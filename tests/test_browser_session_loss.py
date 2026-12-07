import contextlib
import io
import threading
import unittest
from unittest.mock import MagicMock, call, patch

from selenium.common.exceptions import InvalidSessionIdException, StaleElementReferenceException

import UnipusAI_Helper as app
from unipus_helper.workbench_controller import WorkbenchController


class PublishBrowserSessionTests(unittest.TestCase):
    def setUp(self):
        self.driver = MagicMock()
        self.field = MagicMock()
        self.field.get_attribute.return_value = ''
        self.executor = app.PublishAnswerExecutor(self.driver)
        self.captured = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.captured))
        self.enterContext(patch('UnipusAI_Helper.time.sleep'))

    def test_input_mismatch_remains_an_ordinary_failure_after_two_attempts(self):
        self.assertFalse(self.executor._fill_required_inputs([self.field], ['sample']))
        self.assertEqual(self.field.send_keys.call_args_list.count(call('sample')), 2)
        self.assertIn('输入框回读值与预期不一致', self.captured.getvalue())
        self.assertNotIn('会话失效', self.captured.getvalue())

    def test_stale_field_is_not_misclassified_as_session_loss(self):
        self.field.send_keys.side_effect = StaleElementReferenceException('element replaced')
        self.assertFalse(self.executor._fill_required_inputs([self.field], ['sample']))
        self.assertEqual(self.field.send_keys.call_count, 2)
        self.assertIn('StaleElementReferenceException', self.captured.getvalue())

    def test_stale_field_during_value_verification_is_not_a_value_mismatch(self):
        self.field.get_attribute.side_effect = ['', StaleElementReferenceException('element replaced'),
                                                '', StaleElementReferenceException('element replaced')]
        self.assertFalse(self.executor._fill_required_inputs([self.field], ['sample']))
        self.assertIn('StaleElementReferenceException', self.captured.getvalue())
        self.assertNotIn('输入框回读值与预期不一致', self.captured.getvalue())

    def test_session_loss_during_input_is_not_retried(self):
        self.field.send_keys.side_effect = InvalidSessionIdException('session deleted')
        with self.assertRaises(InvalidSessionIdException):
            self.executor._fill_required_inputs([self.field], ['sample'])
        self.field.send_keys.assert_called_once_with(app.Keys.CONTROL, 'a')
        self.assertNotIn('写入后校验失败', self.captured.getvalue())

    def test_session_loss_during_value_verification_stops_later_fields(self):
        self.field.get_attribute.side_effect = ['', InvalidSessionIdException('session deleted')]
        next_field = MagicMock()
        with self.assertRaises(InvalidSessionIdException):
            self.executor._fill_required_inputs([self.field, next_field], ['first', 'second'])
        self.assertEqual(self.field.get_attribute.call_count, 2)
        next_field.send_keys.assert_not_called()
        self.assertNotIn('输入框回读值与预期不一致', self.captured.getvalue())

    def test_no_browser_cleanup_command_is_sent_to_a_dead_session(self):
        with patch.object(app.PublishFrameContext, 'enter', return_value=True), \
                patch.object(app.PublishPlayer, 'reset') as reset:
            with self.assertRaises(InvalidSessionIdException):
                with app.PublishFrameContext(self.driver):
                    raise InvalidSessionIdException('session deleted')
        reset.assert_not_called()

    def test_workbench_leaves_failed_and_remaining_tasks_selected_until_reconnected(self):
        solver = MagicMock(spec=app.AISolver)
        solver._should_stop.return_value = False
        solver.ai_client = MagicMock()
        solver.processed_hashes = set()
        solver.process_selected_tabs.side_effect = lambda *args, **kwargs: (
            app.AISolver.process_selected_tabs(solver, *args, **kwargs)
        )
        self.field.get_attribute.side_effect = ['', InvalidSessionIdException('session deleted')]
        solver._process_selected_tab.side_effect = lambda *_args: self.executor._fill_required_inputs(
            [self.field], ['sample'])

        controller = object.__new__(WorkbenchController)
        controller._tasks = [
            {'id': 'first', 'l1_title': 'first', '_directory_url': 'directory', 'status': 'todo'},
            {'id': 'second', 'l1_title': 'second', 'status': 'todo'},
        ]
        controller._selected = {'first', 'second'}
        controller._completed = 0
        controller._closed = threading.Event()
        controller._stop_requested = threading.Event()
        controller._lock = threading.RLock()
        controller._operation = 'run'
        controller._add_log = MagicMock()
        controller._redact = str
        controller.logger = None
        controller.solver = solver

        with self.assertLogs(app.logger, level='ERROR'):
            controller._run_operation('run')

        self.assertEqual(solver._process_selected_tab.call_count, 1)
        solver._ensure_active_window.assert_not_called()
        solver._release_transcriber.assert_called_once_with()
        self.assertEqual(controller._selected, {'first', 'second'})
        self.assertEqual([task['status'] for task in controller._tasks], ['todo', 'todo'])
        self.assertEqual(controller._completed, 0)
        self.assertEqual(controller._status, '需要检查')
        self.assertIn('核对页面进度', controller._error)
        self.assertNotIn('全部 2 个任务处理完毕', self.captured.getvalue())


if __name__ == '__main__':
    unittest.main()
