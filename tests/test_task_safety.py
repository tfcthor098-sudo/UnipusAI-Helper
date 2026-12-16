import contextlib
import functools
import io
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from selenium.common.exceptions import InvalidSessionIdException, NoSuchElementException, TimeoutException

import UnipusAI_Helper as m
import unipus_helper.executor.dropdown as dropdown_executor
import unipus_helper.page_scripts as page_scripts
import unipus_helper.page_waits as page_waits
from unipus_helper.course_catalog import CourseCatalogMixin, select_course_unit
from unipus_helper.run_history import create_run_record, hydrate_run_record
from unipus_helper.workbench_controller import WorkbenchController


# solver_stub() 上默认执行真实实现的 AISolver 方法。
# MagicMock(spec=AISolver) 会把 self.xxx(...) 接住、返回一个 MagicMock，真实逻辑不执行，测试照样能过。
# 名单里的方法仍是 MagicMock（可断言调用；单个测试可以改它的 side_effect），默认走真实逻辑。
# 所以生产代码调用这些方法可以直接写 self.xxx(...)，不必写成 AISolver.xxx(self, ...)。
# 新加的纯逻辑方法（不碰浏览器、AI、文件）在这里登记即可。
# 见 docs/plans/2026-12-14_cleanup-02_solver-mixin-lookup.md。
REAL_METHODS = (
    '_tab_failure_status',
    '_wait_completed_task_redo_entry',
    '_ensure_writing_length',
    # _process_current_tab_content 拆出的阶段方法（整理方案 01），拆分前它们是内联代码，本来就执行真实逻辑。
    '_enter_tab_content',
    '_process_tab_page',
    '_prepare_tab_page',
    '_parse_tab_page',
    '_run_special_handlers',
    '_submit_scored_video_page',
    '_split_page_questions',
    '_answer_record_questions',
    '_answer_normal_questions',
    '_answer_from_official_api',
    '_prepare_ai_context',
    '_answer_large_fills',
    '_get_ai_response',
    '_write_answers',
    '_prepare_answer',
    '_submit_self_check_page',
    '_go_to_next_page',
    '_submit_or_finish_tab',
    # 多题组页面（「我的作业」整卷）按大题块逐块作答。
    '_find_page_blocks',
    '_process_multi_block_page',
    '_block_label',
    '_answer_question_block',
)


def solver_stub():
    solver = MagicMock(spec=m.AISolver)
    for name in REAL_METHODS:
        getattr(solver, name).side_effect = functools.partial(getattr(m.AISolver, name), solver)
    for name in ('driver', 'prompt_builder', 'video_handler', 'parser', 'executor', 'ai_client'):
        setattr(solver, name, MagicMock())
    solver.stop_requested = threading.Event()
    solver.stop_requested.wait = MagicMock(return_value=False)
    solver._should_stop.return_value = False
    solver.processed_hashes = set()
    solver.content_handlers = []
    solver._is_publish_page.return_value = False
    solver._is_skipped_record_only_page.return_value = False
    solver._ai_available.return_value = True
    solver._skip_record_mode.return_value = 'off'
    solver._answer_api_covers_current_page.return_value = False
    solver._answer_api_page_answers.return_value = None
    solver._answer_api_publish_answers.return_value = None
    solver._ensure_reading_context_for_ai.return_value = False
    solver._ensure_active_window.return_value = True
    solver._last_tab_outcome = ''
    solver.REDO_ENTRY_WAIT_SECONDS = 0
    solver.REDO_ENTRY_POLL_SECONDS = 0
    solver.TASK_PAGE_ENTER_WAIT_SECONDS = 0
    solver._generate_content_hash_from_direction.return_value = 'direction'
    solver._skip_transcription.return_value = False
    solver._preprocess_video_if_needed.return_value = True
    solver._preprocess_audio_if_needed.return_value = True
    solver._needs_vocabulary.return_value = False
    solver._generate_questions_signature.return_value = 'page-one'
    solver._retry_hint = ''
    solver._question_screenshot.return_value = None
    solver._requires_image_context.return_value = False
    solver._extract_single_answer.return_value = 'A'
    solver._find_next_question_button.return_value = None
    solver._wait_for_submit_complete.return_value = True
    solver._has_video_page_submit_button.return_value = False
    solver._handle_confirm_dialog.return_value = False
    solver.ai_client.material_messages = []
    solver.ai_client.ask.return_value = '1. A'
    solver.executor.execute.return_value = True
    solver.executor.submit.return_value = True
    solver.parser.incomplete = False
    solver.parser.parse_all.return_value = (
        [m.Question(1, 'Choose', m.QuestionType.SINGLE_CHOICE, None)], '')
    return solver


class QuietTests(unittest.TestCase):
    def setUp(self):
        capture = contextlib.redirect_stdout(io.StringIO())
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        sleep = patch.object(m.time, 'sleep')
        sleep.start()
        self.addCleanup(sleep.stop)


class TaskCompletionTests(QuietTests):
    def process(self, solver):
        return m.AISolver._process_current_tab_content(solver, 'chapter', 'task', 0, 0)

    def test_failed_submit_stays_retryable(self):
        solver = solver_stub()
        solver.executor.submit.return_value = False
        self.assertFalse(self.process(solver))
        self.assertFalse(solver.processed_hashes)
        solver.executor.submit.return_value = True
        self.assertTrue(self.process(solver))
        self.assertTrue(solver.processed_hashes)

    def test_unopenable_dropdown_is_not_sent_back_to_ai_or_submitted(self):
        solver = solver_stub()
        solver.parser.parse_all.return_value = ([m.Question(
            1, 'Select', m.QuestionType.DROPDOWN_SELECT, None, banked_blanks=[{'element': object()}])], '')
        def menu_never_opens(question, answer):
            solver.executor.last_dropdown_open_failed = True
            return False
        solver.executor.execute.side_effect = menu_never_opens
        self.assertFalse(self.process(solver))
        solver._repair_questions.assert_not_called()
        solver.executor.submit.assert_not_called()
        self.assertFalse(solver.processed_hashes)

    def test_unconfirmed_submit_is_not_complete(self):
        solver = solver_stub()
        solver._wait_for_submit_complete.return_value = False
        self.assertFalse(self.process(solver))
        self.assertFalse(solver.processed_hashes)

    def test_failed_page_change_is_not_complete(self):
        for clicked in (False, True):
            with self.subTest(clicked=clicked):
                solver = solver_stub()
                solver._find_next_question_button.return_value = object()
                solver._wait_for_content_change.return_value = False
                with patch.object(m.WebDriverHelper, 'safe_click', return_value=clicked):
                    self.assertFalse(self.process(solver))
                self.assertFalse(solver.processed_hashes)
                solver.executor.submit.assert_not_called()

    def test_failed_special_handlers_are_not_complete(self):
        for kind in (m.QuestionType.DISCUSSION_BOARD, m.QuestionType.VIDEO,
                     m.QuestionType.VOCABULARY_FLASHCARD, m.QuestionType.AUDIO,
                     m.QuestionType.SELF_CHECK):
            with self.subTest(kind=kind):
                solver = solver_stub()
                solver.parser.parse_all.return_value = ([m.Question(1, 'Task', kind, None)], '')
                handler = MagicMock()
                handler.handle.return_value = False
                solver.content_handlers = [handler]
                self.assertFalse(self.process(solver))
                self.assertFalse(solver.processed_hashes)

    def test_empty_page_is_not_complete(self):
        solver = solver_stub()
        solver.parser.parse_all.return_value = ([], '')
        self.assertFalse(self.process(solver))

    def test_incomplete_parse_prevents_answering_and_submission(self):
        solver = solver_stub()
        solver.parser.incomplete = True
        self.assertFalse(self.process(solver))
        solver.ai_client.ask.assert_not_called()
        solver.executor.submit.assert_not_called()

    def test_submit_confirmation_success_and_timeout(self):
        solver = solver_stub()
        solver._find_visible_submit_button.return_value = object()
        solver.driver.find_element.return_value.text = 'Please try again'
        with patch.object(m.time, 'time', side_effect=[0, 0, 19]):
            self.assertFalse(m.AISolver._wait_for_submit_complete(solver))
        solver.driver.find_element.return_value.text = '提交成功'
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        solver._find_visible_submit_button.return_value = None
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))

    def test_submit_confirmation_checks_full_body_and_ignores_submitted_labels(self):
        solver = solver_stub()
        solver._find_visible_submit_button.return_value = object()
        solver.driver.find_element.return_value.text = ('passage ' * 100) + '提交成功'
        with patch.object(m.time, 'time', side_effect=[0, 12, 19]):
            self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        for text, expected in (('提交', True), ('Submit', True), ('已提交', False),
                               ('已完成', False), ('提交成功', False), ('Submitted', False)):
            elem = MagicMock()
            elem.text = text
            elem.tag_name = 'a'
            elem.get_attribute.return_value = ''
            self.assertEqual(m.AnswerExecutor._is_submit_button(elem), expected, msg=text)

    def test_confirmation_dialog_is_handled_before_completion_check(self):
        solver = solver_stub()
        solver._handle_confirm_dialog.side_effect = [True, False]
        solver._find_visible_submit_button.return_value = None
        def confirm():
            self.assertEqual(solver._handle_confirm_dialog.call_count, 2)
            return None
        solver._find_visible_submit_button.side_effect = confirm
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))

    def test_stuck_confirm_dialog_does_not_hide_finished_submission(self):
        # 2026-12-14 13:09:47 现场：「确定提交吗？」关不掉，每秒被再点一次，提交按钮其实早已变成「继续学习」。
        solver = solver_stub()
        def stuck_dialog():
            solver._last_dialog_kind = 'confirm'
            solver._last_dialog_text = '! 本单元仅记录第一次作答的得分，确定提交吗？ 取 消确 定'
            return True
        solver._handle_confirm_dialog.side_effect = stuck_dialog
        solver._find_visible_submit_button.return_value = None
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        self.assertEqual(solver._handle_confirm_dialog.call_count, 2)

    def test_confirm_pending_goes_straight_to_completion_check(self):
        solver = solver_stub()
        def pending():
            solver._last_dialog_kind = 'confirm_pending'
            solver._last_dialog_text = '确定提交吗？'
            return True
        solver._handle_confirm_dialog.side_effect = pending
        solver._find_visible_submit_button.return_value = object()
        solver.driver.find_element.return_value.text = '提交成功'
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        self.assertEqual(solver._handle_confirm_dialog.call_count, 1)

    def test_success_dialog_confirms_submission(self):
        solver = solver_stub()
        def success():
            solver._last_dialog_kind = 'success_dialog'
            solver._last_dialog_text = '提交成功'
            return True
        solver._handle_confirm_dialog.side_effect = success
        self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        solver._find_visible_submit_button.assert_not_called()

    def test_network_success_needs_result_page_as_well(self):
        net = {'reqCount': 1, 'inFlight': 0, 'gradingPending': False, 'submitSucceeded': True, 'lastError': ''}
        for body, expected in (('继续学习 作答详情', True), ('Please wait', False)):
            with self.subTest(body=body):
                solver = solver_stub()
                solver._find_visible_submit_button.return_value = object()
                solver.driver.find_element.return_value.text = body
                solver.driver.execute_script.side_effect = lambda *args: net if 'Monitor' in args[0] else ''
                with patch.object(m.time, 'time', side_effect=[0, 0, 19, 19, 19]):
                    self.assertEqual(m.AISolver._wait_for_submit_complete(solver), expected)

    def test_failure_messages_do_not_confirm_submission(self):
        for message in ('Unsuccessful. Not submitted.', '未提交成功', '未保存成功'):
            with self.subTest(message=message):
                solver = solver_stub()
                solver._find_visible_submit_button.return_value = object()
                solver.driver.find_element.return_value.text = message
                with patch.object(m.time, 'time', side_effect=[0, 0, 19]):
                    self.assertFalse(m.AISolver._wait_for_submit_complete(solver))

    def test_self_submitting_record_pages_complete_without_submit_button(self):
        cases = (
            m.Question(1, 'Vocab', m.QuestionType.RECORD, None,
                       record_items=[{'vocab': True, 'vocab_total': 61, 'url': 'https://a.test/w.mp3', 'text': 'word'}]),
            m.Question(1, 'Oral', m.QuestionType.ORAL_ALOUD, None,
                       record_items=[{'url': '', 'text': 'Read aloud paragraph.'}]),
            m.Question(1, 'Role', m.QuestionType.RECORD, None,
                       record_items=[{'role_play': True, 'url': 'https://a.test/r.mp3', 'text': 'line'}]),
        )
        for question in cases:
            with self.subTest(q=question.text):
                solver = solver_stub()
                solver._tts.return_value.enabled = True
                solver.parser.parse_all.return_value = ([question], '')
                solver.executor.submit.return_value = False
                self.assertTrue(self.process(solver))
                self.assertTrue(solver.processed_hashes)
                self.assertEqual(solver._last_tab_outcome, 'done')

    def test_display_only_sample_page_is_classified_as_skipped(self):
        parser = m.QuestionParser(MagicMock())
        parser._is_discussion_board_page = lambda: False
        sample_container = MagicMock()
        sample_container.find_elements.return_value = []
        parser._find_containers = lambda: [sample_container]
        parser._extract_directions_from_page = lambda: ''
        parser._is_really_visible = lambda _: True
        parser._parse_single = MagicMock(return_value=None)
        questions, _ = parser.parse_all()
        self.assertEqual(questions, [])
        self.assertFalse(parser.incomplete)
        self.assertEqual(parser.non_answer_containers, 1)

        solver = solver_stub()
        solver.parser = parser
        solver._page_needs_answer.return_value = False
        self.assertFalse(self.process(solver))
        self.assertEqual(solver._last_tab_outcome, 'skipped')
        self.assertFalse(solver.processed_hashes)

        solver._process_tab_with_accumulation.return_value = False
        solver._get_level1_tabs.return_value = [{'title': 'Sample', 'element': object()}]
        with patch.object(m.WebDriverHelper, 'safe_click', return_value=True):
            status = m.AISolver._process_selected_tab(
                solver, {'l1_idx': 0, 'l2_idx': -1, 'l1_title': 'Sample'}, 0, 1, 'Ch', 'url')
        self.assertEqual(status, 'skipped_no_answer')

    def test_batch_continues_after_skipped_and_failed_tasks_and_unchecks_sample(self):
        solver = solver_stub()
        solver.driver.current_url = 'https://example.test/course'
        solver._run_tracked_tab.side_effect = lambda tab, *args: m.AISolver._run_tracked_tab(
            solver, tab, *args)
        solver._last_question_types = set()
        solver._read_task_score.return_value = None
        solver._score_is_abnormal.return_value = False
        solver._read_task_score.return_value = None
        solver._score_is_abnormal.return_value = False
        solver._last_question_types = set()
        tabs = [
            {'id': 'task-0', 'l1_title': 'Sample', 'display': 'Sample'},
            {'id': 'task-1', 'l1_title': 'SlowQuiz', 'display': 'SlowQuiz'},
            {'id': 'task-2', 'l1_title': 'NextQuiz', 'display': 'NextQuiz'},
        ]
        solver._process_selected_tab.side_effect = ['skipped_no_answer', 'error', 'done']
        done_ids, skipped_ids = [], []
        m.AISolver.process_selected_tabs(
            solver, tabs,
            on_task_done=lambda tab: done_ids.append(tab['id']),
            on_task_skipped=lambda tab: skipped_ids.append(tab['id']),
        )
        self.assertEqual(skipped_ids, ['task-0'])
        self.assertEqual(done_ids, ['task-2'])
        self.assertEqual(solver._process_selected_tab.call_count, 3)

    def test_low_score_retry_reads_answer_analysis_independent_of_answer_api(self):
        for enabled in (False, True):
            with self.subTest(answer_api_enabled=enabled):
                solver = solver_stub()
                solver.config = SimpleNamespace(answer_api_enabled=enabled)
                solver._last_question_types = {m.QuestionType.SINGLE_CHOICE}
                solver._read_task_score.side_effect = [20, 85]
                solver._read_current_attempt_score.side_effect = [20, 85]
                solver._score_is_abnormal.side_effect = lambda score: score < 80
                solver._prepare_completed_task_redo.return_value = True
                solver._read_answer_analysis.return_value = 'Platform hint'
                tab = {'id': 'task-0', 'l1_title': 'Quiz', 'display': 'Quiz'}
                hints = []

                def complete_attempt(*_args):
                    if not m.AISolver._prepare_selected_low_score_redo(solver, 'Quiz'):
                        return m.AISolver._tab_failure_status(solver)
                    if solver._redo_current_attempt:
                        solver._retry_hint = solver._read_answer_analysis()
                    hints.append(solver._retry_hint)
                    return 'done'

                solver._process_selected_tab.side_effect = complete_attempt
                with self.assertLogs(m.logger, level='WARNING'):
                    self.assertTrue(m.AISolver.process_selected_tabs(solver, [tab]))

                self.assertEqual(solver._read_answer_analysis.call_count, 1)
                self.assertEqual(hints, ['', 'Platform hint'])
                self.assertEqual(tab['score'], 85)

    def test_low_score_retry_clears_video_preprocess_caches_so_video_replays(self):
        # 同会话自动重做：视频预处理缓存不清的话，_preprocess_video_if_needed 直接跳过播放，弹题不会重新出现。
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False)
        solver._last_question_types = {m.QuestionType.VIDEO}
        solver._read_task_score.side_effect = [0, 90]
        solver._read_current_attempt_score.side_effect = [0, 90]
        solver._score_is_abnormal.side_effect = lambda score: score < 80
        solver._prepare_completed_task_redo.return_value = True
        solver._processed_video_tabs = set()
        solver._skipped_video_tabs = set()
        solver._publish_processed_groups = set()
        tab = {'id': 'task-0', 'l1_title': 'Critical thinking skill', 'display': 'Critical thinking skill',
               'is_scored': True}
        seen = []

        def attempt(*_args):
            if not m.AISolver._prepare_selected_low_score_redo(solver, 'Critical thinking skill'):
                return m.AISolver._tab_failure_status(solver)
            seen.append((set(solver._processed_video_tabs), set(solver._skipped_video_tabs),
                         set(solver._publish_processed_groups)))
            solver._processed_video_tabs.add('https://example.test/critical.mp4')
            solver._skipped_video_tabs.add('https://example.test/other.mp4')
            solver._publish_processed_groups.add('group-1')
            return 'done'

        solver._process_selected_tab.side_effect = attempt
        with self.assertLogs(m.logger, level='WARNING'):
            self.assertTrue(m.AISolver.process_selected_tabs(solver, [tab]))
        self.assertEqual(seen, [(set(), set(), set()), (set(), set(), set())])
        self.assertEqual(tab['score'], 90)

    def test_completed_low_score_task_uses_redo_button_and_finishes_if_unavailable(self):
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False)
        solver._last_question_types = {m.QuestionType.SINGLE_CHOICE}
        solver._read_task_score.side_effect = [20]
        solver._read_current_attempt_score.side_effect = [20]
        solver._score_is_abnormal.side_effect = lambda score: score < 80
        solver._prepare_completed_task_redo.return_value = False
        solver._run_tracked_tab.side_effect = lambda tab, *_args: m.AISolver._run_tracked_tab(solver, tab, *_args)
        tab = {'id': 'task-0', 'l1_title': 'Completed quiz', 'display': 'Completed quiz', 'status': 'done',
               'redo_requested': True}
        solver._process_selected_tab.side_effect = lambda *_args: (
            'done' if m.AISolver._prepare_selected_low_score_redo(solver, 'Completed quiz')
            else m.AISolver._tab_failure_status(solver))
        completed, skipped = [], []
        self.assertTrue(m.AISolver.process_selected_tabs(
            solver, [tab], on_task_done=lambda task: completed.append(task['id']),
            on_task_skip_finished=lambda task: skipped.append(task['id'])))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)
        self.assertEqual(completed, [])
        self.assertEqual(skipped, ['task-0'])
        self.assertEqual(tab['status'], 'done')
        self.assertTrue(tab['score_abnormal'])

    def test_unconfirmed_completed_redo_preserves_score_and_remains_selectable(self):
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False, score_threshold=80)
        solver._last_question_types = {m.QuestionType.SINGLE_CHOICE}
        solver._read_task_score.side_effect = [20]
        solver._read_current_attempt_score.side_effect = [20]
        solver._score_is_abnormal.side_effect = lambda score: score < 80
        solver._prepare_completed_task_redo.return_value = None
        solver._run_tracked_tab.side_effect = lambda tab, *_args: m.AISolver._run_tracked_tab(
            solver, tab, *_args)
        tab = {'id': 'task-0', 'l1_title': 'Quiz', 'display': 'Quiz', 'status': 'done',
               'score': 20, 'redo_requested': True}
        solver._process_selected_tab.side_effect = lambda *_args: (
            'done' if m.AISolver._prepare_selected_low_score_redo(solver, 'Quiz')
            else m.AISolver._tab_failure_status(solver))
        finished = []

        self.assertTrue(m.AISolver.process_selected_tabs(
            solver, [tab], on_task_skip_finished=lambda task: finished.append(task.copy())))

        self.assertEqual(tab['score'], 20)
        self.assertEqual(tab['status'], 'done')
        self.assertTrue(tab['redo_unconfirmed'])
        self.assertFalse(tab['redo_unavailable'])
        self.assertEqual(finished[0]['id'], 'task-0')
        controller = WorkbenchController.__new__(WorkbenchController)
        controller._lock = threading.RLock()
        controller._operation = None
        controller._tasks = [tab]
        controller._selected = set()
        controller._exclude_ungraded = False
        controller.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80))
        self.assertEqual(controller.select_tasks('redo', ['task-0']), {'ok': True})
        self.assertEqual(controller._selected, {'task-0'})

    def _run_low_score_retry_blocked(self, retry_status, *, was_completed):
        """本轮第 1 次作答已提交出分（70），同轮自动复重做返回 retry_status。"""
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False, score_threshold=90)
        solver._last_question_types = {m.QuestionType.TEXT}
        solver._read_task_score.side_effect = [70.0]
        solver._score_is_abnormal.side_effect = lambda score: score < 90
        solver._run_tracked_tab.side_effect = lambda tab, *_args: m.AISolver._run_tracked_tab(solver, tab, *_args)
        solver._process_selected_tab.side_effect = ['done', retry_status]
        extra = {'status': 'done', 'score': 19, 'redo_requested': True} if was_completed else {'status': 'todo'}
        tab = {'id': 'task-0', 'l1_title': 'Writing task', 'display': 'Writing task',
               'unit_label': 'Unit 2', 'section': 'Career skills', 'is_scored': True, **extra}
        controller = object.__new__(WorkbenchController)
        controller._lock = threading.RLock()
        controller._selected = {'task-0'}
        controller._completed = controller._newly_completed = 0
        controller._redone_completed = controller._already_completed = 0
        controller._add_log = MagicMock()
        tab['_batch_initially_completed'] = was_completed
        controller._current_run = create_run_record(1, 'run', tasks=[tab])
        finished = []
        with contextlib.redirect_stdout(io.StringIO()), self.assertLogs(m.logger, level='WARNING'):
            self.assertTrue(m.AISolver.process_selected_tabs(
                solver, [tab], on_task_done=controller._task_done,
                on_task_skip_finished=lambda task: finished.append(task['id'])))
        self.assertEqual(finished, [])
        self.assertEqual(solver._process_selected_tab.call_count, 2)
        item = hydrate_run_record(controller._current_run, [tab], score_threshold=90)['tasks'][0]
        return tab, controller, item

    def test_low_score_retry_unconfirmed_after_successful_redo_keeps_done(self):
        tab, controller, item = self._run_low_score_retry_blocked('redo_unconfirmed', was_completed=True)
        self.assertEqual(tab['score'], 70.0)
        self.assertEqual(tab['status'], 'done')
        self.assertIs(tab['redo_unconfirmed'], True)
        self.assertIs(tab['redo_unavailable'], False)
        self.assertEqual(tab['status_text'], '已完成（低分，再次重做入口未确认）')
        self.assertNotIn('_retry_stop_reason', tab)  # 控制器读完即清
        self.assertEqual((controller._redone_completed, controller._newly_completed,
                          controller._already_completed), (1, 0, 0))
        self.assertEqual(item['outcome'], 'redone')
        self.assertEqual(item['outcomeLabel'], '重做完成')
        self.assertEqual(item['scoreChangeText'], '19 → 70 分')
        self.assertIn('后续自动重做未确认入口', item['detail'])
        self.assertIs(item['canRedo'], True)
        warnings = [c.args[0] for c in controller._add_log.call_args_list if c.args[1:] == ('warning',)]
        self.assertTrue(any('最新得分 70' in text for text in warnings))

    def test_low_score_retry_unavailable_after_successful_redo_keeps_done_and_locks_redo(self):
        tab, controller, item = self._run_low_score_retry_blocked('redo_unavailable', was_completed=True)
        self.assertEqual(tab['score'], 70.0)
        self.assertIs(tab['redo_unavailable'], True)
        self.assertIs(tab['redo_unconfirmed'], False)
        self.assertEqual(tab['status_text'], '已完成（低分，平台限制再次重做）')
        self.assertEqual(item['outcome'], 'redone')
        self.assertEqual(item['outcomeLabel'], '重做完成')
        self.assertIn('平台限制再次重做', item['detail'])
        self.assertIs(item['canRedo'], False)

    def test_new_task_low_score_retry_unconfirmed_still_counts_as_newly_done(self):
        for retry_status in ('redo_unconfirmed', 'redo_unavailable'):
            with self.subTest(retry_status=retry_status):
                tab, controller, item = self._run_low_score_retry_blocked(retry_status, was_completed=False)
                self.assertEqual(tab['score'], 70.0)
                self.assertEqual(item['outcome'], 'done')
                self.assertEqual(item['outcomeLabel'], '新完成')
                self.assertEqual((controller._newly_completed, controller._redone_completed,
                                  controller._already_completed), (1, 0, 0))

    def test_completed_low_score_task_with_redo_entry_is_reprocessed(self):
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False)
        solver._last_question_types = {m.QuestionType.SINGLE_CHOICE}
        solver._read_task_score.side_effect = [20, 85]
        solver._read_current_attempt_score.side_effect = [20, 85]
        solver._score_is_abnormal.side_effect = lambda score: score < 80
        solver._prepare_completed_task_redo.side_effect = lambda *_args, **_kwargs: (
            setattr(solver, '_retry_hint', solver._read_answer_analysis()) or True)
        solver._read_answer_analysis.return_value = 'Correct answer: B'
        solver._run_tracked_tab.side_effect = lambda tab, *args: m.AISolver._run_tracked_tab(
            solver, tab, *args)
        tab = {'id': 'task-0', 'l1_title': 'Completed quiz', 'display': 'Completed quiz', 'status': 'done',
               'redo_requested': True}
        seen_hints = []

        def process(*_args):
            if not m.AISolver._prepare_selected_low_score_redo(solver, 'Completed quiz'):
                return m.AISolver._tab_failure_status(solver)
            seen_hints.append(solver._retry_hint)
            return 'done'

        solver._process_selected_tab.side_effect = process
        self.assertTrue(m.AISolver.process_selected_tabs(solver, [tab]))
        self.assertEqual(solver._prepare_completed_task_redo.call_count, 1)
        self.assertEqual(seen_hints, ['Correct answer: B'])
        self.assertEqual(tab['score'], 85)

    def test_batch_aborts_on_fatal_driver_session_error(self):
        solver = solver_stub()
        solver.driver.current_url = 'https://example.test/course'
        tabs = [
            {'id': 'task-0', 'l1_title': 'First', 'display': 'First'},
            {'id': 'task-1', 'l1_title': 'Second', 'display': 'Second'},
        ]
        solver._process_selected_tab.side_effect = InvalidSessionIdException('session deleted')
        with self.assertLogs(m.logger, level='ERROR'):
            m.AISolver.process_selected_tabs(solver, tabs)
        self.assertEqual(solver._process_selected_tab.call_count, 1)

    def test_completed_tasks_are_skipped_before_opening_unless_redo_is_explicit(self):
        solver = solver_stub()
        solver.driver.current_url = 'https://example.test/course'
        solver._run_tracked_tab.side_effect = lambda tab, *args: m.AISolver._run_tracked_tab(
            solver, tab, *args)
        solver._last_question_types = set()
        solver._read_task_score.return_value = None
        solver._score_is_abnormal.return_value = False
        completed = {'id': 'done', 'l1_title': 'Already done', 'display': 'Already done', 'status': 'done'}
        todo = {'id': 'todo', 'l1_title': 'To do', 'display': 'To do'}
        solver._process_selected_tab.return_value = 'done'
        skipped = []
        completed_count = []

        m.AISolver.process_selected_tabs(
            solver, [completed, todo],
            on_task_done=lambda task: completed_count.append(task['id']),
            on_task_skipped=lambda task: skipped.append(task['id']))

        self.assertEqual(skipped, ['done'])
        self.assertEqual(completed_count, ['todo'])
        self.assertEqual(solver._process_selected_tab.call_count, 1)
        self.assertEqual(solver._process_selected_tab.call_args.args[0], todo)

    def test_workbench_selection_defaults_to_pending_and_allows_explicit_single_redo(self):
        controller = object.__new__(WorkbenchController)
        controller._lock = threading.RLock()
        controller._operation = None
        controller._tasks = [
            {'id': 'done', 'status': 'done', 'is_compulsory': True, 'score': 95},
            {'id': 'pending', 'status': 'todo', 'is_compulsory': True},
        ]
        controller._selected = set()
        controller._exclude_ungraded = False
        controller.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80))
        controller._redone_completed = 0
        controller._already_completed = 0
        controller._skipped = 0

        controller.select_tasks('all', ['done', 'pending'])
        self.assertEqual(controller._selected, {'pending'})
        self.assertTrue(controller.set_selection(['done'], True)['ok'])
        self.assertEqual(controller._selected, {'pending'})
        self.assertFalse(controller._tasks[0].get('redo_requested', False))

    def test_workbench_task_skipped_unchecks_without_marking_done(self):
        controller = object.__new__(WorkbenchController)
        controller._lock = threading.RLock()
        controller._selected = {'task-0', 'task-1'}
        controller._completed = 0
        controller._skipped = 0
        controller._already_completed = 0
        controller._add_log = MagicMock()
        task = {'id': 'task-0', 'l1_title': 'Sample', 'status': 'todo'}
        controller._task_skipped(task)
        self.assertNotIn('task-0', controller._selected)
        self.assertIn('task-1', controller._selected)
        self.assertEqual(controller._completed, 1)
        self.assertEqual(task['status'], 'todo')

    def test_workbench_selects_completed_low_scores_for_retry(self):
        controller = object.__new__(WorkbenchController)
        controller._lock = threading.RLock()
        controller._operation = None
        controller._tasks = [
            {'id': 'low', 'status': 'done', 'score': 20},
            {'id': 'high', 'status': 'done', 'score': 92},
            {'id': 'pending', 'status': 'todo', 'score': None},
        ]
        controller._selected = set()
        controller._exclude_ungraded = False
        controller.solver = SimpleNamespace(config=SimpleNamespace(score_threshold=80))

        result = controller.select_tasks('redo', ['low', 'high', 'pending'])

        self.assertTrue(result['ok'])
        self.assertEqual(controller._selected, {'low'})
        self.assertTrue(controller.set_selection(['high'], True)['ok'])
        self.assertEqual(controller._selected, {'low'})

    def test_high_scores_use_existing_retry_thresholds(self):
        solver = solver_stub()
        solver.config = SimpleNamespace(score_threshold=80, record_score_threshold=70)
        for kind, threshold in ((m.QuestionType.SINGLE_CHOICE, 80), (m.QuestionType.RECORD, 70)):
            solver._last_question_types = {kind}
            self.assertFalse(m.AISolver._score_is_abnormal(solver, 97))
            self.assertFalse(m.AISolver._score_is_abnormal(solver, threshold))
            self.assertTrue(m.AISolver._score_is_abnormal(solver, threshold - 1))


class QuestionIntegrityTests(QuietTests):
    def test_every_text_and_listening_input_must_be_filled(self):
        for kind in (m.QuestionType.TEXT, m.QuestionType.LISTENING_FILL_IN):
            for results, expected in (([True, False], False), ([True, True], True)):
                with self.subTest(kind=kind, results=results):
                    executor = m.AnswerExecutor(MagicMock())
                    executor._fill_text_input_verified = MagicMock(side_effect=results)
                    inputs = [object(), object()]
                    question = m.Question(1, 'Fill both', kind, None, inputs=inputs,
                                          banked_blanks=[{'input': element} for element in inputs])
                    self.assertEqual(executor.execute(question, '1. alpha\n2. beta'), expected)

    def test_missing_answers_do_not_complete_multi_input_question(self):
        executor = m.AnswerExecutor(MagicMock())
        executor._fill_text_input_verified = MagicMock(return_value=True)
        question = m.Question(1, 'Fill both', m.QuestionType.TEXT, None,
                              inputs=[object(), object()])
        self.assertFalse(executor.execute(question, '1. alpha'))

    def test_every_dropdown_blank_must_be_selected(self):
        for results, expected in (([True, False], False), ([True, True], True)):
            with self.subTest(results=results):
                executor = m.AnswerExecutor(MagicMock())
                executor._force_select_by_js = MagicMock(side_effect=results)
                question = m.Question(1, 'Select both', m.QuestionType.DROPDOWN_SELECT, None,
                                      banked_blanks=[{'element': MagicMock()} for _ in results])
                with patch.object(dropdown_executor, 'ActionChains'), patch.object(page_scripts, 'ActionChains'):
                    self.assertEqual(executor.execute(question, '1. alpha\n2. beta'), expected)

    def test_missing_dropdown_answer_prevents_selection(self):
        executor = m.AnswerExecutor(MagicMock())
        question = m.Question(1, 'Select both', m.QuestionType.DROPDOWN_SELECT, None,
                              banked_blanks=[{'element': object()}, {'element': object()}])
        self.assertFalse(executor.execute(question, '1. alpha'))
        executor.driver.execute_script.assert_not_called()

    def test_dropdown_verification_error_is_not_success(self):
        driver = MagicMock()
        option = MagicMock()
        option.text = 'alpha'
        driver.find_elements.return_value = [option]
        wrapper = MagicMock()
        wrapper.find_element.side_effect = [MagicMock(), NoSuchElementException('answer missing')]
        question = m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, None,
                              banked_blanks=[{'element': wrapper}])
        with patch.object(dropdown_executor, 'ActionChains'), patch.object(page_scripts, 'ActionChains'):
            self.assertFalse(m.AnswerExecutor(driver).execute(question, '1. alpha'))

    def test_dropdown_dom_text_alone_does_not_confirm_selection(self):
        driver, wrapper = MagicMock(), MagicMock()
        wrapper.find_element.return_value.text = 'alpha'
        executor = m.AnswerExecutor(driver)
        for result, expected in (('dom_updated', False), ('react_onChange_triggered', True)):
            with self.subTest(result=result):
                driver.execute_script.return_value = result
                self.assertEqual(executor._force_select_by_js(wrapper, 'alpha'), expected)

    def test_unparsed_interactive_container_marks_page_incomplete(self):
        parser = m.QuestionParser(MagicMock())
        parser._is_discussion_board_page = lambda: False
        containers = [MagicMock(), MagicMock()]
        widget = MagicMock()
        widget.is_displayed.return_value = True
        containers[1].find_elements.return_value = [widget]
        parser._find_containers = lambda: containers
        parser._extract_directions_from_page = lambda: ''
        parser._is_really_visible = lambda _: True
        parsed = m.Question(1, 'Choose', m.QuestionType.SINGLE_CHOICE, containers[0],
                            options=[m.Option('A', 'Answer', None)])
        parser._parse_single = MagicMock(side_effect=[parsed, None])
        self.assertEqual(len(parser.parse_all()[0]), 1)
        self.assertTrue(parser.incomplete)
        containers[1].find_elements.return_value = []
        parser._parse_single.side_effect = [parsed, None]
        parser.parse_all()
        self.assertFalse(parser.incomplete)

    def test_parse_exception_preserves_incomplete_state(self):
        parser = m.QuestionParser(MagicMock())
        parser._is_discussion_board_page = lambda: False
        container = MagicMock()
        widget = MagicMock()
        widget.is_displayed.return_value = True
        container.find_elements.return_value = [widget]
        parser._find_containers = lambda: [container]
        parser._extract_directions_from_page = lambda: ''
        parser._is_really_visible = lambda _: True
        parser._parse_single = MagicMock(side_effect=ValueError('unsupported question'))
        with self.assertLogs(m.logger, level='ERROR'):
            self.assertEqual(parser.parse_all()[0], [])
        self.assertTrue(parser.incomplete)


class MaterialTests(QuietTests):
    def media_solver(self):
        solver = solver_stub()
        solver.ai_client = object.__new__(m.OpenAICompatibleClient)
        solver.ai_client.force_reset('first')
        solver._processed_audio_tabs = set()
        solver._processed_audio_context = solver.ai_client.material_messages
        solver._processed_video_tabs = set()
        solver._skipped_video_tabs = set()
        solver._video_transcripts = {}
        return solver

    def test_empty_audio_is_retried_and_never_starts_prefetch(self):
        solver = self.media_solver()
        solver._has_video_on_page.return_value = False
        solver._has_audio_on_page.return_value = True
        solver._extract_audio_urls_from_page.return_value = ['https://example.test/audio.mp3']
        solver.video_handler.transcriber.transcribe.side_effect = ['', 'The interview.']
        notify = MagicMock()
        with patch('unipus_helper.solver.media.find_record_buttons', return_value=[]), \
                patch.object(m.AudioStrategy, 'is_audio_only_page', return_value=False):
            self.assertFalse(m.AISolver._preprocess_audio_if_needed(solver, 'Task', 0, 0, False, notify))
            notify.assert_not_called()
            self.assertFalse(solver._processed_audio_tabs)
            self.assertTrue(m.AISolver._preprocess_audio_if_needed(solver, 'Task', 0, 0, False, notify))
        notify.assert_called_once()
        self.assertIn('The interview.', str(solver.ai_client.material_messages))

    def test_failed_media_blocks_answering_in_both_entry_paths(self):
        for method in ('_preprocess_video_if_needed', '_preprocess_audio_if_needed'):
            for accumulation in (False, True):
                with self.subTest(method=method, accumulation=accumulation):
                    solver = solver_stub()
                    getattr(solver, method).return_value = False
                    solver._prepare_media_prefetch.return_value = None
                    if accumulation:
                        result = m.AISolver._process_tab_with_accumulation(solver, 'Task', 0, 0)
                        solver._process_current_tab_content.assert_not_called()
                    else:
                        result = m.AISolver._process_current_tab_content(solver, 'Chapter', 'Task', 0, 0)
                    self.assertFalse(result)
                    solver.ai_client.ask.assert_not_called()

    def test_whitespace_transcripts_are_not_cached_or_prefetched(self):
        for media in ('audio', 'video'):
            with self.subTest(media=media):
                solver = self.media_solver()
                solver._has_video_on_page.return_value = media == 'video'
                solver._has_audio_on_page.return_value = True
                solver._extract_audio_urls_from_page.return_value = ['https://example.test/audio.mp3']
                solver.video_handler.transcriber.transcribe.return_value = ' \n '
                solver.video_handler._get_video_info.return_value = {'url': 'https://example.test/video.mp4'}
                solver.video_handler.video_transcript = ' \n '
                solver.video_handler._play_video_and_handle_popups.return_value = True
                notify = MagicMock()
                with patch('unipus_helper.solver.media.find_record_buttons', return_value=[]), \
                        patch.object(m.AudioStrategy, 'is_audio_only_page', return_value=False):
                    result = getattr(m.AISolver, f'_preprocess_{media}_if_needed')(
                        solver, 'Task', 0, 0, False, notify)
                self.assertFalse(result)
                self.assertFalse(solver._processed_audio_tabs | solver._processed_video_tabs)
                self.assertFalse(solver.ai_client.material_messages)
                notify.assert_not_called()

    def test_video_material_is_restored_after_reset_without_replaying(self):
        solver = self.media_solver()
        solver._has_video_on_page.return_value = True
        solver.video_handler._get_video_info.return_value = {'url': 'https://example.test/video.mp4'}
        solver.video_handler.video_transcript = 'The train leaves at nine.'
        solver.video_handler._play_video_and_handle_popups.return_value = True
        self.assertTrue(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False))
        solver.ai_client.force_reset('second')
        self.assertTrue(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False))
        self.assertIn('The train leaves at nine.', str(solver.ai_client.material_messages))
        solver.video_handler._play_video_and_handle_popups.assert_called_once()

    def test_video_transcript_is_injected_before_prefetch(self):
        solver = self.media_solver()
        solver._has_video_on_page.return_value = True
        solver.video_handler._get_video_info.return_value = {'url': 'https://example.test/video.mp4'}
        solver.video_handler.video_transcript = 'The interview.'
        def play(on_transcript):
            on_transcript('The interview.')
            return True
        solver.video_handler._play_video_and_handle_popups.side_effect = play
        notify = MagicMock(side_effect=lambda _: self.assertIn(
            'The interview.', str(solver.ai_client.material_messages)))
        self.assertTrue(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False, notify))
        notify.assert_called_once()

    def test_empty_video_transcript_is_retried(self):
        solver = self.media_solver()
        solver._has_video_on_page.return_value = True
        solver.video_handler._get_video_info.return_value = {'url': 'https://example.test/video.mp4'}
        solver.video_handler.video_transcript = ''
        solver.video_handler._play_video_and_handle_popups.return_value = True
        self.assertFalse(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False))
        self.assertFalse(solver._processed_video_tabs)
        solver.video_handler.ensure_transcript.return_value = 'Recovered transcript.'
        self.assertTrue(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False))
        solver.video_handler.ensure_transcript.assert_called_once_with('https://example.test/video.mp4')

    def test_failed_playback_is_not_cached_as_completed(self):
        solver = self.media_solver()
        solver._has_video_on_page.return_value = True
        solver.video_handler._get_video_info.return_value = {'url': 'https://example.test/video.mp4'}
        solver.video_handler.video_transcript = 'Transcript.'
        solver.video_handler._play_video_and_handle_popups.return_value = False
        self.assertFalse(m.AISolver._preprocess_video_if_needed(solver, 'Task', 0, 0, False))
        self.assertFalse(solver._processed_video_tabs | solver._skipped_video_tabs)

    def test_reading_cache_expires_with_ai_context(self):
        solver = self.media_solver()
        solver._load_learning_inline.return_value = False
        solver._loaded_reading_units = {('directory', 0, '', '')}
        solver._loaded_reading_context = solver.ai_client.material_messages
        self.assertTrue(m.AISolver._load_reading_context(solver, 'directory', 0))
        solver.driver.switch_to.new_window.assert_not_called()
        solver.ai_client.force_reset('second')
        solver.driver.switch_to.new_window.side_effect = RuntimeError('offline read failure')
        self.assertFalse(m.AISolver._load_reading_context(solver, 'directory', 0))
        solver.driver.switch_to.new_window.assert_called_once()


class VideoPlaybackTests(QuietTests):
    def handler(self):
        handler = object.__new__(m.VideoHandler)
        handler.driver = MagicMock()
        handler.stop_requested = threading.Event()
        handler.stop_monitoring = threading.Event()
        return handler

    def test_missing_video_returns_failure(self):
        handler = self.handler()
        handler.driver.find_element.side_effect = NoSuchElementException('video missing')
        self.assertFalse(handler._play_video(10))

    def test_publish_media_logs_identify_short_clips_and_playback_results(self):
        solver = solver_stub()
        solver._publish_scope = None
        solver._publish_media_durations = {}
        solver.publish_parser = MagicMock()
        solver.publish_parser.group_submitted.return_value = True
        solver._publish_scoped_groups.side_effect = lambda states: states
        solver._should_stop.return_value = False
        solver.stop_requested.wait.return_value = False

        wrappers = []
        media_items = []
        for index, duration in enumerate((1.004, 1.108), 1):
            media = MagicMock()
            media.get_property.return_value = 'https://media.invalid/shared.mp4?token=secret'
            wrapper = MagicMock(id=f'wrapper-{index}')
            wrapper.get_attribute.side_effect = {
                'data-lexical-node-type': 'insert-video',
            }.get
            wrapper.find_elements.return_value = [media]
            wrappers.append(wrapper)
            media_items.append((media, duration))

        solver.driver.find_elements.return_value = wrappers
        script_results = []
        for media, duration in media_items:
            script_results.extend([None, None, None, duration, {'ended': True, 'error': False}, None])
        solver.driver.execute_script.side_effect = script_results

        class ImmediateWait:
            def __init__(self, driver, timeout):
                self.driver = driver

            def until(self, predicate):
                return predicate(self.driver)

        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('unipus_helper.solver.publish_flow.WebDriverWait', ImmediateWait), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = m.AISolver._publish_play_task_media(solver)

        self.assertEqual(result, 2)
        log = output.getvalue()
        self.assertIn('媒体 1/2 (视频)', log)
        self.assertIn('媒体 2/2 (视频)', log)
        self.assertIn('时长 1.004 秒', log)
        self.assertIn('时长 1.108 秒', log)
        self.assertEqual(log.count('播放完成'), 2)
        self.assertIn('来源标识', log)
        self.assertNotIn('token=secret', log)

    def test_publish_media_logs_player_error_before_returning_failure(self):
        solver = solver_stub()
        solver._publish_scope = None
        solver._publish_media_durations = {}
        solver.publish_parser = MagicMock()
        solver.publish_parser.group_submitted.return_value = True
        solver._publish_scoped_groups.side_effect = lambda states: states
        solver._should_stop.return_value = False
        media = MagicMock()
        media.get_property.return_value = ''
        media.get_attribute.return_value = ''
        wrapper = MagicMock(id='wrapper-1')
        wrapper.get_attribute.side_effect = {'data-lexical-node-type': 'insert-audio'}.get
        wrapper.find_elements.return_value = [media]
        solver.driver.find_elements.return_value = [wrapper]
        solver.driver.execute_script.side_effect = [
            None, None, None, 1.0, {'ended': False, 'error': True}, None,
        ]

        class ImmediateWait:
            def __init__(self, driver, timeout):
                self.driver = driver

            def until(self, predicate):
                return predicate(self.driver)

        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('unipus_helper.solver.publish_flow.WebDriverWait', ImmediateWait), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = m.AISolver._publish_play_task_media(solver)

        self.assertIsNone(result)
        self.assertIn('媒体 1/1 (音频)', output.getvalue())
        self.assertIn('播放失败，播放器报告错误', output.getvalue())

    def test_only_ended_playback_returns_success(self):
        handler = self.handler()
        handler.driver.execute_script.side_effect = [{'current': 10, 'ended': True, 'duration': 10}]
        self.assertTrue(handler._wait_for_video_complete(object(), 10))
        handler.driver.execute_script.side_effect = [{'current': 9.9, 'ended': False, 'duration': 10}]
        with patch.object(m.time, 'time', side_effect=[0, 0, 0, 40]):
            self.assertFalse(handler._wait_for_video_complete(object(), 10))

    def test_handle_propagates_playback_result(self):
        handler = self.handler()
        handler._check_video_completed = lambda: False
        handler._play_video_and_handle_popups = lambda: False
        self.assertFalse(handler.handle(m.Question(1, 'Watch', m.QuestionType.VIDEO, None)))

    def test_popup_handling_pause_extends_video_timeout(self):
        handler = self.handler()
        handler._handling_popup = threading.Event()
        handler._handling_popup.set()
        handler.stop_requested.wait = MagicMock(side_effect=lambda _: (handler._handling_popup.clear(), False)[1])
        handler.driver.execute_script.side_effect = [{'current': 320, 'ended': True, 'duration': 320}]
        # start=0, popup_start=150, popup_end=240 (90s paused -> effective elapsed 150 < max_wait 190)
        with patch.object(m.time, 'time', side_effect=[0, 150, 240]):
            self.assertTrue(handler._wait_for_video_complete(object(), 320))

    def test_stalled_video_auto_resumes_when_no_popup(self):
        handler = self.handler()
        handler._handling_popup = threading.Event()
        handler.stop_requested.wait = MagicMock(return_value=False)
        handler._find_popup_question = MagicMock(return_value=None)
        handler._resume_video_if_paused = MagicMock(return_value=True)
        handler.driver.execute_script.side_effect = [
            {'current': 297, 'ended': False, 'duration': 320},
            {'current': 297, 'ended': False, 'duration': 320},
            {'current': 320, 'ended': True, 'duration': 320},
        ]
        with patch.object(m.time, 'time', side_effect=[0, 0, 0, 4, 4, 6]):
            self.assertTrue(handler._wait_for_video_complete(object(), 320))
        handler._resume_video_if_paused.assert_called_once()

    def test_popup_monitor_resumes_video_and_clears_handling_flag(self):
        handler = self.handler()
        handler._handling_popup = threading.Event()
        handler.video_transcript = 'Video transcript.'
        handler.stop_requested.wait = MagicMock(return_value=False)
        popup = MagicMock()
        popup.is_displayed.return_value = True
        popup.text = 'Question 1'
        handler._find_popup_question = MagicMock(side_effect=[popup, None])
        handler._parse_popup_question = MagicMock(return_value={
            'question': 'Q?',
            'options': [{'letter': 'A', 'text': 'One'}, {'letter': 'B', 'text': 'Two'}],
        })
        seen_handling = []
        def select_answer(_):
            seen_handling.append(handler._handling_popup.is_set())
            return 'A'
        handler._intelligent_select_answer = MagicMock(side_effect=select_answer)
        handler._click_option = MagicMock(return_value=True)
        handler._click_submit_if_exists = MagicMock(return_value=True)
        handler._resume_video_if_paused = MagicMock(side_effect=lambda: (handler.stop_monitoring.set(), True)[1])
        handler._monitor_popup_questions()
        self.assertEqual(seen_handling, [True])
        self.assertFalse(handler._handling_popup.is_set())
        handler._resume_video_if_paused.assert_called_once()

    def test_popup_ai_uses_configured_model_budget_and_exact_letter(self):
        handler = self.handler()
        handler.config = SimpleNamespace(model='deepseek-reasoner', temperature=0.3, max_tokens=32768)
        handler.video_transcript = 'The speaker mentions solar energy as the main solution.'
        handler.analyzer_client = MagicMock()
        handler.analyzer_client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='Based on the video, the answer is C.'))]
        )
        question_data = {
            'question': 'What is the main solution?',
            'options': [
                {'letter': 'A', 'text': 'Coal power'},
                {'letter': 'B', 'text': 'Wind turbines'},
                {'letter': 'C', 'text': 'Solar energy'},
            ],
        }
        chosen = handler._intelligent_select_answer(question_data)
        self.assertEqual(chosen, 'C')
        kwargs = handler.analyzer_client.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs['model'], 'deepseek-reasoner')
        self.assertGreaterEqual(kwargs['max_tokens'], 512)

    def test_popup_ai_handles_none_content_from_reasoning_model(self):
        handler = self.handler()
        handler.config = SimpleNamespace(model='deepseek-reasoner', temperature=0.3, max_tokens=2048)
        handler.video_transcript = 'Solar energy is highlighted throughout the clip.'
        handler.analyzer_client = MagicMock()
        handler.analyzer_client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=None))]
        )
        question_data = {
            'question': 'What is highlighted?',
            'options': [
                {'letter': 'A', 'text': 'Coal power'},
                {'letter': 'B', 'text': 'Solar energy'},
            ],
        }
        self.assertEqual(handler._intelligent_select_answer(question_data), 'B')


class LoginTests(QuietTests):
    def test_failed_login_input_never_prints_credentials(self):
        for exception in (False, True):
            with self.subTest(exception=exception):
                element = MagicMock()
                element.parent.execute_script.return_value = 'OLD_SECRET'
                element.get_attribute.return_value = 'OLD_SECRET'
                if exception:
                    element.parent.execute_script.side_effect = ValueError('NEW_SECRET')
                    element.send_keys.side_effect = ValueError('NEW_SECRET')
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertFalse(m.UCampusBot._fill_login_input(element, 'NEW_SECRET', '密码'))
                self.assertNotIn('NEW_SECRET', output.getvalue())
                self.assertNotIn('OLD_SECRET', output.getvalue())


class PublishImageTests(QuietTests):
    def test_publish_choice_passes_required_image(self):
        solver = solver_stub()
        node = MagicMock()
        question = m.Question(1, 'Which picture?', m.QuestionType.SINGLE_CHOICE, node)
        solver.publish_parser = MagicMock()
        solver.publish_parser.unsupported = []
        solver.publish_parser.parse_group.return_value = [question]
        solver.publish_parser._question_nodes.return_value = [node]
        solver.publish_executor = MagicMock()
        solver.publish_executor.execute.return_value = False
        solver._publish_fill_format_hint.return_value = ''
        solver._publish_prepare_ai_items.side_effect = (
            lambda *args, **kwargs: m.AISolver._publish_prepare_ai_items(solver, *args, **kwargs)
        )
        solver._requires_image_context = lambda questions: m.AISolver._requires_image_context(solver, questions)
        solver._question_screenshot.return_value = b'image'
        self.assertFalse(m.AISolver._publish_answer_group(solver, node, 'single_choice_group', 'key'))
        self.assertEqual(solver.ai_client.ask.call_args.kwargs['screenshot'], b'image')
        self.assertTrue(solver.ai_client.ask.call_args.kwargs['require_image'])

    def test_required_image_unavailable_prevents_api_request(self):
        client = object.__new__(m.OpenAICompatibleClient)
        client.client = MagicMock()
        self.assertIsNone(client.ask('Look at the picture', require_image=True))
        client.client.chat.completions.create.assert_not_called()


class UnitSelectionTests(QuietTests):
    def state(self, active=False, ready=True, linked=False, signature='old'):
        return dict(active=active, ready=ready, linked=linked, signature=signature)

    def until_once(self, predicate):
        if not predicate(None):
            raise TimeoutException('unit did not change')
        return True

    def test_inactive_or_stale_task_panel_blocks_unit_selection(self):
        for after in (self.state(), self.state(active=True), self.state(active=True, ready=False)):
            with self.subTest(after=after):
                driver = MagicMock()
                driver.find_elements.return_value = [MagicMock()]
                driver.execute_script.side_effect = [self.state(), None, after]
                with patch('unipus_helper.course_catalog.WebDriverWait') as wait:
                    wait.return_value.until.side_effect = self.until_once
                    with self.assertRaises(TimeoutException):
                        select_course_unit(driver, object())

    def test_confirmed_unit_panel_can_be_used(self):
        for after in (self.state(active=True, linked=True), self.state(active=True, signature='new')):
            with self.subTest(after=after):
                driver = MagicMock()
                driver.execute_script.side_effect = [self.state(), None, after]
                with patch('unipus_helper.course_catalog.WebDriverWait') as wait:
                    wait.return_value.until.side_effect = self.until_once
                    select_course_unit(driver, object())

    def test_delayed_unit_panel_waits_until_content_changes(self):
        driver = MagicMock()
        previous_task = MagicMock()
        previous_task.is_displayed.return_value = True
        driver.find_elements.return_value = [previous_task]
        driver.execute_script.side_effect = [
            self.state(), None, self.state(), self.state(active=True, ready=False),
            self.state(active=True), self.state(active=True, signature='new')]
        def until_ready(predicate):
            for _ in range(3):
                self.assertFalse(predicate(None))
            self.assertTrue(predicate(None))
        with patch('unipus_helper.course_catalog.WebDriverWait') as wait:
            wait.return_value.until.side_effect = until_ready
            select_course_unit(driver, object())

    def test_stopped_unit_selection_never_clicks(self):
        driver = MagicMock()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(TimeoutException):
            select_course_unit(driver, object(), stop)
        driver.execute_script.assert_not_called()

    def selected_solver(self):
        solver = solver_stub()
        solver.driver.current_url = 'directory'
        rows = solver.directory_rows = [{'index': 0, 'name': 'Practicing', 'section': 'Collocation'}]

        def execute_script(script, *args):
            if script == 'arguments[0].click();':  # 点击目录任务后页面跳到任务页
                solver.driver.current_url = 'https://ucontent.unipus.cn/task'
                return None
            return rows
        solver.driver.execute_script.side_effect = execute_script
        unit = MagicMock()
        unit.get_attribute.return_value = 'id-unit2-tab'
        container = MagicMock()
        container.find_elements.return_value = [unit]
        task = MagicMock()
        task.find_element.return_value.text = 'Practicing'
        solver.driver.find_elements.return_value = [task]
        tab = {'l1_title': 'Practicing', '_element': object(), '_unit_idx': 1,
               '_unit_id': 'unit2', 'section': 'Collocation', '_section_title': 'Collocation'}
        return solver, container, tab

    def test_failed_unit_switch_never_opens_same_named_task(self):
        solver, container, tab = self.selected_solver()
        with patch.object(page_waits, 'WebDriverWait') as wait, \
                patch('unipus_helper.solver.task_flow.select_course_unit', side_effect=TimeoutException('locked')):
            wait.return_value.until.return_value = container
            self.assertEqual(m.AISolver._process_selected_tab(solver, tab, 1, 2, 'Chapter', 'directory'), 'skipped')
        solver._process_tab_with_accumulation.assert_not_called()

    def test_context_is_reset_before_reading_materials_are_loaded(self):
        solver, container, tab = self.selected_solver()
        solver.ai_client = object.__new__(m.OpenAICompatibleClient)
        solver.ai_client.force_reset('previous')
        passage = 'Reference text with enough detail to provide the reading context for this task.'
        solver._load_reading_context.side_effect = lambda *args, **kwargs: solver.ai_client.add_passage_if_new(passage)
        def process_tab(*_args):
            m.AISolver._ensure_reading_context_for_ai(solver)
            return bool(solver.ai_client.material_messages)
        solver._process_tab_with_accumulation.side_effect = process_tab
        with patch.object(page_waits, 'WebDriverWait') as wait, \
                patch('unipus_helper.solver.task_flow.select_course_unit'):
            wait.return_value.until.return_value = container
            self.assertEqual(m.AISolver._process_selected_tab(solver, tab, 1, 2, 'Chapter', 'directory'), 'done')
        self.assertIn(passage, str(solver.ai_client.material_messages))

    def test_section_mismatch_blocks_same_named_task(self):
        solver, container, tab = self.selected_solver()
        solver.directory_rows[0]['section'] = 'Other section'
        with patch.object(page_waits, 'WebDriverWait') as wait, \
                patch('unipus_helper.solver.task_flow.select_course_unit'):
            wait.return_value.until.return_value = container
            self.assertEqual(m.AISolver._process_selected_tab(solver, tab, 1, 2, 'Chapter', 'directory'), 'skipped')
        solver._process_tab_with_accumulation.assert_not_called()

    def test_scan_does_not_label_old_tasks_as_locked_unit(self):
        catalog = CourseCatalogMixin()
        catalog.driver = MagicMock()
        catalog.driver.current_url = 'https://example.test/directory'
        catalog.solver = SimpleNamespace(_is_publish_page=lambda: False)
        catalog.gui_log_queue = queue.Queue()
        catalog.logger = MagicMock()
        catalog.WebDriverWait = MagicMock()
        catalog.EC = m.EC
        catalog.By = m.By
        unit = MagicMock()
        unit.get_attribute.return_value = 'id-unit2-tab'
        catalog.WebDriverWait.return_value.until.return_value.find_elements.return_value = [unit]
        catalog.driver.execute_script.side_effect = ['Unit 2', False]
        with patch('unipus_helper.course_catalog.select_course_unit', side_effect=TimeoutException('locked')):
            self.assertEqual(catalog._scan_course_directory(), [])
        self.assertEqual(catalog.driver.execute_script.call_count, 2)


class Issue73ReliabilityTests(QuietTests):
    def _selected_unit_solver(self):
        solver = solver_stub()
        solver.driver.current_url = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/20001217174'
        solver.driver.title = 'U校园'
        unit = MagicMock()
        unit.get_attribute.return_value = 'id-unit5-tab'
        container = MagicMock()
        container.find_elements.return_value = [unit]
        task = MagicMock()
        task.is_displayed.return_value = True
        task.find_element.return_value.text = 'Reading'
        solver.driver.find_elements.return_value = [task]
        tab = {
            'l1_title': 'Reading',
            '_element': object(),
            '_unit_idx': 4,
            '_unit_id': 'unit5',
            'section': 'Unit test',
            '_section_title': 'Unit test',
        }
        return solver, container, tab

    def test_directory_reload_recovers_from_spa_timeout(self):
        solver, container, tab = self._selected_unit_solver()
        solver.driver.execute_script.side_effect = [
            {'url': solver.driver.current_url, 'title': 'U校园', 'body_head': '加载中'},
            {'url': solver.driver.current_url, 'title': 'U校园', 'body_head': '正在加载菜单…'},
            [{'index': 0, 'name': 'Reading', 'section': 'Unit test'}],
            None,
        ]
        click_script = solver.driver.execute_script.side_effect
        def execute_script(script, *args):
            result = next(click_script)
            if script == 'arguments[0].click();':  # 点击目录任务后页面跳到任务页
                solver.driver.current_url = 'https://ucontent.unipus.cn/task'
            return result
        solver.driver.execute_script.side_effect = execute_script
        with patch.object(page_waits, 'WebDriverWait') as wait, \
                patch('unipus_helper.solver.task_flow.select_course_unit'):
            wait.return_value.until.side_effect = [
                TimeoutException('spa slow 1'),
                TimeoutException('spa slow 2'),
                container,
            ]
            status = m.AISolver._process_selected_tab(
                solver, tab, 1, 2, 'Ch', solver.driver.current_url
            )
        self.assertEqual(status, 'done')
        self.assertEqual(solver.driver.get.call_count, 3)

    def test_unit_switch_error_log_strips_stacktrace_and_includes_page_state(self):
        solver, container, tab = self._selected_unit_solver()
        solver.driver.execute_script.return_value = {
            'url': 'https://ucloud.unipus.cn/app/cmgt/resource-detail/123',
            'title': 'U校园',
            'body_head': '正在加载菜单…',
        }
        buf = io.StringIO()
        with patch.object(page_waits, 'WebDriverWait') as wait, \
                patch('unipus_helper.solver.task_flow.select_course_unit',
                             side_effect=TimeoutException('Message: \nStacktrace:\n\tGetHandleVerifier [0x00007F]')), \
                contextlib.redirect_stdout(buf):
            wait.return_value.until.return_value = container
            status = m.AISolver._process_selected_tab(
                solver, tab, 1, 2, 'Ch', solver.driver.current_url
            )
        self.assertEqual(status, 'skipped')
        out = buf.getvalue()
        self.assertNotIn('GetHandleVerifier', out)
        self.assertIn('TimeoutException', out)
        self.assertIn('正在加载菜单…', out)
        self.assertIn('https://ucloud.unipus.cn/app/cmgt/resource-detail/123', out)

    def test_select_course_unit_handles_identical_signature_after_settle(self):
        driver = MagicMock()
        previous_task = MagicMock()
        previous_task.is_displayed.return_value = True
        driver.find_elements.return_value = [previous_task]
        same_before = {'active': False, 'ready': True, 'linked': False, 'signature': 'same', 'taskCount': 45}
        same_active = {'active': True, 'ready': True, 'linked': False, 'signature': 'same', 'taskCount': 45}
        not_ready = {'active': True, 'ready': False, 'linked': False, 'signature': 'same', 'taskCount': 0}
        driver.execute_script.side_effect = [
            same_before, None, same_active, not_ready, same_active, same_active, same_active
        ]

        def until_loop(predicate):
            self.assertFalse(predicate(None))  # active -> starts timer
            self.assertFalse(predicate(None))  # not_ready -> resets timer
            self.assertFalse(predicate(None))  # active again -> starts timer at t=2.0
            self.assertFalse(predicate(None))  # t=3.0 -> < 2.5s
            self.assertTrue(predicate(None))   # t=4.6 -> >= 2.5s

        with patch('unipus_helper.course_catalog.WebDriverWait') as wait, \
                patch('unipus_helper.course_catalog.time.monotonic', side_effect=[0.0, 2.0, 3.0, 4.6]):
            wait.return_value.until.side_effect = until_loop
            select_course_unit(driver, object(), stable_same_signature_sec=2.5)

    def test_my_voice_upload_waits_until_uploading_finishes_or_toast_succeeds(self):
        executor = m.AnswerExecutor(MagicMock())
        question = m.Question(1, 'Project', m.QuestionType.MY_VOICE_TEXT, MagicMock())

        executor.driver.execute_script.side_effect = [
            {'has_item': True, 'uploading': True, 'toast_success': False, 'toast_fail': False, 'fallback': False},
            {'has_item': True, 'uploading': True, 'toast_success': False, 'toast_fail': False, 'fallback': False},
            {'has_item': True, 'uploading': False, 'toast_success': True, 'toast_fail': False, 'fallback': False},
        ]
        with patch.object(m.time, 'monotonic', side_effect=[0.0, 0.2, 0.6, 1.0]):
            self.assertTrue(executor._wait_my_voice_upload_ready(question, timeout=20))

        js_code = executor.driver.execute_script.call_args[0][0]
        self.assertIn('.media-status-done', js_code)
        self.assertIn('.media-status-uploading', js_code)

        executor.driver.execute_script.side_effect = [
            {'has_item': True, 'uploading': False, 'toast_success': False, 'toast_fail': True, 'fallback': False},
        ]
        with patch.object(m.time, 'monotonic', side_effect=[0.0, 0.2]):
            self.assertFalse(executor._wait_my_voice_upload_ready(question, timeout=20))

        executor.driver.execute_script.return_value = {
            'has_item': True, 'uploading': True, 'toast_success': False, 'toast_fail': False, 'fallback': False
        }
        executor.driver.execute_script.side_effect = None
        with patch.object(m.time, 'monotonic', side_effect=[0.0, 0.5, 21.0]):
            self.assertFalse(executor._wait_my_voice_upload_ready(question, timeout=20))

    def test_submit_wait_extends_timeout_during_icorrect_grading_without_resubmit(self):
        solver = solver_stub()
        btn = object()
        solver._find_visible_submit_button.side_effect = [btn, btn, None]
        solver.driver.find_element.return_value.text = 'Please wait'
        solver.driver.execute_script.side_effect = [
            {'reqCount': 1, 'inFlight': 0, 'gradingPending': True, 'submitSucceeded': False, 'lastError': ''},
            '',
            {'reqCount': 2, 'inFlight': 0, 'gradingPending': True, 'submitSucceeded': False, 'lastError': ''},
            '评测中',
        ]
        with patch.object(m.time, 'time', side_effect=[0, 10, 22, 25]):
            self.assertTrue(m.AISolver._wait_for_submit_complete(solver, timeout=18, grading_timeout=60))
        solver.executor.submit.assert_not_called()

    def test_submit_wait_retries_submit_after_info_overlay_dismissed_and_aborts_on_validation_error(self):
        solver = solver_stub()
        calls = {'n': 0}
        def dialog_side_effect():
            calls['n'] += 1
            if calls['n'] == 1:
                solver._last_dialog_kind = 'info_overlay'
                return True
            solver._last_dialog_kind = None
            return False
        solver._handle_confirm_dialog.side_effect = dialog_side_effect
        solver.driver.execute_script.return_value = {
            'reqCount': 0, 'inFlight': 0, 'gradingPending': False, 'submitSucceeded': False, 'lastError': ''
        }
        solver._find_visible_submit_button.return_value = None
        with patch.object(m.time, 'time', side_effect=[0, 1, 2]):
            self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        solver.executor.submit.assert_called_once()

        solver2 = solver_stub()
        def validation_dialog():
            solver2._last_dialog_kind = 'validation_error'
            solver2._last_dialog_text = '还有3道题没有作答'
            return True
        solver2._handle_confirm_dialog.side_effect = validation_dialog
        with patch.object(m.time, 'time', side_effect=[0, 1]):
            self.assertFalse(m.AISolver._wait_for_submit_complete(solver2))
        solver2.executor.submit.assert_not_called()

    def test_confirm_dialog_scoped_to_modals_and_supports_submit_button(self):
        solver = solver_stub()
        solver.driver.execute_script.return_value = {'kind': 'confirm', 'text': '确认提交?'}
        self.assertTrue(m.AISolver._handle_confirm_dialog(solver))
        self.assertEqual(solver._last_dialog_kind, 'confirm')
        js_code = solver.driver.execute_script.call_args[0][0]
        self.assertIn('[role="dialog"]', js_code)
        self.assertIn('确认提交', js_code)
        self.assertIn('提交', js_code)
        self.assertIn('取消', js_code)

    def test_confirm_pending_is_reported_without_waiting(self):
        solver = solver_stub()
        solver.driver.execute_script.return_value = {'kind': 'confirm_pending', 'text': '确定提交吗？'}
        self.assertTrue(m.AISolver._handle_confirm_dialog(solver))
        self.assertEqual(solver._last_dialog_kind, 'confirm_pending')
        solver.stop_requested.wait.assert_not_called()


CONFIRM_FIXTURE = '''<!doctype html><meta charset="utf-8">
<div class="ant-modal-wrap"><div class="ant-modal" role="dialog"><div class="ant-modal-content">
  <div class="ant-modal-body">! 本单元仅记录第一次作答的得分，确定提交吗？</div>
  <div class="ant-modal-footer"><button class="cancel">取 消</button><button class="ok">确 定</button></div>
</div></div></div>
<script>window.clicks = []; document.querySelectorAll('button').forEach((b) =>
  b.addEventListener('click', () => window.clicks.push(b.className)));</script>'''


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class ConfirmDialogBrowserTests(unittest.TestCase):
    """在真实 Chrome 里跑 _handle_confirm_dialog 的脚本：脚本语法错误会被静默吞掉，只能这样验。"""

    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-confirm-test-')))
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', f'--user-data-dir={profile}', '--window-size=1000,700',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check'):
            options.add_argument(arg)
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        html = CONFIRM_FIXTURE
        for word in ('本单元仅记录第一次作答的得分，确定提交吗？', '取 消', '确 定'):
            html = html.replace(word, ''.join(f'&#{ord(ch)};' for ch in word))
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        self.solver = SimpleNamespace(driver=self.driver, _should_stop=lambda: False,
                                      stop_requested=MagicMock())
        self.solver.stop_requested.wait.return_value = False

    def handle(self):
        found = m.AISolver._handle_confirm_dialog(self.solver)
        return found, self.solver._last_dialog_kind

    def clicks(self):
        return self.driver.execute_script('return window.clicks;')

    def test_confirm_button_is_not_clicked_again_within_cooldown(self):
        self.assertEqual(self.handle(), (True, 'confirm'))
        self.assertEqual(self.handle(), (True, 'confirm_pending'))
        self.assertEqual(self.clicks(), ['ok'])
        self.driver.execute_script(
            "document.querySelector('.ok').__unipusConfirmClickedAt = Date.now() - 5000;")
        self.assertEqual(self.handle(), (True, 'confirm'))
        self.assertEqual(self.clicks(), ['ok', 'ok'])

    def test_leaving_or_transparent_dialog_is_ignored(self):
        for script in ("document.querySelector('.ant-modal').classList.add('ant-zoom-leave', 'ant-zoom-leave-active');",
                       "document.querySelector('.ant-modal-wrap').style.opacity = '0';"):
            with self.subTest(script=script):
                self.setUp()
                self.driver.execute_script(script)
                self.assertEqual(self.handle(), (False, None))
                self.assertEqual(self.clicks(), [])

    def test_success_dialog_is_acknowledged(self):
        self.driver.execute_script("""
            document.querySelector('.ant-modal-body').textContent = '提交成功';
            document.querySelector('.cancel').remove();
            document.querySelector('.ok').textContent = '我知道了';
        """)
        self.assertEqual(self.handle(), (True, 'success_dialog'))
        self.assertEqual(self.clicks(), ['ok'])


if __name__ == '__main__':
    unittest.main()
