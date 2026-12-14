"""运行日志分区、按区复制与异常诊断报告，不连接课程平台。"""

import logging
import os
import threading
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from unipus_helper.log_sections import (classify_section, format_ai_diagnostic_bundle, format_entry_context,
                                        format_plain_section_text, format_section_copy, format_selected_entries,
                                        format_single_entry, format_timeline_copy, section_entries)
from unipus_helper.native_ui import LogListModel, NativeBridge
from unipus_helper.workbench_controller import MAX_LOGS_PER_SECTION, WorkbenchController


def make_controller(**globals_):
    config = SimpleNamespace(username="13800001234", password="secret-pass", api_key="sk-test-key",
                             token_full="", model="demo-model", base_url="https://api.example.com/v1",
                             browser="edge", answer_api_enabled=False, skip_record_mode="skip",
                             score_threshold=80)
    controller = WorkbenchController(bot=SimpleNamespace(config=config),
                                     app_globals=dict({"APP_VERSION": "9.9.9"}, **globals_))
    controller._ready = True
    return controller


class ClassifySectionTests(unittest.TestCase):
    def test_login_and_environment_messages_always_go_to_startup(self):
        self.assertEqual(classify_section("登录状态失效，正在重新登录", operation="run", ready=True), "startup")
        self.assertEqual(classify_section("登录状态失效，正在重新登录", operation="run", ready=True, level="warning"), "startup")
        self.assertEqual(classify_section("本地缓存的 Edge driver 不可用", operation=None, ready=True), "startup")

    def test_operation_and_level_decide_section(self):
        self.assertEqual(classify_section("读取单元目录", operation="scan", ready=True), "scan")
        self.assertEqual(classify_section("扫描完成", operation="scan_unit", ready=True, level="success"), "scan")
        self.assertEqual(classify_section("正在调用 AI 解析题目", operation="run", ready=True, level="info"), "task_info")
        self.assertEqual(classify_section("本页成功填写 3/3 题", operation="run", ready=True, level="success"), "task_result")
        self.assertEqual(classify_section("已跳过跟读/录音任务", operation="quick", ready=True, level="warning"), "task_result")
        self.assertEqual(classify_section("点击下一题失败", operation="run", ready=True, level="error"), "task")
        self.assertEqual(classify_section("正在准备", operation=None, ready=False), "startup")
        self.assertEqual(classify_section("迟到的消息", operation=None, ready=True, fallback="scan"), "scan")
        self.assertEqual(classify_section("迟到的信息", operation=None, ready=True, fallback="task_result", level="info"), "task_info")
        self.assertEqual(classify_section("迟到的提醒", operation=None, ready=True, fallback="task_info", level="warning"), "task_result")


class ControllerSectionTests(unittest.TestCase):
    def setUp(self):
        self.controller = make_controller()
        self.addCleanup(self.controller._closed.set)

    def test_entries_are_tagged_and_task_splits_info_vs_result_and_errors_mirror_to_issue(self):
        c = self.controller
        c._operation = "scan"
        c._add_log("读取第 1 单元", "info")
        c._operation = "run"
        c._add_log("正在解析第 1 题", "info")
        c._add_log("已跳过（跟读/录音任务，保留未完成）：口语练习", "warning")
        c._add_log("本页成功填写 3/3 题", "success")
        c._add_log("点击下一题失败", "error")
        logs = c.snapshot()["logs"]

        self.assertEqual([row["message"] for row in section_entries(logs, "scan")], ["读取第 1 单元"])
        self.assertEqual([row["message"] for row in section_entries(logs, "task_info")], ["正在解析第 1 题"])
        self.assertEqual([row["message"] for row in section_entries(logs, "task_result")], [
            "已跳过（跟读/录音任务，保留未完成）：口语练习",
            "本页成功填写 3/3 题",
        ])
        issue_rows = section_entries(logs, "issue")
        self.assertTrue(any(row["message"] == "点击下一题失败" for row in issue_rows))
        self.assertTrue(any(row.get("incidentId") for row in issue_rows))
        self.assertEqual(len(c.snapshot()["incidents"]), 1)

    def test_each_section_keeps_its_own_history(self):
        c = self.controller
        c._add_log("账号登录成功", "success", section="startup")
        c._add_log("已跳过（无需作答）：阅读材料", "warning", section="task")
        for index in range(MAX_LOGS_PER_SECTION + 5):
            c._add_log(f"任务信息 {index}", "info", section="task")
        logs = c.snapshot()["logs"]
        self.assertEqual(len(section_entries(logs, "task_info")), MAX_LOGS_PER_SECTION)
        self.assertEqual([row["message"] for row in section_entries(logs, "task_result")],
                         ["已跳过（无需作答）：阅读材料"])
        self.assertEqual(section_entries(logs, "startup")[0]["message"], "账号登录成功")

    def test_task_skipped_logs_go_to_task_result_section(self):
        c = self.controller
        c._operation = "run"
        for title, reason in (("口语跟读", "record"), ("写作任务", "no_ai"),
                              ("已完成阅读", "already_completed"), ("背景导读", None)):
            task = {"id": title, "l1_title": title}
            if reason is not None:
                task["skip_reason"] = reason
            c._task_skipped(task)
        logs = c.snapshot()["logs"]
        result_rows = section_entries(logs, "task_result")
        self.assertEqual(len(result_rows), 4)
        self.assertTrue(all(row["level"] == "warning" for row in result_rows))
        self.assertEqual(section_entries(logs, "task_info"), [])

    def test_operation_failure_generates_ai_friendly_report_with_traceback(self):
        c = self.controller

        class FailingSolver:
            config = SimpleNamespace(score_threshold=80)
            processed_hashes = set()

            def clear_stop(self):
                pass

            def _should_stop(self):
                return False

            def solve_current_page(self):
                raise ValueError("选项定位失败 password=secret-pass")

        c.solver = FailingSolver()
        c._add_log("开始处理当前停留的页面", section="task")
        c._operation = "quick"
        c._run_operation("quick")

        incident = c.snapshot()["incidents"][-1]
        report = incident["report"]
        self.assertEqual(incident["section"], "task")
        for expected in ("异常诊断报告 #1", "所属阶段: 任务处理与 AI 调用", "触发操作: 处理当前页",
                         "程序状态: 需要检查", "builtins.ValueError", "Traceback", "solve_current_page",
                         "开始处理当前停留的页面", "程序版本: 9.9.9", "接口域名: api.example.com",
                         "给 AI 的排查提示"):
            self.assertIn(expected, report)
        self.assertNotIn("secret-pass", report)
        self.assertNotIn("sk-test-key", report)
        home = os.path.expanduser("~")
        self.assertNotIn(home, report)

    def test_errors_close_together_merge_into_one_report(self):
        c = self.controller
        c._operation = "run"
        c._add_log("浏览器连接异常，已中断批量处理", "error")
        c._add_log("该任务处理异常，已保留勾选", "error")
        incidents = c.snapshot()["incidents"]
        self.assertEqual(len(incidents), 1)
        self.assertEqual(len(incidents[0]["errors"]), 2)
        self.assertIn("同一时段的错误消息", incidents[0]["report"])

    def test_logged_exceptions_without_gui_message_still_produce_reports(self):
        logger = logging.getLogger("UnipusAI.test.log_sections")
        logger.propagate = False
        controller = make_controller(logger=logger)
        controller._closed.set()
        controller._log_worker.join(timeout=2)
        self.addCleanup(controller.close)
        try:
            raise RuntimeError("登录线程异常")
        except RuntimeError:
            logger.error("登录线程异常: boom", exc_info=True)
        controller._drain_captured_exceptions()

        incident = controller.snapshot()["incidents"][-1]
        self.assertEqual(incident["section"], "startup")
        self.assertIn("RuntimeError: 登录线程异常", incident["report"])
        controller.close()
        self.assertNotIn(controller._exception_capture, logger.handlers)


class SectionCopyTests(unittest.TestCase):
    def test_issue_and_task_sections_copy_expected_entries(self):
        entries = [
            {"id": 1, "time": "10:00:00", "level": "info", "section": "task_info", "issue": False, "message": "普通"},
            {"id": 2, "time": "10:00:01", "level": "warning", "section": "task_result", "issue": False, "message": "已跳过：口语题"},
            {"id": 3, "time": "10:00:02", "level": "success", "section": "task_result", "issue": False, "message": "已完成：听力题"},
            {"id": 4, "time": "10:00:03", "level": "error", "section": "task", "issue": True, "message": "坏了"},
            {"id": 5, "time": "10:00:03", "level": "error", "section": "issue", "issue": True,
             "incidentId": 1, "message": "已生成异常诊断报告 #1"},
        ]
        text = format_section_copy("issue", entries, [{"report": "===== 异常诊断报告 #1 ====="}], version="1.0")
        self.assertIn("【UnipusAI-Helper 运行日志 · 异常与后续处理】", text)
        self.assertIn("10:00:03 [错误] [任务处理与 AI 调用] 坏了", text)
        self.assertNotIn("普通", text)
        self.assertNotIn("已跳过：口语题", text)
        self.assertIn("===== 异常诊断报告 #1 =====", text)

        info_text = format_section_copy("task_info", entries, version="1.0")
        self.assertIn("【UnipusAI-Helper 运行日志 · 任务处理与 AI 调用 · 信息】", info_text)
        self.assertIn("10:00:00 [信息] 普通", info_text)
        self.assertNotIn("已跳过：口语题", info_text)
        self.assertNotIn("异常诊断报告", info_text)

        result_text = format_section_copy("task_result", entries, version="1.0")
        self.assertIn("【UnipusAI-Helper 运行日志 · 任务处理 · 提醒与成功】", result_text)
        self.assertIn("共 2 条（提醒 1 条，成功 1 条）", result_text)
        self.assertIn("10:00:01 [提醒] 已跳过：口语题", result_text)
        self.assertIn("10:00:02 [成功] 已完成：听力题", result_text)
        self.assertNotIn("普通", result_text)
        self.assertNotIn("坏了", result_text)


class SelectedCopyTests(unittest.TestCase):
    ENTRIES = [
        {"id": 1, "time": "10:00:00", "level": "info", "section": "task_info", "issue": False, "message": "第一条"},
        {"id": 2, "time": "10:00:01", "level": "error", "section": "task", "issue": True, "message": "坏了"},
        {"id": 3, "time": "10:00:01", "level": "error", "section": "issue", "issue": True,
         "incidentId": 1, "message": "已生成异常诊断报告 #1（任务处理与 AI 调用）：坏了"},
        {"id": 4, "time": "10:00:05", "level": "success", "section": "task_result", "issue": False, "message": "第四条"},
        {"id": 5, "time": "10:00:06", "level": "warning", "section": "task_result", "issue": False, "message": "跳过提示"},
        {"id": 6, "time": "10:00:07", "level": "info", "section": "task_info", "issue": False, "message": "第六条"},
    ]

    def test_selected_entries_keep_time_order_and_ignore_other_sections(self):
        text, count = format_selected_entries("task_info", self.ENTRIES, [6, "1", 3, 4, 99])
        self.assertEqual(count, 2)
        self.assertEqual(text, "10:00:00 [信息] 第一条\n10:00:07 [信息] 第六条\n")

        res_text, res_count = format_selected_entries("task_result", self.ENTRIES, [5, 1, 4])
        self.assertEqual(res_count, 2)
        self.assertEqual(res_text, "10:00:05 [成功] 第四条\n10:00:06 [提醒] 跳过提示\n")

    def test_issue_section_adds_source_except_report_summary_line(self):
        text, count = format_selected_entries("issue", self.ENTRIES, [3, 2])
        self.assertEqual(count, 2)
        self.assertEqual(text.splitlines(), [
            "10:00:01 [错误] [任务处理与 AI 调用] 坏了",
            "10:00:01 [错误] 已生成异常诊断报告 #1（任务处理与 AI 调用）：坏了",
        ])

    def test_nothing_selected_returns_empty_text(self):
        self.assertEqual(format_selected_entries("task_info", self.ENTRIES, []), ("", 0))


class MoreCopyFormatTests(unittest.TestCase):
    ENTRIES = SelectedCopyTests.ENTRIES

    def test_message_only_selection_drops_time_level_and_source(self):
        text, count = format_selected_entries("issue", self.ENTRIES, [2, 3], message_only=True)
        self.assertEqual(count, 2)
        self.assertEqual(text, "坏了\n已生成异常诊断报告 #1（任务处理与 AI 调用）：坏了\n")

    def test_single_entry_formats_and_missing_id_is_safe(self):
        self.assertEqual(format_single_entry("task_info", self.ENTRIES, 6), ("10:00:07 [信息] 第六条\n", True))
        self.assertEqual(format_single_entry("task_info", self.ENTRIES, "6", message_only=True), ("第六条\n", True))
        self.assertEqual(format_single_entry("issue", self.ENTRIES, 2),
                         ("10:00:01 [错误] [任务处理与 AI 调用] 坏了\n", True))
        # 不在当前分区、不存在、非法 id 都不复制
        self.assertEqual(format_single_entry("task_info", self.ENTRIES, 4), ("", False))
        self.assertEqual(format_single_entry("task_info", self.ENTRIES, 99), ("", False))
        self.assertEqual(format_single_entry("task_info", self.ENTRIES, None), ("", False))

    @staticmethod
    def timeline(count=30):
        sections = ("startup", "scan", "task_info")
        return [{"id": i, "time": f"10:{i:02d}:00", "level": "info", "section": sections[i % 3],
                 "issue": False, "message": f"日志 {i}"} for i in range(1, count + 1)]

    def test_context_marks_target_and_clamps_at_edges(self):
        entries = self.timeline()
        text, count = format_entry_context(entries, 15, before=3, after=3)
        self.assertEqual(count, 7)
        lines = text.splitlines()
        self.assertIn("跨分区时间线", lines[0])
        body = [line for line in lines[3:] if line]
        self.assertEqual([line.split("] ")[-1] for line in body], [f"日志 {i}" for i in range(12, 19)])
        self.assertTrue(body[3].startswith(">>> ") and body[3].endswith("日志 15"))
        self.assertTrue(all(line.startswith("    ") for i, line in enumerate(body) if i != 3))
        self.assertIn("[课程扫描]", body[1])  # 每行带来源分区（日志 13 在课程扫描区）

        self.assertEqual(format_entry_context(entries, 1, before=10, after=2)[1], 3)
        self.assertEqual(format_entry_context(entries, 30, before=2, after=10)[1], 3)
        self.assertEqual(format_entry_context(entries, 999), ("", 0))

    def test_context_of_report_summary_row_is_placed_by_id(self):
        text, count = format_entry_context(self.ENTRIES, 3, before=1, after=1)
        self.assertEqual(count, 3)
        body = [line for line in text.splitlines()[3:] if line]
        self.assertTrue(body[0].endswith("坏了"))
        self.assertTrue(body[1].startswith(">>> ") and "已生成异常诊断报告 #1" in body[1])
        self.assertTrue(body[2].endswith("第四条"))

    def test_timeline_merges_sections_in_order_and_limits_to_latest(self):
        now = datetime(2026, 12, 14, 9, 0, 0)
        text, count = format_timeline_copy(self.ENTRIES, [{"report": "REPORT-1"}], version="1.0", now=now)
        self.assertEqual(count, 5)  # 报告摘要行不重复输出
        self.assertIn("【UnipusAI-Helper 运行日志 · 全部日志（时间线）】", text)
        self.assertIn("共 5 条（错误 1 条，提醒 1 条）", text)
        body = text.split("\n\n", 1)[1]
        self.assertLess(body.index("第一条"), body.index("坏了"))
        self.assertLess(body.index("坏了"), body.index("第六条"))
        self.assertIn("10:00:05 [成功] [任务处理 · 提醒与成功] 第四条", text)
        self.assertIn("REPORT-1", text)

        recent, recent_count = format_timeline_copy(self.timeline(80), [{"report": "REPORT-1"}], limit=50)
        self.assertEqual(recent_count, 50)
        self.assertIn("最近 50 条日志（时间线）", recent)
        self.assertIn("日志 80", recent)
        self.assertIn("日志 31", recent)
        self.assertNotIn("日志 30\n", recent)
        self.assertNotIn("REPORT-1", recent)
        self.assertEqual(format_timeline_copy([], limit=None)[1], 0)

    def test_timeline_and_context_scrub_home_directory(self):
        home = os.path.expanduser("~")
        entries = [{"id": 1, "time": "10:00:00", "level": "info", "section": "startup",
                    "message": f"配置文件 {home}\\app\\config.json"}]
        self.assertNotIn(home, format_timeline_copy(entries)[0])
        self.assertIn("~\\app\\config.json", format_timeline_copy(entries)[0])
        self.assertNotIn(home, format_entry_context(entries, 1)[0])

    def test_plain_section_text_has_no_header(self):
        self.assertEqual(format_plain_section_text("task_info", self.ENTRIES),
                         "10:00:00 [信息] 第一条\n10:00:07 [信息] 第六条")
        self.assertEqual(format_plain_section_text("scan", self.ENTRIES), "")

    def test_ai_bundle_has_sections_and_keeps_everything_when_short(self):
        text = format_ai_diagnostic_bundle(
            self.ENTRIES, [{"report": "===== 异常诊断报告 #1 =====\n错误摘要: 坏了"}],
            environment=["程序版本: 1.0（源码运行）"], progress="已处理 1/3", status="就绪",
            operation="run", version="1.0", log_file="~/logs/ucampus_1.log",
            now=datetime(2026, 12, 14, 9, 0, 0))
        self.assertTrue(text.startswith("# UnipusAI-Helper AI 排查包\n"))
        for heading in ("## 运行环境", "## 任务进度", "## 关键日志（跨分区时间线）",
                        "## 异常诊断报告", "## 详细日志文件", "## 给 AI 的排查提示"):
            self.assertIn(heading, text)
        self.assertIn("- 当前操作：批量处理选中任务", text)
        self.assertIn("- 日志：共 5 条（错误 1 条，提醒 1 条）；异常诊断报告 1 份", text)
        self.assertIn("```text\n10:00:00 [信息] [任务处理与 AI 调用 · 信息] 第一条", text)
        self.assertNotIn("已省略", text)
        self.assertIn("错误摘要: 坏了", text)
        self.assertIn("`~/logs/ucampus_1.log`", text)

    def test_ai_bundle_trims_long_logs_but_keeps_head_errors_and_tail(self):
        entries = [{"id": i, "time": "10:00:00", "level": "info", "section": "task_info",
                    "message": f"常规 {i}"} for i in range(1, 301)]
        for i in (120, 200):
            entries[i - 1].update(level="error", section="task", issue=True, message=f"出错 {i}")
        reports = [{"report": f"REPORT-{n}"} for n in range(1, 6)]
        text = format_ai_diagnostic_bundle(entries, reports, max_lines=120)
        block = text.split("```text\n", 1)[1].split("\n```", 1)[0].splitlines()
        logged = [line for line in block if not line.startswith("...")]
        self.assertLessEqual(len(logged), 120)
        kept = {line.rsplit(" ", 1)[-1] for line in logged}
        for i in list(range(1, 11)) + list(range(117, 124)) + list(range(197, 204)) + list(range(261, 301)):
            self.assertIn(str(i), kept, i)
        self.assertNotIn("50", kept)
        self.assertIn("...（已省略 106 条常规信息日志）...", block)
        self.assertIn("日志较多", text)
        # 诊断报告最多附 3 份（最近的）
        self.assertIn("共 5 份，以下为最近 3 份。", text)
        self.assertNotIn("REPORT-2", text)
        self.assertIn("REPORT-5", text)

        tiny = format_ai_diagnostic_bundle(entries, max_lines=5)
        tiny_block = tiny.split("```text\n", 1)[1].split("\n```", 1)[0].splitlines()
        tiny_logged = [line for line in tiny_block if not line.startswith("...")]
        # 预算很小时优先保留最新的日志
        self.assertEqual([line.rsplit(" ", 1)[-1] for line in tiny_logged], ["296", "297", "298", "299", "300"])


class BridgeMoreCopyTests(unittest.TestCase):
    def setUp(self):
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.controller = make_controller()
        self.addCleanup(self.controller._closed.set)
        self.controller._add_log("启动完成", "success", section="startup")
        self.controller._operation = "run"
        for message in ("第一步", "第二步", "第三步"):
            self.controller._add_log(message)
        self.controller._add_log("提交失败：密码 secret-pass 被拒绝", "error")
        self.controller._operation = None
        self.bridge = NativeBridge(self.controller)
        self.bridge.timer.stop()
        self.bridge.chooseLogSection("task_info")
        self.ids = self.bridge.log_model.allIds()

    def clipboard(self):
        return self.app.clipboard().text()

    def test_single_line_and_message_only(self):
        self.assertTrue(self.bridge.copySingleLog(self.ids[1], False))
        self.assertTrue(self.clipboard().endswith("[信息] 第二步\n"))
        self.assertEqual(self.bridge.notice, "已复制该条日志")
        self.assertTrue(self.bridge.copySingleLog(self.ids[1], True))
        self.assertEqual(self.clipboard(), "第二步\n")
        self.assertEqual(self.bridge.notice, "已复制该条日志正文")
        self.app.clipboard().setText("原内容")
        self.assertFalse(self.bridge.copySingleLog(987654, False))
        self.assertEqual(self.clipboard(), "原内容")

    def test_selected_messages_context_and_timeline(self):
        self.assertEqual(self.bridge.copySelectedMessages([self.ids[2], self.ids[0]]), 2)
        self.assertEqual(self.clipboard(), "第一步\n第三步\n")
        self.assertEqual(self.bridge.notice, "已复制选中的 2 条日志正文")

        self.assertGreater(self.bridge.copyLogContext(self.ids[1], 10), 3)
        copied = self.clipboard()
        self.assertIn(">>> ", copied)
        self.assertIn("启动完成", copied)  # 跨分区
        self.assertIn("跨分区", self.bridge.notice)

        self.assertEqual(self.bridge.copyAllTimeline(0), 5)
        self.assertIn("全部日志（时间线）", self.clipboard())
        self.assertIn("异常诊断报告", self.clipboard())
        self.assertEqual(self.bridge.copyAllTimeline(2), 2)
        self.assertIn("最近 2 条日志（时间线）", self.clipboard())
        self.assertNotIn("secret-pass", self.clipboard())

    def test_empty_timeline_keeps_clipboard(self):
        controller = make_controller()
        self.addCleanup(controller._closed.set)
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        self.app.clipboard().setText("原内容")
        self.assertEqual(bridge.copyAllTimeline(0), 0)
        self.assertEqual(self.clipboard(), "原内容")
        self.assertEqual(bridge.notice, "当前暂无可复制的日志")

    def test_ai_bundle_is_redacted(self):
        self.assertTrue(self.bridge.copyAiBundle())
        text = self.clipboard()
        self.assertIn("# UnipusAI-Helper AI 排查包", text)
        self.assertIn("程序版本: 9.9.9", text)
        self.assertIn("已处理 0/0", text)
        self.assertIn("异常诊断报告 #1", text)
        for secret in ("secret-pass", "sk-test-key", "13800001234", os.path.expanduser("~")):
            self.assertNotIn(secret, text)
        self.assertIn("AI 排查包", self.bridge.notice)

    def test_diagnostic_context_and_log_paths(self):
        handler = logging.FileHandler(os.path.join(tempfile.mkdtemp(), "ucampus_2026.log"), delay=True)
        self.controller.logger = logging.getLogger("test-diagnostic-context")
        self.controller.logger.addHandler(handler)
        self.addCleanup(self.controller.logger.removeHandler, handler)
        self.assertEqual(self.controller.log_file_path(), handler.baseFilename)
        self.assertEqual(self.controller.logs_directory(), Path(handler.baseFilename).parent)
        context = self.controller.diagnostic_context()
        self.assertEqual(context["version"], "9.9.9")
        self.assertTrue(context["log_file"].endswith("ucampus_2026.log"))
        self.assertFalse(any("secret-pass" in line for line in context["environment"]))

        self.controller.logger = None
        self.assertEqual(self.controller.log_file_path(), "")
        self.assertEqual(self.controller.logs_directory().name, "logs")

    def test_export_writes_file_and_cancel_is_silent(self):
        folder = Path(tempfile.mkdtemp())
        self.controller.logs_directory = lambda: folder
        target = folder / "out.log"
        chosen = []

        def choose(default_path, file_filter):
            chosen.append((Path(default_path), file_filter))
            return str(target)

        with patch.object(NativeBridge, "_choose_export_path", side_effect=choose):
            self.assertTrue(self.bridge.exportLogs("timeline"))
        self.assertEqual(chosen[0][0].parent, folder)
        self.assertTrue(chosen[0][0].name.startswith("UnipusAI-Helper-logs-") and chosen[0][0].suffix == ".log")
        self.assertIn("全部日志（时间线）", target.read_text(encoding="utf-8"))
        self.assertIn("已导出日志到", self.bridge.notice)

        with patch.object(NativeBridge, "_choose_export_path", side_effect=choose):
            self.assertTrue(self.bridge.exportLogs("ai"))
        self.assertEqual(chosen[1][0].suffix, ".md")
        self.assertIn("# UnipusAI-Helper AI 排查包", target.read_text(encoding="utf-8"))

        with patch.object(NativeBridge, "_choose_export_path", side_effect=choose):
            self.assertTrue(self.bridge.exportLogs("section"))
        self.assertIn("任务处理与 AI 调用 · 信息", target.read_text(encoding="utf-8"))

        self.bridge._notice = "before"
        with patch.object(NativeBridge, "_choose_export_path", return_value=""):
            self.assertFalse(self.bridge.exportLogs("timeline"))
        self.assertEqual(self.bridge.notice, "before")

    def test_open_logs_folder_creates_and_opens_directory(self):
        folder = Path(tempfile.mkdtemp()) / "logs" / "nested"
        self.controller.logs_directory = lambda: folder
        with patch.object(NativeBridge, "_open_local_path", return_value=True) as opener:
            self.assertTrue(self.bridge.openLogsFolder())
        opener.assert_called_once_with(folder)
        self.assertTrue(folder.is_dir())
        self.assertIn("已打开日志目录", self.bridge.notice)
        with patch.object(NativeBridge, "_open_local_path", return_value=False):
            self.assertFalse(self.bridge.openLogsFolder())
        self.assertIn("无法打开日志目录", self.bridge.notice)

    def test_section_plain_text_follows_active_section(self):
        self.assertEqual(self.bridge.getSectionPlainText().splitlines()[-1].split("] ", 1)[1], "第三步")
        self.bridge.chooseLogSection("startup")
        self.assertTrue(self.bridge.getSectionPlainText().endswith("[成功] 启动完成"))


class LogListModelTests(unittest.TestCase):
    @staticmethod
    def rows(ids, extra=None):
        extra = extra or {}
        return [dict({"id": i, "time": "10:00:00", "level": "info", "message": f"日志 {i}"}, **extra.get(i, {}))
                for i in ids]

    def setUp(self):
        self.model = LogListModel()
        self.events = []
        self.model.rowsInserted.connect(lambda _p, a, b: self.events.append(("insert", a, b)))
        self.model.rowsRemoved.connect(lambda _p, a, b: self.events.append(("remove", a, b)))
        self.model.dataChanged.connect(lambda a, b, _r: self.events.append(("change", a.row(), b.row())))
        self.model.modelReset.connect(lambda: self.events.append(("reset",)))

    def ids(self):
        return self.model.allIds()

    def test_append_and_head_trim_are_incremental(self):
        self.model.update(self.rows(range(1, 6)))
        self.assertEqual(self.events, [("insert", 0, 4)])
        self.events.clear()
        self.model.update(self.rows(range(1, 9)))
        self.assertEqual(self.events, [("insert", 5, 7)])
        self.events.clear()
        # 超过上限时头部旧日志被裁剪、尾部追加
        self.model.update(self.rows(range(3, 11)))
        self.assertEqual(self.events, [("remove", 0, 1), ("insert", 6, 7)])
        self.assertEqual(self.ids(), list(range(3, 11)))
        self.assertEqual(self.model.indexOfId(3), 0)
        self.assertEqual(self.model.indexOfId(1), -1)
        self.assertEqual(self.model.idsBetween(5, 2), [5, 6, 7, 8])
        self.assertEqual(self.model.existingIds([1, 4, 10, "x"]), [4, 10])
        self.assertNotIn(("reset",), self.events)

    def test_middle_removal_and_content_update(self):
        self.model.update(self.rows([1, 2, 3, 4, 5]))
        self.events.clear()
        self.model.update(self.rows([1, 3, 5, 6], {5: {"message": "已补全摘要"}}))
        self.assertEqual(self.events, [("remove", 3, 3), ("remove", 1, 1), ("change", 2, 2), ("insert", 3, 3)])
        self.assertEqual(self.ids(), [1, 3, 5, 6])
        index = self.model.index(2)
        message_role = next(role for role, name in self.model.roleNames().items() if name == b"message")
        self.assertEqual(self.model.data(index, message_role), "已补全摘要")

    def test_section_switch_replaces_rows_and_out_of_order_resets(self):
        self.model.update(self.rows([1, 2]))
        self.model.update(self.rows([7, 9]))
        self.assertEqual(self.ids(), [7, 9])
        self.events.clear()
        self.model.update(self.rows([9, 7]))
        self.assertEqual(self.events, [("reset",)])
        self.model.update([])
        self.assertEqual(self.model.rowCount(), 0)

    def test_500_entry_trim_keeps_model_in_sync_with_controller(self):
        controller = make_controller()
        self.addCleanup(controller._closed.set)
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        bridge.chooseLogSection("task_info")
        for index in range(MAX_LOGS_PER_SECTION):
            controller._add_log(f"任务日志 {index}", section="task")
        bridge.refresh()
        first_ids = bridge.log_model.allIds()
        self.assertEqual(len(first_ids), MAX_LOGS_PER_SECTION)
        events = []
        bridge.log_model.modelReset.connect(lambda: events.append("reset"))
        for index in range(7):
            controller._add_log(f"新日志 {index}", section="task")
        bridge.refresh()
        expected = [row["id"] for row in section_entries(controller.snapshot()["logs"], "task_info")]
        self.assertEqual(bridge.log_model.allIds(), expected)
        self.assertEqual(bridge.log_model.allIds()[:-7], first_ids[7:])
        self.assertEqual(events, [])


class BridgeSectionTests(unittest.TestCase):
    def test_bridge_filters_by_section_and_copies_section_and_incident(self):
        app = QGuiApplication.instance() or QGuiApplication([])
        controller = make_controller()
        self.addCleanup(controller._closed.set)
        controller._operation = "scan"
        controller._add_log("扫描第 2 单元")
        controller._operation = "run"
        controller._add_log("正在解析选择题", "info")
        controller._add_log("已跳过（跟读/录音任务，保留未完成）：口语练习", "warning")
        controller._add_log("已完成：听力理解，得分 100", "success")
        controller._add_log("提交失败或未进入已批改状态", "error")
        controller._operation = None

        bridge = NativeBridge(controller)
        bridge.timer.stop()
        self.assertEqual(bridge.activeLogSection, "startup")
        sections = {row["id"]: row for row in bridge.state["logSections"]}
        self.assertEqual(list(sections.keys()), ["startup", "scan", "task_info", "task_result", "issue"])
        self.assertEqual(sections["scan"]["count"], 1)
        self.assertEqual(sections["task_info"]["count"], 1)
        self.assertEqual(sections["task_result"]["count"], 2)
        self.assertEqual(sections["task_result"]["warnings"], 1)
        self.assertEqual(sections["issue"]["count"], 2)

        bridge.chooseLogSection("scan")
        self.assertEqual([row["message"] for row in bridge.state["logs"]], ["扫描第 2 单元"])
        bridge.copyLogs()
        self.assertIn("课程扫描", app.clipboard().text())
        self.assertIn("扫描第 2 单元", app.clipboard().text())

        bridge.chooseLogSection("task_result")
        self.assertEqual([row["message"] for row in bridge.state["logs"]], [
            "已跳过（跟读/录音任务，保留未完成）：口语练习",
            "已完成：听力理解，得分 100",
        ])
        bridge.copyLogs()
        copied = app.clipboard().text()
        self.assertIn("任务处理 · 提醒与成功", copied)
        self.assertIn("提醒 1 条，成功 1 条", copied)
        self.assertIn("已跳过（跟读/录音任务，保留未完成）：口语练习", copied)
        self.assertNotIn("正在解析选择题", copied)

        bridge.chooseLogSection("issue")
        rows = bridge.state["logs"]
        self.assertEqual(rows[0]["source"], "任务处理与 AI 调用")
        incident_id = next(row["incidentId"] for row in rows if row["incidentId"])
        bridge.copyIncident(incident_id)
        self.assertIn("异常诊断报告 #1", app.clipboard().text())
        self.assertIn("诊断报告", bridge.notice)

    def test_bridge_copies_selected_logs_and_updates_notice(self):
        app = QGuiApplication.instance() or QGuiApplication([])
        controller = make_controller()
        self.addCleanup(controller._closed.set)
        controller._operation = "run"
        for message in ("第一步", "第二步", "第三步"):
            controller._add_log(message)
        controller._operation = None
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        bridge.chooseLogSection("task_info")
        ids = bridge.log_model.allIds()
        self.assertEqual(len(ids), 3)

        self.assertEqual(bridge.copySelectedLogs([ids[2], ids[0]]), 2)
        lines = app.clipboard().text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("[信息] 第一步"))
        self.assertTrue(lines[1].endswith("[信息] 第三步"))
        self.assertEqual(bridge.notice, "已复制选中的 2 条日志")

        app.clipboard().setText("原内容")
        self.assertEqual(bridge.copySelectedLogs([987654]), 0)
        self.assertEqual(app.clipboard().text(), "原内容")
        self.assertIn("重新选择", bridge.notice)


if __name__ == "__main__":
    unittest.main()
