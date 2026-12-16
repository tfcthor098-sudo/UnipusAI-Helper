import contextlib
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.common.exceptions import InvalidSessionIdException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from UnipusAI_Helper import AISolver
from unipus_helper.solver.task_flow import _is_explorationpc_root_route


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

    DIRECT_READY = {'ready': True, 'submitFound': True, 'submitText': '提交', 'editableCount': 3,
                    'hasCourseButtons': True, 'hasTipDetail': True, 'hasQuestionShell': True}

    def test_direct_editable_old_player_page_marks_redo_prepared_without_clicking_redo(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 2
        solver.driver = Mock()
        solver.driver.execute_script.return_value = dict(self.DIRECT_READY)
        solver._is_currently_on_sso = Mock(return_value=False)
        solver._is_publish_page = Mock(return_value=False)

        def scan(*_args, **_kwargs):
            solver._last_redo_entry_diag = {'url': 'pc.html', 'iframes': 1, 'matched': 0, 'controls': []}
            return None

        solver._prepare_completed_task_redo = Mock(side_effect=scan)
        with patch('builtins.print') as out:
            self.assertTrue(solver._prepare_selected_low_score_redo('Exercise'))
        self.assertTrue(solver._redo_prepared_for_attempt)
        self.assertEqual(solver._last_tab_outcome, '')
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)
        solver.driver.execute_script.assert_called_once_with(AISolver.DIRECT_REDO_READY_JS)
        self.assertTrue(any('无需点击重做按钮' in str(call.args[0]) for call in out.call_args_list))
        # 已放行后，页面流程再次调用时直接跳过，不重复扫描
        self.assertTrue(solver._prepare_selected_low_score_redo('Exercise'))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)

    def test_explicit_restriction_takes_precedence_over_direct_editable_check(self):
        solver = self._low_score_solver()
        solver.driver = Mock()
        solver.driver.execute_script.return_value = dict(self.DIRECT_READY)
        solver._is_currently_on_sso = Mock(return_value=False)
        solver._is_publish_page = Mock(return_value=False)
        solver._prepare_completed_task_redo = Mock(return_value=False)

        self.assertFalse(solver._prepare_selected_low_score_redo('Exercise'))
        self.assertEqual(solver._last_tab_outcome, 'redo_unavailable')
        solver.driver.execute_script.assert_not_called()

    def test_ambiguous_multiple_redo_buttons_not_treated_as_direct_editable(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 0.05
        solver.driver = Mock()
        solver.driver.execute_script.return_value = dict(self.DIRECT_READY)
        solver._is_currently_on_sso = Mock(return_value=False)
        solver._is_publish_page = Mock(return_value=False)

        def scan(*_args, **_kwargs):
            solver._last_redo_entry_diag = {'url': 'pc.html', 'iframes': 0, 'matched': 2, 'controls': []}
            return None

        solver._prepare_completed_task_redo = Mock(side_effect=scan)
        with patch('builtins.print'), patch('unipus_helper.solver.task_flow.logger'):
            self.assertFalse(solver._prepare_selected_low_score_redo('Exercise'))
        self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')
        solver.driver.execute_script.assert_not_called()

    def test_non_dict_or_not_ready_direct_check_still_times_out_with_diagnostics(self):
        for script_result in (Mock(), None, {'ready': 'yes'},
                              {'ready': False, 'submitFound': True, 'editableCount': 0,
                               'hasQuestionShell': True, 'hasTipDetail': True}):
            with self.subTest(script_result=script_result):
                solver = self._low_score_solver()
                solver.REDO_ENTRY_WAIT_SECONDS = 0.03
                solver.driver = Mock()
                solver.driver.execute_script.return_value = script_result
                solver._is_currently_on_sso = Mock(return_value=False)
                solver._is_publish_page = Mock(return_value=False)

                def scan(*_args, solver=solver, **_kwargs):
                    solver._last_redo_entry_diag = {'url': 'pc.html', 'iframes': 1, 'matched': 0,
                                                    'controls': ['a.btn:"提 交"']}
                    return None

                solver._prepare_completed_task_redo = Mock(side_effect=scan)
                with patch('unipus_helper.solver.task_flow.logger') as log, patch('builtins.print'):
                    self.assertFalse(solver._prepare_selected_low_score_redo('Exercise'))
                self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')
                self.assertFalse(solver._redo_prepared_for_attempt)
                logged = ' '.join(str(arg) for arg in log.warning.call_args.args)
                self.assertIn('a.btn:"提 交"', logged)
                self.assertEqual('direct=submit:True/editable:0' in logged,
                                 isinstance(script_result, dict) and script_result['ready'] is False)

    def test_unconfirmed_diagnostics_report_video_count_after_editable(self):
        solver = self._low_score_solver()
        solver.REDO_ENTRY_WAIT_SECONDS = 0.03
        solver.driver = Mock()
        solver.driver.execute_script.return_value = {
            'ready': False, 'submitFound': True, 'editableCount': 0, 'videoCount': 1,
            'hasQuestionShell': True, 'hasTipDetail': True}
        solver._is_currently_on_sso = Mock(return_value=False)
        solver._is_publish_page = Mock(return_value=False)

        def scan(*_args, **_kwargs):
            solver._last_redo_entry_diag = {'url': 'pc.html', 'iframes': 1, 'matched': 0, 'controls': []}
            return None

        solver._prepare_completed_task_redo = Mock(side_effect=scan)
        with patch('unipus_helper.solver.task_flow.logger') as log, patch('builtins.print'):
            self.assertFalse(solver._prepare_selected_low_score_redo('Critical thinking skill'))
        logged = ' '.join(str(arg) for arg in log.warning.call_args.args)
        self.assertIn('direct=submit:True/editable:0/video:1/shell:True/tip:True', logged)

    def test_unconfirmed_diagnostics_append_page_state_after_direct(self):
        solver = object.__new__(AISolver)
        solver._last_redo_entry_diag = {
            'url': ROOT_URL, 'iframes': 1, 'matched': 0, 'controls': ['a.ant-breadcrumb-link:"课程"'],
            'direct': {'submitFound': False, 'editableCount': 0, 'videoCount': 0,
                       'hasQuestionShell': True, 'hasTipDetail': False},
            'readyState': 'complete', 'spinning': True, 'bodyHead': '  加载中\n请稍候 ' + 'x' * 120}
        with patch('unipus_helper.solver.task_flow.logger') as log, patch('builtins.print'):
            solver._report_redo_entry_unconfirmed()
        logged = ' '.join(str(arg) for arg in log.warning.call_args.args)
        self.assertIn('direct=submit:False/editable:0/video:0/shell:True/tip:False state=complete/spin=True '
                      'body="加载中 请稍候 x', logged)
        self.assertNotIn('x' * 80, logged)  # bodyHead 截到 80 字
        # 旧诊断（没有这几个字段）不追加任何内容
        solver._last_redo_entry_diag = {'url': 'pc.html', 'iframes': 1, 'matched': 0, 'controls': []}
        with patch('unipus_helper.solver.task_flow.logger') as log, patch('builtins.print'):
            solver._report_redo_entry_unconfirmed()
        logged = ' '.join(str(arg) for arg in log.warning.call_args.args)
        self.assertNotIn('state=', logged)
        self.assertNotIn('body=', logged)

    def test_video_page_submit_button_check_is_false_without_driver_or_on_script_error(self):
        solver = object.__new__(AISolver)
        self.assertIs(solver._has_video_page_submit_button(), False)
        solver.driver = Mock()
        for result in (None, Mock(), {'ready': False}, {'ready': True, 'submitFound': 'yes'},
                       {'ready': False, 'submitFound': False}):
            with self.subTest(result=result):
                solver.driver.execute_script.return_value = result
                self.assertIs(solver._has_video_page_submit_button(), False)
        solver.driver.execute_script.return_value = {'ready': False, 'submitFound': True}
        self.assertIs(solver._has_video_page_submit_button(), True)
        solver.driver.execute_script.assert_called_with(AISolver.DIRECT_REDO_READY_JS)
        solver.driver.execute_script.side_effect = RuntimeError('boom')
        self.assertIs(solver._has_video_page_submit_button(), False)
        # 超时/断连不能吞掉，交给上层熔断
        solver.driver.execute_script.side_effect = InvalidSessionIdException('session deleted')
        with self.assertRaises(InvalidSessionIdException):
            solver._has_video_page_submit_button()

    def test_direct_check_without_driver_or_with_script_error_returns_none(self):
        solver = object.__new__(AISolver)
        self.assertIsNone(solver._check_direct_editable_redo_page())
        solver.driver = Mock()
        solver.driver.execute_script.side_effect = RuntimeError('boom')
        self.assertIsNone(solver._check_direct_editable_redo_page())

    def test_direct_redo_ready_script_regexes_use_single_backslashes(self):
        self.assertNotIn(r'\\s', AISolver.DIRECT_REDO_READY_JS)
        self.assertNotIn(r'\\b', AISolver.DIRECT_REDO_READY_JS)
        self.assertIn(r'/\s+/g', AISolver.DIRECT_REDO_READY_JS)
        # 只读脚本：绝不点击任何控件
        self.assertNotIn('.click(', AISolver.DIRECT_REDO_READY_JS)

    def test_redo_entry_script_regexes_use_single_backslashes(self):
        # 原始字符串里写成 \\s 时，浏览器拿到的正则会去匹配“反斜杠+s”，空白处理全部失效。
        self.assertNotIn(r'\\s', AISolver.REDO_ENTRY_JS)
        self.assertIn(r'/\s+/g', AISolver.REDO_ENTRY_JS)


ROOT_URL = ('https://ucontent.unipus.cn/_explorationpc_default/pc.html?cid=1862698299552702464'
            '&courseResourceId=20001421420#/course-v2:7638a0e510125b4+ydylgjkwhswjjkc_2+20240704/')
TASK_URL = ROOT_URL + 'courseware/73f18100c002750/747f5a40a00223c/747f5a40b04223c/747f5a40b05223c'


class ExplorationRootRouteTests(unittest.TestCase):
    """旧版播放器停在课程根路由 #/course-v2:.../（还没进 /courseware/...）时的宽限等待与目录重进。"""

    def test_root_route_detection(self):
        for url in (ROOT_URL, ROOT_URL.rstrip('/'),
                    'https://ucontent.unipus.cn/_explorationpc_default/pc.html#/course-v2:abc'):
            with self.subTest(url=url):
                self.assertTrue(_is_explorationpc_root_route(url))
        for url in (TASK_URL, '', None, 'pc.html',
                    'https://ucloud.unipus.cn/app/cmgt/resource-detail/course-abc',
                    'https://ucontent.unipus.cn/_ipublish_default/index.html#/course-v2:abc/'):
            with self.subTest(url=url):
                self.assertFalse(_is_explorationpc_root_route(url))

    def _waiting_solver(self, diag, results, *, wait_seconds=1.0, grace=0.5):
        clock = [0.0]
        solver = object.__new__(AISolver)
        solver._redo_current_attempt = True
        solver._redo_prepared_for_attempt = False
        solver._redo_original_score = 19
        solver._last_tab_outcome = ''
        solver._score_is_abnormal = Mock(return_value=True)
        solver.stop_requested = threading.Event()
        solver.REDO_ENTRY_WAIT_SECONDS = wait_seconds
        solver.REDO_ENTRY_POLL_SECONDS = 0.001
        solver.REDO_ROUTE_GRACE_SECONDS = grace
        solver._is_currently_on_sso = Mock(return_value=False)
        solver._is_publish_page = Mock(return_value=False)
        solver._check_direct_editable_redo_page = Mock(return_value={'ready': False})
        outcomes = iter(results)

        def scan(*_args, **_kwargs):
            clock[0] += 2.0  # 每次扫描都让基础等待超时，用假时钟保证测试毫秒级完成
            solver._last_redo_entry_diag = dict(diag)
            return next(outcomes)

        solver._prepare_completed_task_redo = Mock(side_effect=scan)
        return solver, patch('unipus_helper.solver.task_flow.time.monotonic', side_effect=lambda: clock[0])

    def test_root_route_or_spinner_gets_one_grace_extension(self):
        for diag in ({'url': ROOT_URL, 'controls': []},
                     {'url': TASK_URL, 'controls': [], 'spinning': True}):
            with self.subTest(diag=diag):
                solver, clock = self._waiting_solver(diag, [None, True])
                with clock, patch('builtins.print') as out, patch('unipus_helper.solver.task_flow.logger'):
                    self.assertTrue(solver._prepare_selected_low_score_redo('Writing task'))
                self.assertEqual(solver._prepare_completed_task_redo.call_count, 2)
                self.assertTrue(any('延长等待 0.5 秒' in str(c.args[0]) for c in out.call_args_list))

    def test_grace_extension_happens_only_once(self):
        solver, clock = self._waiting_solver({'url': ROOT_URL, 'controls': []}, [None, None, True])
        with clock, patch('builtins.print'), patch('unipus_helper.solver.task_flow.logger'):
            self.assertFalse(solver._prepare_selected_low_score_redo('Writing task'))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 2)
        self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')

    def test_no_grace_for_loaded_page_or_short_test_waits(self):
        cases = [({'url': TASK_URL, 'controls': [], 'spinning': False}, 1.0),
                 ({'url': ROOT_URL, 'controls': []}, 0.03)]
        for diag, wait_seconds in cases:
            with self.subTest(diag=diag, wait_seconds=wait_seconds):
                solver, clock = self._waiting_solver(diag, [None, True], wait_seconds=wait_seconds)
                with clock, patch('builtins.print'), patch('unipus_helper.solver.task_flow.logger'):
                    self.assertFalse(solver._prepare_selected_low_score_redo('Writing task'))
                self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)

    def _directory_solver(self, diag_urls):
        """_process_selected_tab 目录任务分支：第 N 次查找重做入口时页面停在 diag_urls[N]（None 表示找到入口）。"""
        solver = object.__new__(AISolver)
        solver.driver = Mock()
        solver.driver.current_url = 'https://ucloud.unipus.cn/home'
        solver.ai_client = Mock()
        solver.stop_requested = threading.Event()
        solver._should_stop = Mock(return_value=False)
        solver._ensure_active_window = Mock(return_value=True)
        solver._last_tab_outcome = ''
        urls = iter(diag_urls)

        def prepare(_name):
            url = next(urls)
            if url is None:
                return True
            solver._last_tab_outcome = 'redo_unconfirmed'
            solver._last_redo_entry_diag = {'url': url, 'controls': []}
            return False

        solver._prepare_selected_low_score_redo = Mock(side_effect=prepare)
        solver._process_tab_with_accumulation = Mock(return_value=True)
        patches = [patch.object(AISolver, '_click_directory_task', return_value='clicked'),
                   patch.object(AISolver, '_wait_auth_redirect_settle'),
                   patch.object(AISolver, '_is_currently_on_sso', return_value=False),
                   patch.object(solver.stop_requested, 'wait', return_value=False),
                   patch('builtins.print')]
        return solver, patches

    def _run_directory_task(self, diag_urls):
        solver, patches = self._directory_solver(diag_urls)
        tab = {'id': 'task-0', 'l1_title': 'Writing task', '_element': object()}
        with contextlib.ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            status = solver._process_selected_tab(tab, 1, 2, 'chapter', 'https://ucloud.unipus.cn/course')
        return solver, status, mocks[0]

    def test_stuck_root_route_reopens_from_directory_once_and_recovers(self):
        solver, status, click = self._run_directory_task([ROOT_URL, None])
        self.assertEqual(status, 'done')
        self.assertEqual(click.call_count, 2)
        self.assertEqual(solver._prepare_selected_low_score_redo.call_count, 2)
        self.assertEqual([c.args[0] for c in solver.driver.get.call_args_list],
                         ['https://ucloud.unipus.cn/course'] * 2)
        solver._process_tab_with_accumulation.assert_called_once()

    def test_stuck_root_route_reopens_only_once(self):
        solver, status, click = self._run_directory_task([ROOT_URL, ROOT_URL, None])
        self.assertEqual(status, 'redo_unconfirmed')
        self.assertEqual(click.call_count, 2)
        self.assertEqual(solver._prepare_selected_low_score_redo.call_count, 2)
        solver._process_tab_with_accumulation.assert_not_called()

    def test_unconfirmed_on_task_page_does_not_reopen(self):
        solver, status, click = self._run_directory_task([TASK_URL, None])
        self.assertEqual(status, 'redo_unconfirmed')
        self.assertEqual(click.call_count, 1)
        self.assertEqual(solver._prepare_selected_low_score_redo.call_count, 1)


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

    def test_unconfirmed_scan_reports_loading_state_and_body_head(self):
        solver = self.check_controls('<div class="ant-spin ant-spin-spinning">loading</div>'
                                     '<p>  课程  加载中，请稍候 </p>', expected=None)
        diag = solver._last_redo_entry_diag
        self.assertIs(diag['spinning'], True)
        self.assertEqual(diag['readyState'], 'complete')
        self.assertIn('课程 加载中，请稍候', diag['bodyHead'])
        solver = self.check_controls('<p>最终得分：20</p>', expected=None)
        self.assertIs(solver._last_redo_entry_diag['spinning'], False)

    def test_explicit_restriction_marks_redo_unavailable(self):
        self.check_controls('<p>该任务不可重做</p>', expected=False)

    def test_missing_resubmission_control_is_unconfirmed(self):
        self.check_controls('<p>最终得分：20</p><button>提交</button>', expected=None)


    # ---- 旧版播放器（_explorationpc_default / course-v2）直接可重做页 ----
    TIP_DETAIL = '<div class="course-page-tip"><a class="course-page-tip-detail" id="detail">作答详情</a></div>'
    SUBMIT_BAR = '<div class="course-page-buttons"><a class="btn" id="submit">提 交</a></div>'

    def check_direct_redo(self, body, *, expected):
        html = ('''<!doctype html><meta charset="utf-8">
        <script>
        window.clicked = [];
        document.addEventListener('click', event => window.clicked.push(event.target.id));
        </script>''' + re.sub(r'[^\x00-\x7f]', lambda match: f'&#{ord(match.group())};', body))
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        solver.stop_requested = threading.Event()
        solver._should_stop = lambda: False
        solver._retry_hint = ''
        solver._redo_current_attempt = True
        solver._redo_prepared_for_attempt = False
        solver._redo_original_score = 0
        solver._last_tab_outcome = ''
        solver._score_is_abnormal = Mock(return_value=True)
        solver.REDO_ENTRY_WAIT_SECONDS = 0.3
        solver.REDO_ENTRY_POLL_SECONDS = 0.05
        with patch('builtins.print'), patch('unipus_helper.solver.task_flow.logger'):
            self.assertIs(solver._prepare_selected_low_score_redo('Exercise'), expected)
        self.assertIs(solver._redo_prepared_for_attempt, expected)
        if not expected:
            self.assertEqual(solver._last_tab_outcome, 'redo_unconfirmed')
        # 无论是否放行，都绝不能点到「提 交」或其他任何控件
        self.assertEqual(self.driver.execute_script('return window.clicked;'), [])
        return solver

    def test_explorationpc_direct_editable_dropdown_page_is_ready_without_clicking_submit(self):
        blanks = ''.join(f'<div class="scoop-select-wrapper" id="blank{i}">请选择</div>' for i in range(3))
        self.check_direct_redo(self.TIP_DETAIL + f'<div class="layout-container">{blanks}</div>'
                               + self.SUBMIT_BAR, expected=True)

    def test_explorationpc_direct_editable_writing_page_is_ready_without_clicking_submit(self):
        self.check_direct_redo(self.TIP_DETAIL + '<div class="question-inputbox"><textarea id="essay"></textarea></div>'
                               + self.SUBMIT_BAR, expected=True)

    def test_explorationpc_readonly_or_disabled_submit_page_is_not_direct_editable(self):
        for body in (
            self.TIP_DETAIL + '<div class="layout-container"><textarea id="essay"></textarea></div>'
            '<div class="course-page-buttons"><a class="btn disabled" id="submit">提 交</a></div>',
            self.TIP_DETAIL + '<div class="layout-container"><div class="scoop-select-wrapper">A</div></div>'
            '<div class="course-page-buttons"><a class="btn" id="next">继续学习</a></div>',
            '<div class="layout-container"><textarea readonly>old</textarea><input disabled value="x"></div>'
            + self.SUBMIT_BAR,
            '<p>最终得分：20</p><button>提交</button>',
        ):
            with self.subTest(body=body):
                self.check_direct_redo(body, expected=False)

    def test_explorationpc_modal_submit_button_is_not_treated_as_page_submit(self):
        self.check_direct_redo(
            '<div class="layout-container"><textarea id="essay"></textarea></div>'
            '<div class="ant-modal"><button type="submit" id="modal-submit">提交</button></div>',
            expected=False)

    # ---- 旧版播放器计分视频弹题页（Unit 2 · Critical thinking skill，2026-12-15 日志）----
    # 播放前只有视频，题目播放中才以 .popupBox 弹出；页面上还挂着「我知道了」系统提示弹窗。
    VIDEO_BODY = '<div class="layoutBody-container"><div class="video-box"><video id="video"></video></div></div>'
    INFO_MODAL = ('<div class="ant-modal"><div class="ant-modal-confirm-btns">'
                  '<button class="ant-btn ant-btn-primary system-info-cloud-ok-button" id="ok">我知道了</button>'
                  '</div></div>')

    def test_explorationpc_scored_video_popup_page_is_ready_without_clicking_anything(self):
        solver = self.check_direct_redo(self.TIP_DETAIL + self.VIDEO_BODY + self.SUBMIT_BAR + self.INFO_MODAL,
                                        expected=True)
        direct = solver._check_direct_editable_redo_page()
        self.assertEqual(direct['editableCount'], 0)
        self.assertGreater(direct['videoCount'], 0)
        self.assertIs(solver._has_video_page_submit_button(), True)
        self.assertEqual(self.driver.execute_script('return window.clicked;'), [])

    def test_explorationpc_video_pages_without_usable_page_submit_are_not_direct_editable(self):
        for body in (
            # 普通不计分纯视频页（Viewing）：没有提交按钮
            self.TIP_DETAIL + self.VIDEO_BODY,
            # 提交按钮禁用
            self.TIP_DETAIL + self.VIDEO_BODY
            + '<div class="course-page-buttons"><a class="btn disabled" id="submit">提 交</a></div>',
            # 只有弹窗里的视频
            self.TIP_DETAIL + '<div class="ant-modal"><video id="modal-video"></video></div>' + self.SUBMIT_BAR,
            # 视频 + 只读/禁用的作答控件：已交卷的结果页，不能因为有视频就放行
            self.TIP_DETAIL + self.VIDEO_BODY
            + '<div class="layout-container"><textarea readonly>old</textarea>'
            '<input type="radio" disabled></div>' + self.SUBMIT_BAR,
        ):
            with self.subTest(body=body):
                self.check_direct_redo(body, expected=False)

    def test_video_left_at_end_by_previous_attempt_restarts_from_beginning(self):
        # 平台记住上次进度：重做时视频停在结尾，直接 play() 会瞬间结束，中间的弹题都不出现。
        from unipus_helper.content_handlers import VideoHandler
        for ended, current, expected_start in (('true', 30, 0), ('false', 29, 0), ('false', 12, 12)):
            with self.subTest(ended=ended, current=current):
                html = f'''<!doctype html><video id="video"></video><script>
                const v = document.getElementById('video');
                window.fake = {{ended: {ended}, currentTime: {current}, startedAt: null}};
                Object.defineProperty(v, 'ended', {{get: () => window.fake.ended}});
                Object.defineProperty(v, 'duration', {{get: () => 30}});
                Object.defineProperty(v, 'currentTime', {{
                    get: () => window.fake.currentTime, set: value => {{ window.fake.currentTime = value; }}}});
                v.play = () => {{ window.fake.startedAt = window.fake.currentTime; return Promise.resolve(); }};
                </script>'''
                self.driver.get('data:text/html;charset=utf-8,' + quote(html))
                handler = object.__new__(VideoHandler)
                handler.driver = self.driver
                handler.stop_requested = threading.Event()
                with patch.object(VideoHandler, '_wait_for_video_complete', return_value=True), \
                        patch('builtins.print'):
                    self.assertTrue(handler._play_video(30))
                self.assertEqual(self.driver.execute_script('return window.fake.startedAt;'), expected_start)

    def test_video_page_submit_button_check_matches_page_submit_only(self):
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        for body, expected in (
            (self.VIDEO_BODY + self.SUBMIT_BAR, True),
            (self.VIDEO_BODY, False),
            (self.VIDEO_BODY + '<div class="course-page-buttons"><a class="btn disabled">提 交</a></div>', False),
            (self.VIDEO_BODY + '<div class="ant-modal"><button type="submit">提交</button></div>', False),
            (self.VIDEO_BODY + '<div class="course-page-buttons"><a class="btn">继续学习</a></div>', False),
        ):
            with self.subTest(body=body):
                html = '<!doctype html><meta charset="utf-8">' + re.sub(
                    r'[^\x00-\x7f]', lambda match: f'&#{ord(match.group())};', body)
                self.driver.get('data:text/html;charset=utf-8,' + quote(html))
                self.assertIs(solver._has_video_page_submit_button(), expected)

if __name__ == '__main__':
    unittest.main()
