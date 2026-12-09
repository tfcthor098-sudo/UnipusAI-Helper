"""运行日志分区、按区复制与异常诊断报告，不连接课程平台。"""

import logging
import os
import threading
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

from unipus_helper.log_sections import (classify_section, format_section_copy, format_selected_entries,
                                        section_entries)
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
