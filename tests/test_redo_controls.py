import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from UnipusAI_Helper import AISolver


class RedoOutcomeTests(unittest.TestCase):
    def test_only_confirmed_platform_restriction_marks_redo_unavailable(self):
        for result in (True, False, None):
            with self.subTest(result=result):
                solver = object.__new__(AISolver)
                solver._redo_current_attempt = True
                solver._redo_prepared_for_attempt = False
                solver._redo_original_score = 20
                solver._last_tab_outcome = ''
                solver._score_is_abnormal = Mock(return_value=True)
                solver._is_publish_page = Mock(return_value=False)
                solver.REDO_ENTRY_WAIT_SECONDS = 0
                solver._prepare_completed_task_redo = Mock(return_value=result)

                self.assertIs(solver._prepare_selected_low_score_redo('Quiz'), result is True)
                self.assertIs(solver._redo_prepared_for_attempt, result is True)
                self.assertEqual(solver._last_tab_outcome == 'redo_unavailable', result is False)
                if result is None:
                    solver._prepare_completed_task_redo = Mock(return_value=result)
                    self.assertFalse(solver._prepare_selected_low_score_redo('Quiz'))
                    self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')

    def _low_score_solver(self):
        solver = object.__new__(AISolver)
        solver._redo_current_attempt = True
        solver._redo_prepared_for_attempt = False
        solver._redo_original_score = 0
        solver._last_tab_outcome = ''
        solver._score_is_abnormal = Mock(return_value=True)
        solver.stop_requested = threading.Event()
        solver.REDO_ENTRY_POLL_SECONDS = 0.01
        return solver

    def test_publish_page_defers_redo_lookup_to_frame_scoped_flow(self):
        solver = self._low_score_solver()
        solver._is_publish_page = Mock(return_value=True)
        solver._prepare_completed_task_redo = Mock(return_value=None)

        self.assertTrue(solver._prepare_selected_low_score_redo('Viewing and synthesizing'))
        solver._prepare_completed_task_redo.assert_not_called()
        self.assertFalse(solver._redo_prepared_for_attempt)
        self.assertEqual(solver._last_tab_outcome, '')

    def test_publish_frame_detected_after_slow_load_still_defers(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 2
        solver._is_publish_page = Mock(side_effect=[False, False, True])
        solver._prepare_completed_task_redo = Mock(return_value=None)

        self.assertTrue(solver._prepare_selected_low_score_redo('Quiz'))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 2)
        self.assertFalse(solver._redo_prepared_for_attempt)

    def test_redo_button_rendered_late_is_found_by_polling(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 2
        solver._is_publish_page = Mock(return_value=False)
        solver._prepare_completed_task_redo = Mock(side_effect=[None, None, True])

        self.assertTrue(solver._prepare_selected_low_score_redo('Quiz'))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 3)
        self.assertTrue(solver._redo_prepared_for_attempt)

    def test_missing_redo_entry_times_out_as_unconfirmed(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 0.05
        solver._is_publish_page = Mock(return_value=False)
        solver._prepare_completed_task_redo = Mock(return_value=None)

        self.assertFalse(solver._prepare_selected_low_score_redo('Quiz'))
        self.assertGreater(solver._prepare_completed_task_redo.call_count, 1)
        self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')

    def test_stop_request_ends_redo_polling(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 5
        solver.stop_requested.set()
        solver._is_publish_page = Mock(return_value=False)
        solver._prepare_completed_task_redo = Mock(return_value=None)

        self.assertFalse(solver._prepare_selected_low_score_redo('Quiz'))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)

    def test_unconfirmed_redo_entry_reports_last_page_controls(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 0.02
        solver._is_publish_page = Mock(return_value=False)

        def scan(*_args, **_kwargs):
            solver._last_redo_entry_diag = {
                'url': 'https://ucontent.unipus.cn/pc.html', 'iframes': 0, 'matched': 0,
                'controls': ['button.submit-btn:"答案"', 'div.btn-next:"下一页"']}
            return None

        solver._prepare_completed_task_redo = Mock(side_effect=scan)
        with patch('unipus_helper.solver.task_flow.logger') as log, patch('builtins.print') as out:
            self.assertFalse(solver._prepare_selected_low_score_redo('Country profile'))
        logged = ' '.join(str(arg) for arg in log.warning.call_args.args)
        self.assertIn('pc.html', logged)
        self.assertIn('button.submit-btn:"答案"', logged)
        self.assertTrue(any('重做入口诊断' in str(call.args[0]) for call in out.call_args_list))

    def test_redo_entry_script_regexes_use_single_backslashes(self):
        # 原始字符串里写成 \\s 时，浏览器拿到的正则会去匹配“反斜杠+s”，空白处理全部失效。
        self.assertNotIn(r'\\s', AISolver.REDO_ENTRY_JS)
        self.assertIn(r'/\s+/g', AISolver.REDO_ENTRY_JS)


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class RedoControlsBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-redo-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--disable-background-networking')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def check_controls(self, controls, *, expected, clicked=None, scope=None):
        html = '''<!doctype html><meta charset="utf-8">
        <script>
        window.clicked = [];
        document.addEventListener('click', event => window.clicked.push(event.target.id));
        </script>''' + re.sub(r'[^\x00-\x7f]', lambda match: f'&#{ord(match.group() )};', controls)
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        solver.stop_requested = threading.Event()
        solver._should_stop = lambda: False
        solver._retry_hint = ''
        roots = [self.driver.find_element(By.ID, scope)] if scope else None

        def short_wait(driver, timeout, *args, **kwargs):
            kwargs['poll_frequency'] = 0.05
            return WebDriverWait(driver, min(timeout, 0.4), *args, **kwargs)

        with patch('UnipusAI_Helper.WebDriverWait', side_effect=short_wait):
            self.assertIs(solver._prepare_completed_task_redo(roots=roots), expected)
        self.assertEqual(self.driver.execute_script('return window.clicked;'),
                         [clicked] if clicked else [])
        return solver

    def test_explicit_resubmission_labels_are_recognized(self):
        for label in ('重新提交', '再次提交', '重新作答'):
            with self.subTest(label=label):
                self.check_controls(f'<button id="redo">{label}</button>', expected=True, clicked='redo')

    def test_non_native_platform_submit_control_is_recognized(self):
        self.check_controls('<div id="redo" data-ipublish-event-type="question-submit">重新作答</div>',
                            expected=True, clicked='redo')

    def test_ordinary_submit_and_nested_other_scope_are_not_mistaken_for_redo(self):
        self.check_controls('''<section id="task"><button id="submit">提交</button></section>
                            <section><button id="other">重新作答</button></section>''',
                            expected=None, scope='task')

    def test_missing_hidden_disabled_and_ambiguous_controls_are_unconfirmed(self):
        for controls in (
            '<button id="submit">提交</button>',
            '<div style="visibility:hidden"><button id="redo">重新提交</button></div>',
            '<fieldset disabled><button id="redo">再次提交</button></fieldset>',
            '<div aria-disabled="true"><div role="button" id="redo">重新作答</div></div>',
            '<button id="redo">重新提交</button><button id="another">再次作答</button>',
        ):
            with self.subTest(controls=controls):
                self.check_controls(controls, expected=None)

    def test_spaced_two_character_labels_are_recognized(self):
        self.check_controls('<button id="redo" class="ant-btn"><span id="redo-text">重 做</span></button>',
                            expected=True, clicked='redo')
        self.check_controls('<button id="redo">重 新 作 答</button>', expected=True, clicked='redo')

    def test_legacy_div_button_class_is_recognized(self):
        self.check_controls('<div class="btns-submit"><div class="redo-btn" id="redo">重新作答</div></div>',
                            expected=True, clicked='redo')

    def test_unconfirmed_scan_collects_visible_controls(self):
        solver = self.check_controls('<button class="submit-btn">答 案</button><a class="btn-next">下一页</a>',
                                     expected=None)
        diag = solver._last_redo_entry_diag
        self.assertEqual(diag['matched'], 0)
        self.assertTrue(any('submit-btn' in item and '答 案' in item for item in diag['controls']))
        self.assertTrue(any('下一页' in item for item in diag['controls']))

    def test_explicit_restriction_marks_redo_unavailable(self):
        self.check_controls('<p>该任务不可重做</p>', expected=False)

    def test_missing_resubmission_control_is_unconfirmed(self):
        self.check_controls('<p>最终得分：20</p><button>提交</button>', expected=None)


if __name__ == '__main__':
    unittest.main()
