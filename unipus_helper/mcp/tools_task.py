"""C 组：任务托管（start_task_job）、外部作答（submit_answer）与打开任务（open_task）（1c）。

- 课程任务复用 ``solver.process_selected_tabs([task])``，作业只走 ``homework.answer_homework``（自带 hold_for_manual_submit，
  只作答到待提交，绝不提交）；已提交的作业直接拒绝；
- ``answer_source="external"`` 时把 ``solver.ai_client.client`` 换成 ``McpAnswerBridge``，job 结束恢复；
  视频弹题仍用本地模型（``VideoHandler.analyzer_client``），没配本地模型时走关键词兜底；
- ``use_official_api=None`` 沿用 config.json；给定时用 ``dataclasses.replace`` 临时改，job 结束还原，不写回文件。
solver 相关模块都在函数内导入（冷启动检查）。
"""
import contextlib
import dataclasses
from typing import Any, Dict, Optional

from unipus_helper.mcp import guards
from unipus_helper.mcp.answer_bridge import McpAnswerBridge, attach_request
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager

ANSWER_SOURCES = ('local', 'external')
HOMEWORK_NOTE = '「我的作业」只作答到待提交状态，提交必须由用户在浏览器作答页手动完成。'


def _is_homework(task: Dict[str, Any]) -> bool:
    return task.get('kind') == 'homework'


def _is_submitted_homework(task: Dict[str, Any]) -> bool:
    return _is_homework(task) and task.get('_homework_tab', 'pending') != 'pending'


def _title(task: Dict[str, Any]) -> str:
    return task.get('_homework_title') or task.get('l1_title') or task.get('display') or ''


@contextlib.contextmanager
def official_api_override(solver, use_official_api: Optional[bool]):
    if use_official_api is None or getattr(solver, 'config', None) is None:
        yield
        return
    original = solver.config
    solver.apply_config(dataclasses.replace(original, answer_api_enabled=bool(use_official_api)))
    try:
        yield
    finally:
        solver.apply_config(original)


@contextlib.contextmanager
def external_answers(session: McpSessionManager, job, solver, answer_source: str):
    """换入外部作答桥；必须在 official_api_override 之内（apply_config 可能重建 ai_client.client）。"""
    if answer_source != 'external':
        yield None
        return
    ai = solver.ai_client
    bridge = McpAnswerBridge(session.jobs, job)
    bridge.bind_owner()
    saved = (ai.client, ai.enabled)
    ai.client, ai.enabled = bridge, True
    session.answer_bridge = bridge
    job.on_stop(bridge.cancel)
    try:
        yield bridge
    finally:
        ai.client, ai.enabled = saved
        session.answer_bridge = None
        bridge.cancel()  # 唤醒还挂着的预取请求


def _course_result(task: Dict[str, Any], outcome: str, solver) -> Dict[str, Any]:
    score = task.get('session_score')
    if type(score) in (int, float):
        task['score'] = score
    result = {'outcome': outcome, 'title': _title(task), 'status': task.get('status'),
              'score': score if type(score) in (int, float) else task.get('score'),
              'skip_reason': task.get('skip_reason'), 'redo_unavailable': task.get('redo_unavailable'),
              'redo_unconfirmed': task.get('redo_unconfirmed'),
              'retry_stop_reason': task.pop('_retry_stop_reason', None),
              'last_tab_outcome': getattr(solver, '_last_tab_outcome', '') or None}
    return {key: value for key, value in result.items() if value not in (None, '')}


def run_course_task(solver, task: Dict[str, Any], redo: bool) -> Dict[str, Any]:
    """按工作台的做法跑单个课程任务：回调里记录结果（参考 WorkbenchController._task_done / _task_skipped）。"""
    seen = {'outcome': 'not_completed'}

    def done(t):
        t['status'] = 'done'
        seen['outcome'] = 'done'

    def skipped(_t):
        seen['outcome'] = 'skipped'

    def skip_finished(t):
        t['status'] = 'done'
        seen['outcome'] = 'skip_finished'

    task.pop('skip_reason', None)
    task.pop('session_score', None)
    if redo:
        task['redo_requested'] = True
    try:
        finished = solver.process_selected_tabs([task], on_task_done=done, on_task_skipped=skipped,
                                                on_task_skip_finished=skip_finished)
    finally:
        task.pop('redo_requested', None)
    if finished is False:
        raise McpToolError('browser_aborted', '浏览器连接异常，任务处理已中断。',
                           hint='调用 get_session_status 查看浏览器状态；必要时 close_browser 后重新 login_account。')
    if seen['outcome'] == 'not_completed' and solver._should_stop():
        seen['outcome'] = 'stopped'
    return _course_result(task, seen['outcome'], solver)


def run_homework_task(solver, task: Dict[str, Any]) -> Dict[str, Any]:
    from unipus_helper import homework
    if homework.is_submitted_homework(task):
        raise McpToolError('homework_submitted', '这份作业已经提交过，不能再次作答。')
    outcome = homework.answer_homework(solver, task)
    if outcome == 'filled':
        task['status'] = 'doing'
    return {'outcome': outcome, 'title': _title(task), 'note': HOMEWORK_NOTE}


def start_task_job(session: McpSessionManager, task_id: str, redo: bool = False, answer_source: str = 'local',
                   use_official_api: Optional[bool] = None, wait_seconds: float = 25) -> Dict[str, Any]:
    task = session.get_task(task_id)
    source = str(answer_source or 'local').strip().lower()
    if source not in ANSWER_SOURCES:
        raise McpToolError('bad_argument', 'answer_source 只能是 local 或 external。')
    homework = _is_homework(task)
    if _is_submitted_homework(task):
        raise McpToolError('homework_submitted', '这份作业已经提交过，不能再次作答。')
    if homework and redo:
        raise McpToolError('bad_argument', '作业不支持重做（只能提交一次）。')
    session.require_driver()
    if source == 'local' and not session.solver._ai_available():
        raise McpToolError('no_local_model', 'config.json 没有配置可用的大模型。',
                           hint='改用 answer_source="external" 由外部客户端作答，或先在桌面端配置模型。')

    def work(job):
        with session.browser_job(job) as (_driver, solver):
            with official_api_override(solver, use_official_api), external_answers(session, job, solver, source) as bridge:
                result = run_homework_task(solver, task) if homework else run_course_task(solver, task, bool(redo))
                if bridge is not None:
                    result['external_answers'] = bridge.answered
        result.update({'task_id': task_id, 'answer_source': source})
        return result

    label = ('作答作业 ' if homework else '托管任务 ') + _title(task)[:40]
    return attach_request(session, session.jobs.run('task', work, wait_seconds, label))


def submit_answer(session: McpSessionManager, job_id: str, request_id: str, text: str) -> Dict[str, Any]:
    job = session.jobs.get(job_id)
    bridge = session.answer_bridge
    if bridge is None or bridge.job is not job:
        raise McpToolError('stale_request', f'任务 {job_id} 没有在等待外部回答。',
                           hint='只有 start_task_job(answer_source="external") 的任务会等待回答；用 get_job_status 查看状态。')
    return bridge.submit(request_id, text)


def get_job_status(session: McpSessionManager, job_id: str, wait_seconds: float = 25,
                   full_context: bool = False) -> Dict[str, Any]:
    return attach_request(session, session.jobs.wait(job_id, wait_seconds), bool(full_context))


# ---- open_task ---------------------------------------------------------------
def _redo_entry(solver) -> str:
    if solver._is_publish_page():
        return 'publish_use_start_task_job'
    ready = solver._prepare_completed_task_redo()
    return {True: 'clicked', False: 'unavailable'}.get(ready, 'not_found')


def _open_course_task(solver, task: Dict[str, Any], redo: bool) -> Dict[str, Any]:
    directory = task.get('_directory_url') or ''
    if task.get('_element') is None or not directory:
        raise McpToolError('task_not_openable', '该任务不是从课程目录扫描得到的，无法打开。', hint='先 scan_course_tasks。')
    if not solver._ensure_active_window():
        raise McpToolError('browser_unavailable', '没有可用的浏览器窗口。', hint='close_browser 后重新 login_account。')
    solver._publish_scope = None
    failure = solver._open_task_for_page_score(task, task.get('l1_title', ''), directory)
    if failure:
        raise McpToolError('open_failed', f'没能打开任务：{failure}')
    result: Dict[str, Any] = {'player': 'ipublish' if solver._is_publish_page() else 'explorationpc'}
    if redo:
        result['redo'] = _redo_entry(solver)
    return result


def _open_homework_task(session: McpSessionManager, driver, solver, task: Dict[str, Any], stop_event) -> Dict[str, Any]:
    from unipus_helper import homework
    if homework.is_submitted_homework(task):
        raise McpToolError('homework_submitted', '这份作业已经提交过，不能再次作答。')
    opened, _handle = homework.open_homework(driver, task, stop_event, recover_login=getattr(solver, '_recover_sso_login', None))
    if not opened:
        raise McpToolError('open_failed', '没能打开作业作答页。', hint='查看 recent_logs，或 screenshot_page 看现场。')
    return {'player': 'homework', 'note': HOMEWORK_NOTE}


def open_task(session: McpSessionManager, task_id: str, redo: bool = False, wait_seconds: float = 25) -> Dict[str, Any]:
    task = session.get_task(task_id)
    if _is_homework(task) and redo:
        raise McpToolError('bad_argument', '作业不支持重做（只能提交一次）。')
    session.require_driver()

    def work(job):
        with session.browser_job(job) as (driver, solver):
            if _is_homework(task):
                result = _open_homework_task(session, driver, solver, task, job.stop_event)
            else:
                result = _open_course_task(solver, task, bool(redo))
            url = driver.current_url or ''
        result.update({'task_id': task_id, 'title': _title(task), 'url': guards.redact_value(url),
                       'page_kind': guards.classify_page(url),
                       'hint': '可用 extract_page_context 读题，或 screenshot_page(annotate=True) + click_ref / fill_ref 作答。'})
        return result

    return session.jobs.run('open_task', work, wait_seconds, '打开任务 ' + _title(task)[:40])
