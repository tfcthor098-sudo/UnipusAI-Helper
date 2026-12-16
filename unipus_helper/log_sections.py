"""运行日志分区与异常诊断报告。

日志按阶段与类型分成五个区：
- 启动与登录（startup）
- 课程扫描（scan）
- 任务信息（task_info）：任务处理与 AI 调用过程中的普通信息
- 提醒与成功（task_result）：任务处理过程中的提醒（含跳过提示）与成功记录，便于复制给 AI 处理
- 异常与后续处理（issue）：各阶段错误与自动生成的异常诊断报告
错误级别的日志会进入「异常与后续处理」区，并自动生成诊断报告，方便集中排查。
"""
from __future__ import annotations

import os
import platform
import re
import sys
from datetime import datetime
from urllib.parse import urlparse

SECTIONS = (
    {"id": "startup", "name": "启动与登录", "title": "启动与环境检查、登录与会话状态"},
    {"id": "scan", "name": "课程扫描", "title": "课程扫描"},
    {"id": "task_info", "name": "任务信息", "title": "任务处理与 AI 调用 · 信息"},
    {"id": "task_result", "name": "提醒与成功", "title": "任务处理 · 提醒与成功"},
    {"id": "issue", "name": "异常与后续处理", "title": "异常与后续处理"},
)
SECTION_IDS = tuple(section["id"] for section in SECTIONS)
SECTION_TITLES = {
    **{section["id"]: section["title"] for section in SECTIONS},
    "task": "任务处理与 AI 调用",
}
LEVEL_NAMES = {"error": "错误", "warning": "提醒", "success": "成功", "info": "信息"}
OPERATION_NAMES = {
    "scan": "扫描全部单元", "scan_unit": "扫描当前单元", "scan_homework": "扫描我的作业",
    "run": "批量处理选中任务",
    "quick": "处理当前页", "rescore": "重新查分", "restart": "重启浏览器", None: "无（空闲或启动阶段）",
}

# 登录/会话、启动/环境类关键词：无论当前处于哪个操作，都归到「启动与登录」区。
_STARTUP_KEYWORDS = (
    "登录", "会话", "人机验证", "验证码", "服务协议", "隐私政策",
    "运行环境", "环境检查", "模型接口检测", "建立连接", "启动课程浏览器", "浏览器启动",
    "浏览器配置目录", "driver 不可用", "取不到 driver", "的 driver", "FFmpeg", "ffmpeg",
)


def section_title(section_id):
    return SECTION_TITLES.get(section_id, section_id)


def resolve_section(section, level="info"):
    """把阶段名和日志级别映射到具体日志分区。

    任务处理阶段（task）按级别拆分：
    - info -> task_info（任务信息）
    - warning / success -> task_result（提醒与成功）
    - error -> 保留 task 作为来源阶段，并由 issue=True 归入「异常与后续处理」
    """
    if section == "task":
        if level in ("warning", "success"):
            return "task_result"
        if level == "error":
            return "task"
        return "task_info"
    return section


def classify_section(message, *, operation=None, ready=False, fallback="startup", level="info"):
    """根据消息内容、当前操作和级别推断日志所属分区（不会返回 issue）。"""
    text = str(message or "")
    if any(word in text for word in _STARTUP_KEYWORDS):
        stage = "startup"
    elif operation == "restart":
        stage = "startup"
    elif operation in ("scan", "scan_unit", "scan_homework"):
        stage = "scan"
    elif operation in ("run", "quick", "rescore"):
        stage = "task"
    elif not ready:
        stage = "startup"
    elif fallback in ("task", "task_info", "task_result"):
        stage = "task"
    elif fallback in SECTION_IDS:
        stage = fallback
    else:
        stage = "task"
    return resolve_section(stage, level)


def entry_in_section(entry, section_id):
    if section_id == "issue":
        return entry.get("section") == "issue" or bool(entry.get("issue"))
    if section_id == "task_info":
        return entry.get("section") == "task_info" or (
            entry.get("section") == "task" and entry.get("level") == "info"
        )
    if section_id == "task_result":
        return entry.get("section") == "task_result" or (
            entry.get("section") == "task" and entry.get("level") in ("warning", "success")
        )
    return entry.get("section") == section_id


def section_entries(entries, section_id):
    return [entry for entry in entries if entry_in_section(entry, section_id)]


def section_summaries(entries, incidents=()):
    summaries = []
    for section in SECTIONS:
        rows = section_entries(entries, section["id"])
        summaries.append(dict(
            section, count=len(rows),
            errors=sum(row.get("level") == "error" for row in rows),
            warnings=sum(row.get("level") == "warning" for row in rows),
            incidents=len(incidents) if section["id"] == "issue" else 0,
        ))
    return summaries


def scrub_paths(text):
    """把用户目录替换成 ~，避免复制给 AI 时带出本机用户名。"""
    text = str(text)
    home = os.path.expanduser("~")
    if home and home != "~":
        for variant in {home, home.replace("\\", "/"), home.replace("/", "\\")}:
            text = re.sub(re.escape(variant), "~", text, flags=re.IGNORECASE)
    return text


def format_entry_line(entry, *, with_source=False):
    level = LEVEL_NAMES.get(entry.get("level"), "信息")
    source = ""
    if with_source and entry.get("section") not in (None, "issue"):
        source = f"[{section_title(entry.get('section'))}] "
    return f"{entry.get('time', '')} [{level}] {source}{entry.get('message', '')}"


def _run_span_text(run):
    started = str(run.get("startedAt") or "").strip()
    ended = str(run.get("endedAt") or "").strip()
    if started and ended:
        return f"{started} ~ {ended}"
    if started:
        return f"{started} ~ 进行中"
    return ""


def format_section_copy(section_id, entries, incidents=(), *, version="", now=None, run=None):
    """生成按区复制的文本：带分区、版本和级别标记，便于直接粘贴给 AI。"""
    now = now or datetime.now()
    rows = section_entries(entries, section_id)
    if section_id == "task_result":
        warn_count = sum(row.get("level") == "warning" for row in rows)
        ok_count = sum(row.get("level") == "success" for row in rows)
        count_text = f"共 {len(rows)} 条（提醒 {warn_count} 条，成功 {ok_count} 条）"
    else:
        count_text = f"共 {len(rows)} 条"
    run_suffix = ""
    if run:
        span = _run_span_text(run)
        run_suffix = f" | 轮次 {run.get('title', '')}" + (f"（{span}）" if span else "")
    lines = [
        f"【UnipusAI-Helper 运行日志 · {section_title(section_id)}】",
        f"版本 {version or '未知'} | 复制时间 {now:%Y-%m-%d %H:%M:%S} | {count_text}{run_suffix}",
        "格式：时间 [类型] 内容",
        "",
    ]
    lines.extend(format_entry_line(row, with_source=section_id == "issue")
                 for row in rows if not row.get("incidentId"))
    if section_id == "issue" and incidents:
        lines.append("")
        lines.append(f"===== 以下为自动生成的 {len(incidents)} 份异常诊断报告 =====")
        for incident in incidents:
            lines.append("")
            lines.append(incident.get("report", ""))
    return "\n".join(lines).rstrip() + "\n"


def _entry_text(row, *, section_id, message_only=False):
    """单条日志的复制文本：message_only 时只要正文，否则带时间与类型（异常区的非报告行带来源）。"""
    if message_only:
        return str(row.get("message", ""))
    return format_entry_line(row, with_source=section_id == "issue" and not row.get("incidentId"))


def format_selected_entries(section_id, entries, selected_ids, *, message_only=False):
    """把当前分区中被选中的日志按原始时间顺序拼成文本，返回 (文本, 实际条数)。

    选区按日志全局唯一 id 记录；已被上限裁剪掉的 id 会被自然忽略。
    异常区的非报告行附带来源阶段；诊断报告提示行只输出摘要，完整报告由行尾「复制报告」按钮复制。
    message_only=True 时每行只输出内容正文，不带时间、类型与来源。
    """
    wanted = set()
    for value in selected_ids or ():
        try:
            wanted.add(int(value))
        except (TypeError, ValueError):
            continue
    rows = [row for row in section_entries(entries, section_id) if row.get("id") in wanted]
    lines = [_entry_text(row, section_id=section_id, message_only=message_only) for row in rows]
    return ("\n".join(lines) + "\n" if lines else ""), len(rows)


def format_single_entry(section_id, entries, log_id, *, message_only=False):
    """复制当前分区里的某一条日志，返回 (文本, 是否找到)。"""
    try:
        log_id = int(log_id)
    except (TypeError, ValueError):
        return "", False
    row = next((row for row in section_entries(entries, section_id) if row.get("id") == log_id), None)
    if row is None:
        return "", False
    return _entry_text(row, section_id=section_id, message_only=message_only) + "\n", True


def _timeline_rows(entries):
    """全部分区按全局 id 合并成一条时间线；诊断报告提示行（incidentId）只是摘要占位，不重复输出。"""
    return sorted((row for row in entries if not row.get("incidentId")), key=lambda row: row.get("id", 0))


def format_entry_context(entries, target_id, *, before=10, after=10):
    """跨全部分区取目标行前后各若干条日志，目标行以 >>> 标出，返回 (文本, 条数)。"""
    try:
        target_id = int(target_id)
    except (TypeError, ValueError):
        return "", 0
    target = next((row for row in entries if row.get("id") == target_id), None)
    if target is None:
        return "", 0
    target_run = int(target.get("runId") or 0)
    scoped_entries = [row for row in entries if int(row.get("runId") or 0) == target_run] if target_run > 0 else entries
    rows = _timeline_rows(scoped_entries)
    if target.get("incidentId"):
        # 诊断报告提示行不在时间线里：按 id 找到它应在的位置，把它插回窗口中间
        position = sum(row.get("id", 0) < target_id for row in rows)
        rows = rows[:position] + [target] + rows[position:]
    index = next(i for i, row in enumerate(rows) if row.get("id") == target_id)
    window = rows[max(0, index - before):index + after + 1]
    scope_label = f"第 {target_run} 轮 · 跨分区时间线" if target_run > 0 else "跨分区时间线"
    lines = [
        f"【UnipusAI-Helper 日志上下文（目标行前后各 {before} 条 · {scope_label}）】",
        "格式：时间 [类型] [分区] 内容；>>> 为目标行",
        "",
    ]
    lines.extend((">>> " if row is target or row.get("id") == target_id else "    ")
                 + format_entry_line(row, with_source=True) for row in window)
    return scrub_paths("\n".join(lines) + "\n"), len(window)


def format_timeline_copy(entries, incidents=(), *, version="", now=None, limit=None, run=None):
    """全部分区按时间线合并复制，每行标出所属分区；limit 为正数时只取最近 limit 条。返回 (文本, 条数)。"""
    now = now or datetime.now()
    rows = _timeline_rows(entries)
    limited = isinstance(limit, int) and limit > 0
    if limited:
        rows = rows[-limit:]
    if run:
        base_title = str(run.get("title") or f"第 {run.get('id', '')} 轮")
        title = f"{base_title} · 最近 {limit} 条日志（时间线）" if limited else f"{base_title} · 全部日志（时间线）"
    else:
        title = f"最近 {limit} 条日志（时间线）" if limited else "全部日志（时间线）"
    errors = sum(row.get("level") == "error" for row in rows)
    warnings = sum(row.get("level") == "warning" for row in rows)
    span = _run_span_text(run) if run else ""
    span_suffix = f" | 轮次时间 {span}" if span else ""
    lines = [
        f"【UnipusAI-Helper 运行日志 · {title}】",
        f"版本 {version or '未知'} | 复制时间 {now:%Y-%m-%d %H:%M:%S}{span_suffix} | 共 {len(rows)} 条（错误 {errors} 条，提醒 {warnings} 条）",
        "格式：时间 [类型] [分区] 内容",
        "",
    ]
    lines.extend(format_entry_line(row, with_source=True) for row in rows)
    if not limited and incidents:
        lines.append("")
        lines.append(f"===== 以下为自动生成的 {len(incidents)} 份异常诊断报告 =====")
        for incident in incidents:
            lines.append("")
            lines.append(incident.get("report", ""))
    return scrub_paths("\n".join(lines).rstrip() + "\n"), len(rows)


def format_plain_section_text(section_id, entries):
    """文本模式显示用：当前分区逐行纯文本，不带复制头，方便自由划选。"""
    return "\n".join(_entry_text(row, section_id=section_id) for row in section_entries(entries, section_id))


AI_BUNDLE_HEAD_LINES = 10
AI_BUNDLE_TAIL_LINES = 40
AI_BUNDLE_CONTEXT_LINES = 3
AI_BUNDLE_MAX_INCIDENTS = 3


def _trim_timeline(rows, max_lines):
    """超过 max_lines 时保留：最近若干条、错误及其前后上下文、开头基线、提醒及其上下文（按此优先级）。

    返回 (保留下标的有序列表, 是否裁剪)。
    """
    total = len(rows)
    if total <= max_lines:
        return list(range(total)), False
    # 从最新往前取，预算不够时先丢更早的
    tail = list(reversed(range(max(0, total - AI_BUNDLE_TAIL_LINES), total)))

    def windows(level):
        picked = []
        for i in reversed(range(total)):
            if rows[i].get("level") == level:
                picked.extend(range(max(0, i - AI_BUNDLE_CONTEXT_LINES),
                                    min(total, i + AI_BUNDLE_CONTEXT_LINES + 1)))
        return picked

    head = list(range(min(AI_BUNDLE_HEAD_LINES, total)))
    kept = []
    seen = set()
    for index in tail + windows("error") + head + windows("warning"):
        if len(kept) >= max_lines:
            break
        if index not in seen:
            seen.add(index)
            kept.append(index)
    return sorted(kept), True


def format_ai_diagnostic_bundle(entries, incidents=(), *, environment=(), progress="", status="",
                                operation=None, version="", log_file="", now=None, max_lines=120, run=None):
    """生成直接粘贴给 AI 排查的 Markdown 排查包：环境、进度、关键时间线日志、诊断报告与日志文件位置。"""
    now = now or datetime.now()
    rows = _timeline_rows(entries)
    errors = sum(row.get("level") == "error" for row in rows)
    warnings = sum(row.get("level") == "warning" for row in rows)
    lines = [
        "# UnipusAI-Helper AI 排查包",
        "",
        f"- 程序版本：{version or '未知'}",
        f"- 生成时间：{now:%Y-%m-%d %H:%M:%S}",
        f"- 当前状态：{status or '未知'}",
        f"- 当前操作：{OPERATION_NAMES.get(operation, operation)}",
    ]
    if run:
        span = _run_span_text(run)
        run_status = run.get("statusLabel") or run.get("status") or ""
        meta = "，".join(part for part in (span, f"状态：{run_status}" if run_status else "") if part)
        lines.append(f"- 日志范围：{run.get('title', '')}" + (f"（{meta}）" if meta else ""))
    lines.append(f"- 日志：共 {len(rows)} 条（错误 {errors} 条，提醒 {warnings} 条）；异常诊断报告 {len(incidents)} 份")
    if environment:
        lines += ["", "## 运行环境", ""]
        lines.extend(f"- {line}" for line in environment)
    if progress:
        lines += ["", "## 任务进度", "", progress]
    if run and run.get("tasks"):
        lines += ["", "## 本轮任务清单", ""]
        for item in run["tasks"]:
            loc = " / ".join(part for part in (item.get("unit"), item.get("section"), item.get("title")) if part)
            score_part = f" · {item['scoreText']}" if item.get("scoreText") else ""
            detail_part = f"（{item['detail']}）" if item.get("detail") else ""
            lines.append(f"- [{item.get('outcomeLabel') or item.get('outcome') or '未知'}] {loc}{score_part}{detail_part}")
    kept, trimmed = _trim_timeline(rows, max(1, int(max_lines or 1)))
    lines += ["", "## 关键日志（跨分区时间线）", ""]
    if trimmed:
        lines.append(f"日志较多，保留开头、全部错误/提醒前后各 {AI_BUNDLE_CONTEXT_LINES} 条与最近 "
                     f"{AI_BUNDLE_TAIL_LINES} 条，共 {len(kept)}/{len(rows)} 条；完整日志见「详细日志文件」。")
        lines.append("")
    lines.append("```text")
    if not rows:
        lines.append("（暂无日志）")
    previous = -1
    for index in kept:
        if index - previous > 1:
            skipped = rows[previous + 1:index]
            notable = sum(row.get("level") in ("error", "warning") for row in skipped)
            lines.append(f"...（已省略 {len(skipped)} 条常规信息日志）..." if not notable else
                         f"...（已省略 {len(skipped)} 条日志，其中错误/提醒 {notable} 条）...")
        lines.append(format_entry_line(rows[index], with_source=True))
        previous = index
    if kept and previous < len(rows) - 1:
        lines.append(f"...（已省略 {len(rows) - 1 - previous} 条日志）...")
    lines.append("```")
    if incidents:
        shown = list(incidents)[-AI_BUNDLE_MAX_INCIDENTS:]
        lines += ["", "## 异常诊断报告", ""]
        if len(incidents) > len(shown):
            lines.append(f"共 {len(incidents)} 份，以下为最近 {len(shown)} 份。")
            lines.append("")
        for incident in shown:
            lines += ["```text", str(incident.get("report", "")).rstrip(), "```", ""]
        lines.pop()
    if log_file:
        lines += ["", "## 详细日志文件", "", f"`{log_file}`"]
    lines += ["", "## 给 AI 的排查提示", "",
              "这是 U 校园学习助手（Python + Selenium + PySide6/QML）的运行日志排查包。"
              "请先看错误和提醒附近的日志与诊断报告中的异常堆栈，判断最可能的原因"
              "（页面结构变化、网络/接口、浏览器会话、配置或代码缺陷），指出相关代码位置，并给出修复或规避建议。"]
    return scrub_paths("\n".join(lines).rstrip() + "\n")


def environment_lines(config=None, driver=None, globals_=None):
    globals_ = globals_ or {}
    lines = [
        f"程序版本: {globals_.get('APP_VERSION', '未知')}"
        f"{'（打包版）' if getattr(sys, 'frozen', False) else '（源码运行）'}",
        f"Python: {platform.python_version()} | 系统: {platform.platform()}",
    ]
    browser = str(getattr(config, "browser", "") or "未知")
    try:
        capabilities = dict(getattr(driver, "capabilities", None) or {})
    except Exception:  # noqa: BLE001
        capabilities = {}
    if capabilities:
        browser += f" {capabilities.get('browserName', '')} {capabilities.get('browserVersion', '')}".rstrip()
    else:
        browser += "（浏览器未连接）" if driver is None else ""
    lines.append(f"浏览器: {browser}")
    if config is not None:
        host = urlparse(str(getattr(config, "base_url", "") or "")).netloc or "未配置"
        lines.append(f"AI 模型: {getattr(config, 'model', '') or '未配置'} | 接口域名: {host}")
        lines.append(f"官方答案接口: {'开启' if getattr(config, 'answer_api_enabled', False) else '关闭'}"
                     f" | 跟读/录音处理: {getattr(config, 'skip_record_mode', '未知')}"
                     f" | 低分重做阈值: {getattr(config, 'score_threshold', '未知')}")
    return lines


def build_incident_report(incident, *, environment=(), progress=None, recent=(), log_file=""):
    """把一次异常整理成结构化文本，内容按「先结论、后证据」排列，方便 AI 定位原因。"""
    lines = [
        f"===== 异常诊断报告 #{incident['number']} =====",
        f"发生时间: {incident['date']} {incident['time']}",
        f"所属阶段: {section_title(incident['section'])}",
        f"触发操作: {OPERATION_NAMES.get(incident.get('operation'), incident.get('operation'))}",
        f"程序状态: {incident.get('status') or '未知'}",
        f"错误摘要: {incident['summary']}",
    ]
    if incident.get("exception"):
        lines.append(f"异常类型: {incident['exception']}")
    if len(incident.get("errors", ())) > 1:
        lines.append("")
        lines.append("--- 同一时段的错误消息 ---")
        lines.extend(incident["errors"])
    if environment:
        lines.append("")
        lines.append("--- 运行环境 ---")
        lines.extend(environment)
    if progress:
        lines.append("")
        lines.append("--- 任务进度 ---")
        lines.append(progress)
    lines.append("")
    lines.append("--- 异常堆栈 ---")
    lines.extend(incident.get("tracebacks") or ["（未捕获到 Python 堆栈，错误来自程序输出的提示信息）"])
    if recent:
        lines.append("")
        lines.append(f"--- 异常前最近 {len(recent)} 条日志（全部分区，按时间） ---")
        lines.extend(format_entry_line(entry, with_source=True) for entry in recent)
    if log_file:
        lines.append("")
        lines.append(f"详细日志文件: {log_file}")
    lines.append("")
    lines.append("--- 给 AI 的排查提示 ---")
    lines.append("这是 U 校园学习助手（Python + Selenium + PySide6/QML）运行时自动生成的异常报告。"
                 "请结合「所属阶段」「错误摘要」「异常堆栈」和异常前日志，判断最可能的原因"
                 "（页面结构变化、网络/接口、浏览器会话、配置或代码缺陷），"
                 "指出相关代码位置，并给出修复或规避建议。")
    lines.append(f"===== 报告 #{incident['number']} 结束 =====")
    return "\n".join(lines)
