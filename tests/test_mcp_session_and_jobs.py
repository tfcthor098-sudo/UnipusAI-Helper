"""MCP 1a：任务（job）模式、账号脱敏、浏览器互斥、目录扫描适配器依赖与冷启动导入。"""
import ast
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from unipus_helper.accounts import AccountStore
from unipus_helper.mcp import tools_session
from unipus_helper.mcp.jobs import JobRunner, clamp_wait
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager
from unipus_helper.mcp.stdio_guard import LogSink

ROOT = Path(__file__).resolve().parents[1]


def _wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class JobRunnerTests(unittest.TestCase):
    def setUp(self):
        self.runner = JobRunner(LogSink())

    def test_fast_job_returns_result_within_wait(self):
        data = self.runner.run('demo', lambda job: {'value': 1}, wait_seconds=5)
        self.assertEqual((data['ok'], data['state'], data['result']), (True, 'done', {'value': 1}))

    def test_slow_job_returns_job_id_then_completes(self):
        release = threading.Event()
        data = self.runner.run('slow', lambda job: release.wait(5) and {'value': 2}, wait_seconds=0.1)
        self.assertEqual(data['state'], 'running')
        self.assertIn('hint', data)
        release.set()
        final = self.runner.wait(data['job_id'], 5)
        self.assertEqual((final['state'], final['result']), ('done', {'value': 2}))

    def test_second_exclusive_job_is_busy(self):
        release = threading.Event()
        first = self.runner.start('a', lambda job: release.wait(5))
        with self.assertRaises(McpToolError) as ctx:
            self.runner.start('b', lambda job: None)
        self.assertEqual((ctx.exception.code, ctx.exception.extra['job_id']), ('busy', first.id))
        release.set()
        self.runner.wait(first.id, 5)
        self.runner.start('c', lambda job: None)

    def test_stop_sets_event_and_runs_callbacks_without_lock(self):
        lock = threading.Lock()
        callback = threading.Event()

        def work(job):
            job.on_stop(callback.set)
            with lock:  # 模拟 job 持有浏览器锁；stop 不能依赖这把锁
                while not job.stop_event.wait(0.05):
                    pass
            return {'partial': True}

        job = self.runner.start('loop', work)
        self.assertTrue(_wait_until(lambda: lock.locked()))
        started = time.monotonic()
        data = self.runner.stop(job.id, wait_seconds=3)
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(data['stopped_in_time'])
        self.assertEqual(data['state'], 'stopped')
        self.assertTrue(callback.is_set())

    def test_failures_are_structured(self):
        def tool_error(job):
            raise McpToolError('not_logged_in', '没登录', hint='先登录')

        data = self.runner.run('x', tool_error, 5)
        self.assertEqual((data['ok'], data['state'], data['error_code']), (False, 'failed', 'not_logged_in'))
        data = self.runner.run('y', lambda job: 1 / 0, 5)
        self.assertEqual(data['error_code'], 'internal_error')
        self.assertIn('ZeroDivisionError', data['message'])

    def test_set_state_wakes_waiters_and_action_state_returns_immediately(self):
        release = threading.Event()
        job = self.runner.start('task', lambda j: release.wait(5), 'x')
        threading.Timer(0.2, lambda: self.runner.set_state(job, 'awaiting_answer', request_id='q1')).start()
        started = time.monotonic()
        data = self.runner.wait(job.id, 5)
        self.assertEqual((data['state'], data['request_id']), ('awaiting_answer', 'q1'))
        self.assertLess(time.monotonic() - started, 2)
        started = time.monotonic()
        self.assertEqual(self.runner.wait(job.id, 5)['state'], 'awaiting_answer')  # 需要外部动作：不空等
        self.assertLess(time.monotonic() - started, 1)
        release.set()
        self.runner.set_state(job, 'running')
        final = self.runner.wait(job.id, 5)
        self.assertEqual(final['state'], 'done')
        self.runner.set_state(job, 'awaiting_answer', request_id='late')  # 结束后不再改状态
        self.assertEqual(job.state, 'done')
        self.assertNotIn('request_id', self.runner.snapshot(job))

    def test_unknown_job_and_wait_clamp(self):
        with self.assertRaises(McpToolError) as ctx:
            self.runner.wait('j999', 0)
        self.assertEqual(ctx.exception.code, 'unknown_job')
        self.assertEqual((clamp_wait(100), clamp_wait(-1), clamp_wait('x')), (40.0, 0.0, 25.0))


class FakeSolver:
    def __init__(self):
        self.stop_requested = threading.Event()


class FakeDriver:
    current_url = 'https://ucloud.unipus.cn/home'
    title = 'U校园'


class FakeBot:
    def __init__(self, login_ok=True, fail_start=False):
        self.login_ok = login_ok
        self.fail_start = fail_start
        self.popup_watcher = None
        self.driver = None
        self.activated = []

    def activate_account(self, username, password):
        self.activated.append(username)
        if self.fail_start:
            raise RuntimeError('浏览器启动失败')
        self.driver = FakeDriver()
        return self.driver, FakeSolver()

    def _login(self):
        return self.login_ok


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.accounts_path = self.tmp / 'accounts.json'
        self.mutex = f'Local\\UnipusAI-Helper-Test-{uuid.uuid4().hex}'

    def make_session(self, bot=None, accounts=(('20230001234', 'pw-secret', '本人'),)):
        store = AccountStore(self.accounts_path)
        for username, password, label in accounts:
            store.add(username, password, label)
        session = McpSessionManager(accounts_path=self.accounts_path, mutex_name=self.mutex,
                                    bot_factory=(lambda: bot) if bot else None, sink=LogSink())
        self.addCleanup(session.close)
        return session

    def test_list_accounts_never_returns_password(self):
        session = self.make_session()
        text = json.dumps(tools_session.list_accounts(session), ensure_ascii=False)
        self.assertNotIn('pw-secret', text)
        self.assertNotIn('20230001234', text)
        self.assertIn('202••••1234', text)

    def test_resolve_account_rules(self):
        session = self.make_session(accounts=(('a1234567890', 'x', ''), ('b1234567890', 'y', '')))
        with self.assertRaises(McpToolError) as ctx:
            session.resolve_account('')
        self.assertEqual(ctx.exception.code, 'account_required')
        with self.assertRaises(McpToolError) as ctx:
            session.resolve_account('nope')
        self.assertEqual(ctx.exception.code, 'unknown_account')
        empty = McpSessionManager(accounts_path=self.tmp / 'none.json', sink=LogSink())
        with self.assertRaises(McpToolError) as ctx:
            empty.resolve_account('')
        self.assertEqual(ctx.exception.code, 'no_accounts')

    @unittest.skipUnless(os.name == 'nt', '单实例互斥锁只在 Windows 生效')
    def test_login_refused_while_desktop_holds_mutex(self):
        from unipus_helper.single_instance import acquire_single_instance, release_single_instance
        bot = FakeBot()
        session = self.make_session(bot)
        handle = acquire_single_instance(self.mutex)
        try:
            data = tools_session.login_account(session, wait_seconds=5)
        finally:
            release_single_instance(handle)
        self.assertEqual((data['ok'], data['error_code']), (False, 'desktop_running'))
        self.assertEqual(bot.activated, [])
        data = tools_session.login_account(session, wait_seconds=5)
        self.assertEqual(data['state'], 'done', data)
        self.assertTrue(data['result']['logged_in'])
        self.assertTrue(session.holds_browser_mutex)
        self.assertIsNone(acquire_single_instance(self.mutex))  # MCP 持锁时桌面端拿不到
        session.close()
        self.assertFalse(session.holds_browser_mutex)
        handle = acquire_single_instance(self.mutex)
        self.assertIsNotNone(handle)
        release_single_instance(handle)

    def test_browser_start_failure_releases_mutex(self):
        session = self.make_session(FakeBot(fail_start=True))
        data = tools_session.login_account(session, wait_seconds=5)
        self.assertEqual(data['error_code'], 'internal_error')
        self.assertFalse(session.holds_browser_mutex)

    def test_login_failure_keeps_browser_for_manual_captcha(self):
        session = self.make_session(FakeBot(login_ok=False))
        data = tools_session.login_account(session, wait_seconds=5)
        self.assertEqual(data['error_code'], 'login_failed')
        self.assertIsNotNone(session.driver)
        self.assertFalse(session.status()['logged_in'])

    def test_browser_op_busy_while_job_runs(self):
        session = self.make_session(FakeBot())
        tools_session.login_account(session, wait_seconds=5)
        release = threading.Event()
        session.jobs.start('hold', lambda job: release.wait(5))
        with self.assertRaises(McpToolError) as ctx:
            with session.browser_op():
                pass
        self.assertEqual(ctx.exception.code, 'busy')
        self.assertIn('active_job', session.status())
        release.set()

    def test_tool_needs_login(self):
        session = self.make_session()
        with self.assertRaises(McpToolError) as ctx:
            tools_session.scan_course_tasks(session)
        self.assertEqual(ctx.exception.code, 'not_logged_in')

    def test_task_short_ids_and_filters(self):
        session = self.make_session()
        tasks = [{'l1_title': 'Reading', 'unit_label': 'Unit 1', 'status': 'done', 'score': 90, '_element': object()},
                 {'l1_title': 'Listening', 'unit_label': 'Unit 2', 'status': 'todo', 'score': None}]
        summaries = session.remember_tasks('t', tasks)
        self.assertEqual([s['task_id'] for s in summaries], ['t001', 't002'])
        self.assertNotIn('_element', summaries[0])
        self.assertIs(session.get_task('t002'), tasks[1])
        shown = tools_session._filtered_tasks(summaries, 'unit 2', True)
        self.assertEqual((shown['count'], shown['shown'], shown['tasks'][0]['task_id']), (2, 1, 't002'))
        self.assertNotIn('score', shown['tasks'][0])
        session.remember_tasks('hw', [{'kind': 'homework', 'l1_title': 'HW', 'score': 88}])
        self.assertEqual(session.get_task('t001')['l1_title'], 'Reading')
        data = tools_session.read_task_score(session, 'hw001')
        self.assertEqual((data['score'], data['source']), (88, 'homework_list'))
        with self.assertRaises(McpToolError):
            session.get_task('t009')


class CatalogAdapterTests(unittest.TestCase):
    def test_adapter_provides_every_self_attribute_course_catalog_uses(self):
        """course_catalog.py 新增 self.xxx 依赖而适配器没跟上时，这里先失败。"""
        from unipus_helper.mcp.catalog_adapter import McpCatalogAdapter
        tree = ast.parse((ROOT / 'unipus_helper' / 'course_catalog.py').read_text(encoding='utf-8'))
        names = {node.attr for node in ast.walk(tree)
                 if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self'}
        assigned = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                    and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) and node.value.id == 'self'}
        adapter = McpCatalogAdapter(object(), object(), threading.Event())
        missing = sorted(name for name in names - assigned if not hasattr(adapter, name))
        self.assertEqual(missing, [])
        self.assertIs(adapter._scan_stop_event(), adapter._stop_requested)


class ColdImportTests(unittest.TestCase):
    def test_server_import_skips_heavy_modules(self):
        code = ('import sys, unipus_helper.mcp.server, unipus_helper.mcp.__main__; '
                'heavy = ("PySide6", "whisper", "torch", "unipus_helper.ucampus_bot", "unipus_helper.solver", '
                '"unipus_helper.native_ui", "unipus_helper.workbench_controller", "UnipusAI_Helper"); '
                'print([m for m in heavy if m in sys.modules])')
        proc = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), '[]')

    def test_mcp_package_never_imports_main_module(self):
        for path in (ROOT / 'unipus_helper' / 'mcp').glob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                modules = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                           else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
                for module in modules:
                    with self.subTest(file=path.name, module=module):
                        self.assertFalse(module.split('.')[0] in ('UnipusAI_Helper', 'PySide6'))


if __name__ == '__main__':
    unittest.main()
