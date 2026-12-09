import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

from UnipusAI_Helper import AISolver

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
        solver.driver.execute_script.assert_not_called()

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


if __name__ == '__main__':
    unittest.main()
