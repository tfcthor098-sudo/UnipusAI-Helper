"""A 组（会话、账号与导航）、B 组（课程目录、作业与查分）与 job 查询工具的实现。

纯 Python，不依赖 ``mcp`` SDK；协议注册在 server.py。长耗时工具都经 session.jobs 运行。
"""
import time
from typing import Any, Dict, List

from unipus_helper.mcp import guards
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager

HOME_URL = 'https://ucloud.unipus.cn/home'
UNFINISHED_STATUSES = ('todo', 'doing', 'unknown', '')

HOME_COURSES_JS = r"""
const clean = t => (t || '').replace(/\s+/g, ' ').trim();
const cards = [...document.querySelectorAll('.course-card-stu')].filter(el => !el.closest('.slick-cloned'));
return cards.map((card, index) => {
  const nameEl = card.querySelector('.course-name');
  const text = clean(card.textContent);
  return {
    index,
    name: clean(nameEl && (nameEl.innerText || nameEl.textContent)),
    learned: (text.match(/已学任务[:：]?\s*(\d+\s*\/\s*\d+)/) || [])[1] || '',
    progress: (text.match(/学习进度[:：]?\s*([\d.]+%)/) || [])[1] || '',
  };
}).filter(item => item.name);
"""

OPEN_COURSE_JS = r"""
const cards = [...document.querySelectorAll('.course-card-stu')].filter(el => !el.closest('.slick-cloned'));
const card = cards[arguments[0]];
if (!card) return false;
const target = card.querySelector('.link-to-course') || card.querySelector('.course-name') || card;
target.scrollIntoView({block: 'center'});
const opts = {bubbles: true, cancelable: true, view: window};
['mouseover', 'mousedown', 'mouseup', 'click'].forEach(ev => target.dispatchEvent(new MouseEvent(ev, opts)));
return true;
"""


def _compact(item: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in item.items() if value not in (None, '')}


# ---- A 组 -------------------------------------------------------------------
def list_accounts(session: McpSessionManager) -> Dict[str, Any]:
    return session.list_accounts()


def login_account(session: McpSessionManager, account_id: str = '', headless: bool = False,
                  wait_seconds: float = 25) -> Dict[str, Any]:
    account = session.resolve_account(account_id)
    label = '登录 ' + session.masked_account(account)['masked_username']
    return session.jobs.run('login', lambda job: session.login(job, account, bool(headless)), wait_seconds, label)


def get_session_status(session: McpSessionManager) -> Dict[str, Any]:
    return session.status()


def navigate_url(session: McpSessionManager, url: str) -> Dict[str, Any]:
    if not guards.is_allowed_unipus_url(url):
        raise McpToolError('url_not_allowed', '只允许打开 unipus.cn 及其子域的 http(s) 地址。')
    from unipus_helper.web_helper import command_timeout
    with session.browser_op() as driver:
        with command_timeout(driver, 60):
            driver.get(url)
            current = driver.current_url or ''
    return {'ok': True, 'url': guards.redact_value(current), 'page_kind': guards.classify_page(current)}


def close_browser(session: McpSessionManager) -> Dict[str, Any]:
    return session.close()


# ---- B 组 -------------------------------------------------------------------
def _goto_home(driver) -> None:
    if guards.classify_page(driver.current_url) != 'home':
        driver.get(HOME_URL)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if driver.execute_script("return document.querySelectorAll('.course-card-stu').length"):
            return
        time.sleep(0.5)


def _read_home_courses(driver) -> List[Dict[str, Any]]:
    seen, courses = set(), []
    for item in driver.execute_script(HOME_COURSES_JS) or []:
        if item.get('name') in seen:
            continue
        seen.add(item.get('name'))
        courses.append(item)
    return courses


def list_home_courses(session: McpSessionManager) -> Dict[str, Any]:
    from unipus_helper.web_helper import command_timeout
    with session.browser_op() as driver:
        with command_timeout(driver, 60):
            _goto_home(driver)
            courses = _read_home_courses(driver)
    result = [_compact({'course_index': c['index'], 'name': c['name'], 'learned_tasks': c.get('learned'),
                        'progress': c.get('progress')}) for c in courses]
    return {'ok': True, 'courses': result,
            'hint': '用 open_home_course(name 或 course_index) 进入课程目录，再调用 scan_course_tasks。'}


def _pick_course(courses, name: str, course_index: int) -> Dict[str, Any]:
    if course_index is not None and course_index >= 0:
        for course in courses:
            if course['index'] == course_index:
                return course
    key = str(name or '').strip().casefold()
    if key:
        exact = [c for c in courses if c['name'].casefold() == key]
        partial = [c for c in courses if key in c['name'].casefold()]
        if exact or len(partial) == 1:
            return (exact or partial)[0]
    raise McpToolError('unknown_course', '没有唯一匹配的课程。', hint='先调用 list_home_courses 查看课程名与序号。',
                       courses=[c['name'] for c in courses])


def open_home_course(session: McpSessionManager, name: str = '', course_index: int = -1) -> Dict[str, Any]:
    from unipus_helper import window_guard
    from unipus_helper.web_helper import command_timeout
    with session.browser_op() as driver:
        with command_timeout(driver, 60):
            _goto_home(driver)
            course = _pick_course(_read_home_courses(driver), name, course_index)
            before_handles, before_url = list(driver.window_handles), driver.current_url
            if not driver.execute_script(OPEN_COURSE_JS, course['index']):
                raise McpToolError('course_click_failed', f"没能点击课程卡片：{course['name']}")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                new_handles = [h for h in driver.window_handles if h not in before_handles]
                if new_handles:
                    window_guard.switch_to_window(driver, new_handles[-1])
                    break
                if driver.current_url != before_url:
                    break
                time.sleep(0.5)
            time.sleep(1.5)
            url = driver.current_url or ''
    kind = guards.classify_page(url)
    result = {'ok': kind != 'home', 'course': course['name'], 'url': guards.redact_value(url), 'page_kind': kind}
    if kind == 'home':
        result.update({'error_code': 'course_not_opened', 'message': '点击课程卡片后页面没有跳转。',
                       'hint': '可用 screenshot_page 查看首页现场。'})
    return result


def scan_course_tasks(session: McpSessionManager, current_unit_only: bool = False, unit_filter: str = '',
                      only_unfinished: bool = False, wait_seconds: float = 25) -> Dict[str, Any]:
    session.require_driver()

    def work(job):
        from unipus_helper.mcp.catalog_adapter import McpCatalogAdapter
        with session.browser_job(job) as (driver, solver):
            url = driver.current_url or ''
            tasks = McpCatalogAdapter(driver, solver, job.stop_event).scan_tasks(bool(current_unit_only))
        if not tasks and not job.stop_event.is_set():
            raise McpToolError('no_tasks', '没有找到课程任务。', page_kind=guards.classify_page(url),
                               hint='先用 open_home_course 进入课程目录（或在课程浏览器里打开课程目录）再扫描。')
        summaries = session.remember_tasks('t', tasks)
        return _filtered_tasks(summaries, unit_filter, only_unfinished)

    return session.jobs.run('scan_course', work, wait_seconds, '扫描课程目录')


def _filtered_tasks(summaries, unit_filter: str, only_unfinished: bool) -> Dict[str, Any]:
    key = str(unit_filter or '').strip().casefold()
    shown = [s for s in summaries
             if (not key or key in (s.get('unit_label') or '').casefold())
             and (not only_unfinished or s.get('status') in UNFINISHED_STATUSES)]
    return {'count': len(summaries), 'shown': len(shown), 'tasks': [_compact(s) for s in shown]}


def scan_homework_tasks(session: McpSessionManager, include_submitted: bool = False,
                        wait_seconds: float = 25) -> Dict[str, Any]:
    session.require_driver()

    def work(job):
        from unipus_helper import homework
        with session.browser_job(job) as (driver, _solver):
            tasks = homework.scan_homework(driver, job.stop_event, log=session.sink.emit)
        if not include_submitted:
            tasks = [t for t in tasks if t.get('_homework_tab') == 'pending']
        summaries = session.remember_tasks('hw', tasks)
        for summary, task in zip(summaries, tasks):
            summary['deadline'] = task.get('_homework_deadline') or ''
            summary['course'] = task.get('_homework_course') or ''
        return {'count': len(summaries), 'tasks': [_compact(s) for s in summaries],
                'note': '「我的作业」只会作答到待提交状态，提交必须由用户在浏览器里手动完成。'}

    return session.jobs.run('scan_homework', work, wait_seconds, '扫描我的作业')


def read_task_score(session: McpSessionManager, task_id: str = '', wait_seconds: float = 25) -> Dict[str, Any]:
    task = session.get_task(task_id) if str(task_id or '').strip() else None
    if task is not None and task.get('kind') == 'homework':
        return {'ok': True, 'task_id': task_id, 'score': task.get('score'), 'source': 'homework_list',
                'detail': '作业分数来自「我的作业」列表接口；未批阅的作业没有分数。'}
    session.require_driver()

    def work(job):
        with session.browser_job(job) as (_driver, solver):
            if task is None:
                score, detail = solver._read_task_score(), '当前页面'
            else:
                score, detail = solver.read_task_page_score(task, task.get('_directory_url') or '')
        if task is not None and score is not None:
            task['score'] = score
        return {'task_id': task_id or None, 'score': score, 'detail': detail}

    return session.jobs.run('read_score', work, wait_seconds, '只读查分')


# ---- job 查询 ----------------------------------------------------------------
def get_job_status(session: McpSessionManager, job_id: str, wait_seconds: float = 25) -> Dict[str, Any]:
    return session.jobs.wait(job_id, wait_seconds)


def stop_job(session: McpSessionManager, job_id: str) -> Dict[str, Any]:
    return session.jobs.stop(job_id)
