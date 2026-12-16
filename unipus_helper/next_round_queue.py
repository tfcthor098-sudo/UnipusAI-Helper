"""处理进行中预选「下一轮」任务，本轮正常结束后自动接力。

由 ``WorkbenchController`` 混入。所有方法都假定调用方持有 ``self._lock``（公开方法自己加锁）。
- 只在 ``run`` / ``rescore`` / ``quick`` 进行时允许排队；登录、扫描、重启会重建任务列表，仍然锁定。
- 排队期间只改 ``_queued_next_ids``，不碰 ``_selected`` 与 ``redo_requested``，不干扰正在跑的 solver。
- 本轮正常结束：按护栏重新过滤后自动开新一轮（「自动接力处理」）。
- 手动停止或异常中断：绝不自动接力，把预选并回普通勾选并写提醒日志。
"""
from __future__ import annotations

from .homework import is_submitted_homework
from .task_grading import selectable_task

QUEUEABLE_OPERATIONS = ("run", "rescore", "quick")
RELAY_LABEL = "自动接力处理"


class NextRoundQueueMixin:
    def _queued_ids(self):
        return self.__dict__.setdefault("_queued_next_ids", set())

    def _active_ids(self):
        return self.__dict__.setdefault("_active_task_ids", set())

    def _queue_mode(self):
        return getattr(self, "_operation", None) in QUEUEABLE_OPERATIONS

    def _queue_threshold(self):
        threshold = getattr(getattr(getattr(self, "solver", None), "config", None), "score_threshold", 80)
        return threshold if type(threshold) in (int, float) else 80

    def _can_queue_task(self, task, threshold=None):
        """能否进下一轮：可选、不在本轮、不是已提交作业，且未完成或属于可重做的低分任务。"""
        threshold = self._queue_threshold() if threshold is None else threshold
        return (selectable_task(task, getattr(self, "_exclude_ungraded", False))
                and task["id"] not in self._active_ids()
                and not is_submitted_homework(task)
                and (task.get("status") != "done" or self._is_redo_candidate(task, threshold)))

    def _queue_set_selection(self, ids, selected):
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            return {"ok": False, "error": "任务选择无效。"}
        queued, wanted = self._queued_ids(), set(ids)
        if selected:
            threshold = self._queue_threshold()
            queued.update(t["id"] for t in self._tasks if t["id"] in wanted and self._can_queue_task(t, threshold))
        else:
            queued.difference_update(wanted)
        return {"ok": True}

    def _queue_toggle(self, ids):
        threshold, wanted = self._queue_threshold(), set(ids or ())
        valid = {t["id"] for t in self._tasks if t["id"] in wanted and self._can_queue_task(t, threshold)}
        queued = self._queued_ids()
        if valid and not valid.issubset(queued):
            queued.update(valid)
        else:
            queued.difference_update(valid)
        return {"ok": True}

    def _queue_select(self, mode, ids):
        threshold, queued = self._queue_threshold(), self._queued_ids()
        scope = {item for item in ids if isinstance(item, str)}
        queued.difference_update(scope)
        if mode == "none":
            return {"ok": True}
        for task in self._tasks:
            if task["id"] not in scope or not self._can_queue_task(task, threshold):
                continue
            redo = task.get("status") == "done"  # _can_queue_task 已保证已完成的都是可重做低分
            if (mode == "all" or mode == "redo" and redo
                    or mode == "required" and task.get("is_compulsory") and not redo
                    or mode == "pending" and task.get("is_compulsory") and not redo):
                queued.add(task["id"])
        return {"ok": True}

    def _queue_exclude_ungraded(self, enabled):
        self._exclude_ungraded = bool(enabled)
        if enabled:
            ungraded = {t["id"] for t in self._tasks if t.get("is_scored") is False}
            self._queued_ids().difference_update(ungraded)
            self._selected.difference_update(ungraded)
        return {"ok": True}

    def clear_next_queue(self):
        with self._lock:
            self._queued_ids().clear()
        return {"ok": True}

    def _mark_active_round(self, action, tasks):
        """_launch_operation 里调用：冻结本轮任务，并从下一轮队列中剔除。"""
        ids = {t["id"] for t in tasks} if action in ("run", "rescore") else set()
        self._active_task_ids = ids
        self._queued_ids().difference_update(ids)
        if action.startswith("scan"):
            self._queued_ids().clear()

    def _queued_runnable_tasks(self):
        """按任务列表顺序取出仍可执行的下一轮任务，低分已完成的补 redo_requested。"""
        threshold, queued = self._queue_threshold(), self._queued_ids()
        self._active_task_ids = set()
        tasks = [t for t in self._tasks if t["id"] in queued and self._can_queue_task(t, threshold)]
        for task in tasks:
            if task.get("status") == "done":
                task["redo_requested"] = True
            else:
                task.pop("redo_requested", None)
        return tasks

    def _settle_next_round(self, action, outcome):
        """_run_operation 收尾时调用（持锁）。outcome 取 done / stopped / error；返回是否已接力开启新一轮。"""
        queued = self._queued_ids()
        if action not in QUEUEABLE_OPERATIONS or not queued or outcome is None:
            queued.clear()
            return False
        if outcome == "done" and not self._closed.is_set():
            next_tasks = self._queued_runnable_tasks()
            queued.clear()
            if not next_tasks:
                self._add_log("预选的下一轮任务已全部完成或不再满足重做条件，未自动接力。", "info", section="task")
                return False
            self._launch_operation("run", tasks=next_tasks, action_label=RELAY_LABEL,
                                   explicit_ids=[t["id"] for t in next_tasks])
            # 新轮次已开启（仍持锁，新线程还没跑），提示记在新一轮开头
            self._add_log(f"上一轮已结束，自动接力开启下一轮处理（共 {len(next_tasks)} 项任务）。",
                          "success", section="task")
            return True
        kept = self._queued_runnable_tasks()
        queued.clear()
        if not kept:
            return False
        self._selected.update(t["id"] for t in kept)
        if outcome == "stopped":
            message = f"已停止当前轮次，未自动开始下一轮；预选的 {len(kept)} 项下一轮任务已保留勾选。"
        else:
            message = (f"当前轮次因异常中断，已暂停自动接力；预选的 {len(kept)} 项下一轮任务已保留勾选，"
                       "排查后可手动点击「开始处理」。")
        self._add_log(message, "warning", section="task")
        return False
