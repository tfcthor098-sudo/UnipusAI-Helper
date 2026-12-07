"""运行日志分区、按区复制与异常诊断报告，不连接课程平台。"""

import logging
import os
import threading
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QGuiApplication

from unipus_helper.log_sections import classify_section, format_section_copy, section_entries
from unipus_helper.native_ui import NativeBridge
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
        self.assertEqual(classify_section("本地缓存的 Edge driver 不可用", operation=None, ready=True), "startup")

    def test_operation_decides_stage(self):
        self.assertEqual(classify_section("读取单元目录", operation="scan", ready=True), "scan")
        self.assertEqual(classify_section("读取单元目录", operation="scan_unit", ready=True), "scan")
        self.assertEqual(classify_section("本页成功填写 3/3 题", operation="run", ready=True), "task")
        self.assertEqual(classify_section("本页成功填写 3/3 题", operation="quick", ready=True), "task")
        self.assertEqual(classify_section("正在准备", operation=None, ready=False), "startup")
        self.assertEqual(classify_section("迟到的消息", operation=None, ready=True, fallback="scan"), "scan")


class ControllerSectionTests(unittest.TestCase):
    def setUp(self):
        self.controller = make_controller()
        self.addCleanup(self.controller._closed.set)

    def test_entries_are_tagged_and_errors_are_mirrored_to_issue_section(self):
        c = self.controller
        c._operation = "scan"
        c._add_log("读取第 1 单元", "info")
        c._operation = "run"
        c._add_log("本页成功填写 3/3 题", "success")
        c._add_log("点击下一题失败", "error")
        logs = c.snapshot()["logs"]

        self.assertEqual([row["message"] for row in section_entries(logs, "scan")], ["读取第 1 单元"])
        task_messages = [row["message"] for row in section_entries(logs, "task")]
        self.assertEqual(task_messages, ["本页成功填写 3/3 题", "点击下一题失败"])
        issue_rows = section_entries(logs, "issue")
        self.assertTrue(any(row["message"] == "点击下一题失败" for row in issue_rows))
        self.assertTrue(any(row.get("incidentId") for row in issue_rows))
        self.assertEqual(len(c.snapshot()["incidents"]), 1)

    def test_each_section_keeps_its_own_history(self):
        c = self.controller
        c._add_log("账号登录成功", "success", section="startup")
        for index in range(MAX_LOGS_PER_SECTION + 5):
            c._add_log(f"任务日志 {index}", section="task")
        logs = c.snapshot()["logs"]
        self.assertEqual(len(section_entries(logs, "task")), MAX_LOGS_PER_SECTION)
        self.assertEqual(section_entries(logs, "startup")[0]["message"], "账号登录成功")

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
    def test_issue_section_copy_includes_source_stage_and_full_reports(self):
        entries = [
            {"id": 1, "time": "10:00:00", "level": "info", "section": "task", "issue": False, "message": "普通"},
            {"id": 2, "time": "10:00:01", "level": "error", "section": "task", "issue": True, "message": "坏了"},
            {"id": 3, "time": "10:00:01", "level": "error", "section": "issue", "issue": True,
             "incidentId": 1, "message": "已生成异常诊断报告 #1"},
        ]
        text = format_section_copy("issue", entries, [{"report": "===== 异常诊断报告 #1 ====="}], version="1.0")
        self.assertIn("【UnipusAI-Helper 运行日志 · 异常与后续处理】", text)
        self.assertIn("10:00:01 [错误] [任务处理与 AI 调用] 坏了", text)
        self.assertNotIn("普通", text)
        self.assertIn("===== 异常诊断报告 #1 =====", text)

        task_text = format_section_copy("task", entries, version="1.0")
        self.assertIn("10:00:00 [信息] 普通", task_text)
        self.assertNotIn("异常诊断报告", task_text)


class BridgeSectionTests(unittest.TestCase):
    def test_bridge_filters_by_section_and_copies_section_and_incident(self):
        app = QGuiApplication.instance() or QGuiApplication([])
        controller = make_controller()
        self.addCleanup(controller._closed.set)
        controller._operation = "scan"
        controller._add_log("扫描第 2 单元")
        controller._operation = "run"
        controller._add_log("提交失败或未进入已批改状态", "error")
        controller._operation = None

        bridge = NativeBridge(controller)
        bridge.timer.stop()
        self.assertEqual(bridge.activeLogSection, "startup")
        counts = {row["id"]: row["count"] for row in bridge.state["logSections"]}
        self.assertEqual(counts["scan"], 1)
        self.assertEqual(counts["task"], 1)
        self.assertEqual(counts["issue"], 2)

        bridge.chooseLogSection("scan")
        self.assertEqual([row["message"] for row in bridge.state["logs"]], ["扫描第 2 单元"])
        bridge.copyLogs()
        self.assertIn("课程扫描", app.clipboard().text())
        self.assertIn("扫描第 2 单元", app.clipboard().text())

        bridge.chooseLogSection("issue")
        rows = bridge.state["logs"]
        self.assertEqual(rows[0]["source"], "任务处理与 AI 调用")
        incident_id = next(row["incidentId"] for row in rows if row["incidentId"])
        bridge.copyIncident(incident_id)
        self.assertIn("异常诊断报告 #1", app.clipboard().text())
        self.assertIn("诊断报告", bridge.notice)


if __name__ == "__main__":
    unittest.main()
