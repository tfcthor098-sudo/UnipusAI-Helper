from __future__ import annotations

import collections
import copy
import json
import logging
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from types import SimpleNamespace

from .browser import quit_driver as close_browser_driver
from .course_catalog import CourseCatalogMixin
from .log_sections import (build_incident_report, classify_section, environment_lines,
                           scrub_paths, section_title)
from .task_grading import (confirm_task_score, keeps_confirmed_score, refresh_score_display, selectable_task,
                           task_score_diagnostic)


def log_level(message):
    text = message.casefold()
    if any(word in text for word in ("失败", "异常", "错误", "阻断")) or re.search(r"\b(error|exception|traceback|fatal)\b", text):
        return "error"
    if (any(word in text for word in ("警告", "重试", "超时", "跳过", "未找到", "未能", "没有找到", "请手动"))
            or re.search(r"(未|没有).{0,6}(完成|成功|提交|就绪)", text)
            or re.search(r"\b(warning|warn|retry|timeout|skipped)\b", text)):
        return "warning"
    if any(word in text for word in ("成功", "完成", "就绪", "已提交")):
        return "success"
    return "info"


MAX_LOGS_PER_SECTION = 500
MAX_INCIDENTS = 30
INCIDENT_MERGE_SECONDS = 10


class _ExceptionCapture(logging.Handler):
    """收集带堆栈的 ERROR 日志，交给日志线程生成诊断报告（自身不加锁、不写日志）。"""

    def __init__(self, sink):
        super().__init__(logging.ERROR)
        self.sink = sink

    def emit(self, record):
        if not record.exc_info or record.exc_info[0] is None:
            return
        try:
            stack = "".join(traceback.format_exception(*record.exc_info)).rstrip()
            self.sink.append((record.getMessage(), stack))
        except Exception:  # noqa: BLE001
            pass


class WorkbenchController(CourseCatalogMixin):
    def __init__(self, driver=None, solver=None, bot=None, app_globals=None):
        self.driver, self.solver, self.bot = driver, solver, bot
        self._globals = app_globals or {}
        self.logger = self._globals.get("logger")
        self.gui_log_queue = self._globals.get("gui_log_queue", queue.Queue())
        for name in ("WebDriverWait", "EC", "By", "NoSuchElementException", "WebDriverHelper"):
            setattr(self, name, self._globals.get(name))
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._stop_requested = threading.Event()
        self._tasks = []
        self._selected = set()
        self._logs = []
        self._log_id = 0
        self._last_section = "startup"
        self._incidents = []
        self._incident_number = 0
        self._captured_exceptions = collections.deque(maxlen=20)
        self._exception_capture = None
        if isinstance(self.logger, logging.Logger):
            self._exception_capture = _ExceptionCapture(self._captured_exceptions)
            self.logger.addHandler(self._exception_capture)
        self._ready = False
        self._operation = None
        self._worker = None
        self._status = "正在登录"
        self._error = ""
        self._exclude_ungraded = False
        self._completed = 0
        self._total = 0
        self._newly_completed = 0
        self._redone_completed = 0
        self._already_completed = 0
        self._skipped = 0
        self._api_testing = False
        self._api_status, self._api_ok, self._api_fail = (
            ("未检测", False, False) if self._has_ai_config() else ("未配置 API", False, False)
        )
        self._log_worker = threading.Thread(target=self._collect_logs, daemon=True, name="workbench-logs")
        self._log_worker.start()

    def _has_ai_config(self):
        config = getattr(self.bot, "config", None)
        base = str(getattr(config, "base_url", "") or "").strip()
        key = str(getattr(config, "api_key", "") or "").strip()
        model = str(getattr(config, "model", "") or "").strip()
        return bool(base and key and model)

    def test_api(self):
        with self._lock:
            if self._closed.is_set():
                return {"ok": False, "error": "工作台已关闭。"}
            if self._api_testing:
                return {"ok": False, "error": "正在检测接口，请稍候。"}
            if not self._has_ai_config():
                self._api_status, self._api_ok, self._api_fail = "未配置 API", False, False
                self._add_log("模型接口检测：未配置 API，跳过检测。", "info", section="startup")
                return {"ok": True}
            self._api_testing = True
            self._api_status, self._api_ok, self._api_fail = "检测中…", False, False
            threading.Thread(target=self._probe_api, daemon=True, name="workbench-api").start()
        return {"ok": True}

    def _api_request(self, config):
        base = str(getattr(config, "base_url", "") or "").rstrip("/")
        payload = json.dumps({
            "model": getattr(config, "model", "") or "",
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        }).encode("utf-8")
        request = urllib.request.Request(
            base + "/chat/completions", data=payload, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + str(getattr(config, "api_key", "") or "")})
        started = time.monotonic()
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read(64)
        return (time.monotonic() - started) * 1000

    def _probe_api(self):
        try:
            config = getattr(self.bot, "config", None)
            if not self._has_ai_config():
                status, ok, fail = "未配置 API", False, False
            else:
                probe = getattr(self, "_api_request", None)
                try:
                    elapsed = probe(config) if probe else 0
                    status, ok, fail = "接口正常 · %.1f s" % (elapsed / 1000), True, False
                except urllib.error.HTTPError as exc:
                    hidden = exc.code in (401, 403)
                    status, ok, fail = ("API Key 无效 · %d" % exc.code if hidden
                                        else "接口异常 · %d" % exc.code), False, True
                except Exception as exc:  # noqa: BLE001
                    status, ok, fail = "接口连不上 · %s" % type(exc).__name__, False, True
            with self._lock:
                self._api_status, self._api_ok, self._api_fail = status, ok, fail
                self._add_log("模型接口检测：%s" % status, "success" if ok else "warning" if fail else "info",
                              section="startup")
        finally:
            with self._lock:
                self._api_testing = False

    @staticmethod
    def after(ms, callback):
        if ms:
            timer = threading.Timer(ms / 1000, callback)
            timer.daemon = True
            timer.start()
        else:
            callback()

    def enable_scan_button(self):
        with self._lock:
            if self._closed.is_set():
                return
            self._ready = True
            self._status = "就绪"
        self._add_log("账号登录成功，等待扫描课程。", "success", section="startup")

    def _redact(self, message):
        config = getattr(self.bot, "config", None)
        for name in ("password", "api_key", "token_full", "username",
                     "answer_api_secret", "answer_api_open_id"):
            secret = str(getattr(config, name, "") or "")
            if secret:
                message = str(message).replace(secret, "••••")
        return str(message)

    def _current_section(self, message=""):
        return classify_section(message, operation=getattr(self, "_operation", None),
                                ready=getattr(self, "_ready", False),
                                fallback=getattr(self, "_last_section", "startup"))

    def _append_log(self, entry):
        """调用方需持有 self._lock。每个分区各自保留最近 MAX_LOGS_PER_SECTION 条。"""
        self._log_id = getattr(self, "_log_id", 0) + 1
        entry["id"] = self._log_id
        self._logs.append(entry)
        same = [index for index, row in enumerate(self._logs) if row.get("section") == entry["section"]]
        if len(same) > MAX_LOGS_PER_SECTION:
            del self._logs[same[0]]
        return entry

    def _add_log(self, message, level="info", *, section=None, exc=None):
        """section 取 startup / scan / task / issue；不指定时按当前操作和内容推断。

        错误级别的日志会同时出现在「异常与后续处理」区，并自动生成可复制的诊断报告。
        """
        message = self._redact(message)
        with self._lock:
            section = section or self._current_section(message)
            if section != "issue":
                self._last_section = section
            self._append_log({"time": datetime.now().strftime("%H:%M:%S"), "message": str(message),
                              "level": level, "section": section, "issue": level == "error"})
        if level == "error":
            self._record_incident(message, section=section, exc=exc)

    def _record_incident(self, message, *, section, exc=None, stack=None):
        """把异常整理成诊断报告；首个错误后 INCIDENT_MERGE_SECONDS 秒内的错误合并到同一份。"""
        try:
            if stack is None and exc is not None and exc.__traceback__ is not None:
                stack = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip()
            message = self._redact(message)
            now, mono = datetime.now(), time.monotonic()
            with self._lock:
                incidents = self.__dict__.setdefault("_incidents", [])
                incident = incidents[-1] if incidents else None
                if incident is None or mono - incident["_created"] > INCIDENT_MERGE_SECONDS:
                    self._incident_number = getattr(self, "_incident_number", 0) + 1
                    incident = {"id": self._incident_number, "number": self._incident_number,
                                "date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S"),
                                "section": section, "summary": message[:300], "errors": [],
                                "tracebacks": [], "exception": "", "_created": mono}
                    incident["_entry"] = self._append_log({
                        "time": incident["time"], "level": "error", "section": "issue", "issue": True,
                        "incidentId": incident["id"], "message": ""})
                    incidents.append(incident)
                    del incidents[:-MAX_INCIDENTS]
                if message and len(incident["errors"]) < 20 and not any(
                        item.endswith(" " + message) for item in incident["errors"]):
                    incident["errors"].append(f"{now:%H:%M:%S} [{section_title(section)}] {message}")
                if exc is not None and not incident["exception"]:
                    incident["exception"] = f"{type(exc).__module__}.{type(exc).__name__}"
                if stack:
                    stack = scrub_paths(self._redact(stack))[-6000:]
                    if stack not in incident["tracebacks"] and len(incident["tracebacks"]) < 3:
                        incident["tracebacks"].append(stack)
                incident["operation"] = getattr(self, "_operation", None)
                incident["status"] = getattr(self, "_status", "")
                incident["report"] = self._render_incident(incident)
                incident["_entry"]["message"] = (
                    f"已生成异常诊断报告 #{incident['number']}（{section_title(incident['section'])}）："
                    f"{incident['summary'][:120]}")
        except Exception:  # noqa: BLE001
            pass  # 生成诊断报告失败不能影响主流程

    def _render_incident(self, incident):
        config = getattr(self.bot, "config", None) or getattr(getattr(self, "solver", None), "config", None)
        progress = (f"已处理 {getattr(self, '_completed', 0)}/{getattr(self, '_total', 0)}，"
                    f"新完成 {getattr(self, '_newly_completed', 0)}，跳过 {getattr(self, '_skipped', 0)}；"
                    f"已扫描任务 {len(getattr(self, '_tasks', ()))} 项，"
                    f"当前勾选 {len(getattr(self, '_selected', ()))} 项")
        entry_id = incident["_entry"]["id"]
        plain = [row for row in getattr(self, "_logs", []) if not row.get("incidentId")]
        recent = [row for row in plain if row["id"] < entry_id][-30:] + \
                 [row for row in plain if row["id"] > entry_id][:10]
        log_file = ""
        for handler in getattr(self.logger, "handlers", ()):
            name = str(getattr(handler, "baseFilename", ""))
            if "ucampus_" in name:
                log_file = name
        report = build_incident_report(
            incident, environment=environment_lines(config, getattr(self, "driver", None),
                                                    getattr(self, "_globals", {})),
            progress=progress, recent=recent, log_file=log_file)
        return scrub_paths(self._redact(report))

    def _drain_captured_exceptions(self):
        captured = getattr(self, "_captured_exceptions", None)
        while captured:
            try:
                message, stack = captured.popleft()
            except IndexError:
                return
            self._record_incident(message, section=self._current_section(message), stack=stack)

    def _collect_logs(self):
        while not self._closed.is_set():
            self._drain_captured_exceptions()
            try:
                message = str(self.gui_log_queue.get(timeout=.5)).strip()
            except queue.Empty:
                continue
            if not message or set(message) <= {"=", "*", "-", " "}:
                continue
            self._add_log(message, log_level(message))

    def snapshot(self):
        with self._lock:
            redo_threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
            if type(redo_threshold) not in (int, float):
                redo_threshold = 80
            tasks = [{"id": t["id"], "title": t.get("l1_title") or t.get("display", ""),
                      "unit": t.get("unit_label") or "当前单元", "unitName": t.get("unit_name", ""),
                      "section": t.get("section") or t.get("l2_title") or "课程任务",
                      "required": bool(t.get("is_compulsory")),
                      "scored": t.get("is_scored"), "score": t.get("score"),
                      "scoreSource": t.get("score_source"), "scoreState": t.get("score_state"),
                      "scoreReason": task_score_diagnostic(t)[1],
                      "score_abnormal": self._is_low_score_task(t, redo_threshold),
                      "redo_selectable": self._is_redo_candidate(t, redo_threshold),
                      "redo_unavailable": bool(t.get("redo_unavailable")),
                      "redo_unconfirmed": bool(t.get("redo_unconfirmed")),
                      "progress": t.get("progress"), "status": t.get("status", "unknown"),
                      "selected": t["id"] in self._selected, "questionDetails": details,
                      "questionCoverage": coverage}
                     for t in self._tasks
                     for details, coverage in (t.get("_question_progress", ([], "")),)]
            config = getattr(self.bot, "config", SimpleNamespace(username="", model=""))
            username = str(getattr(config, "username", ""))
            account = f"{username[:3]}••••{username[-4:]}" if len(username) > 7 else "已连接账号" if username else "未连接账号"
            return copy.deepcopy({
                "version": self._globals.get("APP_VERSION", "3.9.20"),
                "ready": self._ready, "busy": self._operation is not None, "operation": self._operation,
                "status": self._status, "error": self._error,
                "excludeUngraded": self._exclude_ungraded, "debug": bool(self._globals.get("DEBUG_MODE")),
                "tasks": tasks, "logs": self._logs, "account": account,
                "incidents": [{key: value for key, value in incident.items() if not key.startswith("_")}
                              for incident in getattr(self, "_incidents", [])],
                "model": getattr(config, "model", "") or "未配置",
                "apiConfigured": self._has_ai_config(),
                "answerApiEnabled": bool(getattr(config, "answer_api_enabled", False)),
                "apiTesting": self._api_testing,
                "apiStatus": self._api_status, "apiOk": self._api_ok, "apiFail": self._api_fail,
                "progress": {"completed": self._completed, "total": self._total,
                             "newlyCompleted": self._newly_completed,
                             "redoneCompleted": self._redone_completed,
                             "alreadyCompleted": self._already_completed,
                             "skipped": self._skipped},
            })

    def set_selection(self, ids, selected):
        with self._lock:
            if self._operation:
                return {"ok": False, "error": "请先停止当前操作，再调整任务。"}
            redo_threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
            if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
                return {"ok": False, "error": "任务选择无效。"}
            valid = {t["id"] for t in self._tasks if selectable_task(t, self._exclude_ungraded)
                     and (not selected or t.get("status") != "done"
                          or self._is_redo_candidate(t, redo_threshold))}
            chosen = set(ids) & valid
            self._selected.update(chosen) if selected else self._selected.difference_update(chosen)
            for task in self._tasks:
                if task["id"] in chosen and task.get("status") == "done":
                    task["redo_requested"] = True
                elif task["id"] in ids and not selected:
                    task.pop("redo_requested", None)
            return {"ok": True}

    def toggle_selection(self, ids):
        with self._lock:
            if self._operation:
                return {"ok": False, "error": "请先停止当前操作，再调整任务。"}
            valid_ids = {task["id"] for task in self._tasks
                         if task["id"] in ids and selectable_task(task, self._exclude_ungraded)
                         and (task.get("status") != "done"
                              or self._is_redo_candidate(
                                  task, getattr(getattr(self.solver, "config", None), "score_threshold", 80)))}
            should_select = not valid_ids.issubset(self._selected)
            if should_select:
                self._selected.update(valid_ids)
            else:
                self._selected.difference_update(valid_ids)
            for task in self._tasks:
                if task["id"] not in valid_ids:
                    continue
                if should_select and task.get("status") == "done":
                    task["redo_requested"] = True
                elif not should_select:
                    task.pop("redo_requested", None)
            return {"ok": True}

    def select_tasks(self, mode, ids):
        if mode not in ("all", "required", "pending", "redo", "none") or not isinstance(ids, list):
            return {"ok": False, "error": "选择方式无效。"}
        with self._lock:
            if self._operation:
                return {"ok": False, "error": "当前操作进行中。"}
            redo_threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
            scope = {item for item in ids if isinstance(item, str)}
            self._selected.difference_update(scope)
            for task in self._tasks:
                if task["id"] in scope:
                    task.pop("redo_requested", None)
            if mode != "none":
                chosen = {t["id"] for t in self._tasks if t["id"] in scope
                                      and selectable_task(t, self._exclude_ungraded)
                                      and (t.get("status") != "done"
                                           or mode in ("redo", "all")
                                           and self._is_redo_candidate(t, redo_threshold))
                                      and (mode != "redo" or self._is_redo_candidate(t, redo_threshold))
                                      and (mode in ("redo", "all") or t.get("is_compulsory"))
                                      and (mode != "pending" or t.get("status") != "done")}
                self._selected.update(chosen)
                for task in self._tasks:
                    if task["id"] in chosen and task.get("status") == "done":
                        task["redo_requested"] = True
            return {"ok": True}

    def set_exclude_ungraded(self, enabled):
        with self._lock:
            if self._operation:
                return {"ok": False, "error": "当前操作进行中。"}
            self._exclude_ungraded = bool(enabled)
            if enabled:
                self._selected.difference_update(t["id"] for t in self._tasks if t.get("is_scored") is False)
        return {"ok": True}

    def start_action(self, action):
        if action not in ("scan", "scan_unit", "run", "quick", "rescore"):
            return {"ok": False, "error": "无法识别此操作。"}
        with self._lock:
            if self._closed.is_set() or not self._ready or self._operation:
                return {"ok": False, "error": "请等待登录或当前操作完成。"}
            if action in ("run", "rescore") and not self._selected:
                return {"ok": False, "error": "请先选择至少一项任务。"}
            self._operation = action
            self._error = ""
            self._completed = 0
            self._total = len(self._selected) if action == "run" else 0
            self._newly_completed = 0
            self._already_completed = 0
            self._skipped = 0
            self._stop_requested.clear()
            if self.solver:
                self.solver.clear_stop()
            self._status = ("正在扫描" if action.startswith("scan")
                            else "正在查分" if action == "rescore" else "正在处理")
            self._worker = threading.Thread(target=self._run_operation, args=(action,),
                                            daemon=True, name="course-operation")
            self._worker.start()
        return {"ok": True}

    def _run_operation(self, action):
        try:
            if action.startswith("scan"):
                tasks = self.scan_tasks(current_unit_only=action == "scan_unit")
                stopped = self._stop_requested.is_set() or (self.solver is not None and self.solver._should_stop())
                if not tasks and not stopped:
                    raise RuntimeError("没有找到课程任务。请先在浏览器中打开课程目录，再重新扫描。")
                if tasks:
                    with self._lock:
                        self._retain_scanned_scores(self._tasks, tasks)
                        redo_threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
                        for index, task in enumerate(tasks):
                            task["id"] = f"task-{index}"
                            task["score_abnormal"] = self._is_redo_candidate(task, redo_threshold)
                        self._tasks = tasks
                        self._selected = {t["id"] for t in tasks if t.get("is_compulsory")
                                          and t.get("status") != "done"
                                          and selectable_task(t, self._exclude_ungraded)}
                        for task in tasks:
                            task.pop("redo_requested", None)
                    self._add_log(f"扫描完成，共发现 {len(tasks)} 项任务。", "success", section="scan")
                    for task in tasks:
                        self._log_missing_score(task, "扫描")
                else:
                    self._add_log("扫描已停止。", "warning", section="scan")
            elif action == "rescore":
                with self._lock:
                    selected = [t for t in self._tasks if t["id"] in self._selected]
                self._rescore_tasks(selected)
            else:
                if action == "run":
                    with self._lock:
                        selected = [t for t in self._tasks if t["id"] in self._selected]
                        for task in selected:
                            task["_batch_initially_completed"] = task.get("status") == "done"
                    batch_result = self.solver.process_selected_tabs(
                        selected, on_task_done=self._task_done, on_task_skipped=self._task_skipped,
                        on_task_skip_finished=self._task_skip_finished)
                    if batch_result is False:
                        raise RuntimeError("浏览器连接异常，批量处理已中断，当前和剩余任务保留勾选。"
                                           "请检查浏览器，必要时点击「重启浏览器」，核对页面进度后再继续。")
                    self._refresh_task_grades(selected_tasks=selected)
                    for task in selected:
                        task.pop("redo_requested", None)
                        task.pop("_batch_initially_completed", None)
                else:
                    self.solver.processed_hashes.clear()
                    page_complete = self.solver.solve_current_page()
                    if page_complete:
                        self._refresh_task_grades()
                    elif not self.solver._should_stop():
                        raise RuntimeError("当前页面未处理完成，请查看运行日志。")
            with self._lock:
                stopped = self._stop_requested.is_set() or (self.solver is not None and self.solver._should_stop())
                self._status = "已停止" if stopped else "就绪"
        except Exception as exc:
            if self._closed.is_set():
                return
            with self._lock:
                self._status = "需要检查"
                self._error = self._redact(exc)[:250]
            self._add_log(str(exc), "error", section="scan" if action.startswith("scan") else "task", exc=exc)
            if self.logger:
                self.logger.error("Workbench operation failed", exc_info=True)
        finally:
            with self._lock:
                self._operation = None

    def _refresh_task_grades(self, *, selected_tasks=(), only_selected=False):
        if self._closed.is_set() or self._stop_requested.is_set() or self.solver._should_stop():
            return
        with self._lock:
            tasks = list(selected_tasks) if only_selected else list(self._tasks)
        selected_ids = {task['id'] for task in selected_tasks}
        confirmed = 0
        not_scored = 0
        missing = 0
        unavailable = 0
        try:
            for task, updates in self._course_task_record_updates(tasks):
                if self._closed.is_set() or self._stop_requested.is_set() or self.solver._should_stop():
                    return
                with self._lock:
                    previous_score = task.get('score')
                    task.update(updates)
                    refresh_score_display(task)
                selected = task['id'] in selected_ids
                record_score = updates.get('record_score')
                if 'score' not in updates and keeps_confirmed_score(task, record_score) \
                        and record_score is not None:
                    confirmed += 1
                    if selected and record_score != task['score']:
                        self._add_log(f"学习记录仍为 {record_score:g} 分（平台未同步），"
                                      f"保留答题页面显示的 {task['score']:g} 分：{self._score_task_location(task)}",
                                      'info', section="task")
                    continue
                if 'score' in updates:
                    confirmed += 1
                    if selected and updates['score'] != previous_score:
                        self._add_log(f"补查成绩更新：{self._score_task_location(task)}，{updates['score']:g} 分。",
                                      'success', section="task")
                    continue
                self._log_missing_score(task, '补查', in_ui=selected and task.get('is_scored') is not False,
                                        retained_score=previous_score)
                if updates.get('score_state') == 'unavailable':
                    unavailable += 1
                elif task.get('is_scored') is False:
                    not_scored += 1
                else:
                    missing += 1
        except Exception:
            unavailable = max(unavailable, 1)
        if confirmed or not_scored or missing or unavailable:
            self._add_log(f"学习记录补查：确认分数 {confirmed} 项，不计分 {not_scored} 项，"
                          f"缺少数字成绩 {missing} 项，暂未读取成功 {unavailable} 项。", section="task")
        if unavailable:
            self._add_log("部分学习记录暂未读取成功，已保留已有成绩。可稍后重新扫描课程。", "warning",
                          section="task")

    def _rescore_tasks(self, tasks):
        """重新查分：先刷新学习记录，再逐个打开任务页面读取页面显示的分数（只读，不作答）。"""
        total = len(tasks)
        self._add_log(f"开始重新查分：共 {total} 项任务。先读取平台学习记录，再逐个打开任务页面核对分数。",
                      section="task")
        self._refresh_task_grades(selected_tasks=tasks, only_selected=True)
        threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
        updated = unchanged = failed = skipped = 0
        home_url = ""
        for index, task in enumerate(tasks, 1):
            if self._closed.is_set() or self._stop_requested.is_set() or self.solver._should_stop():
                break
            with self._lock:
                self._status = f"正在查分 {index}/{total}"
            location = self._score_task_location(task)
            if task.get("is_scored") is False:
                skipped += 1
                self._add_log(f"重新查分：{location} 不计分，跳过。", section="task")
                continue
            home_url = task.get("_directory_url") or home_url
            try:
                score, detail = self.solver.read_task_page_score(task, task.get("_directory_url") or "")
            except Exception as exc:
                if self.solver._is_fatal_driver_error(exc) or self.solver._is_window_closed_error(exc):
                    raise
                score, detail = None, f"{type(exc).__name__}: {str(exc).splitlines()[0][:80] if str(exc) else ''}"
            if score is None:
                failed += 1
                current = task.get("score")
                kept = f"保留当前 {current:g} 分" if type(current) in (int, float) else "仍无分数"
                self._add_log(f"重新查分：{location} 未能从任务页面读到分数（{detail}），{kept}。",
                              "warning", section="task")
                continue
            with self._lock:
                previous = task.get("score")
                record = task.get("record_score")
                confirm_task_score(task, score, "page")
                task["score_state"] = None
                task["score_reason"] = None
                refresh_score_display(task)
                task["score_abnormal"] = self._is_redo_candidate(task, threshold)
            note = (f"；学习记录仍为 {record:g} 分，平台未同步" if type(record) in (int, float) and record != score
                    else "")
            note += f"；{detail}" if detail else ""
            if previous != score:
                updated += 1
                before = f"{previous:g} 分" if type(previous) in (int, float) else "无分数"
                self._add_log(f"重新查分更新：{location}，{before} → {score:g} 分（任务页面{note}）。",
                              "success", section="task")
            else:
                unchanged += 1
                self._add_log(f"重新查分：{location}，任务页面显示 {score:g} 分，与当前一致{note}。",
                              section="task")
        stopped = self._stop_requested.is_set() or self.solver._should_stop()
        self._add_log(f"重新查分{'已停止' if stopped else '完成'}：更新 {updated} 项，一致 {unchanged} 项，"
                      f"未读到 {failed} 项，不计分跳过 {skipped} 项。",
                      "warning" if failed or stopped else "success", section="task")
        if home_url and not self._closed.is_set():
            try:
                self.driver.get(home_url)
            except Exception:
                pass

    @staticmethod
    def _score_task_location(task):
        location = " / ".join(str(part) for part in (
            task.get("unit_label") or task.get("unit_name") or task.get("_unit_id"),
            task.get("section") or task.get("l2_title"),
            task.get("l1_title") or task.get("display"),
        ) if part)
        return location or '未命名任务'

    def _log_missing_score(self, task, stage, *, in_ui=False, retained_score=None):
        current_record = dict(task, score=None) if retained_score is not None else task
        code, reason = task_score_diagnostic(current_record)
        if not code:
            return
        message = f"[{code}] {stage}未取得数字成绩：{self._score_task_location(task)}。{reason}"
        if type(retained_score) in (int, float):
            message += f"已保留此前的 {retained_score:g} 分。"
        message = self._redact(message)
        if in_ui:
            self._add_log(message, 'warning' if task.get('score_state') == 'unavailable' else 'info',
                          section="scan" if stage == "扫描" else "task")
        if self.logger:
            self.logger.log(logging.DEBUG, "%s", message, extra={"score_diagnostic": True})

    def _task_done(self, task):
        with self._lock:
            task["status"] = "done"
            self._selected.discard(task["id"])
            self._completed += 1
            if task.get("_batch_initially_completed"):
                self._redone_completed += 1
            if task.get("redo_unavailable"):
                self._already_completed += 1
            else:
                self._newly_completed += 1
        score = task.get("session_score")
        if task.get("_batch_initially_completed"):
            self._add_log(f"已重新处理此前完成的任务：{task.get('l1_title', '')}", "success")
            return
        elif type(score) in (int, float):
            suffix = f"，得分 {score:g}"
        elif task.get("is_scored") is False:
            suffix = "，不计分"
        else:
            suffix = "，本次未读到成绩"
        self._add_log(f"已完成：{task.get('l1_title', '')}{suffix}", "success")

    def _task_skipped(self, task):
        with self._lock:
            self._selected.discard(task["id"])
            self._completed += 1
            if task.get("skip_reason") == "already_completed":
                self._already_completed += 1
            else:
                self._skipped += 1
        if task.get("skip_reason") == "record":
            self._add_log(f"已跳过（跟读/录音任务，保留未完成）：{task.get('l1_title', '')}", "warning")
        elif task.get("skip_reason") == "no_ai":
            self._add_log(f"已跳过（未配置 AI 接口，保留未完成）：{task.get('l1_title', '')}", "warning")
        elif task.get("skip_reason") == "already_completed":
            self._add_log(f"已跳过（任务此前已完成）：{task.get('l1_title', '')}", "info")
        else:
            self._add_log(f"已跳过（无需作答）：{task.get('l1_title', '')}", "info")

    def _task_skip_finished(self, task):
        with self._lock:
            task["status"] = "done"
            self._selected.discard(task["id"])
            self._completed += 1
            if task.get("_batch_initially_completed"):
                self._already_completed += 1
            else:
                self._newly_completed += 1
        if task.get("redo_unconfirmed"):
            self._add_log(f"重做入口未确认，已保留原成绩并结束当前处理：{task.get('l1_title', '')}", "warning")
        else:
            self._add_log(f"平台限制重做，已保留原成绩并结束当前处理：{task.get('l1_title', '')}", "warning")

    @staticmethod
    def _is_redo_candidate(task, threshold):
        return (WorkbenchController._is_low_score_task(task, threshold)
                and not task.get("redo_unavailable"))

    @staticmethod
    def _is_low_score_task(task, threshold):
        if type(threshold) not in (int, float):
            threshold = 80
        score = task.get("score")
        return (task.get("status") == "done" and task.get("is_scored") is not False
                and type(score) in (int, float) and score < threshold)

    def stop(self):
        self._stop_requested.set()
        if self.solver:
            self.solver.request_stop()
        with self._lock:
            if self._operation:
                self._status = "正在停止"
        return {"ok": True}

    def restart_browser(self):
        with self._lock:
            if self._closed.is_set() or self._operation:
                return {"ok": False, "error": "请等待当前操作完成。"}
            self._ready = False
            self._error = ""
            self._status = "正在重启浏览器"
            self._operation = "restart"
            self._worker = threading.Thread(target=self._restart_browser, daemon=True,
                                            name="browser-restart")
            self._worker.start()
        self._add_log("正在重启课程浏览器…", section="issue")
        return {"ok": True}

    def _restart_browser(self):
        succeeded = False
        try:
            if not self.bot or not hasattr(self.bot, "restart_browser"):
                raise RuntimeError("当前环境不支持重启浏览器。")
            driver = self.bot.restart_browser()
            config = getattr(self.bot, "config", None) or getattr(self.solver, "config", None)
            solver = type(self.solver)(driver, config) if self.solver else None
            with self._lock:
                self.driver = driver
                self.solver = solver
                self._tasks = []
                self._selected = set()
            for task in self._tasks:
                task.pop("redo_requested", None)
            self._add_log("课程浏览器已重新启动，正在重新登录…", section="issue")
            if solver is not None and not self.bot._login():
                raise RuntimeError("浏览器已重启，但重新登录没有完成。")
            if self.logger:
                self.logger.info("Browser restarted")
            with self._lock:
                self._status = "就绪"
                self._error = ""
            succeeded = True
            self._add_log("课程浏览器重启完成。", "success", section="issue")
        except Exception as exc:
            if self._closed.is_set():
                return
            with self._lock:
                self._status = "需要检查"
                self._error = self._redact(exc)[:250]
            self._add_log(str(exc), "error", section="issue", exc=exc)
            if self.logger:
                self.logger.error("Restart browser failed", exc_info=True)
        finally:
            with self._lock:
                self._operation = None
                self._ready = succeeded and not self._closed.is_set()

    def close(self):
        capture = getattr(self, "_exception_capture", None)
        if capture is not None and isinstance(self.logger, logging.Logger):
            self.logger.removeHandler(capture)
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
        if self.bot and hasattr(self.bot, "request_shutdown"):
            self.bot.request_shutdown()
        if self.bot and hasattr(self.bot, "wait_for_shutdown"):
            self.bot.wait_for_shutdown()
        self.stop()
        if self._log_worker is not threading.current_thread():
            self._log_worker.join(timeout=.6)
        if self._worker and self._worker is not threading.current_thread():
            self._worker.join(timeout=.8)
        if self.driver and not getattr(self.bot, "_browser_starting", False):
            driver, self.driver = self.driver, None
            def quit_driver():
                try:
                    close_browser_driver(driver)
                except Exception:
                    pass
            worker = threading.Thread(target=quit_driver, daemon=True, name="browser-cleanup")
            worker.start()
            worker.join(timeout=6)
            if worker.is_alive():
                service = getattr(driver, "service", None)
                process = getattr(service, "process", None)
                if process and process.poll() is None:
                    try:
                        if sys.platform == "win32":
                            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                           capture_output=True, timeout=3,
                                           creationflags=subprocess.CREATE_NO_WINDOW)
                        else:
                            process.terminate()
                    except (OSError, subprocess.TimeoutExpired):
                        pass
