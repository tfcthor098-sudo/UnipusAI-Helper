"""处理进行中预选下一轮任务、本轮正常结束后自动接力，以及停止/异常时保留预选的离线测试。"""

from __future__ import annotations

import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from unipus_helper.native_ui import NativeBridge
from unipus_helper.workbench_controller import WorkbenchController

APP = QApplication.instance() or QApplication([])
COURSE_URL = "https://ucloud.unipus.cn/app/cmgt/resource-detail/course-abc"


def make_task(tid, title, *, status="todo", score=None, is_scored=True, is_compulsory=True, **extra):
    task = {"id": tid, "l1_title": title, "display": title, "unit_label": "Unit 1", "unit_name": "Unit 1",
            "_unit_id": "u1", "section": "Section A", "_directory_url": COURSE_URL, "status": status,
            "score": score, "is_scored": is_scored, "is_compulsory": is_compulsory}
    task.update(extra)
    return task


class Harness:
    """第 1 轮卡在 gate 上，测试在此期间预选下一轮；之后各轮立即完成。"""

    def __init__(self, tasks, *, fail_first=False):
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.batches = []
        self.fail_first = fail_first
        solver = mock.Mock()
        solver.config = SimpleNamespace(score_threshold=80, skip_record_mode="off")
        solver.processed_hashes = set()
        solver._should_stop.return_value = False
        solver._is_fatal_driver_error.return_value = False
        solver._is_window_closed_error.return_value = False
        solver.process_selected_tabs.side_effect = self.process
        config = SimpleNamespace(username="13800001234", password="pw", api_key="sk", token_full="",
                                 model="m", base_url="https://api.example.com/v1", browser="edge",
                                 answer_api_enabled=False, skip_record_mode="off", score_threshold=80)
        self.controller = c = WorkbenchController(driver=mock.Mock(), solver=solver,
                                                  bot=SimpleNamespace(config=config),
                                                  app_globals={"APP_VERSION": "9.9.9"})
        c._ready = True
        c._tasks = list(tasks)
        c._refresh_task_grades = lambda **_kw: None
        c._ensure_sso_session_fresh = lambda: True
        self.solver = solver

    def process(self, tabs, on_task_done, on_task_skipped, on_task_skip_finished):
        self.batches.append([(t["id"], bool(t.get("redo_requested"))) for t in tabs])
        if len(self.batches) == 1:
            self.entered.set()
            self.gate.wait(5)
            if self.fail_first:
                return False  # 浏览器连接异常 → RuntimeError
        for task in tabs:
            task["status"] = "done"
            task["score"] = 95
            on_task_done(task)
        return True

    def wait_idle(self, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.controller._lock:
                if self.controller._operation is None:
                    return True
            time.sleep(0.02)
        return False


def standard_tasks():
    return [make_task("a", "Round One A"), make_task("b", "Round One B"),
            make_task("c", "Pending C"), make_task("low", "Low Done", status="done", score=40),
            make_task("high", "High Done", status="done", score=96),
            make_task("locked", "Locked Low", status="done", score=30, redo_unavailable=True),
            {"id": "hw", "kind": "homework", "l1_title": "已交作业", "_homework_tab": "reviewed",
             "status": "done", "score": 50, "is_scored": True}]


class NextRoundQueueTests(unittest.TestCase):
    def start_round_one(self, harness):
        c = harness.controller
        self.addCleanup(c._closed.set)
        self.addCleanup(harness.gate.set)
        c._selected = {"a", "b"}
        self.assertTrue(c.start_action("run")["ok"])
        self.assertTrue(harness.entered.wait(3))
        return c

    def test_queue_during_run_respects_guards_and_leaves_selection_alone(self):
        harness = Harness(standard_tasks())
        c = self.start_round_one(harness)
        self.assertTrue(c.set_selection(["a", "c", "low", "high", "locked", "hw"], True)["ok"])
        self.assertEqual(c._queued_next_ids, {"c", "low"}, "本轮任务、高分、不可重做与已提交作业都被护栏拒绝")
        self.assertEqual(c._selected, {"a", "b"}, "排队不改动本轮勾选")
        self.assertFalse(any(t.get("redo_requested") for t in c._tasks if t["id"] == "low"),
                         "排队期间不提前设置重做标记")
        c.toggle_selection(["c", "low"])
        self.assertEqual(c._queued_next_ids, set())
        c.select_tasks("redo", [t["id"] for t in c._tasks])
        self.assertEqual(c._queued_next_ids, {"low"})
        c.select_tasks("all", [t["id"] for t in c._tasks])
        self.assertEqual(c._queued_next_ids, {"c", "low"})
        snap = c.snapshot()
        self.assertTrue(snap["canQueueNext"])
        self.assertEqual(snap["queuedNextCount"], 2)
        self.assertEqual(snap["activeTaskCount"], 2)
        rows = {t["id"]: t for t in snap["tasks"]}
        self.assertTrue(rows["a"]["inActiveRound"] and not rows["a"]["queueable"])
        self.assertTrue(rows["c"]["queuedNext"] and rows["c"]["queueable"])
        self.assertFalse(rows["high"]["queueable"])
        c.clear_next_queue()
        self.assertEqual(c._queued_next_ids, set())
        harness.gate.set()
        self.assertTrue(harness.wait_idle())
        self.assertEqual(len(harness.batches), 1, "队列清空后不接力")

    def test_scan_and_login_still_lock_selection(self):
        c = WorkbenchController.__new__(WorkbenchController)
        c._lock = threading.RLock()
        c._tasks = standard_tasks()
        c._selected = set()
        c._exclude_ungraded = False
        c.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80))
        for operation in ("login", "scan", "scan_unit", "scan_homework", "restart"):
            c._operation = operation
            self.assertFalse(c.set_selection(["c"], True)["ok"], operation)
            self.assertFalse(c.toggle_selection(["c"])["ok"], operation)
            self.assertFalse(c.select_tasks("all", ["c"])["ok"], operation)
            self.assertFalse(c.set_exclude_ungraded(True)["ok"], operation)
        self.assertEqual(c._selected, set())
        self.assertFalse(getattr(c, "_queued_next_ids", set()))

    def test_normal_finish_relays_next_round_with_isolated_runs(self):
        harness = Harness(standard_tasks())
        c = self.start_round_one(harness)
        c.set_selection(["c", "low"], True)
        c._add_log("第一轮里的日志", "info", section="task")
        harness.gate.set()
        self.assertTrue(harness.wait_idle())
        self.assertEqual(harness.batches, [[("a", False), ("b", False)], [("c", False), ("low", True)]])
        snap = c.snapshot()
        runs = {r["id"]: r for r in snap["taskRuns"]}
        self.assertEqual(runs[1]["status"], "done")
        self.assertEqual(runs[2]["status"], "done")
        self.assertEqual(runs[2]["actionName"], "自动接力处理")
        self.assertEqual(snap["runSummarySeq"], 2)
        self.assertIsNone(c._operation, "接力结束后 _operation 干净归零，旧线程没有误杀新线程")
        self.assertEqual(c._active_task_ids, set())
        self.assertEqual(c._queued_next_ids, set())
        first = [row["message"] for row in snap["logs"] if row.get("runId") == 1]
        second = [row["message"] for row in snap["logs"] if row.get("runId") == 2]
        self.assertIn("第一轮里的日志", first)
        self.assertNotIn("第一轮里的日志", second)
        self.assertTrue(any("自动接力开启下一轮" in m for m in second), "接力提示记在新一轮开头")

    def test_manual_stop_never_relays_and_keeps_queue_selected(self):
        harness = Harness(standard_tasks())
        c = self.start_round_one(harness)
        c.set_selection(["c", "low"], True)
        c.stop()
        harness.solver._should_stop.return_value = True
        harness.gate.set()
        self.assertTrue(harness.wait_idle())
        self.assertEqual(len(harness.batches), 1, "手动停止后绝不自动开始下一轮")
        self.assertTrue({"c", "low"} <= c._selected)
        self.assertTrue(next(t for t in c._tasks if t["id"] == "low").get("redo_requested"))
        self.assertEqual(c._queued_next_ids, set())
        logs = [row["message"] for row in c.snapshot()["logs"]]
        self.assertTrue(any("未自动开始下一轮" in m and "2 项" in m for m in logs))

    def test_error_never_relays_and_keeps_queue_selected(self):
        harness = Harness(standard_tasks(), fail_first=True)
        c = self.start_round_one(harness)
        c.set_selection(["c", "low"], True)
        harness.gate.set()
        self.assertTrue(harness.wait_idle())
        self.assertEqual(len(harness.batches), 1)
        self.assertTrue({"c", "low"} <= c._selected)
        logs = [row["message"] for row in c.snapshot()["logs"]]
        self.assertTrue(any("已暂停自动接力" in m for m in logs))
        self.assertEqual(c.snapshot()["taskRuns"][0]["status"], "error")

    def test_bridge_shows_queue_as_checkbox_state_during_run(self):
        harness = Harness(standard_tasks())
        c = self.start_round_one(harness)
        bridge = NativeBridge(c)
        self.addCleanup(lambda: bridge.timer.stop())
        bridge.selectTask("c", True)
        rows = {r["taskId"]: r for r in bridge.task_model.rows}
        self.assertTrue(rows["c"]["chosen"] and rows["c"]["queuedNext"])
        self.assertTrue(rows["a"]["inActiveRound"] and not rows["a"]["selectable"])
        self.assertFalse(rows["a"]["chosen"], "本轮任务不显示为下一轮勾选")
        self.assertEqual(bridge.summary["queuedNext"], 1)
        self.assertTrue(bridge.summary["canQueueNext"])
        self.assertEqual(bridge.summary["selected"], 2, "本轮勾选数不变")
        bridge.clearNextQueue()
        self.assertEqual(bridge.summary["queuedNext"], 0)
        harness.gate.set()
        self.assertTrue(harness.wait_idle())


if __name__ == "__main__":
    unittest.main()
