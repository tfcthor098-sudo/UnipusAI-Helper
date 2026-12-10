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

from selenium.common.exceptions import NoSuchDriverException, SessionNotCreatedException

import UnipusAI_Helper as app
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
        self.enterContext(patch.object(app, 'ensure_writable_temp_dir', return_value=''))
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
        self.enterContext(patch.object(app, 'BASE_DIR', self.program))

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
                patch.object(app, 'ensure_writable_temp_dir', return_value=''), \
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
                patch.object(app, 'driver_api', return_value=(lambda: options, fake_driver_cls, MagicMock())), \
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
        with patch.object(app, 'gui_log_queue') as gui_log:
            self.assertFalse(self.bot._restore_login_cookies())
        self.assertFalse(os.path.exists(self.path))
        self.bot.driver.execute_cdp_cmd.assert_not_called()
        self.assertIn('SSO', gui_log.put.call_args.args[0])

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
