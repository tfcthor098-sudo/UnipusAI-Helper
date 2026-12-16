"""运行轮次历史记录、任务结果汇总与日志按轮次分桶隔离。

统一支撑「任务处理」轮次折叠页与「运行日志」轮次折叠页：
- 每次操作（批量处理、重做处理、处理当前页、重新查分、扫描）生成一个独立递增的 RunRecord；
- 启动/登录/空闲期日志归入 runId = 0；
- 日志按 (runId, section) 分桶保留上限，确保后续轮次绝不冲掉前面轮次的报错现场；
- 任务点通过 (taskId, taskKey) 跨重新扫描稳健匹配当前任务，实时回填最新分数与可重做/可查分状态。
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from datetime import datetime

from .homework import is_homework_task, is_submitted_homework
from .task_grading import score_text

MAX_LOG_RUNS = 20

ACTION_LABELS = {
    "run": "批量处理",
    "quick": "处理当前页",
    "rescore": "重新查分",
    "scan": "扫描全部单元",
    "scan_unit": "扫描当前单元",
    "scan_homework": "扫描我的作业",
}

OUTCOME_LABELS = {
    "done": "新完成",
    "redone": "重做完成",
    "filled": "待手动提交",
    "skipped": "已跳过",
    "skip_finished": "无法重做",
    "submitted_skip": "已提交跳过",
    "rescore_updated": "查分已更新",
    "rescore_unchanged": "分数一致",
    "rescore_failed": "未读到分数",
    "rescore_skipped": "不计分跳过",
    "pending": "未处理",
    "error": "处理失败",
}


def _resolve_outcome_label(outcome, *, redo_unavailable=False, redo_unconfirmed=False):
    """「无法重做」只给平台明确限制的任务；入口未确认的仍可再点「重做低分」，徽章要分开。"""
    if outcome == "skip_finished" and redo_unconfirmed and not redo_unavailable:
        return "入口未确认"
    return OUTCOME_LABELS.get(outcome, str(outcome))


RUN_STATUS_LABELS = {
    "running": "进行中",
    "done": "已完成",
    "stopped": "已停止",
    "error": "需检查",
}


def _directory_resource(url):
    match = re.search(r"/resource-detail/([^/?#]+)", str(url or ""))
    return match.group(1) if match else ""


def task_identity_key(task):
    """生成跨重新扫描稳定的任务身份键。"""
    if is_homework_task(task):
        ident = str(task.get("_homework_id") or task.get("l1_title") or task.get("display") or "").strip()
        return ["homework", ident, int(task.get("_homework_occurrence") or 0)]
    return [
        "course",
        _directory_resource(task.get("_directory_url")),
        str(task.get("_unit_id") or task.get("unit_label") or "").strip(),
        str(task.get("section") or task.get("l2_title") or "").strip(),
        str(task.get("l1_title") or task.get("display") or "").strip(),
    ]


def _task_title(task):
    return str(task.get("l1_title") or task.get("display") or "未命名任务").strip()


def _task_unit(task):
    if is_homework_task(task):
        return "我的作业"
    return str(task.get("unit_label") or task.get("unit_name") or "当前单元").strip()


def _task_section(task):
    return str(task.get("section") or task.get("l2_title") or "课程任务").strip()


def _shorten(text, limit=26):
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def build_run_title(run_id, action, *, action_label=None, started_at="", tasks=()):
    """按编号、开始时间、操作类型和范围特征生成轮次名称。"""
    hhmm = str(started_at or "")[:5] or datetime.now().strftime("%H:%M")
    name = str(action_label or ACTION_LABELS.get(action, action or "任务处理")).strip()
    prefix = f"#{run_id} · {hhmm} · {name}"
    if not tasks:
        return prefix
    all_hw = all(is_homework_task(t) for t in tasks)
    if all_hw:
        if len(tasks) == 1:
            return f"{prefix} · 我的作业 · {_shorten(_task_title(tasks[0]))}"
        return f"{prefix} · 我的作业（{len(tasks)} 项）"
    units = list(dict.fromkeys(_task_unit(t) for t in tasks))
    if len(tasks) == 1:
        return f"{prefix} · {units[0]} · {_shorten(_task_title(tasks[0]))}"
    if len(units) == 1:
        return f"{prefix} · {units[0]}（{len(tasks)} 项）"
    return f"{prefix} · {units[0]} 等 {len(units)} 单元（{len(tasks)} 项）"


def _initial_task_item(task):
    score = task.get("score")
    return {
        "taskId": str(task.get("id") or ""),
        "taskKey": task_identity_key(task),
        "title": _task_title(task),
        "unit": _task_unit(task),
        "section": _task_section(task),
        "isHomework": is_homework_task(task),
        "isScored": task.get("is_scored"),
        "outcome": "pending",
        "outcomeLabel": OUTCOME_LABELS["pending"],
        "detail": "",
        "skipReason": "",
        "scoreBefore": score if type(score) in (int, float) else None,
        "scoreAfter": score if type(score) in (int, float) else None,
        "scoreSource": task.get("score_source"),
        "scoreState": task.get("score_state"),
        "scoreReason": task.get("score_reason") or "",
        "redoUnavailable": bool(task.get("redo_unavailable")),
        "redoUnconfirmed": bool(task.get("redo_unconfirmed")),
        "submittedHomework": is_submitted_homework(task),
    }


def create_run_record(run_id, action, *, tasks=(), action_label=None, now=None):
    """创建一轮新的操作记录。"""
    now = now or datetime.now()
    started = now.strftime("%H:%M:%S")
    action_name = str(action_label or ACTION_LABELS.get(action, action or "任务处理")).strip()
    return {
        "id": int(run_id),
        "action": str(action or "run"),
        "kind": "scan" if str(action or "").startswith("scan") else "task",
        "actionName": action_name,
        "title": build_run_title(run_id, action, action_label=action_name, started_at=started, tasks=tasks),
        "startedAt": started,
        "endedAt": "",
        "status": "running",
        "errorMessage": "",
        "tasks": [_initial_task_item(task) for task in tasks],
    }


def record_task_outcome(run, task, outcome, *, detail="", skip_reason=""):
    """更新本轮中指定任务点的执行结果。"""
    if not run or not task:
        return
    task_id = str(task.get("id") or "")
    key = task_identity_key(task)
    target = next((item for item in run.get("tasks", ()) if item.get("taskId") == task_id), None)
    if target is None:
        target = next((item for item in run.get("tasks", ()) if item.get("taskKey") == key), None)
    if target is None:
        target = _initial_task_item(task)
        run.setdefault("tasks", []).append(target)
    target["outcome"] = outcome
    if detail:
        target["detail"] = str(detail)
    if skip_reason:
        target["skipReason"] = str(skip_reason)
    sync_item_from_task(target, task)
    target["outcomeLabel"] = _resolve_outcome_label(
        outcome, redo_unavailable=target.get("redoUnavailable"), redo_unconfirmed=target.get("redoUnconfirmed"))


def sync_item_from_task(item, task):
    """把任务字典里的最新分数和状态同步到轮次任务项。"""
    score = task.get("score")
    if type(score) not in (int, float):
        session_score = task.get("session_score")
        if type(session_score) in (int, float):
            score = session_score
    if type(score) in (int, float):
        item["scoreAfter"] = score
    item["isScored"] = task.get("is_scored")
    item["scoreSource"] = task.get("score_source")
    item["scoreState"] = task.get("score_state")
    item["scoreReason"] = task.get("score_reason") or ""
    item["redoUnavailable"] = bool(task.get("redo_unavailable"))
    item["redoUnconfirmed"] = bool(task.get("redo_unconfirmed"))
    item["submittedHomework"] = is_submitted_homework(task)


def finalize_run_record(run, *, status="done", error_message="", tasks=(), now=None):
    """在操作结束时结算本轮时间、状态与最终分数。"""
    if not run:
        return
    now = now or datetime.now()
    run["endedAt"] = now.strftime("%H:%M:%S")
    run["status"] = status
    if error_message:
        run["errorMessage"] = str(error_message)
    by_id = {str(t.get("id") or ""): t for t in tasks}
    for item in run.get("tasks", ()):
        task = by_id.get(item.get("taskId"))
        if task is not None:
            sync_item_from_task(item, task)


def build_task_lookup(current_tasks):
    """构建 (by_id, by_unique_key) 查找表，用于跨重扫匹配当前任务。"""
    by_id = {}
    key_counts = Counter()
    by_key = {}
    for task in current_tasks or ():
        tid = str(task.get("id") or "")
        if tid:
            by_id[tid] = task
        key = tuple(task_identity_key(task))
        if key[-1]:
            key_counts[key] += 1
            by_key[key] = task
    unique_by_key = {key: task for key, task in by_key.items() if key_counts[key] == 1}
    return by_id, unique_by_key


def resolve_current_task(item, by_id, unique_by_key):
    """按 taskId（校验身份键）或唯一 taskKey 定位当前任务列表中的对应任务。"""
    item_key = tuple(item.get("taskKey") or ())
    direct = by_id.get(str(item.get("taskId") or ""))
    if direct is not None:
        if not item_key or tuple(task_identity_key(direct)) == item_key:
            return direct
    if item_key and item_key in unique_by_key:
        return unique_by_key[item_key]
    return None


def _is_low_score(score, *, status, is_scored, threshold):
    if type(threshold) not in (int, float):
        threshold = 80
    return status == "done" and is_scored is not False and type(score) in (int, float) and score < threshold


def _default_score_label(score, is_scored):
    if type(score) in (int, float) and 0 <= score <= 100:
        return f"{score_text(score)} 分", True
    if is_scored is False:
        return "不计分", False
    return "暂无分数", False


def _hydrate_task_item(item, current_task, *, threshold, skip_record_mode, score_presenter):
    out = copy.deepcopy(item)
    in_current = current_task is not None
    if current_task is not None:
        sync_item_from_task(out, current_task)
        # 平台后来明确限制/入口仍未确认时跟着刷新；任务之后重做成功、两个标记都清掉了，就保留当轮记录的文案
        if out.get("redoUnavailable") or out.get("redoUnconfirmed"):
            out["outcomeLabel"] = _resolve_outcome_label(
                out.get("outcome"), redo_unavailable=out.get("redoUnavailable"),
                redo_unconfirmed=out.get("redoUnconfirmed"))
        status = current_task.get("status", "unknown")
        resolved_id = str(current_task.get("id") or out.get("taskId") or "")
        is_hw = is_homework_task(current_task)
        submitted_hw = is_submitted_homework(current_task)
    else:
        status = "done" if out.get("outcome") in ("done", "redone", "skip_finished", "submitted_skip") else "todo"
        resolved_id = ""
        is_hw = bool(out.get("isHomework"))
        submitted_hw = bool(out.get("submittedHomework"))

    score = out.get("scoreAfter")
    is_scored = out.get("isScored")
    score_abnormal = _is_low_score(score, status=status, is_scored=is_scored, threshold=threshold)
    redo_unavailable = bool(out.get("redoUnavailable"))

    if callable(score_presenter):
        presentation = score_presenter({
            "score": score, "scored": is_scored, "scoreSource": out.get("scoreSource"),
            "scoreState": out.get("scoreState"), "scoreReason": out.get("scoreReason"),
        })
        base_score_text, has_score = presentation[0], presentation[2]
    else:
        base_score_text, has_score = _default_score_label(score, is_scored)

    before = out.get("scoreBefore")
    if has_score and type(before) in (int, float) and before != score:
        score_change = f"{score_text(before)} → {score_text(score)} 分"
    else:
        score_change = ""

    can_redo_low = in_current and not is_hw and score_abnormal and not redo_unavailable
    can_redo_skipped = (
        in_current and status != "done" and not submitted_hw
        and out.get("outcome") in ("skipped", "pending", "error")
    )
    redo_kind = "low_score" if can_redo_low else "skipped" if can_redo_skipped else ""
    redo_hint = ""
    if not in_current:
        redo_hint = "任务不在当前扫描列表中，请先重新扫描课程"
    elif can_redo_skipped and out.get("skipReason") == "record" and str(skip_record_mode or "off") != "off":
        redo_hint = "当前配置已启用跳过跟读/录音；如需作答请先在配置中关闭跳过选项"
    elif score_abnormal and redo_unavailable:
        redo_hint = "平台限制该任务重做，无法再次作答"

    can_rescore = in_current and is_scored is not False and (not is_hw or submitted_hw)

    out.update(
        resolvedTaskId=resolved_id,
        currentStatus=status,
        inCurrentTasks=in_current,
        scoreText=score_change or base_score_text,
        scoreChangeText=score_change,
        hasScore=has_score,
        scoreAbnormal=score_abnormal,
        canRedo=bool(redo_kind),
        redoKind=redo_kind,
        redoHint=redo_hint,
        canRescore=can_rescore,
    )
    return out


def _build_summary_text(run, items, *, error_count, warning_count):
    if run.get("kind") == "scan":
        return f"日志 {len(items)} 条" if items else (f"错误 {error_count} 条" if error_count else "扫描记录")
    if not items:
        if run.get("action") == "quick":
            return "当前页处理" + (" · 有错误" if error_count else "")
        return f"错误 {error_count} 条" if error_count else f"提醒 {warning_count} 条" if warning_count else "无任务明细"
    done = sum(i["outcome"] == "done" for i in items)
    redone = sum(i["outcome"] == "redone" for i in items)
    filled = sum(i["outcome"] == "filled" for i in items)
    low = sum(i["redoKind"] == "low_score" for i in items)
    skipped = sum(i["outcome"] in ("skipped", "skip_finished", "submitted_skip") for i in items)
    failed = sum(i["outcome"] == "error" for i in items)
    rescore_upd = sum(i["outcome"] == "rescore_updated" for i in items)
    rescore_same = sum(i["outcome"] == "rescore_unchanged" for i in items)
    parts = []
    if done:
        parts.append(f"新完成 {done}")
    if redone:
        parts.append(f"重做 {redone}")
    if filled:
        parts.append(f"待手动提交 {filled}")
    if low:
        parts.append(f"低分 {low}")
    if skipped:
        parts.append(f"跳过 {skipped}")
    if failed:
        parts.append(f"失败 {failed}")
    if rescore_upd:
        parts.append(f"更新 {rescore_upd}")
    if rescore_same:
        parts.append(f"一致 {rescore_same}")
    return " · ".join(parts) if parts else f"共 {len(items)} 项"


def hydrate_run_record(run, current_tasks, *, logs=(), incidents=(), score_threshold=80,
                       skip_record_mode="off", score_presenter=None, lookup=None):
    """生成带实时分数、可操作状态与日志计数的轮次视图字典。"""
    by_id, unique_by_key = lookup if lookup is not None else build_task_lookup(current_tasks)
    run_id = int(run.get("id") or 0)
    run_logs = [row for row in logs if int(row.get("runId") or 0) == run_id]
    plain_logs = [row for row in run_logs if not row.get("incidentId")]
    run_incidents = [inc for inc in incidents if int(inc.get("runId") or 0) == run_id]
    error_count = sum(row.get("level") == "error" for row in plain_logs)
    warning_count = sum(row.get("level") == "warning" for row in plain_logs)

    items = [
        _hydrate_task_item(
            item, resolve_current_task(item, by_id, unique_by_key),
            threshold=score_threshold, skip_record_mode=skip_record_mode,
            score_presenter=score_presenter,
        )
        for item in run.get("tasks", ())
    ]
    redo_low_ids = [i["resolvedTaskId"] for i in items if i["redoKind"] == "low_score" and i["resolvedTaskId"]]
    redo_skip_ids = [i["resolvedTaskId"] for i in items if i["redoKind"] == "skipped" and i["resolvedTaskId"]]
    rescore_ids = [i["resolvedTaskId"] for i in items if i["canRescore"] and i["resolvedTaskId"]]

    out = copy.deepcopy(run)
    out.update(
        tasks=items,
        taskCount=len(items),
        statusLabel=RUN_STATUS_LABELS.get(run.get("status"), str(run.get("status") or "")),
        logCount=len(plain_logs),
        errorCount=error_count,
        warningCount=warning_count,
        incidentCount=len(run_incidents),
        hasError=error_count > 0 or run.get("status") == "error",
        doneCount=sum(i["outcome"] in ("done", "redone") for i in items),
        filledCount=sum(i["outcome"] == "filled" for i in items),
        redoLowCount=len(redo_low_ids),
        redoSkippedCount=len(redo_skip_ids),
        rescoreCount=len(rescore_ids),
        redoLowIds=redo_low_ids,
        redoSkippedIds=redo_skip_ids,
        rescoreIds=rescore_ids,
        summaryText=_build_summary_text(run, items, error_count=error_count, warning_count=warning_count),
    )
    return out


def build_run_views(runs, current_tasks, *, logs=(), incidents=(), score_threshold=80,
                    skip_record_mode="off", score_presenter=None):
    """构建按时间倒序排列的 (taskRuns, logRuns) 视图列表。"""
    lookup = build_task_lookup(current_tasks)
    hydrated = [
        hydrate_run_record(
            run, current_tasks, logs=logs, incidents=incidents,
            score_threshold=score_threshold, skip_record_mode=skip_record_mode,
            score_presenter=score_presenter, lookup=lookup,
        )
        for run in reversed(runs or ())
    ]
    task_runs = [run for run in hydrated if run.get("kind") == "task"]
    log_runs = list(hydrated)
    sys_logs = [row for row in logs if int(row.get("runId") or 0) == 0 and not row.get("incidentId")]
    if log_runs and sys_logs:
        sys_incidents = [inc for inc in incidents if int(inc.get("runId") or 0) == 0]
        sys_errors = sum(row.get("level") == "error" for row in sys_logs)
        sys_warnings = sum(row.get("level") == "warning" for row in sys_logs)
        log_runs.append({
            "id": 0, "action": "startup", "kind": "system", "actionName": "系统基础",
            "title": "启动、登录与会话基础",
            "startedAt": sys_logs[0].get("time", ""), "endedAt": sys_logs[-1].get("time", ""),
            "status": "error" if sys_errors else "done",
            "statusLabel": "需检查" if sys_errors else "已完成",
            "errorMessage": "", "tasks": [], "taskCount": 0,
            "logCount": len(sys_logs), "errorCount": sys_errors, "warningCount": sys_warnings,
            "incidentCount": len(sys_incidents), "hasError": sys_errors > 0,
            "doneCount": 0, "filledCount": 0, "redoLowCount": 0, "redoSkippedCount": 0,
            "rescoreCount": 0, "redoLowIds": [], "redoSkippedIds": [], "rescoreIds": [],
            "summaryText": f"共 {len(sys_logs)} 条",
        })
    return task_runs, log_runs


def filter_entries_by_run(entries, run_id):
    """按轮次过滤日志；run_id 为 None 或负数时返回全部。"""
    if run_id is None or int(run_id) < 0:
        return list(entries)
    target = int(run_id)
    return [row for row in entries if int(row.get("runId") or 0) == target]


def filter_incidents_by_run(incidents, run_id):
    """按轮次过滤异常诊断报告；run_id 为 None 或负数时返回全部。"""
    if run_id is None or int(run_id) < 0:
        return list(incidents)
    target = int(run_id)
    return [inc for inc in incidents if int(inc.get("runId") or 0) == target]


def trim_logs_for_bucket(logs, *, run_id, section, max_per_bucket):
    """按 (runId, section) 桶裁剪日志，避免第 2 轮把第 1 轮的报错现场冲掉。"""
    target_run = int(run_id or 0)
    same = [index for index, row in enumerate(logs)
            if int(row.get("runId") or 0) == target_run and row.get("section") == section]
    while len(same) > max_per_bucket:
        del logs[same.pop(0)]
        same = [idx - 1 for idx in same]


def prune_old_runs(runs, logs, incidents, *, max_runs=MAX_LOG_RUNS, active_run_id=None):
    """超过 max_runs 个轮次时，优先淘汰最早的无错误且非活跃轮次，保护报错现场。"""
    while len(runs) > max_runs:
        error_runs = {int(row.get("runId") or 0) for row in logs if row.get("level") == "error"}
        victim = next(
            (run for run in runs
             if run.get("id") != active_run_id
             and run.get("status") != "error"
             and run.get("id") not in error_runs),
            None,
        )
        if victim is None:
            victim = next((run for run in runs if run.get("id") != active_run_id), runs[0])
        victim_id = victim.get("id")
        runs.remove(victim)
        logs[:] = [row for row in logs if int(row.get("runId") or 0) != victim_id]
        incidents[:] = [inc for inc in incidents if int(inc.get("runId") or 0) != victim_id]
