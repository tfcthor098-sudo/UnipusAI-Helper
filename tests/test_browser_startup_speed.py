import base64
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from selenium.common.exceptions import (NoSuchDriverException, NoSuchElementException, SessionNotCreatedException,
                                        UnexpectedAlertPresentException)
from selenium.webdriver.common.by import By

import UnipusAI_Helper as app
# UCampusBot 已移到 unipus_helper.ucampus_bot：替换模块级名字的 patch 要打在被测代码所在的模块上。
import unipus_helper.ucampus_bot as bot_mod
from unipus_helper.browser import CHROME, EDGE


def _make_bot(browser=CHROME, username='student01'):
    bot = app.UCampusBot.__new__(app.UCampusBot)
    bot.browser = browser
    bot.config = SimpleNamespace(username=username)
    bot._shutdown_event = threading.Event()
    return bot


def _jwt(exp):
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip('=')
    return f"{part({'alg': 'HS256'})}.{part({'exp': exp})}.sig"


class OfflineDriverResolutionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(bot_mod, 'ensure_writable_temp_dir', return_value=''))
        self.enterContext(patch.dict(os.environ, {}, clear=False))
        os.environ['LOCALAPPDATA'] = self.enterContext(tempfile.TemporaryDirectory())
        os.environ.pop('SE_OFFLINE', None)
        self.bot = _make_bot()
        self.enterContext(patch.object(app.UCampusBot, '_persistent_profile_dir', return_value='PROFILE'))
        self.calls = []

    def _record(self, results):
        results = list(results)

        def start(temp_dir, extra_args=(), profile_dir=None):
            self.calls.append((os.environ.get('SE_OFFLINE'), profile_dir, tuple(extra_args)))
            result = results.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result
        return start

    def test_cached_driver_is_used_offline_first(self):
        driver = object()
        with patch.object(self.bot, '_start_browser', side_effect=self._record([driver])):
            self.assertIs(self.bot._create_driver(), driver)
        self.assertEqual(self.calls, [('true', 'PROFILE', ())])
        self.assertNotIn('SE_OFFLINE', os.environ)

    def test_missing_cached_driver_falls_back_to_online_resolution(self):
        driver = object()
        results = [NoSuchDriverException('offline'), driver]
        with patch.object(self.bot, '_start_browser', side_effect=self._record(results)):
            self.assertIs(self.bot._create_driver(), driver)
        self.assertEqual(self.calls, [('true', 'PROFILE', ()), (None, 'PROFILE', ())])

    def test_user_forced_offline_setting_is_preserved(self):
        os.environ['SE_OFFLINE'] = 'false'
        with patch.object(self.bot, '_start_browser', side_effect=self._record([object()])):
            self.bot._create_driver()
        self.assertEqual(self.calls[0][0], 'true')
        self.assertEqual(os.environ['SE_OFFLINE'], 'false')

    def test_profile_in_use_retries_offline_with_temporary_profile(self):
        driver = object()
        busy = SessionNotCreatedException(
            'session not created: probably user data directory is already in use')
        with patch.object(self.bot, '_start_browser', side_effect=self._record([busy, driver])):
            self.assertIs(self.bot._create_driver(), driver)
        self.assertEqual(self.calls, [('true', 'PROFILE', ()), ('true', None, ())])

    def test_compat_retry_uses_temporary_profile(self):
        driver = object()
        results = [SessionNotCreatedException('offline'), SessionNotCreatedException('online'), driver]
        with patch.object(self.bot, '_start_browser', side_effect=self._record(results)):
            self.assertIs(self.bot._create_driver(), driver)
        self.assertEqual(self.calls[-1], (None, None, app.UCampusBot.COMPAT_BROWSER_ARGS))


class PersistentProfileTests(unittest.TestCase):
    def setUp(self):
        self.appdata = self.enterContext(tempfile.TemporaryDirectory())
        self.program = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'LOCALAPPDATA': self.appdata}))
        self.enterContext(patch.object(bot_mod, 'BASE_DIR', self.program))

    def test_profile_dir_is_separate_per_account_and_browser(self):
        first = _make_bot(CHROME, 'Alice')._persistent_profile_dir()
        same = _make_bot(CHROME, ' alice ')._persistent_profile_dir()
        other_account = _make_bot(CHROME, 'bob')._persistent_profile_dir()
        other_browser = _make_bot(EDGE, 'alice')._persistent_profile_dir()
        self.assertEqual(first, same)
        self.assertNotEqual(first, other_account)
        self.assertNotEqual(first, other_browser)
        self.assertTrue(os.path.isdir(first))
        self.assertNotIn('alice', first.lower())

    def test_profile_lives_in_local_appdata_not_program_folder(self):
        # 重新打包会清空程序文件夹，登录会话必须放在用户数据目录才能保留。
        path = _make_bot()._persistent_profile_dir()
        expected_root = os.path.join(self.appdata, 'UnipusAI-Helper', 'browser_profile')
        self.assertEqual(os.path.dirname(path), expected_root)
        self.assertFalse(os.path.exists(os.path.join(self.program, 'browser_profile')))

    def test_unwritable_local_appdata_falls_back_to_program_folder(self):
        blocker = os.path.join(self.appdata, 'UnipusAI-Helper')
        with open(blocker, 'w', encoding='utf-8') as handle:
            handle.write('not a directory')
        path = _make_bot()._persistent_profile_dir()
        self.assertTrue(path.startswith(os.path.join(self.program, 'browser_profile')))

    def test_driver_cache_lives_in_local_appdata(self):
        os.environ.pop('SE_CACHE_PATH', None)
        bot = _make_bot()
        with contextlib.redirect_stdout(io.StringIO()), \
                patch.object(bot_mod, 'ensure_writable_temp_dir', return_value=''), \
                patch.object(bot, '_start_browser', return_value=object()):
            bot._create_driver()
        self.assertEqual(os.environ['SE_CACHE_PATH'],
                         os.path.join(self.appdata, 'UnipusAI-Helper', 'selenium_cache'))
        self.assertTrue(os.path.isdir(os.environ['SE_CACHE_PATH']))

    def test_persistent_profile_is_not_deleted_on_quit(self):
        fake_driver = MagicMock(spec=['quit', 'set_page_load_timeout', 'set_script_timeout', 'execute_cdp_cmd'])
        fake_driver_cls = MagicMock(return_value=fake_driver)
        options = MagicMock()
        with tempfile.TemporaryDirectory() as profile, \
                patch.object(bot_mod, 'driver_api', return_value=(lambda: options, fake_driver_cls, MagicMock())), \
                patch.object(CHROME.__class__, 'detect_install_path', return_value=None):
            bot = _make_bot()
            driver = bot._start_browser('', profile_dir=profile)
            self.assertIs(driver, fake_driver)
            self.assertIsNone(getattr(driver, '_unipus_profile_dir', None))
            options.add_argument.assert_any_call(f'--user-data-dir={profile}')
            app.quit_driver(driver)
            self.assertTrue(os.path.isdir(profile))


@unittest.skipUnless(os.name == 'nt', 'Windows only')
class StaleProfileCleanupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.profile = self.enterContext(tempfile.TemporaryDirectory())
        self.lock = os.path.join(self.profile, 'lockfile')
        with open(self.lock, 'w'):
            pass
        self.bot = _make_bot()

    def test_no_lockfile_does_nothing(self):
        os.remove(self.lock)
        with patch.object(app.subprocess, 'run') as run:
            self.bot._release_stale_profile(self.profile)
        run.assert_not_called()

    def test_unlocked_stale_lockfile_is_removed_without_scanning(self):
        with patch.object(app.subprocess, 'run') as run:
            self.bot._release_stale_profile(self.profile)
        run.assert_not_called()
        self.assertFalse(os.path.exists(self.lock))

    def test_locked_profile_kills_only_its_browser_and_driver(self):
        other = self.profile + 'x'
        listing = "\n".join([
            f'10\t1\tchromedriver.exe\tchromedriver.exe --port=1',
            f'11\t10\tchrome.exe\t"chrome.exe" --headless=new --user-data-dir="{self.profile}" about:blank',
            f'12\t11\tchrome.exe\t"chrome.exe" --type=renderer --user-data-dir="{self.profile}"',
            f'20\t1\tchrome.exe\t"chrome.exe" --user-data-dir="{other}"',
            f'30\t1\tchrome.exe\t"chrome.exe" --source-shortcut-location=taskbar',
        ])
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            if args[0] == 'powershell':
                return SimpleNamespace(stdout=listing)
            return SimpleNamespace(stdout='')

        real_remove = os.remove
        state = {'locked': True}

        def fake_remove(path):
            if path == self.lock and state['locked']:
                raise PermissionError(path)
            real_remove(path)

        def fake_run_and_unlock(args, **kwargs):
            if args[0] == 'taskkill':
                state['locked'] = False
            return fake_run(args, **kwargs)

        with patch.object(app.subprocess, 'run', side_effect=fake_run_and_unlock), \
                patch.object(app.os, 'remove', side_effect=fake_remove):
            self.bot._release_stale_profile(self.profile)
        killed = [args[2] for args in calls if args[0] == 'taskkill']
        self.assertEqual(sorted(killed), ['10', '11'])
        self.assertFalse(os.path.exists(self.lock))


class LoginEntryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('UnipusAI_Helper.time.sleep'))
        self.bot = _make_bot()
        self.bot.driver = MagicMock()

    def test_saved_session_is_detected_without_waiting_for_form(self):
        self.bot.driver.current_url = 'https://ucloud.unipus.cn/home'
        self.bot.driver.get_cookie.return_value = {'value': _jwt(time.time() + 3600)}
        self.assertEqual(self.bot._wait_login_entry(timeout=5), 'session')

    def test_expired_saved_session_is_reported(self):
        self.bot.driver.current_url = 'https://ucloud.unipus.cn/home'
        self.bot.driver.get_cookie.return_value = {'value': _jwt(time.time() - 10)}
        self.assertEqual(self.bot._wait_login_entry(timeout=5), 'expired')

    def test_login_form_element_is_returned(self):
        field = MagicMock()
        field.is_displayed.return_value = True
        field.is_enabled.return_value = True
        self.bot.driver.current_url = 'https://uai.unipus.cn/sso/index.html'
        self.bot.driver.find_element.return_value = field
        self.assertIs(self.bot._wait_login_entry(timeout=5), field)

    def test_unparseable_jwt_is_treated_as_live(self):
        self.assertFalse(app.UCampusBot._jwt_expired('not-a-jwt'))

    def _field(self):
        field = MagicMock()
        field.is_displayed.return_value = True
        field.is_enabled.return_value = True
        return field

    def test_legacy_cas_form_without_username_id_is_returned(self):
        # 旧版 CAS 页（uai 脚本失败后的降级页）账号框只有 name="username"，没有 id。
        field = self._field()

        def find_element(by, value):
            if by == By.ID:
                raise NoSuchElementException(value)
            self.assertEqual((by, value), (By.CSS_SELECTOR, 'input[name="username"]'))
            return field
        self.bot.driver.current_url = 'https://sso.unipus.cn/sso/login?service=x'
        self.bot.driver.find_element.side_effect = find_element
        self.bot.driver.execute_script.return_value = False
        self.assertIs(self.bot._wait_login_entry(timeout=5), field)

    def test_broken_login_page_is_reported_instead_of_its_form(self):
        self.bot.driver.current_url = 'https://sso.unipus.cn/sso/login?service=x'
        self.bot.driver.find_element.return_value = self._field()
        self.bot.driver.execute_script.side_effect = (
            lambda script, *args: script == app.AISolver._SSO_PAGE_BROKEN_JS)
        self.assertEqual(self.bot._wait_login_entry(timeout=5), 'broken')

    def test_native_alert_is_dismissed_and_reported_broken(self):
        self.bot.driver.current_url = 'https://uai.unipus.cn/sso/index.html'
        self.bot.driver.execute_script.side_effect = UnexpectedAlertPresentException(
            alert_text="TypeError: Cannot read properties of undefined (reading 'login')")
        self.assertEqual(self.bot._wait_login_entry(timeout=5), 'broken')
        self.bot.driver.switch_to.alert.dismiss.assert_called_once()
        self.assertIn('reading', self.bot._last_login_alert)

    def test_switches_back_to_password_tab_when_form_missing(self):
        field = self._field()
        switched = []

        def find_element(by, value):
            if switched and by == By.ID:
                return field
            raise NoSuchElementException(value)

        def execute_script(script, *args):
            if script == app.UCampusBot._SWITCH_PASSWORD_TAB_JS:
                switched.append(True)
                return True
            return False
        self.bot.driver.current_url = 'https://uai.unipus.cn/sso/index.html'
        self.bot.driver.find_element.side_effect = find_element
        self.bot.driver.execute_script.side_effect = execute_script
        with patch.object(app.UCampusBot, 'LOGIN_TAB_SWITCH_DELAY', 0), \
                patch.object(bot_mod, 'gui_log_queue'):
            self.assertIs(self.bot._wait_login_entry(timeout=5), field)
        self.assertEqual(switched, [True])

    def test_tab_switch_is_capped(self):
        calls = []
        self.bot.driver.current_url = 'https://uai.unipus.cn/sso/index.html'
        self.bot.driver.find_element.side_effect = NoSuchElementException('x')
        self.bot.driver.execute_script.side_effect = (
            lambda script, *args: calls.append(1) or True
            if script == app.UCampusBot._SWITCH_PASSWORD_TAB_JS else False)
        with patch.object(app.UCampusBot, 'LOGIN_TAB_SWITCH_DELAY', 0), \
                patch.object(bot_mod, 'gui_log_queue'):
            self.assertIsNone(self.bot._wait_login_entry(timeout=0.5))
        self.assertEqual(len(calls), app.UCampusBot.LOGIN_TAB_SWITCH_ATTEMPTS)


class LoginFlowTests(unittest.TestCase):
    """_login 在 SSO 过期、登录页损坏、降级到旧版 CAS 页时的恢复流程。"""
    LEGACY = 'https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome'

    def setUp(self):
        self.enterContext(patch('UnipusAI_Helper.time.sleep'))
        self.gui = self.enterContext(patch.object(bot_mod, 'gui_log_queue'))
        self.bot = _make_bot()
        self.bot.config = SimpleNamespace(username='student01', password='pw', url='')
        self.bot.driver = MagicMock()
        self.bot.driver.current_url = app.DEFAULT_LOGIN_URL
        for name in ('anti_anti_cheat', '_dismiss_login_notices', '_save_login_cookies'):
            self.enterContext(patch.object(app.UCampusBot, name))
        self.enterContext(patch.object(app.UCampusBot, '_restore_login_cookies', return_value=False))
        self.reset = self.enterContext(patch.object(app.UCampusBot, '_reset_login_state'))
        self.enterContext(patch.object(app.UCampusBot, 'LOGIN_RELOAD_MIN_INTERVAL', 0))

    def _gui_text(self):
        return '\n'.join(str(c.args[0]) for c in self.gui.put.call_args_list)

    def _submit_lands_on_home(self):
        def submit(element):
            self.bot.driver.current_url = 'https://ucloud.unipus.cn/home'
            return True
        return self.enterContext(patch.object(app.UCampusBot, '_submit_login_form', side_effect=submit))

    def test_discarded_sso_session_clears_browser_cookies_before_opening_login_page(self):
        order = []
        self.reset.side_effect = lambda: order.append('reset')
        self.bot.driver.get.side_effect = lambda url: order.append(('get', url))

        def restore(_self):
            _self._session_file_discarded = True
            return False
        field = MagicMock()
        self._submit_lands_on_home()
        with patch.object(app.UCampusBot, '_restore_login_cookies', restore), \
                patch.object(app.UCampusBot, '_wait_login_entry', return_value=field):
            self.assertTrue(self.bot._login())
        self.assertEqual(order, ['reset', ('get', app.DEFAULT_LOGIN_URL)])

    def test_missing_session_file_does_not_reset(self):
        field = MagicMock()
        self._submit_lands_on_home()
        with patch.object(app.UCampusBot, '_restore_login_cookies',
                          lambda _self: setattr(_self, '_session_file_discarded', False) or False), \
                patch.object(app.UCampusBot, '_wait_login_entry', return_value=field):
            self.assertTrue(self.bot._login())
        self.reset.assert_not_called()

    def test_broken_login_page_is_refreshed_then_form_is_submitted(self):
        field = MagicMock()
        submit = self._submit_lands_on_home()
        with patch.object(app.UCampusBot, '_wait_login_entry', side_effect=['broken', field]):
            self.assertTrue(self.bot._login())
        self.bot.driver.refresh.assert_called_once()
        submit.assert_called_once_with(field)
        self.assertIn('正在刷新重试（第 1 次）', self._gui_text())

    def test_error_page_is_reopened_instead_of_refreshed(self):
        field = MagicMock()
        self._submit_lands_on_home()
        self.bot.driver.get.side_effect = (
            lambda url: setattr(self.bot.driver, 'current_url', 'chrome-error://chromewebdata/'))
        with patch.object(app.UCampusBot, '_wait_login_entry', side_effect=[None, field]):
            self.assertTrue(self.bot._login())
        self.bot.driver.refresh.assert_not_called()
        self.assertEqual([c.args[0] for c in self.bot.driver.get.call_args_list],
                         [app.DEFAULT_LOGIN_URL, app.DEFAULT_LOGIN_URL])

    def test_falls_back_to_legacy_cas_page_and_submits_with_compatible_autofill(self):
        legacy_field = MagicMock()
        legacy_field.get_attribute.return_value = None  # 旧版页账号框没有 id
        scripts = []

        def execute_script(script, *args):
            if script == app.AISolver._SSO_AUTOFILL_JS:
                scripts.append(args)
                if len(scripts) == 1:
                    return 'waiting_button'
                self.bot.driver.current_url = 'https://ucloud.unipus.cn/home'
                return 'submitted'
            return None
        self.bot.driver.execute_script.side_effect = execute_script
        waits = MagicMock(side_effect=[None, 'broken', None, legacy_field])
        with patch.object(app.UCampusBot, '_wait_login_entry', waits), \
                patch.object(app.UCampusBot, '_fill_login_input') as fill:
            self.assertTrue(self.bot._login())
        self.assertEqual([c.args[0] for c in self.bot.driver.get.call_args_list],
                         [app.DEFAULT_LOGIN_URL, self.LEGACY])
        self.assertEqual(self.bot.driver.refresh.call_count, 2)
        self.assertEqual([c.kwargs['timeout'] for c in waits.call_args_list],
                         [12.0, 12.0, 12.0, 20.0])
        fill.assert_called_once_with(legacy_field, 'student01', '账号')
        self.assertEqual(scripts[-1], ('student01', 'pw'))
        self.assertIn('改用旧版 U校园 登录页', self._gui_text())
        self.assertIn('登录验证握手成功', self._gui_text())

    def test_custom_login_url_tries_default_entry_before_legacy_page(self):
        self.bot.config.url = 'https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fcourse'
        field = MagicMock()
        self._submit_lands_on_home()
        with patch.object(app.UCampusBot, '_wait_login_entry', side_effect=[None, None, None, field]):
            self.assertTrue(self.bot._login())
        self.assertEqual([c.args[0] for c in self.bot.driver.get.call_args_list],
                         [self.bot.config.url, app.DEFAULT_LOGIN_URL])
        self.assertIn('兼容登录入口', self._gui_text())

    def test_expired_session_on_login_page_is_reset_and_reopened(self):
        field = MagicMock()
        self._submit_lands_on_home()
        with patch.object(app.UCampusBot, '_wait_login_entry', side_effect=['expired', field]):
            self.assertTrue(self.bot._login())
        self.reset.assert_called_once()
        self.bot.driver.refresh.assert_not_called()

    def test_failure_logs_sanitized_page_diagnostics(self):
        self.bot.driver.current_url = self.LEGACY + '&ticket=ST-123-secret'

        def execute_script(script, *args):
            if script == app.UCampusBot._LOGIN_DIAGNOSTICS_JS:
                return {'title': '登录', 'readyState': 'complete', 'has_usso': 'undefined',
                        'has_jquery': 'undefined', 'inputs': 'text[name=username](hidden)',
                        'body_head': '业务要求需要二次密码验证'}
            return False
        self.bot.driver.execute_script.side_effect = execute_script
        with patch.object(app.UCampusBot, '_wait_login_entry', return_value=None), \
                patch.object(bot_mod, 'logger') as log:
            self.assertFalse(self.bot._login())
        # 已经在旧版页：刷新 2 次后没有新的备用入口可换。
        self.assertEqual(self.bot.driver.refresh.call_count, 2)
        diag_calls = [c for c in log.error.call_args_list if '页面现场' in str(c.args[0])]
        self.assertEqual(len(diag_calls), 1)
        diagnostics = diag_calls[0].args[1]
        self.assertEqual(diagnostics['url'], 'https://sso.unipus.cn/sso/login')
        self.assertEqual(diagnostics['readyState'], 'complete')
        self.assertIs(diagnostics['broken'], False)
        self.assertNotIn('ST-123', repr(diagnostics))
        self.assertNotIn('student01', repr(diagnostics))
        self.assertIn('登录页没有显示账号表单（sso.unipus.cn', self._gui_text())

    def test_unsubmitted_autofill_asks_for_manual_login(self):
        element = MagicMock()
        element.get_attribute.return_value = ''
        self.bot.driver.execute_script.side_effect = (
            lambda script, *args: 'no_form' if script == app.AISolver._SSO_AUTOFILL_JS else None)
        with patch.object(app.UCampusBot, '_fill_login_input'), \
                patch.object(app.UCampusBot, 'LOGIN_AUTOFILL_RETRY_SECONDS', 0):
            self.assertFalse(self.bot._submit_login_form(element))
        text = self._gui_text()
        self.assertIn('手动登录', text)
        self.assertNotIn('如果遇到验证码', text)

    def test_quickly_broken_pages_are_not_refreshed_back_to_back(self):
        field = MagicMock()
        self._submit_lands_on_home()
        waits = []
        with patch.object(app.UCampusBot, 'LOGIN_RELOAD_MIN_INTERVAL', 5.0), \
                patch.object(self.bot._shutdown_event, 'wait', side_effect=lambda t: waits.append(t) or False), \
                patch.object(app.UCampusBot, '_wait_login_entry', side_effect=['broken', field]):
            self.assertTrue(self.bot._login())
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 4.0)

    def test_stop_during_refresh_pause_aborts_login(self):
        self.bot._shutdown_event.wait = lambda t: self.bot._shutdown_event.set() or True
        with patch.object(app.UCampusBot, 'LOGIN_RELOAD_MIN_INTERVAL', 5.0), \
                patch.object(app.UCampusBot, '_wait_login_entry', return_value='broken'):
            self.assertFalse(self.bot._login())
        self.bot.driver.refresh.assert_not_called()
        self.assertNotIn('登录执行流阻断', self._gui_text())

    def test_legacy_cas_url_keeps_service(self):
        build = app.UCampusBot._legacy_cas_login_url
        self.assertEqual(build(app.DEFAULT_LOGIN_URL), self.LEGACY)
        self.assertEqual(build('https://ucloud.unipus.cn/home'), app.UCampusBot.LEGACY_CAS_LOGIN_URL)
        self.assertEqual(build('https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fa.cn%2Fx%3Fy%3D1'),
                         'https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fa.cn%2Fx%3Fy%3D1')


class LoginCookiePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.profile = self.enterContext(tempfile.TemporaryDirectory())
        self.bot = _make_bot()
        self.bot.driver = MagicMock()
        self.bot.driver._unipus_session_dir = self.profile
        self.path = os.path.join(self.profile, app.UCampusBot._LOGIN_COOKIE_FILE)

    def _all_cookies(self, jwt_value):
        return {'cookies': [
            {'name': 'TGC', 'value': 't', 'domain': 'sso.unipus.cn', 'path': '/cas', 'secure': True,
             'httpOnly': True, 'session': True},
            {'name': 'jwt', 'value': jwt_value, 'domain': '.unipus.cn', 'path': '/', 'secure': False,
             'httpOnly': False, 'session': True},
            {'name': 'other', 'value': 'x', 'domain': '.example.com', 'path': '/', 'session': True},
        ]}

    def test_session_cookies_round_trip_into_new_browser(self):
        self.bot.driver.execute_cdp_cmd.return_value = self._all_cookies(_jwt(time.time() + 3600))
        self.assertTrue(self.bot._save_login_cookies())
        with open(self.path, encoding='utf-8') as handle:
            names = [c['name'] for c in json.load(handle)['cookies']]
        self.assertEqual(names, ['TGC', 'jwt'])

        self.bot.driver.execute_cdp_cmd.reset_mock()
        self.assertTrue(self.bot._restore_login_cookies())
        command, params = self.bot.driver.execute_cdp_cmd.call_args.args
        self.assertEqual(command, 'Network.setCookies')
        tgc, jwt_cookie = params['cookies']
        self.assertEqual(tgc['url'], 'https://sso.unipus.cn/cas')
        self.assertNotIn('domain', tgc)
        self.assertEqual(jwt_cookie['domain'], '.unipus.cn')
        self.assertNotIn('expires', jwt_cookie)

    def test_expired_saved_session_is_discarded(self):
        self.bot.driver.execute_cdp_cmd.return_value = self._all_cookies(_jwt(time.time() - 10))
        self.bot._save_login_cookies()
        self.bot.driver.execute_cdp_cmd.reset_mock()
        self.assertFalse(self.bot._restore_login_cookies())
        self.assertFalse(os.path.exists(self.path))
        self.bot.driver.execute_cdp_cmd.assert_not_called()

    def _with_sso_expire(self, jwt_value, sso_expire):
        payload = self._all_cookies(jwt_value)
        payload['cookies'].append({'name': 'SSOExpireTime', 'value': str(int(sso_expire)),
                                   'domain': '.unipus.cn', 'path': '/', 'httpOnly': True, 'session': True})
        return payload

    def test_saved_session_with_expired_sso_is_discarded(self):
        # jwt 还有 2 天，但 SSO 登录态已过期：恢复后新版课程页会被踢回 SSO，应改用账号密码登录。
        self.bot.driver.execute_cdp_cmd.return_value = self._with_sso_expire(
            _jwt(time.time() + 86400), time.time() - 3600)
        self.bot._save_login_cookies()
        self.bot.driver.execute_cdp_cmd.reset_mock()
        with patch.object(bot_mod, 'gui_log_queue') as gui_log:
            self.assertFalse(self.bot._restore_login_cookies())
        self.assertFalse(os.path.exists(self.path))
        self.bot.driver.execute_cdp_cmd.assert_not_called()
        self.assertIn('SSO', gui_log.put.call_args.args[0])
        self.assertTrue(self.bot._session_file_discarded)

    def test_missing_session_file_is_not_marked_discarded(self):
        self.assertFalse(self.bot._restore_login_cookies())
        self.assertFalse(self.bot._session_file_discarded)

    def test_saved_session_with_live_sso_is_restored(self):
        self.bot.driver.execute_cdp_cmd.return_value = self._with_sso_expire(
            _jwt(time.time() + 86400), time.time() + 3600)
        self.bot._save_login_cookies()
        self.assertTrue(self.bot._restore_login_cookies())

    def test_sso_expire_cookie_parsing(self):
        expired = app.UCampusBot._sso_cookie_expired
        now = time.time()
        self.assertTrue(expired([{'name': 'SSOExpireTime', 'value': str(int(now - 10))}]))
        self.assertTrue(expired([{'name': 'SSOExpireTime', 'value': str(int((now - 10) * 1000))}]))
        self.assertTrue(expired([{'name': 'SSOExpireTime', 'value': str(int(now + 60))}]))  # 2 分钟余量
        self.assertFalse(expired([{'name': 'SSOExpireTime', 'value': str(int(now + 3600))}]))
        self.assertFalse(expired([{'name': 'SSOExpireTime', 'value': 'garbage'}]))
        self.assertFalse(expired([{'name': 'jwt', 'value': 'x'}]))
        self.assertFalse(expired(None))

    def test_live_sso_state_read_from_browser(self):
        self.bot.driver.execute_cdp_cmd.return_value = self._with_sso_expire('x', time.time() + 120)
        self.assertTrue(self.bot.sso_session_expired(leeway=300))
        self.assertFalse(self.bot.sso_session_expired(leeway=0))
        self.bot.driver.execute_cdp_cmd.side_effect = RuntimeError('gone')
        self.assertFalse(self.bot.sso_session_expired())

    def test_refresh_sso_login_resets_logs_in_and_returns_to_course(self):
        course = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/1'
        self.bot.driver.current_url = course
        calls = []
        with patch.object(app.UCampusBot, '_reset_login_state', lambda _self: calls.append('reset')), \
                patch.object(app.UCampusBot, '_login', lambda _self: calls.append('login') or True):
            self.assertTrue(self.bot.refresh_sso_login())
        self.assertEqual(calls, ['reset', 'login'])
        self.bot.driver.get.assert_called_once_with(course)

    def test_refresh_sso_login_failure_does_not_navigate(self):
        self.bot.driver.current_url = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/1'
        with patch.object(app.UCampusBot, '_reset_login_state', lambda _self: None), \
                patch.object(app.UCampusBot, '_login', lambda _self: False):
            self.assertFalse(self.bot.refresh_sso_login())
        self.bot.driver.get.assert_not_called()

    def test_temporary_profile_never_writes_cookies(self):
        self.bot.driver = MagicMock(spec=['execute_cdp_cmd'])
        self.assertFalse(self.bot._save_login_cookies())
        self.assertFalse(self.bot._restore_login_cookies())
        self.bot.driver.execute_cdp_cmd.assert_not_called()

    def test_reset_removes_saved_cookies(self):
        self.bot.driver.execute_cdp_cmd.return_value = self._all_cookies(_jwt(time.time() + 3600))
        self.bot._save_login_cookies()
        self.bot._reset_login_state()
        self.assertFalse(os.path.exists(self.path))

    def test_session_kicked_back_to_sso_is_not_alive(self):
        self.bot.driver.current_url = 'https://sso.unipus.cn/sso/login'
        self.assertFalse(self.bot._confirm_session_alive(timeout=1))

    def test_rendered_home_confirms_session(self):
        self.bot.driver.current_url = 'https://ucloud.unipus.cn/home'
        with patch.object(app.UCampusBot, '_home_ready', return_value=True):
            self.assertTrue(self.bot._confirm_session_alive(timeout=1))


class LoginNoticeTests(unittest.TestCase):
    def setUp(self):
        self.bot = _make_bot()
        self.bot.driver = MagicMock()

    def test_no_notice_returns_within_short_window(self):
        self.bot.driver.find_elements.return_value = []
        started = time.monotonic()
        self.assertEqual(self.bot._dismiss_login_notices(initial_wait=0.3), 0)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_visible_notices_are_clicked_once_each(self):
        notice = MagicMock()
        notice.is_displayed.return_value = True
        self.bot.driver.find_elements.return_value = [notice]
        with patch('UnipusAI_Helper.time.sleep'):
            self.assertEqual(self.bot._dismiss_login_notices(initial_wait=0.3, settle=0.1), 2)
        self.assertEqual(notice.click.call_count, 2)


if __name__ == '__main__':
    unittest.main()
