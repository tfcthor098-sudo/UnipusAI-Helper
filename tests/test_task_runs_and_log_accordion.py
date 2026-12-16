"""「任务处理」轮次折叠页、低分/跳过重做与「运行日志」按轮次折叠隔离的离线测试。"""

from __future__ import annotations

import os
import queue
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from unipus_helper.log_sections import format_ai_diagnostic_bundle, format_entry_context, format_timeline_copy
from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.run_history import (
    MAX_LOG_RUNS, build_run_title, create_run_record, finalize_run_record,
    hydrate_run_record, record_task_outcome, task_identity_key,
)
from unipus_helper.system_tray import SystemTray
from unipus_helper.workbench_controller import MAX_LOGS_PER_SECTION, WorkbenchController

APP = QApplication.instance() or QApplication([])

COURSE_URL = "https://ucloud.unipus.cn/app/cmgt/resource-detail/course-abc"


def make_task(tid, title, *, unit="Unit 1", unit_id="u1", section="Section A",
              status="todo", score=None, is_scored=True, is_compulsory=True, **extra):
    task = {
        "id": tid, "l1_title": title, "display": title,
        "unit_label": unit, "unit_name": unit, "_unit_id": unit_id,
        "section": section, "_directory_url": COURSE_URL,
        "status": status, "score": score, "is_scored": is_scored,
        "is_compulsory": is_compulsory,
    }
    task.update(extra)
    return task


def make_controller(tasks=None, solver=None):
    config = SimpleNamespace(
        username="13800001234", password="secret-pass", api_key="sk-test-key",
        token_full="", model="demo-model", base_url="https://api.example.com/v1",
        browser="edge", answer_api_enabled=False, skip_record_mode="skip",
        score_threshold=80,
    )
    if solver is None:
        solver = mock.Mock()
        solver.config = config
        solver.processed_hashes = set()
        solver._should_stop.return_value = False
        solver._is_fatal_driver_error.return_value = False
        solver._is_window_closed_error.return_value = False
    controller = WorkbenchController(
        driver=mock.Mock(), solver=solver, bot=SimpleNamespace(config=config),
        app_globals={"APP_VERSION": "9.9.9"},
    )
    controller._ready = True
    if tasks is not None:
        controller._tasks = list(tasks)
    return controller


class StaticConfig(QObject):
    saved = Signal(str, bool)
    firstRun = Property(bool, lambda self: False, constant=True)
    values = Property("QVariantMap", lambda self: {}, constant=True)


class RunHistoryUnitTests(unittest.TestCase):
    def test_build_run_title_covers_scopes_and_actions(self):
        t1 = make_task("t1", "Reading comprehension", unit="Unit 1")
        t2 = make_task("t2", "Vocabulary", unit="Unit 1")
        t3 = make_task("t3", "Listening", unit="Unit 2", unit_id="u2")
        hw1 = {"id": "hw-0", "kind": "homework", "l1_title": "阅读5-Book 1", "_homework_tab": "pending", "_homework_id": "h1"}
        hw2 = {"id": "hw-1", "kind": "homework", "l1_title": "综合测验", "_homework_tab": "reviewed", "_homework_id": "h2"}

        self.assertEqual(build_run_title(1, "run", started_at="20:10:05", tasks=[t1]),
                         "#1 · 20:10 · 批量处理 · Unit 1 · Reading comprehension")
        self.assertEqual(build_run_title(2, "run", started_at="20:15:00", tasks=[t1, t2]),
                         "#2 · 20:15 · 批量处理 · Unit 1（2 项）")
        self.assertEqual(build_run_title(3, "run", started_at="20:20:00", tasks=[t1, t3]),
                         "#3 · 20:20 · 批量处理 · Unit 1 等 2 单元（2 项）")
        self.assertEqual(build_run_title(4, "run", started_at="20:25:00", tasks=[hw1, hw2]),
                         "#4 · 20:25 · 批量处理 · 我的作业（2 项）")
        self.assertEqual(build_run_title(5, "run", action_label="重做处理", started_at="20:30:00", tasks=[t1, t2]),
                         "#5 · 20:30 · 重做处理 · Unit 1（2 项）")
        self.assertEqual(build_run_title(6, "quick", started_at="20:35:00"), "#6 · 20:35 · 处理当前页")
        self.assertEqual(build_run_title(7, "scan", started_at="20:40:00"), "#7 · 20:40 · 扫描全部单元")

    def test_hydrate_matches_tasks_across_rescan_id_changes_and_blocks_missing(self):
        old_low = make_task("task-0", "Critical thinking", status="done", score=58)
        old_skip = make_task("task-1", "Oral aloud", status="todo", score=None)
        old_unavail = make_task("task-2", "Locked quiz", status="done", score=40, redo_unavailable=True)
        run = create_run_record(1, "run", tasks=[old_low, old_skip, old_unavail], now=datetime(2026, 12, 16, 10, 0, 0))
        record_task_outcome(run, old_low, "done")
        record_task_outcome(run, old_skip, "skipped", detail="跟读跳过", skip_reason="record")
        record_task_outcome(run, old_unavail, "skip_finished", detail="平台限制重做")
        finalize_run_record(run, status="done", tasks=[old_low, old_skip, old_unavail])

        # 重新扫描后：taskId 全部移位，old_low 分数刷新为 64（仍低分），old_unavail 不再在列表里
        rescanned = [
            make_task("task-0", "Unrelated task", status="todo"),
            make_task("task-5", "Critical thinking", status="done", score=64),
            make_task("task-6", "Oral aloud", status="todo", score=None),
        ]
        view = hydrate_run_record(run, rescanned, score_threshold=80, skip_record_mode="skip")
        items = view["tasks"]

        self.assertEqual(items[0]["resolvedTaskId"], "task-5")
        self.assertTrue(items[0]["inCurrentTasks"])
        self.assertEqual(items[0]["scoreAfter"], 64)
        self.assertEqual(items[0]["scoreChangeText"], "58 → 64 分")
        self.assertTrue(items[0]["canRedo"])
        self.assertEqual(items[0]["redoKind"], "low_score")

        self.assertEqual(items[1]["resolvedTaskId"], "task-6")
        self.assertTrue(items[1]["canRedo"])
        self.assertEqual(items[1]["redoKind"], "skipped")
        self.assertIn("跳过跟读/录音", items[1]["redoHint"])

        self.assertFalse(items[2]["inCurrentTasks"])
        self.assertFalse(items[2]["canRedo"])
        self.assertFalse(items[2]["canRescore"])
        self.assertEqual(view["redoLowIds"], ["task-5"])
        self.assertEqual(view["redoSkippedIds"], ["task-6"])
        self.assertEqual(task_identity_key(old_low), task_identity_key(rescanned[1]))


    def test_skip_finished_label_separates_platform_restriction_from_unconfirmed_entry(self):
        locked = make_task("task-0", "Locked quiz", status="done", score=40, redo_unavailable=True)
        unsure = make_task("task-1", "Writing task", status="done", score=46, redo_unconfirmed=True,
                           redo_unavailable=False)
        run = create_run_record(1, "run", tasks=[locked, unsure], now=datetime(2026, 12, 16, 15, 0, 0))
        record_task_outcome(run, locked, "skip_finished", detail="平台限制重做，已保留原成绩")
        record_task_outcome(run, unsure, "skip_finished", detail="重做入口未确认，已保留原成绩")
        self.assertEqual([i["outcomeLabel"] for i in run["tasks"]], ["无法重做", "入口未确认"])

        items = hydrate_run_record(run, [locked, unsure], score_threshold=80)["tasks"]
        self.assertEqual((items[0]["outcomeLabel"], items[0]["canRedo"]), ("无法重做", False))
        self.assertEqual((items[1]["outcomeLabel"], items[1]["canRedo"]), ("入口未确认", True))

        # 平台后来明确限制：徽章跟着变；之后重做成功、两个标记都清掉：保留当轮记录的文案
        unsure["redo_unavailable"] = True
        self.assertEqual(hydrate_run_record(run, [locked, unsure], score_threshold=80)["tasks"][1]["outcomeLabel"],
                         "无法重做")
        unsure.pop("redo_unavailable")
        unsure.pop("redo_unconfirmed")
        self.assertEqual(hydrate_run_record(run, [locked, unsure], score_threshold=80)["tasks"][1]["outcomeLabel"],
                         "入口未确认")

    def test_task_done_counts_redone_tasks_once(self):
        controller = make_controller()
        controller._add_log = mock.Mock()
        redone = make_task("task-0", "Quiz", status="done", score=50, _batch_initially_completed=True,
                           session_score=90)
        fresh = make_task("task-1", "Reading", status="todo", session_score=88)
        controller._selected = {"task-0", "task-1"}
        controller._task_done(redone)
        controller._task_done(fresh)
        self.assertEqual((controller._redone_completed, controller._newly_completed,
                          controller._already_completed, controller._completed), (1, 1, 0, 2))


class LogRunIsolationTests(unittest.TestCase):
    def setUp(self):
        self.controller = make_controller()
        self.controller._closed.set()
        self.controller._log_worker.join(timeout=2)
        self.controller._closed.clear()
        self.addCleanup(self.controller._closed.set)

    def test_incidents_never_merge_across_runs_and_context_is_isolated(self):
        c = self.controller
        t1 = make_task("t1", "Task One")
        t2 = make_task("t2", "Task Two")
        c._tasks = [t1, t2]

        c._begin_log_run("run", tasks=[t1])
        c._operation = "run"
        c._add_log("第一轮准备步骤", "info")
        c._add_log("第一轮提交超时报错", "error")
        c._finish_log_run(status="error", error_message="第一轮提交超时报错")

        # 紧接着 1 秒内开启第二轮并再次报错：绝不合并为同一份报告，也不串日志
        c._begin_log_run("run", tasks=[t2])
        c._add_log("第二轮准备步骤", "info")
        c._add_log("第二轮网络异常", "error")
        c._finish_log_run(status="error", error_message="第二轮网络异常")
        c._operation = None

        snap = c.snapshot()
        incidents = snap["incidents"]
        self.assertEqual(len(incidents), 2)
        self.assertEqual(incidents[0]["runId"], 1)
        self.assertEqual(incidents[1]["runId"], 2)
        self.assertIn("第一轮准备步骤", incidents[0]["report"])
        self.assertNotIn("第二轮准备步骤", incidents[0]["report"])
        self.assertIn("第二轮准备步骤", incidents[1]["report"])
        self.assertNotIn("第一轮准备步骤", incidents[1]["report"])
        self.assertNotIn("第一轮提交超时报错", incidents[1]["report"])

        # 同轮上下文提取不越界到另一轮
        logs = snap["logs"]
        r2_err = next(row for row in logs if row["message"] == "第二轮网络异常")
        ctx_text, _cnt = format_entry_context(logs, r2_err["id"], before=10, after=10)
        self.assertIn("第 2 轮", ctx_text)
        self.assertIn("第二轮准备步骤", ctx_text)
        self.assertNotIn("第一轮准备步骤", ctx_text)

    def test_second_run_550_logs_never_evict_first_run_and_queue_flushes_cleanly(self):
        c = self.controller
        c._begin_log_run("run")
        c._operation = "run"
        c._add_log("第一轮关键日志", "info")
        c._add_log("第一轮核心报错", "error")
        # 模拟第一轮结束瞬间还有一条 print() 留在后台队列未消费
        c.gui_log_queue.put("第一轮队列末尾迟到日志")
        c._finish_log_run(status="error")

        c._begin_log_run("run")
        for i in range(MAX_LOGS_PER_SECTION + 50):
            c._add_log(f"第二轮刷屏 {i}", "info")
        c._finish_log_run(status="done")
        c._operation = None

        logs = c.snapshot()["logs"]
        r1_msgs = [row["message"] for row in logs if row.get("runId") == 1 and not row.get("incidentId")]
        r2_info = [row for row in logs if row.get("runId") == 2 and row.get("section") == "task_info"]
        self.assertEqual(r1_msgs, ["第一轮关键日志", "第一轮核心报错", "第一轮队列末尾迟到日志"])
        self.assertEqual(len(r2_info), MAX_LOGS_PER_SECTION)

    def test_prune_old_runs_evicts_clean_runs_before_error_runs(self):
        c = self.controller
        c._operation = "run"
        c._begin_log_run("run")
        c._add_log("第 1 轮重要报错", "error")
        c._finish_log_run(status="error")

        for idx in range(MAX_LOG_RUNS + 2):
            c._begin_log_run("run")
            c._add_log(f"正常轮次 {idx}", "info")
            c._finish_log_run(status="done")
        c._operation = None

        run_ids = [r["id"] for r in c.snapshot()["logRuns"] if r["id"] > 0]
        self.assertEqual(len(run_ids), MAX_LOG_RUNS)
        self.assertIn(1, run_ids, "含错误的早期轮次应被优先保留")
        self.assertNotIn(2, run_ids, "更早的无错误轮次应先被淘汰")

    def test_bridge_copy_run_logs_and_scoped_ai_bundle_are_clean(self):
        c = self.controller
        t1 = make_task("t1", "Reading A", status="todo")
        t2 = make_task("t2", "Reading B", status="todo")
        c._tasks = [t1, t2]
        c._add_log("账号登录成功", "success", section="startup")

        c._operation = "run"
        c._begin_log_run("run", tasks=[t1])
        c._add_log("第 1 轮处理 Reading A", "info")
        c._add_log("第 1 轮失败报错", "error")
        c._record_run_task(t1, "error", detail="提交超时")
        c._finish_log_run(status="error")

        c._begin_log_run("run", tasks=[t2])
        c._add_log("第 2 轮处理 Reading B", "info")
        c._task_done(t2)
        c._finish_log_run(status="done")
        c._operation = None

        bridge = NativeBridge(c)
        bridge.timer.stop()

        # 不展开直接复制第 1 轮 AI 排查包与时间线
        self.assertTrue(bridge.copyRunLogs(1, "ai"))
        ai_text = APP.clipboard().text()
        self.assertIn("# UnipusAI-Helper AI 排查包", ai_text)
        self.assertIn("## 本轮任务清单", ai_text)
        self.assertIn("Reading A", ai_text)
        self.assertIn("第 1 轮失败报错", ai_text)
        self.assertNotIn("第 2 轮处理 Reading B", ai_text)
        self.assertNotIn("Reading B", ai_text)

        self.assertTrue(bridge.copyRunLogs(1, "timeline"))
        tl_text = APP.clipboard().text()
        self.assertIn("第 1 轮处理 Reading A", tl_text)
        self.assertNotIn("第 2 轮处理 Reading B", tl_text)

        # 切换到第 1 轮后，分区计数、文本模式与复制全部只针对第 1 轮
        bridge.chooseLogRun(1)
        sections = {row["id"]: row["count"] for row in bridge.state["logSections"]}
        self.assertEqual(sections["task_info"], 1)
        self.assertEqual(sections["issue"], 2)  # 错误行 + 诊断报告摘要行
        bridge.chooseLogSection("task_info")
        self.assertIn("第 1 轮处理 Reading A", bridge.getSectionPlainText())
        self.assertNotIn("第 2 轮", bridge.getSectionPlainText())

        # include_all_runs=True 可在单轮视图下按需导出全部轮次
        self.assertGreaterEqual(bridge.copyAllTimeline(0, True), 4)
        all_text = APP.clipboard().text()
        self.assertIn("第 1 轮处理 Reading A", all_text)
        self.assertIn("第 2 轮处理 Reading B", all_text)

        # 直接校验格式化纯函数附带轮次标题
        run1 = next(r for r in bridge.state["logRuns"] if r["id"] == 1)
        bundle = format_ai_diagnostic_bundle(
            [r for r in c.snapshot()["logs"] if r.get("runId") == 1],
            [inc for inc in c.snapshot()["incidents"] if inc.get("runId") == 1],
            run=run1,
        )
        self.assertIn(f"日志范围：{run1['title']}", bundle)
        tl_direct, _ = format_timeline_copy([r for r in c.snapshot()["logs"] if r.get("runId") == 1], run=run1)
        self.assertIn(run1["title"], tl_direct)


class TaskRunActionsTests(unittest.TestCase):
    def test_redo_and_rescore_by_ids_respect_safety_guard_and_refresh_scores(self):
        high = make_task("t-high", "High Score", status="done", score=92)
        low = make_task("t-low", "Low Score", status="done", score=58)
        locked = make_task("t-locked", "Locked Low", status="done", score=40, redo_unavailable=True)
        skipped = make_task("t-skip", "Skipped Task", status="todo", score=None)
        unscored_done = make_task("t-noscore", "No Score Done", status="done", score=None)
        hw_sub = {"id": "hw-0", "kind": "homework", "l1_title": "已交作业", "_homework_tab": "reviewed",
                  "status": "done", "score": 80, "is_scored": True, "redo_unavailable": True}

        solver = mock.Mock()
        solver.config = SimpleNamespace(score_threshold=80, skip_record_mode="off")
        solver._should_stop.return_value = False
        solver._is_fatal_driver_error.return_value = False
        solver._is_window_closed_error.return_value = False
        seen_batch = []

        def fake_process(tabs, on_task_done, on_task_skipped, on_task_skip_finished):
            seen_batch.extend((t["id"], bool(t.get("redo_requested"))) for t in tabs)
            for t in tabs:
                t["score"] = 95
                t["session_score"] = 95
                on_task_done(t)
            return True

        solver.process_selected_tabs.side_effect = fake_process
        solver.read_task_page_score.side_effect = lambda t, _url: (96.0, "页面确认")

        c = make_controller([high, low, locked, skipped, unscored_done, hw_sub], solver=solver)
        c._refresh_task_grades = lambda **_kw: None
        c._ensure_sso_session_fresh = lambda: True
        c._selected = {"t-skip"}
        self.addCleanup(c._closed.set)

        # 高分已完成、不可重做、已提交作业全部被拒绝
        refused = c.start_run_for_ids(["t-high", "t-locked", "hw-0"])
        self.assertFalse(refused["ok"])
        self.assertEqual(c._selected, {"t-skip"}, "失败时不改动主列表勾选")

        # 重做低分 + 跳过：低分自动设 redo_requested=True，且不污染主列表其他勾选
        res = c.start_run_for_ids(["t-high", "t-low", "t-skip"], action_label="重做处理")
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 2)
        c._worker.join(timeout=3)
        self.assertEqual(seen_batch, [("t-low", True), ("t-skip", False)])
        snap = c.snapshot()
        self.assertEqual(snap["taskRuns"][0]["actionName"], "重做处理")
        self.assertEqual(snap["taskRuns"][0]["status"], "done")
        self.assertEqual(snap["runSummarySeq"], 1)

        # 只读查分：即使主列表不允许勾选高分/无分已完成任务，start_rescore_for_ids 也能正常查分
        rescore = c.start_rescore_for_ids(["t-high", "t-noscore"])
        self.assertTrue(rescore["ok"])
        c._worker.join(timeout=3)
        self.assertEqual(unscored_done["score"], 96.0)
        self.assertEqual(c.snapshot()["taskRuns"][0]["actionName"], "重新查分")


class TrayRunNotificationTests(unittest.TestCase):
    def test_tray_notifies_only_when_window_inactive_and_handles_click(self):
        fake_window = mock.Mock()
        fake_window.isVisible.return_value = False
        fake_window.isActive.return_value = False
        fake_window.windowState.return_value = Qt.WindowState.WindowNoState
        fake_window.hiddenToTray = mock.Mock()

        with mock.patch.object(SystemTray, "supported", return_value=True), \
                mock.patch("unipus_helper.system_tray.QSystemTrayIcon.show"), \
                mock.patch("unipus_helper.system_tray.QSystemTrayIcon.showMessage") as show_msg:
            tray = SystemTray(APP, fake_window, QIcon())
            self.addCleanup(tray.dispose)
            run = {"id": 3, "title": "#3 · 20:10 · 批量处理 · Unit 1（2 项）",
                   "status": "done", "summaryText": "新完成 2",
                   "tasks": [{"title": "Reading"}, {"title": "Listening"}]}
            clicked = []
            tray.notify_run_finished(run, on_click=lambda: clicked.append(3))
            show_msg.assert_called_once()
            self.assertIn("完成", show_msg.call_args.args[0])
            self.assertIn("Reading、Listening", show_msg.call_args.args[1])

            tray._on_message_clicked()
            self.assertEqual(clicked, [3])
            fake_window.show.assert_called_once()

            # 窗口在前台激活时不重复弹桌面通知
            fake_window.isVisible.return_value = True
            fake_window.isActive.return_value = True
            tray.notify_run_finished(run)
            show_msg.assert_called_once()


class TaskRunsAndLogAccordionQmlTests(unittest.TestCase):
    def setUp(self):
        QQuickStyle.setStyle("Basic")
        self.t1 = make_task("task-0", "Critical thinking", status="done", score=58)
        self.t2 = make_task("task-1", "Oral practice", status="todo", score=None)
        self.t3 = make_task("task-2", "Reading comprehension", status="done", score=94)
        self.controller = make_controller([self.t1, self.t2, self.t3])
        self.controller._closed.set()
        self.controller._log_worker.join(timeout=2)
        self.controller._closed.clear()
        self.addCleanup(self.controller._closed.set)

        # 构造第 1 轮（含报错、低分与跳过）和第 2 轮（正常完成）
        c = self.controller
        c._add_log("账号登录成功", "success", section="startup")
        c._operation = "run"
        c._begin_log_run("run", tasks=[self.t1, self.t2])
        c._add_log("第 1 轮处理日志", "info")
        c._record_run_task(self.t1, "done")
        c._record_run_task(self.t2, "skipped", detail="跟读跳过", skip_reason="record")
        c._add_log("第 1 轮提交超时报错", "error")
        c._finish_log_run(status="error", error_message="提交超时")

        c._begin_log_run("run", tasks=[self.t3])
        c._add_log("第 2 轮处理日志", "info")
        c._record_run_task(self.t3, "done")
        c._finish_log_run(status="done")
        c._operation = None

        self.bridge = NativeBridge(c)
        self.bridge.timer.stop()

        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(str(QML_DIR))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        self.engine.rootContext().setContextProperty("configEditor", StaticConfig(self.engine))
        self.engine.rootContext().setContextProperty("workbench", self.bridge)
        self.engine.rootContext().setContextProperty("taskModel", self.bridge.task_model)
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        self.window.setProperty("width", 1280)
        self.window.setProperty("height", 820)
        self.window.setProperty("currentPage", 0)
        self.addCleanup(self.engine.deleteLater)
        self.addCleanup(lambda: (self.window.setProperty("allowQuit", True), self.window.close()))
        QTest.qWait(100)

    def find_visual(self, name):
        pending = [self.window.property("contentItem")]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return None

    def click_item(self, item):
        self.assertIsNotNone(item)
        pt = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        QTest.qWait(60)

    def hover_click(self, row_name, button_name):
        """先悬停轮次行，单轮「复制 / AI包」浮现后再点击。"""
        row = self.find_visual(row_name)
        self.assertIsNotNone(row)
        QTest.mouseMove(self.window, row.mapToScene(QPointF(row.width() * 0.3, row.height() / 2)).toPoint())
        QTest.qWait(80)
        item = self.find_visual(button_name)
        self.assertTrue(item.isVisible(), f"悬停后 {button_name} 应浮现")
        pt = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseMove(self.window, pt)
        QTest.qWait(40)
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        QTest.qWait(60)

    def test_task_runs_master_detail_selects_latest_and_jumps_both_ways(self):
        # 顶部完成通知条可见，点击导航进入任务处理页
        banner = self.find_visual("runFinishedBanner")
        self.assertTrue(banner.isVisible())
        self.assertEqual(self.bridge.unreadRunCount, 1)
        self.click_item(self.find_visual("taskRunsPage"))
        self.assertEqual(self.window.property("currentPage"), 3)
        self.assertEqual(self.bridge.unreadRunCount, 0)

        # 左右分栏：默认选中最新一轮（第 2 轮），右侧直接显示其明细；全部达标时不出现重做按钮
        title = self.find_visual("taskRunDetailTitle")
        self.assertTrue(title.property("text").startswith("#2 "))
        self.assertIsNotNone(self.find_visual("taskRunDetail_2"))
        self.assertFalse(self.find_visual("runRedoLow_2").isVisible(), "0 项的重做按钮不占位")
        self.assertFalse(self.find_visual("runRedoSkipped_2").isVisible())

        # 点击左侧第 1 轮：右侧切换为第 1 轮明细，按需出现低分/跳过重做与中断原因
        self.click_item(self.find_visual("taskRunToggle_1"))
        self.assertTrue(title.property("text").startswith("#1 "))
        self.assertTrue(self.find_visual("runRedoLow_1").isVisible())
        self.assertTrue(self.find_visual("runRedoSkipped_1").isVisible())
        self.assertTrue(self.find_visual("taskRunError").isVisible())
        redo_btn = self.find_visual("taskRunRedo_1_0")
        self.assertIsNotNone(redo_btn)
        self.assertTrue(redo_btn.isVisible())
        self.assertEqual(redo_btn.property("text"), "重做低分")

        # 「查看报错日志」跳到运行日志页并显示第 1 轮异常区
        self.click_item(self.find_visual("runOpenLog_1"))
        self.assertEqual(self.window.property("currentPage"), 1)
        self.assertEqual(self.bridge.activeLogRunId, 1)
        self.assertEqual(self.bridge.activeLogSection, "issue")

        # 日志页「查看本轮任务点」跳回任务处理页并选中同一轮
        self.click_item(self.find_visual("logJumpToTaskRun"))
        self.assertEqual(self.window.property("currentPage"), 3)
        self.assertTrue(title.property("text").startswith("#1 "))
        self.assertFalse(self.warnings, "\n".join(self.warnings))

    def test_log_workspace_selects_latest_copies_single_run_and_adapts_widths(self):
        self.window.setProperty("currentPage", 1)
        QTest.qWait(80)

        # 进入日志页自动选中最新一轮，右侧立即显示该轮日志，不再出现「展开前一片空白」
        activity = self.find_visual("allActivity")
        self.assertEqual(self.bridge.activeLogRunId, 2)
        self.assertTrue(activity.isVisible())
        self.assertTrue(self.find_visual("logRunRow_1").isVisible())
        self.assertTrue(self.find_visual("logRunRow_2").isVisible())
        sections = self.find_visual("logSections")
        body_top = activity.mapToScene(QPointF(0, 0)).y()
        tabs_bottom = sections.mapToScene(QPointF(0, sections.height())).y()
        self.assertLess(body_top - tabs_bottom, 16, "分区 Tab 紧贴日志正文上方")

        # 不切换轮次，悬停第 1 轮后直接点「AI包」：剪贴板只含第 1 轮
        self.assertFalse(self.find_visual("copyRunAi_1").isVisible(), "未悬停时不显示单轮操作")
        self.hover_click("logRunRow_1", "copyRunAi_1")
        copied = APP.clipboard().text()
        self.assertIn("第 1 轮提交超时报错", copied)
        self.assertNotIn("第 2 轮处理日志", copied)
        self.assertEqual(self.bridge.activeLogRunId, 2, "单轮复制不切换右侧轮次")

        # 点击左侧第 1 轮，右侧切到第 1 轮日志
        self.click_item(self.find_visual("logRunToggle_1"))
        self.assertEqual(self.bridge.activeLogRunId, 1)
        self.bridge.chooseLogSection("task_info")
        QTest.qWait(60)
        self.assertEqual(activity.property("count"), 1)

        # 文本模式仅含第 1 轮
        self.window.setLogViewMode("text")
        QTest.qWait(80)
        area = self.find_visual("logTextArea")
        self.assertIn("第 1 轮处理日志", area.property("text"))
        self.assertNotIn("第 2 轮处理日志", area.property("text"))
        self.window.setLogViewMode("list")

        # 「全部日志」查看不分轮次的完整记录（含启动与登录）
        self.click_item(self.find_visual("logRunAll"))
        self.assertEqual(self.bridge.activeLogRunId, -1)
        self.bridge.chooseLogSection("startup")
        QTest.qWait(60)
        self.assertGreaterEqual(activity.property("count"), 1)

        # 960 / 1280 / 1800 宽度：工具栏不越界、分区 Tab 不越界、零警告
        for width in (960, 1280, 1800):
            self.window.setProperty("width", width)
            QTest.qWait(60)
            for page in (3, 1):
                self.window.setProperty("currentPage", page)
                QTest.qWait(50)
            for name in ("copyLogsMenuTrigger", "copyLogs"):
                item = self.find_visual(name)
                self.assertLessEqual(item.mapToScene(QPointF(item.width(), 0)).x(), width, f"{name} @ {width}")
            pane = self.find_visual("logDetailPane")
            self.assertLessEqual(pane.mapToScene(QPointF(pane.width(), 0)).x(), width)
        self.assertFalse(self.warnings, "\n".join(self.warnings))

if __name__ == "__main__":
    unittest.main()
