import threading
import unittest
from types import SimpleNamespace

from unipus_helper.workbench_controller import WorkbenchController


def controller_with_tasks(tasks):
    controller = object.__new__(WorkbenchController)
    controller._lock = threading.RLock()
    controller._operation = None
    controller._tasks = tasks
    controller._selected = set()
    controller._exclude_ungraded = False
    controller.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80))
    return controller


class RedoSelectionTests(unittest.TestCase):
    def test_redo_requires_completed_scored_low_score_and_available_entry(self):
        tasks = [
            {"id": "low", "status": "done", "score": 20},
            {"id": "high", "status": "done", "score": 80},
            {"id": "pending", "status": "todo", "score": 10},
            {"id": "unavailable", "status": "done", "score": 20, "redo_unavailable": True},
            {"id": "unconfirmed", "status": "done", "score": 20, "redo_unconfirmed": True},
            {"id": "ungraded", "status": "done", "score": 0, "is_scored": False},
        ]
        controller = controller_with_tasks(tasks)

        result = controller.select_tasks("redo", [task["id"] for task in tasks])

        self.assertTrue(result["ok"])
        self.assertEqual(controller._selected, {"low", "unconfirmed"})
        self.assertTrue(tasks[0]["redo_requested"])
        self.assertNotIn("redo_requested", tasks[3])
        self.assertTrue(tasks[4]["redo_requested"])

    def test_done_tasks_cannot_be_selected_as_general_or_bulk_selection(self):
        tasks = [
            {"id": "low", "status": "done", "score": 20},
            {"id": "high", "status": "done", "score": 95},
            {"id": "unavailable", "status": "done", "score": 20, "redo_unavailable": True},
            {"id": "unconfirmed", "status": "done", "score": 20, "redo_unconfirmed": True},
            {"id": "pending", "status": "todo"},
        ]
        controller = controller_with_tasks(tasks)

        controller.set_selection(["high", "unavailable", "pending"], True)
        controller.select_tasks("all", [task["id"] for task in tasks])

        self.assertEqual(controller._selected, {"low", "unconfirmed", "pending"})
        self.assertTrue(tasks[0]["redo_requested"])
        self.assertNotIn("redo_requested", tasks[2])

    def test_toggle_visible_uses_actual_selection_and_can_clear_all(self):
        tasks = [
            {"id": "pending", "status": "todo"},
            {"id": "low", "status": "done", "score": 20},
            {"id": "high", "status": "done", "score": 95},
        ]
        controller = controller_with_tasks(tasks)

        self.assertEqual(controller.toggle_selection(["pending", "low", "high"]), {"ok": True})
        self.assertEqual(controller._selected, {"pending", "low"})
        self.assertTrue(tasks[1]["redo_requested"])

        self.assertEqual(controller.toggle_selection(["pending", "low", "high"]), {"ok": True})
        self.assertFalse(controller._selected)
        self.assertNotIn("redo_requested", tasks[1])

    def test_unavailable_low_score_stays_visible_but_is_not_redo_selectable(self):
        task = {"id": "unavailable", "status": "done", "score": 20, "redo_unavailable": True}
        controller = controller_with_tasks([task])
        controller.bot = SimpleNamespace(config=SimpleNamespace(username="", model=""))
        controller._globals = {}
        controller._logs = []
        controller._completed = 0
        controller._total = 0
        controller._newly_completed = 0
        controller._redone_completed = 0
        controller._already_completed = 0
        controller._skipped = 0
        controller._status = "就绪"
        controller._ready = True
        controller._error = ""
        controller._api_testing = False
        controller._api_status = "未检测"
        controller._api_ok = False
        controller._api_fail = False

        snapshot_task = controller.snapshot()["tasks"][0]

        self.assertTrue(snapshot_task["score_abnormal"])
        self.assertFalse(snapshot_task["redo_selectable"])
        self.assertEqual(controller.select_tasks("redo", ["unavailable"]), {"ok": True})
        self.assertFalse(controller._selected)

    def test_rescanning_does_not_auto_select_completed_low_scores(self):
        task = {"id": "quiz", "status": "done", "score": 20, "is_compulsory": True}
        controller = controller_with_tasks([task])

        controller._retain_scanned_scores = lambda _old, _new: None
        controller.scan_tasks = lambda **_kwargs: [task]
        controller._add_log = lambda *_args, **_kwargs: None
        controller._log_missing_score = lambda *_args, **_kwargs: None
        controller._closed = threading.Event()
        controller._stop_requested = threading.Event()
        controller._ready = True
        controller._newly_completed = 0
        controller._redone_completed = 0
        controller._already_completed = 0
        controller._skipped = 0
        controller._completed = 0
        controller._total = 0
        controller._error = ""
        controller._status = "正在扫描"

        controller.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80),
                                            _should_stop=lambda: False)
        controller._run_operation("scan")

        self.assertFalse(controller._selected)
        self.assertTrue(task["score_abnormal"])


if __name__ == "__main__":
    unittest.main()
