"""最小化浏览器截图卡死 chromedriver 的回归测试：截图超时不再二次阻塞、填答不再吞掉超时、弹窗监控不再刷屏。"""
import base64
import contextlib
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from selenium.common.exceptions import (
    ElementClickInterceptedException, InvalidSessionIdException, JavascriptException,
)
from urllib3.exceptions import ReadTimeoutError

import UnipusAI_Helper  # noqa: F401  先加载主模块，保证子模块导入顺序与运行时一致
from unipus_helper import web_helper
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.solver import media
from unipus_helper.solver.media import MediaMixin
from unipus_helper.ucampus_bot import PopupWatcher
from unipus_helper.web_helper import WebDriverHelper


def read_timeout():
    return ReadTimeoutError(None, None, "Read timed out. (read timeout=120)")


class ErrorClassificationTests(unittest.TestCase):
    def test_timeout_and_fatal_errors_are_unrecoverable(self):
        self.assertTrue(web_helper.is_driver_timeout_error(read_timeout()))
        self.assertTrue(web_helper.is_driver_timeout_error(
            RuntimeError("HTTPConnectionPool(host='localhost', port=54049): Read timed out.")))
        self.assertTrue(web_helper.is_fatal_driver_error(InvalidSessionIdException("invalid session id")))
        self.assertTrue(web_helper.is_fatal_driver_error(ConnectionRefusedError()))
        self.assertTrue(web_helper.is_driver_unrecoverable_error(read_timeout()))

    def test_ordinary_dom_errors_are_recoverable(self):
        for exc in (ElementClickInterceptedException("intercepted"), JavascriptException("js"),
                    ValueError("bad")):
            self.assertFalse(web_helper.is_driver_unrecoverable_error(exc), exc)


class FakeSolver(MediaMixin):
    def __init__(self, driver):
        self.driver = driver
        self.config = SimpleNamespace(screenshot=True)


def screenshot_questions():
    return [SimpleNamespace(visual_context=None, element=MagicMock(), options=[])]


class QuestionScreenshotTests(unittest.TestCase):
    def setUp(self):
        self.driver = MagicMock()
        self.driver.execute_script.side_effect = [[1200, 800], False, {'x': 0, 'y': 0, 'w': 500, 'h': 300}]
        self.cdp_calls = []
        self.capture_effect = lambda: {'data': base64.b64encode(b'png-bytes').decode()}
        self.driver.execute_cdp_cmd.side_effect = self._cdp
        self.guard_entries = []
        sleep_patch = patch.object(media.time, 'sleep')
        guard_patch = patch.object(media.window_guard, 'allow_capture', side_effect=self._guard)
        sleep_patch.start()
        guard_patch.start()
        self.addCleanup(sleep_patch.stop)
        self.addCleanup(guard_patch.stop)

    @contextlib.contextmanager
    def _guard(self, driver):
        self.guard_entries.append('enter')
        try:
            yield
        finally:
            self.guard_entries.append('exit')

    def _cdp(self, cmd, params):
        self.cdp_calls.append(cmd)
        if cmd == 'Page.captureScreenshot':
            return self.capture_effect()
        return {}

    def test_success_runs_inside_capture_guard_and_restores_viewport(self):
        shot = FakeSolver(self.driver)._question_screenshot(screenshot_questions())
        self.assertEqual(shot, b'png-bytes')
        self.assertEqual(self.guard_entries, ['enter', 'exit'])
        self.assertEqual(self.cdp_calls[-1], 'Emulation.clearDeviceMetricsOverride')

    def test_read_timeout_is_raised_without_second_blocking_command(self):
        def hang():
            raise read_timeout()
        self.capture_effect = hang
        with self.assertRaises(ReadTimeoutError):
            FakeSolver(self.driver)._question_screenshot(screenshot_questions())
        self.assertNotIn('Emulation.clearDeviceMetricsOverride', self.cdp_calls)
        self.assertEqual(self.guard_entries, ['enter', 'exit'])

    def test_ordinary_failure_still_restores_viewport_and_returns_none(self):
        def broken():
            raise JavascriptException("clip area invalid")
        self.capture_effect = broken
        self.assertIsNone(FakeSolver(self.driver)._question_screenshot(screenshot_questions()))
        self.assertEqual(self.cdp_calls[-1], 'Emulation.clearDeviceMetricsOverride')

    def test_popup_watcher_is_paused_during_capture(self):
        watcher = PopupWatcher(self.driver)
        self.driver._unipus_popup_watcher = watcher
        seen = []

        def capture():
            seen.append(watcher.is_paused())
            return {'data': ''}
        self.capture_effect = capture
        FakeSolver(self.driver)._question_screenshot(screenshot_questions())
        self.assertEqual(seen, [True])
        self.assertFalse(watcher.is_paused())

    def test_capture_command_uses_shorter_http_timeout(self):
        config = SimpleNamespace(timeout=120)
        self.driver.command_executor._client_config = config
        seen = []

        def capture():
            seen.append(config.timeout)
            return {'data': ''}
        self.capture_effect = capture
        FakeSolver(self.driver)._question_screenshot(screenshot_questions())
        self.assertEqual(seen, [media.SCREENSHOT_COMMAND_TIMEOUT])
        self.assertEqual(config.timeout, 120)

    def test_mock_driver_without_watcher_is_a_no_op(self):
        with web_helper.pause_popup_watcher(MagicMock()):
            pass


class DriverHelperTimeoutTests(unittest.TestCase):
    def setUp(self):
        sleep_patch = patch.object(web_helper.time, 'sleep')
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def test_ensure_focused_raises_read_timeout_immediately(self):
        driver, element = MagicMock(), MagicMock()
        driver.execute_script.side_effect = read_timeout()
        with self.assertRaises(ReadTimeoutError):
            WebDriverHelper.ensure_focused(driver, element)
        self.assertEqual(driver.execute_script.call_count, 1)
        element.click.assert_not_called()

    def test_ensure_focused_raises_invalid_session_from_click(self):
        driver, element = MagicMock(), MagicMock()
        driver.execute_script.side_effect = [None, False]
        element.click.side_effect = InvalidSessionIdException("invalid session id")
        with self.assertRaises(InvalidSessionIdException):
            WebDriverHelper.ensure_focused(driver, element)
        self.assertEqual(element.click.call_count, 1)

    def test_ensure_focused_still_falls_back_on_intercepted_click(self):
        driver, element = MagicMock(), MagicMock()
        driver.execute_script.side_effect = [None, False, True]
        element.click.side_effect = ElementClickInterceptedException("intercepted")
        with patch.object(web_helper, 'ActionChains') as chains:
            self.assertTrue(WebDriverHelper.ensure_focused(driver, element))
        chains.return_value.move_to_element.return_value.click.return_value.perform.assert_called_once()

    def test_clear_input_verified_raises_read_timeout_immediately(self):
        element = MagicMock()
        element.clear.side_effect = read_timeout()
        with self.assertRaises(ReadTimeoutError):
            WebDriverHelper.clear_input_verified(MagicMock(), element)
        element.get_attribute.assert_not_called()

    def test_simulate_typing_raises_instead_of_hanging(self):
        driver = MagicMock()
        driver.execute_script.side_effect = read_timeout()
        with self.assertRaises(ReadTimeoutError):
            WebDriverHelper.simulate_typing(driver, MagicMock(), "Kazakh, Russian")
        self.assertEqual(driver.execute_script.call_count, 1)

    def test_safe_click_raises_without_retrying(self):
        driver, element = MagicMock(), MagicMock()
        element.click.side_effect = read_timeout()
        with self.assertRaises(ReadTimeoutError):
            WebDriverHelper.safe_click(driver, element)
        self.assertEqual(element.click.call_count, 1)
        self.assertEqual(driver.execute_script.call_count, 1)

    def test_safe_click_still_uses_js_click_when_intercepted(self):
        driver, element = MagicMock(), MagicMock()
        element.click.side_effect = ElementClickInterceptedException("intercepted")
        self.assertTrue(WebDriverHelper.safe_click(driver, element))
        self.assertEqual(driver.execute_script.call_count, 2)

    def test_fill_text_input_verified_raises_read_timeout(self):
        executor = AnswerExecutor(MagicMock(), stop_requested=threading.Event())
        inp = MagicMock()
        inp.get_attribute.side_effect = read_timeout()
        with patch.object(WebDriverHelper, 'simulate_typing'), \
                patch('unipus_helper.answer_executor.time.sleep'):
            with self.assertRaises(ReadTimeoutError):
                executor._fill_text_input_verified(inp, "Kazakh, Russian")
        self.assertEqual(inp.get_attribute.call_count, 1)


class PopupWatcherTimeoutTests(unittest.TestCase):
    def _watcher(self, effects):
        watcher = PopupWatcher(MagicMock())
        watcher.TIMEOUT_BACKOFF = 0
        watcher.POLL_INTERVAL = 0
        watcher._stop_event.wait = lambda timeout=None: watcher._stop_event.is_set()
        watcher._click_known_buttons = MagicMock(side_effect=effects)
        return watcher

    def test_stops_after_consecutive_timeouts_without_failure_print(self):
        watcher = self._watcher([read_timeout(), read_timeout(), None])
        with patch('builtins.print') as fake_print, \
                patch('unipus_helper.ucampus_bot.logger') as fake_logger:
            watcher.run()
        self.assertEqual(watcher._click_known_buttons.call_count, 2)
        fake_print.assert_not_called()
        self.assertIn('已自动停止', fake_logger.warning.call_args_list[-1].args[0])

    def test_success_resets_timeout_counter(self):
        watcher = self._watcher([read_timeout(), None, read_timeout(), read_timeout()])
        with patch('unipus_helper.ucampus_bot.logger'):
            watcher.run()
        self.assertEqual(watcher._click_known_buttons.call_count, 4)

    def test_unknown_error_message_is_not_truncated(self):
        message = "HTTPConnectionPool(host='localhost', port=54049): unexpected failure detail"
        watcher = self._watcher(None)
        watcher._click_known_buttons.side_effect = self._then_stop(watcher, RuntimeError(message))
        with patch('builtins.print') as fake_print, patch('unipus_helper.ucampus_bot.logger'):
            watcher.run()
        printed = fake_print.call_args.args[0]
        self.assertIn('RuntimeError', printed)
        self.assertIn('unexpected failure detail', printed)

    @staticmethod
    def _then_stop(watcher, first_error):
        calls = []

        def effect():
            calls.append(1)
            if len(calls) == 1:
                raise first_error
            watcher.stop()
        return effect

    def test_paused_watcher_does_not_poll(self):
        watcher = self._watcher([None])
        waits = []

        def wait(timeout=None):
            waits.append(timeout)
            watcher.stop()
            return True
        watcher._stop_event.wait = wait
        with watcher.paused():
            with watcher.paused():
                self.assertTrue(watcher.is_paused())
            self.assertTrue(watcher.is_paused())
            watcher.run()
        self.assertFalse(watcher.is_paused())
        watcher._click_known_buttons.assert_not_called()
        self.assertEqual(waits, [watcher.PAUSE_POLL_INTERVAL])


if __name__ == '__main__':
    unittest.main()
