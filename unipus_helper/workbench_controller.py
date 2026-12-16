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
from dataclasses import replace as dataclass_replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from . import app_runtime
from .accounts import mask_username
from .browser import quit_driver as close_browser_driver
from .course_catalog import CourseCatalogMixin
from .next_round_queue import NextRoundQueueMixin
from .homework import (answer_homework, is_homework_task, is_submitted_homework, read_homework_scores,
                       scan_homework)
from .paths import PROJECT_ROOT
from .log_sections import (build_incident_report, classify_section, environment_lines,
                           resolve_section, scrub_paths, section_title)
from .run_history import (MAX_LOG_RUNS, build_run_views, create_run_record, finalize_run_record,
                          prune_old_runs, record_task_outcome, trim_logs_for_bucket)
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


class WorkbenchController(CourseCatalogMixin, NextRoundQueueMixin):
    # 由 UCampusBot.start() 注入 AccountStore；为 None 时账号管理不可用。
    account_store = None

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
        self._active_task_ids = set()  # 本轮正在执行的任务（不可再进下一轮）
        self._queued_next_ids = set()  # 处理进行中预选的下一轮任务
        self._logs = []
        self._log_id = 0
        self._log_runs = []
        self._run_seq = 0
        self._current_run = None
        self._active_log_run_id = 0
        self._last_finished_run_id = 0
        self._run_summary_seq = 0
        self._explicit_run_ids = None
        self._explicit_rescore_ids = None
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
        self._status = "未登录"
        self._error = ""
        self._active_account_id = None
        self._exclude_ungraded = False
        self._completed = 0
        self._total = 0
        self._newly_completed = 0
        self._redone_completed = 0
        self._already_completed = 0
        self._skipped = 0
        self._api_testing = False
        self._api_generation = 0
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

    def apply_config(self, raw_data):
        """保存配置后把新配置热更新到 bot / solver 全链路，返回 {"ok", "message"}。

        raw_data 是刚写入 config.json 的原始字典，经 Config.from_dict 与冷启动同一套校验。
        进行中的任务不会被打断：组件原地换配置，下一步操作按新配置执行。"""
        new_config = app_runtime.Config.from_dict(raw_data)
        with self._lock:
            busy = self._operation is not None
            old_config = getattr(self.bot, "config", None) or getattr(self.solver, "config", None)
            info = {}
            if self.bot is not None and hasattr(self.bot, "apply_config"):
                info = self.bot.apply_config(new_config) or {}
                active_config = getattr(self.bot, "config", new_config)
            else:
                active_config = new_config
                if old_config is not None:
                    active_config = dataclass_replace(
                        new_config, username=getattr(old_config, "username", "") or "",
                        password=getattr(old_config, "password", "") or "")
                if self.bot is not None:
                    self.bot.config = active_config
            if self.solver is not None:
                if hasattr(self.solver, "apply_config"):
                    self.solver.apply_config(active_config)
                else:
                    self.solver.config = active_config

            def pick(config, *names):
                return tuple(getattr(config, name, None) for name in names)

            ai_changed = info.get("ai_changed", pick(old_config, "api_key", "base_url", "model")
                                  != pick(active_config, "api_key", "base_url", "model"))
            if ai_changed:
                # 旧检测结果对应旧接口；进行中的检测作废（_probe_api 按代号丢弃结果）。
                self._api_generation = getattr(self, "_api_generation", 0) + 1
                self._api_testing = False
                self._api_status, self._api_ok, self._api_fail = (
                    ("未检测", False, False) if self._has_ai_config() else ("未配置 API", False, False))
            logged_in = bool(getattr(self, "_ready", False) or getattr(self, "driver", None) is not None)
            if info.get("needs_browser_restart"):
                message = "配置已保存并生效；切换浏览器需点击「重启浏览器」后生效"
            elif info.get("auth_changed") and logged_in:
                message = "配置已保存；登录地址/Token 将在下次登录或重启浏览器时生效"
            elif busy:
                message = "配置已保存，已立即生效（进行中的步骤完成后将按新配置执行）"
            else:
                message = "配置已保存并立即生效"
        self._add_log(f"配置已热更新：{message}", "success", section="startup")
        return {"ok": True, "message": message}

    def _sync_solver_config(self, solver):
        """登录/重启浏览器期间保存过配置时，新建的 solver 拿的可能是旧配置，这里补一次热更新。调用方持有锁。"""
        config = getattr(self.bot, "config", None)
        if solver is None or config is None or getattr(solver, "config", None) is config:
            return
        if hasattr(type(solver), "apply_config"):
            solver.apply_config(config)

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
        generation = getattr(self, "_api_generation", 0)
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
                if generation != getattr(self, "_api_generation", 0):
                    return  # 检测期间改了接口配置，结果已作废
                self._api_status, self._api_ok, self._api_fail = status, ok, fail
                self._add_log("模型接口检测：%s" % status, "success" if ok else "warning" if fail else "info",
                              section="startup")
        finally:
            with self._lock:
                if generation == getattr(self, "_api_generation", 0):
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

    def _current_section(self, message="", *, level="info"):
        return classify_section(message, operation=getattr(self, "_operation", None),
                                ready=getattr(self, "_ready", False),
                                fallback=getattr(self, "_last_section", "startup"),
                                level=level)

    def _append_log(self, entry):
        """调用方需持有 self._lock。按 (runId, section) 桶各自保留最近 MAX_LOGS_PER_SECTION 条。"""
        self._log_id = getattr(self, "_log_id", 0) + 1
        entry["id"] = self._log_id
        entry.setdefault("runId", int(getattr(self, "_active_log_run_id", 0) or 0))
        self._logs.append(entry)
        trim_logs_for_bucket(self._logs, run_id=entry["runId"], section=entry["section"],
                             max_per_bucket=MAX_LOGS_PER_SECTION)
        return entry

    def _flush_log_queue(self):
        """非阻塞排空后台日志队列与异常堆栈，避免上一轮末尾输出串入新一轮。"""
        self._drain_captured_exceptions()
        log_queue = getattr(self, "gui_log_queue", None)
        if log_queue is None:
            return
        while True:
            try:
                message = str(log_queue.get_nowait()).strip()
            except queue.Empty:
                break
            if not message or set(message) <= {"=", "*", "-", " "}:
                continue
            self._add_log(message, log_level(message))

    def _begin_log_run(self, action, *, tasks=(), action_label=None):
        """开启一轮新的操作记录：先排空旧队列，再分配递增轮次号并按上限淘汰旧无错轮次。"""
        self._flush_log_queue()
        with self._lock:
            self._run_seq = getattr(self, "_run_seq", 0) + 1
            run = create_run_record(self._run_seq, action, tasks=tasks, action_label=action_label)
            runs = self.__dict__.setdefault("_log_runs", [])
            runs.append(run)
            self._current_run = run
            self._active_log_run_id = run["id"]
            prune_old_runs(runs, self.__dict__.setdefault("_logs", []),
                           self.__dict__.setdefault("_incidents", []),
                           max_runs=MAX_LOG_RUNS, active_run_id=run["id"])
            return run

    def _finish_log_run(self, *, status="done", error_message=""):
        """结束当前轮次：先排空本轮输出，再结算终态与最新分数。"""
        self._flush_log_queue()
        with self._lock:
            run = getattr(self, "_current_run", None)
            if run is None:
                self._active_log_run_id = 0
                return
            finalize_run_record(run, status=status, error_message=error_message,
                                tasks=getattr(self, "_tasks", ()))
            if run.get("kind") == "task":
                self._last_finished_run_id = run["id"]
                self._run_summary_seq = getattr(self, "_run_summary_seq", 0) + 1
            self._current_run = None
            self._active_log_run_id = 0

    def _record_run_task(self, task, outcome, *, detail="", skip_reason=""):
        with self._lock:
            run = getattr(self, "_current_run", None)
            if run is not None:
                record_task_outcome(run, task, outcome, detail=detail, skip_reason=skip_reason)

    def _add_log(self, message, level="info", *, section=None, exc=None):
        """section 取 startup / scan / task_info / task_result / issue（传 task 时按级别自动拆分）。

        错误级别的日志会进入「异常与后续处理」区，并自动生成可复制的诊断报告。
        """
        message = self._redact(message)
        with self._lock:
            section = resolve_section(section, level) if section else self._current_section(message, level=level)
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
                run_id = int(getattr(self, "_active_log_run_id", 0) or 0)
                incidents = self.__dict__.setdefault("_incidents", [])
                incident = incidents[-1] if incidents else None
                if (incident is None or mono - incident["_created"] > INCIDENT_MERGE_SECONDS
                        or int(incident.get("runId") or 0) != run_id):
                    self._incident_number = getattr(self, "_incident_number", 0) + 1
                    incident = {"id": self._incident_number, "number": self._incident_number,
                                "runId": run_id,
                                "date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S"),
                                "section": section, "summary": message[:300], "errors": [],
                                "tracebacks": [], "exception": "", "_created": mono}
                    incident["_entry"] = self._append_log({
                        "time": incident["time"], "level": "error", "section": "issue", "issue": True,
                        "runId": run_id, "incidentId": incident["id"], "message": ""})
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

    def _progress_text(self):
        return (f"已处理 {getattr(self, '_completed', 0)}/{getattr(self, '_total', 0)}，"
                f"新完成 {getattr(self, '_newly_completed', 0)}，跳过 {getattr(self, '_skipped', 0)}；"
                f"已扫描任务 {len(getattr(self, '_tasks', ()))} 项，"
                f"当前勾选 {len(getattr(self, '_selected', ()))} 项")

    def _environment_lines(self):
        config = getattr(self.bot, "config", None) or getattr(getattr(self, "solver", None), "config", None)
        return environment_lines(config, getattr(self, "driver", None), getattr(self, "_globals", {}))

    def log_file_path(self):
        """当前写入的详细日志文件（ucampus_*.log）；没有文件日志时返回空字符串。"""
        log_file = ""
        for handler in getattr(getattr(self, "logger", None), "handlers", ()):
            name = str(getattr(handler, "baseFilename", ""))
            if "ucampus_" in name:
                log_file = name
        return log_file

    def logs_directory(self):
        log_file = self.log_file_path()
        return Path(log_file).parent if log_file else Path(PROJECT_ROOT) / "logs"

    def diagnostic_context(self):
        """AI 排查包用的环境、进度、状态与日志文件位置（已脱敏）。"""
        with self._lock:
            clean = lambda text: scrub_paths(self._redact(text))  # noqa: E731
            return {
                "environment": [clean(line) for line in self._environment_lines()],
                "progress": clean(self._progress_text()),
                "status": clean(getattr(self, "_status", "") or ""),
                "operation": getattr(self, "_operation", None),
                "version": self._globals.get("APP_VERSION", ""),
                "log_file": clean(self.log_file_path()),
            }

    def _render_incident(self, incident):
        entry_id = incident["_entry"]["id"]
        inc_run = int(incident.get("runId") or 0)
        all_plain = [row for row in getattr(self, "_logs", []) if not row.get("incidentId")]
        if inc_run > 0:
            plain = [row for row in all_plain if int(row.get("runId") or 0) == inc_run]
            if not any(row["id"] < entry_id and row.get("level") != "error" for row in plain):
                plain = [row for row in all_plain if int(row.get("runId") or 0) in (0, inc_run)]
        else:
            plain = all_plain
        recent = [row for row in plain if row["id"] < entry_id][-30:] + \
                 [row for row in plain if row["id"] > entry_id][:10]
        report = build_incident_report(
            incident, environment=self._environment_lines(),
            progress=self._progress_text(), recent=recent, log_file=self.log_file_path())
        return scrub_paths(self._redact(report))

    def _drain_captured_exceptions(self):
        captured = getattr(self, "_captured_exceptions", None)
        while captured:
            try:
                message, stack = captured.popleft()
            except IndexError:
                return
            self._record_incident(message, section=self._current_section(message, level="error"), stack=stack)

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
            active_ids, queued_ids, queue_mode = self._active_ids(), self._queued_ids(), self._queue_mode()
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
                      "inActiveRound": t["id"] in active_ids, "queuedNext": t["id"] in queued_ids,
                      "queueable": queue_mode and self._can_queue_task(t, redo_threshold),
                      "questionCoverage": coverage}
                     for t in self._tasks
                     for details, coverage in (t.get("_question_progress", ([], "")),)]
            config = getattr(self.bot, "config", SimpleNamespace(username="", model=""))
            username = str(getattr(config, "username", ""))
            account = f"{username[:3]}••••{username[-4:]}" if len(username) > 7 else "已连接账号" if username else "未登录账号"
            incidents_out = [{key: value for key, value in incident.items() if not key.startswith("_")}
                             for incident in getattr(self, "_incidents", [])]
            skip_mode = getattr(getattr(self.solver, "config", None), "skip_record_mode",
                                getattr(config, "skip_record_mode", "off"))
            task_runs, log_runs = build_run_views(
                getattr(self, "_log_runs", ()), self._tasks, logs=self._logs, incidents=incidents_out,
                score_threshold=redo_threshold, skip_record_mode=skip_mode,
            )
            return copy.deepcopy({
                "version": self._globals.get("APP_VERSION", "3.9.20"),
                "ready": self._ready, "busy": self._operation is not None, "operation": self._operation,
                "canQueueNext": queue_mode, "queuedNextCount": len(queued_ids), "activeTaskCount": len(active_ids),
                "status": self._status, "error": self._error,
                "excludeUngraded": self._exclude_ungraded, "debug": bool(app_runtime.DEBUG_MODE),
                "tasks": tasks, "logs": self._logs, "account": account,
                "activeAccountId": getattr(self, "_active_account_id", None) or "",
                "incidents": incidents_out,
                "taskRuns": task_runs, "logRuns": log_runs,
                "activeRunId": int(getattr(self, "_active_log_run_id", 0) or 0),
                "lastFinishedRunId": int(getattr(self, "_last_finished_run_id", 0) or 0),
                "runSummarySeq": int(getattr(self, "_run_summary_seq", 0) or 0),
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
                if self._queue_mode():
                    return self._queue_set_selection(ids, selected)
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
                if self._queue_mode():
                    return self._queue_toggle(ids)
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
                if self._queue_mode():
                    return self._queue_select(mode, ids)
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
                if self._queue_mode():
                    return self._queue_exclude_ungraded(enabled)
                return {"ok": False, "error": "当前操作进行中。"}
            self._exclude_ungraded = bool(enabled)
            if enabled:
                self._selected.difference_update(t["id"] for t in self._tasks if t.get("is_scored") is False)
        return {"ok": True}

    def _launch_operation(self, action, *, tasks=(), action_label=None, explicit_ids=None):
        """调用方需持有 self._lock。创建轮次、重置计数器并拉起工作线程。"""
        self._operation = action
        self._error = ""
        self._completed = 0
        self._total = len(tasks) if action == "run" else 0
        self._newly_completed = 0
        self._redone_completed = 0
        self._already_completed = 0
        self._skipped = 0
        self._explicit_run_ids = list(explicit_ids) if action == "run" and explicit_ids is not None else None
        self._explicit_rescore_ids = list(explicit_ids) if action == "rescore" and explicit_ids is not None else None
        self._stop_requested.clear()
        if self.solver:
            self.solver.clear_stop()
        self._status = ("正在扫描作业" if action == "scan_homework"
                        else "正在扫描" if action.startswith("scan")
                        else "正在查分" if action == "rescore" else "正在处理")
        self._mark_active_round(action, tasks)
        self._begin_log_run(action, tasks=tasks if action in ("run", "rescore") else (), action_label=action_label)
        self._worker = threading.Thread(target=self._run_operation, args=(action,),
                                        daemon=True, name="course-operation")
        self._worker.start()

    def start_action(self, action):
        if action not in ("scan", "scan_unit", "scan_homework", "run", "quick", "rescore"):
            return {"ok": False, "error": "无法识别此操作。"}
        with self._lock:
            if self._closed.is_set() or not self._ready or self._operation:
                return {"ok": False, "error": "请等待登录或当前操作完成。"}
            if action in ("run", "rescore") and not self._selected:
                return {"ok": False, "error": "请先选择至少一项任务。"}
            selected_tasks = [t for t in self._tasks if t["id"] in self._selected]
            if action == "rescore" and selected_tasks and all(
                    is_homework_task(t) and not is_submitted_homework(t) for t in selected_tasks):
                return {"ok": False, "error": "所选作业都还没有提交，没有成绩可查。"}
            if action == "run" and selected_tasks and all(is_submitted_homework(t) for t in selected_tasks):
                return {"ok": False, "error": "所选作业都已提交，不能再次作答；可点「重新查分」读取分数。"}
            self._launch_operation(action, tasks=selected_tasks)
        return {"ok": True}

    def start_run_for_ids(self, task_ids, *, action_label="重做处理"):
        """从「任务处理」页直接重做指定低分或跳过/未完成任务（不改动主列表勾选，严守防误重做护栏）。"""
        if not isinstance(task_ids, (list, tuple)):
            return {"ok": False, "error": "任务列表无效。"}
        with self._lock:
            if self._closed.is_set() or not self._ready or self._operation:
                return {"ok": False, "error": "请等待登录或当前操作完成。"}
            wanted = {str(item) for item in task_ids if isinstance(item, str)}
            threshold = getattr(getattr(self.solver, "config", None), "score_threshold", 80)
            runnable = []
            for task in self._tasks:
                if task["id"] not in wanted or is_submitted_homework(task):
                    continue
                if task.get("status") == "done":
                    if not self._is_redo_candidate(task, threshold):
                        continue
                    task["redo_requested"] = True
                else:
                    task.pop("redo_requested", None)
                runnable.append(task)
            if not runnable:
                return {"ok": False, "error": "没有可重做的任务（已达标、平台限制重做或作业已提交）。"}
            self._launch_operation("run", tasks=runnable, action_label=action_label,
                                   explicit_ids=[t["id"] for t in runnable])
        return {"ok": True, "count": len(runnable)}

    def start_rescore_for_ids(self, task_ids):
        """从「任务处理」页直接只读查分（绕开主列表高分/无分已完成不可勾选限制，绝不作答）。"""
        if not isinstance(task_ids, (list, tuple)):
            return {"ok": False, "error": "任务列表无效。"}
        with self._lock:
            if self._closed.is_set() or not self._ready or self._operation:
                return {"ok": False, "error": "请等待登录或当前操作完成。"}
            wanted = {str(item) for item in task_ids if isinstance(item, str)}
            targets = [t for t in self._tasks if t["id"] in wanted and t.get("is_scored") is not False
                       and (not is_homework_task(t) or is_submitted_homework(t))]
            if not targets:
                return {"ok": False, "error": "没有可查分的计分任务（不计分或未提交作业无需查分）。"}
            self._launch_operation("rescore", tasks=targets, explicit_ids=[t["id"] for t in targets])
        return {"ok": True, "count": len(targets)}

    def _operation_target_tasks(self, action):
        """取出本次操作的目标任务列表（优先使用显式传入的 ID，兼容直接调 _run_operation 的单测）。"""
        with self._lock:
            explicit = (getattr(self, "_explicit_run_ids", None) if action == "run"
                        else getattr(self, "_explicit_rescore_ids", None) if action == "rescore" else None)
            ids = set(explicit) if explicit is not None else set(self._selected)
            selected = [t for t in self._tasks if t["id"] in ids]
            if getattr(self, "_current_run", None) is None:
                self._begin_log_run(action, tasks=selected if action in ("run", "rescore") else ())
            return selected

    def _run_operation(self, action):
        outcome = None
        try:
            if getattr(self, "_current_run", None) is None and action not in ("run", "rescore"):
                self._begin_log_run(action)
            if action == "scan_homework":
                self._scan_homework()
            elif action.startswith("scan"):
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
                        homework = [t for t in self._tasks if is_homework_task(t)]
                        kept = self._selected & {t["id"] for t in homework}
                        self._tasks = homework + tasks
                        self._selected = kept | {t["id"] for t in tasks if t.get("is_compulsory")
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
                selected = self._operation_target_tasks("rescore")
                homework = [t for t in selected if is_submitted_homework(t)]
                unsubmitted = [t for t in selected if is_homework_task(t) and not is_submitted_homework(t)]
                if unsubmitted:
                    for task in unsubmitted:
                        self._record_run_task(task, "rescore_skipped", detail="作业还没提交，没有成绩可查")
                    self._add_log(f"已跳过 {len(unsubmitted)} 项还没提交的作业，没有成绩可查。",
                                  "warning", section="task")
                course = [t for t in selected if not is_homework_task(t)]
                if homework:
                    self._rescore_homework(homework)
                if course:
                    self._rescore_tasks(course)
            else:
                if action == "run":
                    selected = self._operation_target_tasks("run")
                    with self._lock:
                        for task in selected:
                            task["_batch_initially_completed"] = task.get("status") == "done"
                    submitted = [t for t in selected if is_submitted_homework(t)]
                    if submitted:
                        with self._lock:
                            self._total = max(0, self._total - len(submitted))
                        for task in submitted:
                            self._record_run_task(task, "submitted_skip", detail="作业只能提交一次，不能再次作答")
                        self._add_log(f"已跳过 {len(submitted)} 项已提交的作业：作业只能提交一次，不能再次作答。",
                                      "warning", section="task")
                    homework = [t for t in selected if is_homework_task(t) and not is_submitted_homework(t)]
                    course = [t for t in selected if not is_homework_task(t)]
                    if (course or homework) and not self._ensure_sso_session_fresh():
                        raise RuntimeError("U校园 SSO 登录已过期且重新登录没有完成，任务未开始，勾选已保留。"
                                           "请在课程浏览器中手动登录，或点击「重启浏览器」后再继续。")
                    if course:
                        batch_result = self.solver.process_selected_tabs(
                            course, on_task_done=self._task_done, on_task_skipped=self._task_skipped,
                            on_task_skip_finished=self._task_skip_finished)
                        if batch_result is False:
                            raise RuntimeError("浏览器连接异常，批量处理已中断，当前和剩余任务保留勾选。"
                                               "请检查浏览器，必要时点击「重启浏览器」，核对页面进度后再继续。")
                        self._refresh_task_grades(selected_tasks=course)
                    if homework:
                        self._run_homework(homework)
                    # 停止或未确认后仍保留勾选的低分已完成任务，下次「开始处理」还要重做，不能丢掉重做标记
                    with self._lock:
                        still_selected = set(self._selected)
                    for task in selected:
                        if task.get("id") not in still_selected:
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
            self._finish_log_run(status="stopped" if stopped else "done")
            outcome = "stopped" if stopped else "done"
        except Exception as exc:
            if self._closed.is_set():
                return
            with self._lock:
                self._status = "需要检查"
                self._error = self._redact(exc)[:250]
            self._add_log(str(exc), "error", section="scan" if action.startswith("scan") else "task", exc=exc)
            if self.logger:
                self.logger.error("Workbench operation failed", exc_info=True)
            self._finish_log_run(status="error", error_message=self._error)
            outcome = "error"
        finally:
            with self._lock:
                # 本轮已归档；正常结束且有预选时就地接力新一轮（新线程的 _operation 不能被这里清掉）
                relayed = self._settle_next_round(action, outcome)
                if not relayed:
                    self._active_task_ids = set()
                    self._operation = None
                    self._explicit_run_ids = None
                    self._explicit_rescore_ids = None
                    if getattr(self, "_current_run", None) is not None:
                        self._current_run = None
                        self._active_log_run_id = 0

    def _scan_homework(self):
        """读取「我的作业」待作答、批阅中、已批阅，已批阅的同时读取分数。扫描后默认不勾选。"""
        self._add_log("开始扫描「我的作业」：待作答、批阅中、已批阅，已批阅的作业同时读取分数。",
                      section="scan")
        found = scan_homework(self.driver, self._scan_stop_event())
        stopped = self._stop_requested.is_set() or (self.solver is not None and self.solver._should_stop())
        if stopped:
            self._add_log("作业扫描已停止。", "warning", section="scan")
            return
        with self._lock:
            for index, task in enumerate(found):
                task["id"] = f"hw-{index}"
            old_ids = {t["id"] for t in self._tasks if is_homework_task(t)}
            self._selected.difference_update(old_ids)
            self._tasks = found + [t for t in self._tasks if not is_homework_task(t)]
        if not found:
            self._add_log("「我的作业」三个列表里都没有作业。", section="scan")
            return
        counts = {tab: sum(t.get("_homework_tab") == tab for t in found)
                  for tab in ("pending", "reviewing", "reviewed")}
        scored = [t for t in found if t.get("_homework_tab") == "reviewed" and t.get("score") is not None]
        message = (f"作业扫描完成：待作答 {counts['pending']} 项，批阅中 {counts['reviewing']} 项，"
                   f"已批阅 {counts['reviewed']} 项（读到分数 {len(scored)} 项）。")
        if counts["pending"]:
            message += "作业提交后无法修改，默认不勾选，请确认后再勾选处理。"
        self._add_log(message, "success", section="scan")
        missing = counts["reviewed"] - len(scored)
        if missing:
            self._add_log(f"有 {missing} 项已批阅作业平台没有返回分数，可稍后勾选它点「重新查分」再试。",
                          "warning", section="scan")

    def _rescore_homework(self, tasks):
        """已提交的作业：用「我的作业」列表接口读取状态和分数（只读）。"""
        total = len(tasks)
        with self._lock:
            self._status = f"正在查作业分数（{total} 项）"
        self._add_log(f"开始读取作业分数：共 {total} 项，从「我的作业」的批阅中、已批阅列表读取。", section="task")
        found = read_homework_scores(self.driver, tasks, self._scan_stop_event())
        if found is None:
            if not (self._stop_requested.is_set() or self.solver._should_stop()):
                self._add_log("没能读取「我的作业」列表接口，作业分数未更新。", "warning", section="task")
            return
        updated = reviewing = missing = 0
        for task in tasks:
            title = task.get("l1_title", "")
            hit = found.get(task["id"])
            if hit is None:
                missing += 1
                self._record_run_task(task, "rescore_failed", detail="批阅中、已批阅列表未找到")
                self._add_log(f"批阅中、已批阅列表里都没有找到作业：{title}", "warning", section="task")
                continue
            tab, score, item = hit
            with self._lock:
                previous = task.get("score")
                task.update(_homework_tab=tab, _homework_id=str(item.get("id") or task.get("_homework_id") or ""),
                            status="done", redo_unavailable=True)
                if score is not None:
                    task.update(score=score, score_source="homework_list", score_reason=None)
                else:
                    task.update(score_reason="HOMEWORK_REVIEWING" if tab == "reviewing" else "HOMEWORK_REPORT")
            if tab == "reviewing":
                reviewing += 1
                self._record_run_task(task, "rescore_unchanged", detail="作业还在批阅中，暂无分数")
                self._add_log(f"作业还在批阅中，暂无分数：{title}", section="task")
            elif score is None:
                missing += 1
                self._record_run_task(task, "rescore_failed", detail="作业已批阅，但平台未返回分数")
                self._add_log(f"作业已批阅，但平台没有返回分数：{title}", "warning", section="task")
            else:
                updated += 1
                self._record_run_task(task, "rescore_updated" if previous != score else "rescore_unchanged")
                change = f"（原 {previous:g} 分）" if type(previous) in (int, float) and previous != score else ""
                self._add_log(f"作业分数：{title} {score:g} 分{change}", "success", section="task")
        level = "warning" if missing else "success"
        self._add_log(f"作业查分结束：读到分数 {updated} 项，批阅中 {reviewing} 项，未读到 {missing} 项。",
                      level, section="task")

    def _run_homework(self, tasks):
        total = len(tasks)
        for index, task in enumerate(tasks, 1):
            if self._closed.is_set() or self._stop_requested.is_set() or self.solver._should_stop():
                break
            title = task.get("l1_title", "")
            with self._lock:
                self._status = f"正在处理作业 {index}/{total}"
            print(f"\n  [作业 {index}/{total}] {title}")
            try:
                outcome = answer_homework(self.solver, task)
            except Exception as exc:
                if self.solver._is_fatal_driver_error(exc) or self.solver._is_window_closed_error(exc):
                    raise RuntimeError("浏览器连接异常，作业处理已中断，当前和剩余作业保留勾选。"
                                       "请到浏览器「我的作业」核对后再继续。") from exc
                if self.logger:
                    self.logger.error("作业处理异常: %s", exc, exc_info=True)
                outcome = "error"
            if outcome == "done":
                self._task_done(task)
            elif outcome == "filled":
                # 作业作答完毕后不自动提交：取消勾选防止重复作答，作答页留在浏览器里等用户手动提交。
                with self._lock:
                    task["status"] = "doing"
                    self._selected.discard(task["id"])
                self._record_run_task(task, "filled", detail="已作答完毕，请在浏览器作答页核对后手动提交")
                self._add_log(f"作业已作答完毕，未自动提交：{title}。请在浏览器中打开的作答页核对答案后"
                              "手动点击「提交」；提交后重新扫描任务即可在作业列表中查看批阅状态。", "warning", section="task")
            elif outcome == "skipped_no_ai":
                task["skip_reason"] = "no_ai"
                self._task_skipped(task)
            elif not (self._stop_requested.is_set() or self.solver._should_stop()):
                self._record_run_task(task, "error", detail="作业未提交，请到浏览器「我的作业」核对")
                self._add_log(f"作业未提交，保留勾选：{title}。已填写的答案留在平台作答页，"
                              "请到浏览器「我的作业」核对。", "warning", section="task")

    def _refresh_task_grades(self, *, selected_tasks=(), only_selected=False):
        if self._closed.is_set() or self._stop_requested.is_set() or self.solver._should_stop():
            return
        with self._lock:
            tasks = list(selected_tasks) if only_selected else list(self._tasks)
        tasks = [task for task in tasks if not is_homework_task(task)]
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
        self._file_log(logging.INFO, "开始重新查分：共 %d 项任务", total)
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
                self._record_run_task(task, "rescore_skipped", detail="不计分")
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
                self._record_run_task(task, "rescore_failed", detail=detail or kept)
                self._file_log(logging.WARNING, "重新查分未读到分数：%s（%s），%s", location, detail, kept)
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
            self._file_log(logging.INFO, "重新查分成功：%s -> %g 分（%s）", location, score, detail or "页面确认")
            if previous != score:
                updated += 1
                self._record_run_task(task, "rescore_updated")
                before = f"{previous:g} 分" if type(previous) in (int, float) else "无分数"
                self._add_log(f"重新查分更新：{location}，{before} → {score:g} 分（任务页面{note}）。",
                              "success", section="task")
            else:
                unchanged += 1
                self._record_run_task(task, "rescore_unchanged")
                self._add_log(f"重新查分：{location}，任务页面显示 {score:g} 分，与当前一致{note}。",
                              section="task")
        stopped = self._stop_requested.is_set() or self.solver._should_stop()
        self._file_log(logging.INFO, "重新查分%s：更新 %d 项，一致 %d 项，未读到 %d 项，不计分跳过 %d 项",
                       "已停止" if stopped else "完成", updated, unchanged, failed, skipped)
        self._add_log(f"重新查分{'已停止' if stopped else '完成'}：更新 {updated} 项，一致 {unchanged} 项，"
                      f"未读到 {failed} 项，不计分跳过 {skipped} 项。",
                      "warning" if failed or stopped else "success", section="task")
        if home_url and not self._closed.is_set():
            try:
                self.driver.get(home_url)
            except Exception:
                pass

    def _file_log(self, level, message, *args):
        """只写详细日志文件（ucampus_*.log），不进界面日志。"""
        if isinstance(self.logger, logging.Logger):
            self.logger.log(level, message, *args)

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
            # 本次已提交出分、只是同轮后续自动重做受阻（solver 设置），按完成记录并附说明
            retry_stop = task.pop("_retry_stop_reason", "")
            if task.get("_batch_initially_completed"):
                self._redone_completed += 1
            elif task.get("redo_unavailable") and not retry_stop:
                self._already_completed += 1
            else:
                self._newly_completed += 1
        if is_homework_task(task):
            with self._lock:
                # 已提交的作业移到「已批阅」查找（最新提交排在最前），不能再作答或重做。
                task.update(_homework_tab="submitted", _homework_occurrence=0, redo_unavailable=True,
                            score_reason="HOMEWORK_SUBMITTED")
            self._record_run_task(task, "done", detail="已提交作业，批阅后可重新查分")
            self._add_log(f"已提交作业：{task.get('l1_title', '')}。批阅完成后勾选它并点「重新查分」，"
                          "可读取分数。", "success")
            return
        score = task.get("session_score")
        title = task.get("l1_title", "")
        detail = {"redo_unconfirmed": "已完成本次作答，后续自动重做未确认入口",
                  "redo_unavailable": "已完成本次作答，平台限制再次重做"}.get(retry_stop, "")
        if task.get("_batch_initially_completed"):
            self._record_run_task(task, "redone", detail=detail)
            self._add_log(f"已重新处理此前完成的任务：{title}", "success")
        else:
            if type(score) in (int, float):
                suffix = f"，得分 {score:g}"
            elif task.get("is_scored") is False:
                suffix = "，不计分"
            else:
                suffix = "，本次未读到成绩"
            self._record_run_task(task, "done", detail=detail)
            self._add_log(f"已完成：{title}{suffix}", "success")
        if detail:
            score_part = f"最新得分 {score:g}，" if type(score) in (int, float) else ""
            hint = "，可在「任务处理」里再点「重做低分」" if retry_stop == "redo_unconfirmed" else ""
            self._add_log(f"{title}：{detail}（{score_part}仍低于阈值{hint}）", "warning")

    def _task_skipped(self, task):
        with self._lock:
            self._selected.discard(task["id"])
            self._completed += 1
            if task.get("skip_reason") == "already_completed":
                self._already_completed += 1
            else:
                self._skipped += 1
        reason = task.get("skip_reason") or ""
        if reason == "record":
            self._record_run_task(task, "skipped", detail="跟读/录音任务（按当前设置跳过）", skip_reason="record")
            self._add_log(f"已跳过（跟读/录音任务，保留未完成）：{task.get('l1_title', '')}", "warning")
        elif reason == "no_ai":
            self._record_run_task(task, "skipped", detail="未配置 AI 接口，保留未完成", skip_reason="no_ai")
            self._add_log(f"已跳过（未配置 AI 接口，保留未完成）：{task.get('l1_title', '')}", "warning")
        elif reason == "already_completed":
            self._record_run_task(task, "skipped", detail="任务此前已完成", skip_reason="already_completed")
            self._add_log(f"已跳过（任务此前已完成）：{task.get('l1_title', '')}", "warning")
        else:
            self._record_run_task(task, "skipped", detail="无需作答")
            self._add_log(f"已跳过（无需作答）：{task.get('l1_title', '')}", "warning")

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
            self._record_run_task(task, "skip_finished", detail="重做入口未确认，已保留原成绩")
            self._add_log(f"重做入口未确认，已保留原成绩并结束当前处理：{task.get('l1_title', '')}", "warning")
        else:
            self._record_run_task(task, "skip_finished", detail="平台限制重做，已保留原成绩")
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

    # ---- 账号管理 ---------------------------------------------------------
    def account_rows(self):
        store = self.account_store
        if store is None:
            return []
        with self._lock:
            active_id = getattr(self, "_active_account_id", None)
            logging_in = self._operation == "login"
            ready = self._ready
        rows = []
        for account in store.accounts():
            active = account["id"] == active_id
            last_login = account.get("last_login")
            rows.append({
                "id": account["id"], "username": account["username"],
                "maskedUsername": mask_username(account["username"]),
                "label": account.get("label", ""),
                "lastLogin": datetime.fromtimestamp(last_login).strftime("%Y-%m-%d %H:%M") if last_login else "",
                "active": active and ready, "loggingIn": active and logging_in,
            })
        return rows

    def add_account(self, username, password, label=""):
        if self.account_store is None:
            return {"ok": False, "error": "账号存储不可用。"}
        try:
            account = self.account_store.add(username, password, label)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            return {"ok": False, "error": f"保存账号失败：{exc}"}
        self._add_log(f"已添加账号 {mask_username(account['username'])}", "info", section="startup")
        return {"ok": True, "id": account["id"]}

    def _account_busy(self, account_id):
        with self._lock:
            return self._operation == "login" and account_id == getattr(self, "_active_account_id", None)

    def update_account(self, account_id, username, password, label=""):
        if self.account_store is None:
            return {"ok": False, "error": "账号存储不可用。"}
        if self._account_busy(account_id):
            return {"ok": False, "error": "该账号正在登录，请稍后再修改。"}
        try:
            self.account_store.update(account_id, username, password, label)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            return {"ok": False, "error": f"保存账号失败：{exc}"}
        return {"ok": True, "notice": "账号已保存"}

    def remove_account(self, account_id):
        if self.account_store is None:
            return {"ok": False, "error": "账号存储不可用。"}
        if self._account_busy(account_id):
            return {"ok": False, "error": "该账号正在登录，请稍后再删除。"}
        try:
            removed = self.account_store.remove(account_id)
        except OSError as exc:
            return {"ok": False, "error": f"删除账号失败：{exc}"}
        if not removed:
            return {"ok": False, "error": "账号不存在，可能已被删除。"}
        return {"ok": True, "notice": "账号已删除"}

    def login_account(self, account_id):
        store = self.account_store
        account = store.get(account_id) if store is not None else None
        if account is None:
            return {"ok": False, "error": "账号不存在，请刷新后重试。"}
        if not account.get("password"):
            return {"ok": False, "error": "该账号没有保存密码，请先编辑账号补全密码。"}
        with self._lock:
            if self._closed.is_set() or self._operation:
                return {"ok": False, "error": "请等待当前操作完成。"}
            if self._ready and account_id == getattr(self, "_active_account_id", None):
                return {"ok": True, "notice": "当前已登录该账号"}
            self._ready = False
            self._error = ""
            self._status = "正在登录"
            self._operation = "login"
            self._active_account_id = account_id
            self._tasks = []
            self._selected = set()
            self._stop_requested.clear()
            self._worker = threading.Thread(target=self._login_account, args=(account,), daemon=True,
                                            name="account-login")
            self._worker.start()
        self._add_log(f"正在登录账号 {mask_username(account['username'])}，启动课程浏览器…", section="startup")
        return {"ok": True}

    def _ensure_sso_session_fresh(self) -> bool:
        """SSO 登录态（约 2 小时）比 jwt 短：过期后新版课程页会在做题途中被踢回登录页，所以开始前先重新登录。"""
        bot = getattr(self, "bot", None)
        checker = getattr(bot, "sso_session_expired", None)
        refresher = getattr(bot, "refresh_sso_login", None)
        if not callable(checker) or not callable(refresher):
            return True
        try:
            expired = checker() is True
        except Exception:
            return True
        if not expired:
            return True
        self._add_log("U校园 SSO 登录已过期（有效期约 2 小时），开始任务前先重新登录…", "warning", section="task")
        if refresher() is not True:
            return False
        self._add_log("已重新登录 U校园，开始处理任务。", "success", section="task")
        return True

    def _login_account(self, account):
        succeeded = False
        try:
            if not self.bot or not hasattr(self.bot, "activate_account"):
                raise RuntimeError("当前环境不支持切换账号。")
            driver, solver = self.bot.activate_account(account["username"], account["password"])
            with self._lock:
                self.driver = driver
                self.solver = solver
                self._sync_solver_config(solver)
            self._add_log("课程浏览器已启动，正在连接 U校园…", section="startup")
            if not self.bot._login():
                raise RuntimeError("登录没有完成：请查看运行日志；如遇验证码，请在课程浏览器中手动完成后重新登录。")
            with self._lock:
                self._status = "就绪"
                self._error = ""
            succeeded = True
            try:
                self.account_store.mark_login(account["id"])
            except OSError:
                pass
            self._add_log("账号登录成功，等待扫描课程。", "success", section="startup")
        except Exception as exc:
            if self._closed.is_set():
                return
            with self._lock:
                self._status = "登录失败"
                self._error = self._redact(exc)[:250]
            self._add_log(f"登录失败：{exc}", "error", section="startup", exc=exc)
        finally:
            with self._lock:
                self._operation = None
                self._ready = succeeded and not self._closed.is_set()

    def restart_browser(self):
        with self._lock:
            if self._closed.is_set() or self._operation:
                return {"ok": False, "error": "请等待当前操作完成。"}
            if self.account_store is not None and not getattr(self, "_active_account_id", None):
                return {"ok": False, "error": "请先在「账号管理」中选择账号并登录。"}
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
            if solver is not None and hasattr(self.bot, "_save_login_cookies"):
                solver.on_login_refreshed = self.bot._save_login_cookies
            with self._lock:
                self.driver = driver
                self.solver = solver
                self._sync_solver_config(solver)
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
