import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import quote

import UnipusAI_Helper as app
from UnipusAI_Helper import AISolver, PopupWatcher, _SsoRedirectError, _wait_for_unit_container
from unipus_helper import homework
from unipus_helper.workbench_controller import WorkbenchController

SSO_URL = ('https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fucontent.unipus.cn%3A443'
           '%2Fcas-auth%2Flogin%2F%3Fnext%3Dhttps%253A%252F%252Fucontent.unipus.cn%252F_ipublishpc_default')
CONTENT_URL = 'https://ucontent.unipus.cn/_ipublishpc_default/course-v3:demo'


def make_solver(urls, *, username='user', password='secret'):
    solver = object.__new__(AISolver)
    solver.config = SimpleNamespace(username=username, password=password)
    solver.driver = Mock()
    solver.driver.execute_script.return_value = 'submitted'
    solver.stop_requested = threading.Event()
    solver._publish_current_url = Mock(side_effect=list(urls) + [urls[-1]] * 1000)
    solver.on_login_refreshed = Mock()
    return solver


class SsoReloginTests(unittest.TestCase):
    def test_detects_sso_login_page_only(self):
        solver = make_solver([SSO_URL])
        self.assertTrue(solver._on_sso_login_page())
        for url in (CONTENT_URL, 'https://ucloud.unipus.cn/app/cmgt/resource-detail/1',
                    'https://example.com/sso/login'):
            solver._publish_current_url = Mock(return_value=url)
            self.assertFalse(solver._on_sso_login_page(), url)

    def test_autofill_then_resume_saves_refreshed_session(self):
        solver = make_solver([SSO_URL, SSO_URL, CONTENT_URL])
        solver.stop_requested.wait = Mock(return_value=False)

        self.assertTrue(solver._recover_sso_login())
        args = solver.driver.execute_script.call_args.args
        self.assertEqual(args[1:], ('user', 'secret'))
        solver.on_login_refreshed.assert_called_once()

    def test_without_credentials_waits_for_manual_login(self):
        solver = make_solver([SSO_URL, SSO_URL, SSO_URL, CONTENT_URL], username='', password='')
        solver.stop_requested.wait = Mock(return_value=False)

        self.assertTrue(solver._recover_sso_login())
        # 没配置账号时只会做页面完整性检查，绝不自动填写。
        self.assertFalse(any(c.args[0] == AISolver._SSO_AUTOFILL_JS
                             for c in solver.driver.execute_script.call_args_list))

    def test_relogin_times_out(self):
        solver = make_solver([SSO_URL])
        solver.SSO_RELOGIN_TIMEOUT = 0.05
        solver._publish_current_url = Mock(return_value=SSO_URL)
        solver.stop_requested.wait = Mock(return_value=False)

        self.assertFalse(solver._recover_sso_login())
        solver.on_login_refreshed.assert_not_called()

    def test_prepare_scope_stops_when_relogin_fails(self):
        solver = make_solver([SSO_URL])
        solver._should_stop = Mock(return_value=False)
        solver._recover_sso_login = Mock(return_value=False)

        self.assertFalse(solver._publish_prepare_scope('Viewing and synthesizing', timeout=5))
        solver._recover_sso_login.assert_called_once()

    def test_prepare_scope_relogs_once_then_continues(self):
        solver = make_solver([SSO_URL, SSO_URL])
        solver._should_stop = Mock(return_value=False)
        solver.stop_requested.wait = Mock(return_value=False)
        solver._recover_sso_login = Mock(return_value=True)

        # 重新登录后仍停在 SSO 页：只重试一次，不会无限循环
        self.assertFalse(solver._publish_prepare_scope('Quiz', timeout=5))
        solver._recover_sso_login.assert_called_once()
        self.assertEqual(solver._last_tab_outcome, 'auth_failed')

    def test_autofill_retries_until_form_and_button_ready_and_waits_for_cas_callback(self):
        cas_url = 'https://ucontent.unipus.cn/cas-auth/login/?ticket=ST-1'
        solver = make_solver([SSO_URL, SSO_URL, SSO_URL, cas_url, CONTENT_URL])
        solver.stop_requested.wait = Mock(return_value=False)
        results = iter(['no_form', 'waiting_button', 'submitted'])
        solver.driver.execute_script.side_effect = lambda script, *args: (
            next(results) if script == AISolver._SSO_AUTOFILL_JS else False)
        solver.driver.find_elements.return_value = []

        self.assertTrue(solver._recover_sso_login())
        autofill_calls = [c for c in solver.driver.execute_script.call_args_list
                          if c.args[0] == AISolver._SSO_AUTOFILL_JS]
        self.assertEqual(len(autofill_calls), 3)
        solver.driver.refresh.assert_not_called()
        solver.on_login_refreshed.assert_called_once()

    def test_broken_sso_page_is_refreshed_then_autofilled(self):
        solver = make_solver([SSO_URL] * 4 + [CONTENT_URL])
        solver.stop_requested.wait = Mock(return_value=False)
        solver.driver.find_elements.return_value = []
        state = {'broken': True}

        def execute(script, *args):
            if script == AISolver._SSO_PAGE_BROKEN_JS:
                return state['broken']
            return 'no_form' if state['broken'] else 'submitted'

        solver.driver.execute_script.side_effect = execute
        solver.driver.refresh.side_effect = lambda: state.update(broken=False)

        self.assertTrue(solver._recover_sso_login())
        solver.driver.refresh.assert_called_once()
        solver.on_login_refreshed.assert_called_once()

    def test_broken_page_with_visible_form_is_refreshed_before_filling(self):
        # 样式全没加载时表单可见、「提交」看似成功，但脚本没加载，点击无效：应先刷新再填写。
        solver = make_solver([SSO_URL] * 4 + [CONTENT_URL])
        solver.stop_requested.wait = Mock(return_value=False)
        solver.driver.find_elements.return_value = []
        order = []

        def execute(script, *args):
            if script == AISolver._SSO_PAGE_BROKEN_JS:
                return solver.driver.refresh.call_count == 0
            order.append(('fill', solver.driver.refresh.call_count))
            return 'submitted'

        solver.driver.execute_script.side_effect = execute
        self.assertTrue(solver._recover_sso_login())
        solver.driver.refresh.assert_called_once()
        self.assertEqual(order, [('fill', 1)])

    def test_page_found_broken_while_waiting_is_refreshed_and_refilled(self):
        solver = make_solver([SSO_URL] * 6 + [CONTENT_URL])
        solver.stop_requested.wait = Mock(return_value=False)
        solver.SSO_BROKEN_RECHECK_SECONDS = 0.0
        solver.driver.find_elements.return_value = []
        fills = []
        checks = {'n': 0}

        def execute(script, *args):
            if script == AISolver._SSO_PAGE_BROKEN_JS:
                checks['n'] += 1
                # 第一次填写前正常；等待阶段发现损坏；刷新后恢复正常
                return checks['n'] == 2 and solver.driver.refresh.call_count == 0
            fills.append(solver.driver.refresh.call_count)
            return 'submitted'

        solver.driver.execute_script.side_effect = execute
        self.assertTrue(solver._recover_sso_login())
        solver.driver.refresh.assert_called_once()
        self.assertEqual(fills, [0, 1])

    def test_broken_sso_page_refresh_is_capped(self):
        solver = make_solver([SSO_URL])
        solver._publish_current_url = Mock(return_value=SSO_URL)
        solver.stop_requested.wait = Mock(return_value=False)
        solver.SSO_RELOGIN_TIMEOUT = 0.3
        solver.SSO_BROKEN_RECHECK_SECONDS = 0.0
        solver.driver.execute_script.side_effect = lambda script, *args: (
            True if script == AISolver._SSO_PAGE_BROKEN_JS else 'no_form')

        self.assertFalse(solver._recover_sso_login())
        self.assertEqual(solver.driver.refresh.call_count, AISolver.SSO_PAGE_RELOAD_ATTEMPTS)

    def test_broken_sso_page_is_refreshed_for_manual_login_without_credentials(self):
        solver = make_solver([SSO_URL, SSO_URL, CONTENT_URL], username='', password='')
        solver.stop_requested.wait = Mock(return_value=False)
        solver.driver.execute_script.side_effect = lambda script, *args: (
            script == AISolver._SSO_PAGE_BROKEN_JS and solver.driver.refresh.call_count == 0)

        self.assertTrue(solver._recover_sso_login())
        solver.driver.refresh.assert_called_once()
        self.assertFalse(any(c.args[0] == AISolver._SSO_AUTOFILL_JS
                             for c in solver.driver.execute_script.call_args_list))


class SsoSessionFreshnessTests(unittest.TestCase):
    def _controller(self, bot):
        controller = object.__new__(WorkbenchController)
        controller.bot = bot
        controller._add_log = Mock()
        return controller

    def test_expired_sso_is_refreshed_before_tasks(self):
        bot = Mock()
        bot.sso_session_expired.return_value = True
        bot.refresh_sso_login.return_value = True
        self.assertTrue(self._controller(bot)._ensure_sso_session_fresh())
        bot.refresh_sso_login.assert_called_once()

    def test_live_sso_does_not_relogin(self):
        bot = Mock()
        bot.sso_session_expired.return_value = False
        self.assertTrue(self._controller(bot)._ensure_sso_session_fresh())
        bot.refresh_sso_login.assert_not_called()

    def test_failed_refresh_blocks_batch(self):
        bot = Mock()
        bot.sso_session_expired.return_value = True
        bot.refresh_sso_login.return_value = False
        self.assertFalse(self._controller(bot)._ensure_sso_session_fresh())

    def test_bot_without_support_or_unclear_state_is_ignored(self):
        self.assertTrue(self._controller(None)._ensure_sso_session_fresh())
        bot = MagicMock()  # 返回值不是 True 时不触发重新登录
        self.assertTrue(self._controller(bot)._ensure_sso_session_fresh())
        bot.refresh_sso_login.assert_not_called()

    def test_detects_cas_login_and_uai_sso_urls(self):
        for url in (
            SSO_URL,
            'https://sso.unipus.cn/cas/login?service=https%3A%2F%2Fucontent.unipus.cn',
            'https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome',
        ):
            self.assertTrue(AISolver._is_sso_login_url(url), url)
        for url in (
            CONTENT_URL,
            'https://ucloud.unipus.cn/app/cmgt/resource-detail/1',
            'https://example.com/sso/login',
            '',
            None,
        ):
            self.assertFalse(AISolver._is_sso_login_url(url), repr(url))


class TaskAuthRecoveryTests(unittest.TestCase):
    COURSE_URL = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/20001421420'
    OLD_PLAYER_URL = 'https://ucontent.unipus.cn/_explorationpc_default/pc.html?courseResourceId=20001421420#/course-v2:x'
    UAI_SSO_URL = 'https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome'

    def test_wait_for_unit_container_aborts_immediately_on_sso_redirect(self):
        driver = MagicMock()
        driver.current_url = self.UAI_SSO_URL
        with self.assertRaises(_SsoRedirectError):
            _wait_for_unit_container(driver, self.COURSE_URL, threading.Event(), max_attempts=3, per_attempt_timeout=1)
        driver.get.assert_not_called()

    def test_click_directory_task_recovers_from_sso_and_retries_instead_of_skipping(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.UAI_SSO_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)

        def recover():
            solver.driver.current_url = 'https://ucloud.unipus.cn/home'
            return True

        def fake_get(url):
            solver.driver.current_url = url

        solver._recover_sso_login = Mock(side_effect=recover)
        solver.driver.get.side_effect = fake_get

        unit_tab = MagicMock()
        unit_tab.get_attribute.return_value = 'id-u1-tab'
        unit_container = MagicMock()
        unit_container.find_elements.return_value = [unit_tab]
        name_elem = MagicMock()
        name_elem.text = 'Exercise'
        chapter = MagicMock()
        chapter.is_displayed.return_value = True
        chapter.find_element.return_value = name_elem
        solver.driver.find_elements.return_value = [chapter]
        solver.driver.execute_script.side_effect = [
            [{'index': 0, 'name': 'Exercise', 'section': 'Skill sharpening'}],
            None,
        ]

        tab = {'_unit_idx': 0, '_unit_id': 'u1', '_section_title': 'Skill sharpening', '_name_occurrence': 0}
        with patch('unipus_helper.solver.task_flow._wait_for_unit_container', return_value=unit_container), \
                patch('unipus_helper.solver.task_flow.select_course_unit'):
            result = AISolver._click_directory_task(solver, tab, 'Exercise', self.COURSE_URL)

        self.assertEqual(result, 'clicked')
        solver._recover_sso_login.assert_called_once()
        solver.driver.get.assert_called_with(self.COURSE_URL)

    def test_click_directory_task_returns_auth_failed_when_relogin_fails(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.COURSE_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)
        solver._recover_sso_login = Mock(return_value=False)

        tab = {'_unit_idx': 0, '_unit_id': 'u1'}
        with patch('unipus_helper.solver.task_flow._wait_for_unit_container', side_effect=_SsoRedirectError(self.UAI_SSO_URL)):
            result = AISolver._click_directory_task(solver, tab, 'Exercise', self.COURSE_URL)

        self.assertEqual(result, 'auth_failed')
        solver._recover_sso_login.assert_called_once()

    def test_process_selected_tab_recovers_sso_after_clicking_old_player_task(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.COURSE_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)
        solver.ai_client = MagicMock()
        solver._ensure_active_window = Mock(return_value=True)
        solver._prepare_selected_low_score_redo = Mock(return_value=True)
        solver._process_tab_with_accumulation = Mock(return_value=True)

        def fake_click(_self, _tab, _name, _url):
            solver.driver.current_url = SSO_URL
            return 'clicked'

        def fake_recover():
            solver.driver.current_url = self.OLD_PLAYER_URL
            return True

        solver._recover_sso_login = Mock(side_effect=fake_recover)
        tab = {'_element': object(), 'l1_title': 'Exercise', 'section': 'Overview', 'display': 'Exercise'}
        with patch.object(AISolver, '_click_directory_task', side_effect=fake_click):
            status = AISolver._process_selected_tab(solver, tab, 0, 1, 'Ch', self.COURSE_URL)

        self.assertEqual(status, 'done')
        solver._recover_sso_login.assert_called_once()
        solver._process_tab_with_accumulation.assert_called_once()

    def test_process_selected_tab_reopens_task_if_sso_lands_on_ucloud_home(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.COURSE_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)
        solver.ai_client = MagicMock()
        solver._ensure_active_window = Mock(return_value=True)
        solver._prepare_selected_low_score_redo = Mock(return_value=True)
        solver._process_tab_with_accumulation = Mock(return_value=True)

        clicks = []

        def fake_click(_self, _tab, _name, _url):
            clicks.append(1)
            solver.driver.current_url = self.UAI_SSO_URL if len(clicks) == 1 else self.OLD_PLAYER_URL
            return 'clicked'

        def fake_recover():
            solver.driver.current_url = 'https://ucloud.unipus.cn/home'
            return True

        solver._recover_sso_login = Mock(side_effect=fake_recover)
        tab = {'_element': object(), 'l1_title': 'Exercise', 'section': 'Overview', 'display': 'Exercise'}
        with patch.object(AISolver, '_click_directory_task', side_effect=fake_click):
            status = AISolver._process_selected_tab(solver, tab, 0, 1, 'Ch', self.COURSE_URL)

        self.assertEqual(status, 'done')
        self.assertEqual(len(clicks), 2)
        solver.driver.get.assert_called_with(self.COURSE_URL)

    def test_process_selected_tabs_stops_batch_on_auth_failed_without_skipping_rest(self):
        solver = MagicMock(spec=AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.COURSE_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)
        solver._should_stop.return_value = False
        solver._ensure_active_window.return_value = True
        solver.processed_hashes = set()
        solver.ai_client = MagicMock()
        solver._process_selected_tab.side_effect = ['auth_failed', 'done']
        tabs = [
            {'id': 't1', 'l1_title': 'Task 1', 'display': 'Task 1'},
            {'id': 't2', 'l1_title': 'Task 2', 'display': 'Task 2'},
        ]
        skipped = []
        done = []
        result = AISolver.process_selected_tabs(
            solver, tabs,
            on_task_done=lambda t: done.append(t['id']),
            on_task_skipped=lambda t: skipped.append(t['id']),
        )
        self.assertTrue(result)
        self.assertEqual(solver._process_selected_tab.call_count, 1)
        self.assertEqual(skipped, [])
        self.assertEqual(done, [])

    def test_current_tab_content_never_marks_sso_page_as_skipped_no_answer(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = self.OLD_PLAYER_URL
        solver.stop_requested = threading.Event()
        solver.stop_requested.wait = Mock(return_value=False)
        solver.processed_hashes = set()
        solver.content_handlers = []
        solver._generate_content_hash_from_direction = Mock(return_value='dir')
        solver._is_publish_page = Mock(return_value=False)
        solver._answer_api_reset_tab = Mock()
        solver._prepare_selected_low_score_redo = Mock(return_value=True)
        solver._is_skipped_record_only_page = Mock(return_value=True)
        solver._extract_passage = Mock(return_value='')
        solver._harvest_vocabulary = Mock()
        solver._generate_questions_signature = Mock(return_value='sig')
        solver._page_needs_answer = Mock(return_value=False)
        solver._recover_sso_login = Mock(return_value=False)
        solver.parser = MagicMock()
        solver.parser.incomplete = False
        solver.parser.non_answer_containers = 2

        def parse_after_kick():
            solver.driver.current_url = SSO_URL
            return ([], '')

        solver.parser.parse_all.side_effect = parse_after_kick
        ok = AISolver._process_current_tab_content(solver, 'ch', 'tab', 0, 0)
        self.assertFalse(ok)
        self.assertEqual(solver._last_tab_outcome, 'auth_failed')
        self.assertEqual(solver._tab_failure_status(), 'auth_failed')

    def test_popup_watcher_script_blocks_sso_and_logout_confirm_modals(self):
        driver = MagicMock()
        watcher = PopupWatcher(driver)
        watcher._click_known_buttons()
        script = driver.execute_script.call_args.args[0]
        self.assertIn('sso.unipus.cn', script)
        self.assertIn('uai.unipus.cn', script)
        self.assertIn('退出|登出|注销|重新登录', script)
        self.assertNotIn("'mouseover','mousedown','mouseup','click'", script)

    def test_restart_browser_wires_on_login_refreshed(self):
        bot = MagicMock()
        bot.restart_browser.return_value = MagicMock()
        bot._login.return_value = True
        bot.config = SimpleNamespace(username='u', password='p')
        controller = WorkbenchController(driver=MagicMock(), solver=MagicMock(), bot=bot, app_globals={})
        controller.solver = SimpleNamespace(config=bot.config)
        created = []

        class FakeSolver:
            def __init__(self, drv, cfg):
                self.driver = drv
                self.config = cfg
                self.on_login_refreshed = None
                created.append(self)

            def request_stop(self):
                pass

        controller.solver = FakeSolver(MagicMock(), bot.config)
        created.clear()
        controller._restart_browser()
        self.assertEqual(len(created), 1)
        self.assertIs(created[0].on_login_refreshed, bot._save_login_cookies)
        controller.close()

    def test_homework_list_recovers_from_sso_redirect(self):
        driver = MagicMock()
        driver.current_url = self.UAI_SSO_URL
        driver.execute_script.return_value = {'cards': 1, 'empty': False, 'total': 1, 'activeTab': '待作答'}

        def recover():
            driver.current_url = homework.HOMEWORK_LIST_URL
            return True

        recover_mock = Mock(side_effect=recover)
        state = homework._wait_list_loaded(driver, threading.Event(), timeout=5, recover_login=recover_mock)
        self.assertIsInstance(state, dict)
        self.assertEqual(state['cards'], 1)
        recover_mock.assert_called_once()
        driver.get.assert_called_with(homework.HOMEWORK_LIST_URL)


class PublishRouteTests(unittest.TestCase):
    BASE = ('https://ucontent.unipus.cn/_ipublishpc_default/pc.html?courseResourceId=1&source=cloud'
            '#/course-v3:abc+unit+2024/courseware/n1/n2')

    def _solver(self, current):
        solver = object.__new__(AISolver)
        solver.driver = Mock()
        solver._publish_scope = Mock()
        solver._publish_scope.select.side_effect = lambda _driver, groups: groups
        solver._publish_scope_url = self.BASE
        solver._publish_current_url = Mock(return_value=current)
        return solver

    def test_address_bar_changes_within_same_course_keep_scope(self):
        for current in (self.BASE,
                        self.BASE.replace('source=cloud', 'source=cloud&t=123'),
                        self.BASE + '?anchor=media-3',
                        self.BASE.replace('/courseware/n1/n2', '/courseware/n1/n5')):
            with self.subTest(current=current):
                solver = self._solver(current)
                self.assertEqual(solver._publish_scoped_groups([{'element': 1}]), [{'element': 1}])
                solver._publish_scope.select.assert_called_once()

    def test_leaving_course_shell_stops_task(self):
        for current in ('https://ucloud.unipus.cn/app/cmgt/resource-detail/1',
                        self.BASE.replace('course-v3:abc', 'course-v3:other'),
                        self.BASE.replace('_ipublishpc_default', '_explorationpc_default')):
            with self.subTest(current=current):
                solver = self._solver(current)
                with self.assertRaisesRegex(ValueError, '当前课程页面已切换'):
                    solver._publish_scoped_groups([{'element': 1}])
                solver._publish_scope.select.assert_not_called()


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class SsoAutofillBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-sso-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--no-first-run')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def test_fills_legacy_sso_form_and_accepts_agreement(self):
        html = '''<!doctype html><meta charset="utf-8">
        <form id="f" onsubmit="window.submitted=[u.value,p.value,agree.checked];return false">
          <input id="u" type="text" placeholder="手机号/邮箱/用户名">
          <input id="p" type="password" placeholder="密码">
          <label><input id="remember" type="checkbox" checked>记住我</label>
          <button type="submit">登 录</button>
          <div><input id="agree" type="checkbox"> 我已阅读并同意《外研在线账号注册及使用协议》</div>
        </form>
        <a href="#">第三方账号登录</a>'''
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        result = self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'user', 'secret')
        self.assertEqual(result, 'submitted')
        self.assertEqual(self.driver.execute_script('return window.submitted'), ['user', 'secret', True])
        self.assertTrue(self.driver.execute_script('return remember.checked'))

    def test_clicks_div_styled_login_button_not_tab_title(self):
        html = '''<!doctype html><meta charset="utf-8">
        <div class="tab">密码登录</div>
        <div><input id="u" type="text"><input id="p" type="password"></div>
        <div class="btn" onclick="window.submitted=[u.value,p.value]"><span>登 录</span></div>'''
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        self.assertEqual(self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'user', 'secret'), 'submitted')
        self.assertEqual(self.driver.execute_script('return window.submitted'), ['user', 'secret'])

    def test_reports_missing_form(self):
        self.driver.get('data:text/html;charset=utf-8,' + quote('<p>loading</p>'))
        self.assertEqual(self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'u', 'p'), 'no_form')

    def test_fills_uai_sso_form_with_custom_checkbox_and_agreement_modal(self):
        html = '''<!doctype html><meta charset="utf-8">
        <div id="rc-tabs-0-panel-1">
          <form onsubmit="window.submitted=[username.value,password.value,window.agreed];return false">
            <input id="username" type="text">
            <input id="password" type="password">
            <label class="usso-agreements-checkbox">
              <input id="agreement" type="checkbox" style="display:none">
              <span class="usso-checkbox" onclick="modal.style.display='block'"></span>
              我已阅读并同意协议
            </label>
            <button id="submitBtn" type="submit" disabled>立即登录</button>
          </form>
        </div>
        <div id="modal" class="usso-modal-agreement" style="display:none">
          <button class="usso-btn-primary" onclick="window.agreed=true;agreement.checked=true;submitBtn.disabled=false;modal.style.display='none'">同意</button>
        </div>'''
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        result = self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'alice', 'pw123')
        self.assertEqual(result, 'submitted')
        self.assertEqual(self.driver.execute_script('return window.submitted'), ['alice', 'pw123', True])

    CAS_PAGE = '''<!doctype html><meta charset="utf-8">
        <style>.hidden{display:none!important}.tab-panel{display:none}.tab-panel.active{display:block}
        .login-box{visibility:hidden}#mfa-container{display:flex}</style>
        <div class="login-box" id="box"><div id="login-mode-web">
          <div class="tab-panel" id="pw" data-type="pw"><form id="pw-form">
            <input type="text" name="username" placeholder="手机号/邮箱/用户名">
            <input type="password" name="password" placeholder="密码">
            <div class="checkbox"><label><input type="checkbox" checked> 记住我</label></div>
          </form></div>
          <button class="btn btn-login" type="button" id="login"
            onclick="window.submitted=[document.querySelector('[name=username]').value,
              document.querySelector('[name=password]').value,
              document.querySelector('#agreement input').checked]">登 录</button>
          <div class="checkbox" id="agreement"><label><input type="checkbox"> 我已阅读并同意</label></div>
        </div></div>
        <div class="hidden" id="mfa-container"><p>业务要求需要二次密码验证</p></div>'''

    def _open_cas_page(self, *, initialized, bootstrap=True):
        html = self.CAS_PAGE
        if not bootstrap:
            html = html.replace('.hidden{display:none!important}', '')
        if initialized:
            html += ('<script>window.jQuery=function(){};pw.classList.add("active");'
                     'box.style.visibility="visible";</script>')
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))

    def test_fills_cas_login_page_and_checks_agreement_inside_div(self):
        self._open_cas_page(initialized=True)
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))
        self.assertEqual(self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'user', 'secret'), 'submitted')
        self.assertEqual(self.driver.execute_script('return window.submitted'), ['user', 'secret', True])

    def test_detects_cas_page_whose_scripts_and_styles_failed(self):
        self._open_cas_page(initialized=False, bootstrap=False)
        self.assertTrue(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))
        self.assertEqual(self.driver.execute_script(AISolver._SSO_AUTOFILL_JS, 'u', 'p'), 'no_form')

    def test_page_still_initializing_is_not_reported_broken(self):
        # 脚本、样式都在，只是登录框还没被异步回调设为可见：加载完成后的宽限期内不算损坏。
        self.driver.get('data:text/html;charset=utf-8,' + quote(
            self.CAS_PAGE + '<script>window.jQuery=function(){};</script>'))
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_broken_check_ignores_other_login_pages(self):
        self.driver.get('data:text/html;charset=utf-8,' + quote(
            '<div class="login-box" style="visibility:hidden"><input type="password"></div>'))
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    # 新版 uai.unipus.cn 登录页的外壳：.app-body-layout 在背景配置加载完成前是 visibility:hidden（Loading...）。
    def _open_uai_page(self, *, usso=True, layout_hidden=False, area='form', aged=True):
        forms = {
            'form': '<input id="username" type="text"><input id="password" type="password">',
            'qr': '<div class="usso-qrcode"><canvas width="120" height="120"></canvas></div>',
            'empty': '',
        }
        html = ('<!doctype html><meta charset="utf-8">'
                '<div id="app-root" class="app-container">'
                f'<div class="app-body-layout" style="visibility:{"hidden" if layout_hidden else "visible"}">'
                f'<div id="login-area">{forms[area]}</div></div></div>')
        if usso:
            html += '<script>window.usso={login:{render:function(){}}};</script>'
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        if aged:
            self._age_page()

    def _age_page(self):
        # 模拟页面加载完成已超过 4 秒宽限期，避免测试真的等待。
        self.driver.execute_script(
            'const now = performance.now.bind(performance); performance.now = () => now() + 10000;')

    def test_uai_page_stuck_on_loading_is_broken(self):
        self._open_uai_page(layout_hidden=True)
        self.assertTrue(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_uai_page_without_usso_script_is_broken(self):
        self._open_uai_page(usso=False)
        self.assertTrue(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_uai_page_with_empty_login_area_is_broken(self):
        self._open_uai_page(area='empty')
        self.assertTrue(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_rendered_uai_page_is_not_broken(self):
        self._open_uai_page()
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))
        self._open_uai_page(area='qr')
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_uai_page_within_grace_period_is_not_broken(self):
        self._open_uai_page(usso=False, layout_hidden=True, aged=False)
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def test_broken_check_ignores_other_login_pages_after_grace_period(self):
        self.driver.get('data:text/html;charset=utf-8,' + quote(
            '<div class="login-box" style="visibility:hidden"><input type="password"></div>'
            '<div class="app-body-layout" style="visibility:hidden"></div>'))
        self._age_page()
        self.assertFalse(self.driver.execute_script(AISolver._SSO_PAGE_BROKEN_JS))

    def _make_bot(self):
        bot = app.UCampusBot.__new__(app.UCampusBot)
        bot.driver = self.driver
        bot.config = SimpleNamespace(username='user', password='secret', url='')
        bot._shutdown_event = threading.Event()
        return bot

    def test_login_entry_finds_cas_form_and_submits_it(self):
        self._open_cas_page(initialized=True)
        bot = self._make_bot()
        field = bot._wait_login_entry(timeout=3)
        self.assertNotIsInstance(field, str)
        self.assertEqual(field.get_attribute('name'), 'username')
        self.assertTrue(bot._submit_login_form(field))
        self.assertEqual(self.driver.execute_script('return window.submitted'), ['user', 'secret', True])

    def test_login_entry_reports_broken_cas_page(self):
        self._open_cas_page(initialized=False, bootstrap=False)
        self.assertEqual(self._make_bot()._wait_login_entry(timeout=3), 'broken')

    def test_login_entry_reports_stuck_uai_page_without_waiting_for_timeout(self):
        self._open_uai_page(layout_hidden=True)
        self.assertEqual(self._make_bot()._wait_login_entry(timeout=3), 'broken')

    def test_login_entry_switches_back_to_password_tab(self):
        html = '''<!doctype html><meta charset="utf-8">
        <div class="tabs"><div class="tab" role="tab" onclick="sms.style.display='none';pw.style.display='block'">密码登录</div>
          <div class="tab" role="tab">验证码登录</div></div>
        <div id="sms"><input id="phone" type="tel"></div>
        <div id="pw" style="display:none"><input id="username" type="text"><input id="password" type="password"></div>'''
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        bot = self._make_bot()
        with patch.object(app.UCampusBot, 'LOGIN_TAB_SWITCH_DELAY', 0):
            field = bot._wait_login_entry(timeout=3)
        self.assertNotIsInstance(field, str)
        self.assertEqual(field.get_attribute('id'), 'username')

    def test_login_entry_dismisses_script_error_alert(self):
        html = ('<!doctype html><meta charset="utf-8"><input id="username" type="text">'
                '<script>setTimeout(() => alert("Cannot read properties of undefined (reading login)"), 0)</script>')
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        bot = self._make_bot()
        self.assertEqual(bot._wait_login_entry(timeout=3), 'broken')
        self.assertIn('reading login', bot._last_login_alert)
        # 弹窗已关掉，后续操作不再被挡住。
        self.assertEqual(self.driver.execute_script('return 1'), 1)

    def test_login_diagnostics_do_not_read_input_values(self):
        self._open_cas_page(initialized=True)
        self.driver.execute_script("document.querySelector('[name=password]').value = 'secret-pw';"
                                   "document.querySelector('[name=username]').value = 'alice01';")
        info = self._make_bot()._collect_login_page_diagnostics()
        self.assertEqual(info['readyState'], 'complete')
        self.assertIn('password[name=password]', info['inputs'])
        self.assertNotIn('secret-pw', repr(info))
        self.assertNotIn('alice01', repr(info))

    def test_popup_watcher_skips_logout_confirm_and_clicks_benign_notice(self):
        html = '''<!doctype html><meta charset="utf-8">
        <div class="ant-modal-confirm">
          <div class="ant-modal-content">确定要退出登录吗？</div>
          <div class="ant-modal-confirm-btns">
            <button id="logoutOk" class="ant-btn-primary" onclick="window.logoutClicked=true">确定</button>
          </div>
        </div>
        <div class="know-box"><button id="iknow" class="iKnow" onclick="window.iknowClicks=(window.iknowClicks||0)+1">我知道了</button></div>'''
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        PopupWatcher(self.driver)._click_known_buttons()
        self.assertIsNone(self.driver.execute_script('return window.logoutClicked || null'))
        self.assertEqual(self.driver.execute_script('return window.iknowClicks'), 1)


if __name__ == '__main__':
    unittest.main()
