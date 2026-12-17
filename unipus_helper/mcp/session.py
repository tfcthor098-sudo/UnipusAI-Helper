"""MCP 会话：账号、浏览器互斥、课程浏览器生命周期、浏览器操作锁与任务短 ID。

不导入 PySide6 / workbench_controller；``UCampusBot`` 在第一次登录时才懒加载（导入它会带上整套 AISolver）。
"""
import contextlib
import datetime
import os
import threading
from typing import Any, Callable, Dict, List, Optional

from unipus_helper.mcp import guards
from unipus_helper.mcp.jobs import Job, JobRunner
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.stdio_guard import SINK, LogSink

SHORT_LOCK_TIMEOUT = 60.0
DESKTOP_RUNNING_HINT = ('先关闭桌面端 UnipusAI-Helper，或另一个客户端里启动的 MCP，再重新调用 login_account。'
                        '两个进程同时使用同一个浏览器配置目录会互相结束对方的课程浏览器。')


def _iso(timestamp) -> Optional[str]:
    if not isinstance(timestamp, (int, float)):
        return None
    return datetime.datetime.fromtimestamp(timestamp).isoformat(timespec='minutes')


def summarize_task(task_id: str, task: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'task_id': task_id,
        'kind': task.get('kind') or 'course',
        'unit_label': task.get('unit_label') or '',
        'section': task.get('section') or '',
        'title': task.get('l1_title') or '',
        'status': task.get('status') or '',
        'is_compulsory': task.get('is_compulsory'),
        'is_scored': task.get('is_scored'),
        'score': task.get('score'),
        'score_reason': task.get('score_reason'),
    }


class McpSessionManager:
    def __init__(self, *, config_path: Optional[str] = None, accounts_path=None, mutex_name: Optional[str] = None,
                 bot_factory: Optional[Callable[[], Any]] = None, sink: LogSink = SINK):
        self.config_path = config_path
        self.accounts_path = accounts_path
        self.mutex_name = mutex_name
        self._bot_factory = bot_factory
        self.sink = sink
        self.jobs = JobRunner(sink)
        self.browser_lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._account_store = None
        self._mutex_handle = None
        self.bot = None
        self.driver = None
        self.solver = None
        self.account: Optional[Dict[str, Any]] = None
        self.environment_warnings: List[str] = []
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self.answer_bridge = None  # 外部作答 job 运行期间的 McpAnswerBridge（1c）
        self.snapshot_epoch = 0

    # ---- 账号 ---------------------------------------------------------------
    def account_store(self):
        if self._account_store is None:
            from unipus_helper.accounts import AccountStore, default_accounts_path
            self._account_store = AccountStore(self.accounts_path or default_accounts_path())
        return self._account_store

    def masked_account(self, account: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not account:
            return None
        from unipus_helper.accounts import mask_username
        return {'id': account['id'], 'label': account.get('label') or '',
                'masked_username': mask_username(account.get('username', '')),
                'last_login': _iso(account.get('last_login'))}

    def list_accounts(self) -> Dict[str, Any]:
        accounts = [self.masked_account(item) for item in self.account_store().accounts()]
        return {'ok': True, 'accounts': accounts, 'active_account_id': (self.account or {}).get('id')}

    def resolve_account(self, account_id: str = '') -> Dict[str, Any]:
        store = self.account_store()
        accounts = store.accounts()
        if not accounts:
            raise McpToolError('no_accounts', '软件里还没有保存 U校园 账号。', hint='先在桌面端「账号管理」页添加账号。')
        account_id = str(account_id or '').strip()
        if not account_id:
            if len(accounts) == 1:
                return accounts[0]
            raise McpToolError('account_required', f'保存了 {len(accounts)} 个账号，请指定 account_id。',
                               hint='先调用 list_accounts 查看账号 ID。')
        account = store.get(account_id)
        if account is None:
            raise McpToolError('unknown_account', f'没有 ID 为 {account_id} 的账号。', hint='先调用 list_accounts。')
        return account

    # ---- 浏览器互斥（与桌面端共用单实例锁） ---------------------------------
    def acquire_browser_mutex(self) -> None:
        if self._mutex_handle is not None:
            return
        from unipus_helper.single_instance import MUTEX_NAME, acquire_single_instance
        try:
            handle = acquire_single_instance(self.mutex_name or MUTEX_NAME)
        except OSError as exc:
            raise McpToolError('mutex_failed', f'无法创建浏览器互斥锁：{exc}') from exc
        if handle is None:
            raise McpToolError('desktop_running', '桌面端（或另一个 MCP 进程）正在使用课程浏览器。',
                               hint=DESKTOP_RUNNING_HINT)
        self._mutex_handle = handle

    def release_browser_mutex(self) -> None:
        handle, self._mutex_handle = self._mutex_handle, None
        if handle is not None:
            from unipus_helper.single_instance import release_single_instance
            release_single_instance(handle)

    @property
    def holds_browser_mutex(self) -> bool:
        return self._mutex_handle is not None

    # ---- 课程浏览器 ---------------------------------------------------------
    def _ensure_bot(self):
        if self.bot is not None:
            return self.bot
        if self._bot_factory is not None:
            self.bot = self._bot_factory()
            return self.bot
        from unipus_helper.app_runtime import BASE_DIR, Config
        config_path = self.config_path or os.path.join(BASE_DIR, 'config.json')
        if not os.path.exists(config_path):
            raise McpToolError('config_missing', f'没有找到配置文件 {config_path}。', hint='先运行一次桌面端完成首次配置。')
        from unipus_helper.browser import get_spec
        from unipus_helper.environment_checker import EnvironmentChecker
        checker = EnvironmentChecker(get_spec(Config.from_json(config_path).browser).key)
        if not checker.check_all():
            blocking = [item.strip() for item in checker.issues if 'FFmpeg' not in item]
            if blocking:
                raise McpToolError('environment_incomplete', '运行环境不完整：' + '；'.join(blocking)[:300],
                                   hint='先运行一次桌面端，按修复向导安装浏览器。')
            self.environment_warnings = [item.strip() for item in checker.issues]
        from unipus_helper.ucampus_bot import UCampusBot
        self.bot = UCampusBot(config_path, skip_check=True)
        return self.bot

    def login(self, job: Job, account: Dict[str, Any], headless: bool = False) -> Dict[str, Any]:
        with self.browser_lock:
            self.acquire_browser_mutex()
            try:
                if headless:
                    os.environ['UNIPUS_HEADLESS'] = '1'
                else:
                    os.environ.pop('UNIPUS_HEADLESS', None)
                bot = self._ensure_bot()
                self.jobs.update(job, '正在启动课程浏览器')
                driver, solver = bot.activate_account(account['username'], account['password'])
                with self._state_lock:
                    self.driver, self.solver, self.account = driver, solver, None
                    self._tasks.clear()
                job.on_stop(lambda: solver.stop_requested.set())
                self.jobs.update(job, '正在登录 U校园（遇到验证码请在任务栏点开课程浏览器手动完成）')
                if not bot._login():
                    raise McpToolError('login_failed', '登录没有完成。',
                                       hint='查看 recent_logs；如遇验证码，在任务栏点开课程浏览器手动完成后重新调用 login_account。')
            except Exception:
                if self.driver is None:
                    self.release_browser_mutex()
                raise
            try:
                self.account_store().mark_login(account['id'])
            except OSError:
                pass
            self.account = self.account_store().get(account['id']) or account
            url = self._current_url()
            result = {'logged_in': True, 'account': self.masked_account(self.account),
                      'url': url, 'page_kind': guards.classify_page(url)}
            if self.environment_warnings:
                result['environment_warnings'] = self.environment_warnings
            return result

    def _current_url(self) -> str:
        from unipus_helper.web_helper import command_timeout
        try:
            with command_timeout(self.driver, 10):
                return self.driver.current_url or ''
        except Exception:
            return ''

    def require_driver(self):
        if self.driver is None or self.solver is None:
            raise McpToolError('not_logged_in', '课程浏览器还没有登录。', hint='先调用 login_account。')
        from unipus_helper.web_helper import command_timeout
        try:
            with command_timeout(self.driver, 10):
                self.driver.current_url
        except Exception as exc:
            raise McpToolError('browser_unavailable', f'课程浏览器不可用：{str(exc)[:160]}',
                               hint='调用 close_browser 后重新 login_account。') from exc
        return self.driver

    @contextlib.contextmanager
    def browser_op(self, read_only: bool = False):
        """短操作（截图、快照、跳转）：有 job 在跑就立即返回 busy，不排队。

        read_only=True（只给截图/快照用）：外部作答 job 的主线程正停在等待回答处时，借用浏览器做只读查看；
        借用期间回答到了，solver 也会等借用结束才继续；结束后恢复 solver 原来所在的 iPublish iframe。"""
        active = self.jobs.active()
        if active is not None:
            bridge = self.answer_bridge
            if read_only and bridge is not None and bridge.job is active:
                with bridge.borrow_browser():
                    driver = self.require_driver()
                    with preserve_frame(driver):
                        yield driver
                return
            raise McpToolError('busy', f'任务 {active.id}（{active.label or active.kind}）正在操作浏览器。',
                               hint='用 get_job_status 等它结束，或 stop_job 停止。', job_id=active.id)
        if not self.browser_lock.acquire(timeout=SHORT_LOCK_TIMEOUT):
            raise McpToolError('busy', '浏览器正被其他操作占用。', hint='稍后重试。')
        try:
            yield self.require_driver()
        finally:
            self.browser_lock.release()

    @contextlib.contextmanager
    def browser_job(self, job: Job):
        """job 内操作浏览器：持有浏览器锁，清掉上一次的停止标记，并把 job 的停止接到 solver。"""
        with self.browser_lock:
            driver = self.require_driver()
            solver = self.solver
            stop = getattr(solver, 'stop_requested', None)
            if stop is not None:
                stop.clear()
                job.on_stop(stop.set)
            yield driver, solver

    def close(self) -> Dict[str, Any]:
        stopped = self.jobs.stop_active(8.0)
        acquired = self.browser_lock.acquire(timeout=15)
        try:
            bot, driver = self.bot, self.driver
            watcher = getattr(bot, 'popup_watcher', None)
            if watcher is not None:
                watcher.stop()
            if driver is not None:
                _quit_with_timeout(driver)
            if bot is not None:
                bot.driver = None
            with self._state_lock:
                self.driver = self.solver = self.account = None
                self._tasks.clear()
            self.release_browser_mutex()
        finally:
            if acquired:
                self.browser_lock.release()
        result = {'ok': True, 'closed': driver is not None}
        if stopped:
            result['stopped_job'] = stopped.get('job_id')
        return result

    # ---- 任务短 ID ----------------------------------------------------------
    def remember_tasks(self, prefix: str, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        with self._state_lock:
            for key in [key for key in self._tasks if key.startswith(prefix)]:
                del self._tasks[key]
            summaries = []
            for index, task in enumerate(tasks, start=1):
                task_id = f'{prefix}{index:03d}'
                self._tasks[task_id] = task
                summaries.append(summarize_task(task_id, task))
        return summaries

    def get_task(self, task_id: str) -> Dict[str, Any]:
        with self._state_lock:
            task = self._tasks.get(str(task_id or '').strip())
        if task is None:
            raise McpToolError('unknown_task', f'没有任务 {task_id}。', hint='先调用 scan_course_tasks 或 scan_homework_tasks。')
        return task

    def cached_task_count(self) -> int:
        with self._state_lock:
            return len(self._tasks)

    def next_snapshot_epoch(self) -> int:
        with self._state_lock:
            self.snapshot_epoch += 1
            return self.snapshot_epoch

    # ---- 状态 ---------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            'ok': True, 'logged_in': self.account is not None and self.driver is not None,
            'account': self.masked_account(self.account), 'browser_started': self.driver is not None,
            'holds_browser_mutex': self.holds_browser_mutex, 'cached_tasks': self.cached_task_count(),
        }
        active = self.jobs.active()
        if active is not None:
            data['active_job'] = {'job_id': active.id, 'kind': active.kind, 'progress': active.progress}
        if self.driver is not None and self.browser_lock.acquire(timeout=0.5):
            try:
                from unipus_helper.web_helper import command_timeout
                with command_timeout(self.driver, 10):
                    url, title = self.driver.current_url or '', self.driver.title or ''
                data.update({'browser_alive': True, 'url': guards.redact_value(url), 'title': title,
                             'page_kind': guards.classify_page(url)})
            except Exception as exc:
                data.update({'browser_alive': False, 'browser_error': str(exc)[:160]})
            finally:
                self.browser_lock.release()
        elif self.driver is not None:
            data['browser_busy'] = True
        data['recent_logs'] = self.sink.tail(20)
        return data


@contextlib.contextmanager
def preserve_frame(driver):
    """记下 solver 当前是否在 iPublish iframe 里（及嵌套深度），退出时切回去；截图/快照的 frame_scope 会把它重置到顶层。"""
    from unipus_helper.publish.frame import PublishPlayer, _get_publish_iframe_depth, _set_publish_iframe_depth
    depth = _get_publish_iframe_depth(driver)
    try:
        in_frame = driver.execute_script('return window !== window.top;') is True
    except Exception:
        in_frame = False
    try:
        yield
    finally:
        PublishPlayer.reset(driver)
        if in_frame:
            frame = PublishPlayer.find_frame(driver)
            if frame is not None:
                try:
                    driver.switch_to.frame(frame)
                except Exception:
                    pass
        _set_publish_iframe_depth(driver, depth)


def _quit_with_timeout(driver, timeout: float = 10.0) -> None:
    from unipus_helper.browser import quit_driver

    def quit_now():
        try:
            quit_driver(driver)
        except Exception:
            pass

    worker = threading.Thread(target=quit_now, daemon=True, name='mcp-browser-quit')
    worker.start()
    worker.join(timeout)
