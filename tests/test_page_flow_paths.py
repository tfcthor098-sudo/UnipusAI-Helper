"""_process_current_tab_content 的控制流快照（整理方案 01 拆分前补齐）。

逐条固定各阶段的提前返回、continue/break、return True 路径和关键调用，拆分前后都必须通过。
"""
from __future__ import annotations

import itertools
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import UnipusAI_Helper as m
from unipus_helper.homework import MANUAL_SUBMIT
from unipus_helper.web_helper import WebDriverHelper
from test_task_safety import QuietTests, solver_stub

QT = m.QuestionType
HASH = 'chapter|task|0|0|direction'


def question(number=1, q_type=QT.SINGLE_CHOICE, **kwargs):
    return m.Question(number, f'Q{number}', q_type, None, **kwargs)


def sso_sequence(*values):
    """_is_currently_on_sso 依次返回 values，用完后一直返回 False。"""
    remaining = iter(values)
    return patch.object(m.AISolver, '_is_currently_on_sso', side_effect=lambda *_: next(remaining, False))


class PageFlowPathTests(QuietTests):
    def setUp(self):
        super().setUp()
        self.solver = solver_stub()
        self.solver._track_questions.side_effect = (
            lambda questions, location, **_: [f'{location}#{q.number}' for q in questions])

    def page(self, *questions_, directions=''):
        return (list(questions_), directions)

    def run_tab(self, **kwargs):
        return m.AISolver._process_current_tab_content(self.solver, 'chapter', 'task', 0, 0, **kwargs)

    def statuses(self):
        return [(call.args[0], call.args[1]) for call in self.solver._track_question.call_args_list]

    def two_pages(self, first, second):
        self.solver.parser.parse_all.side_effect = [first, second]
        self.solver._generate_questions_signature.side_effect = ['p1', 'p2']
        self.solver._find_next_question_button.side_effect = [object(), None]


class EntryTests(PageFlowPathTests):
    def test_stop_before_start(self):
        self.solver._should_stop.return_value = True
        self.assertFalse(self.run_tab())
        self.solver.parser.parse_all.assert_not_called()

    def test_sso_on_entry_that_cannot_recover_is_auth_failed(self):
        self.solver._recover_sso_login.return_value = False
        with sso_sequence(True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'auth_failed')

    def test_sso_on_entry_still_there_after_relogin_is_auth_failed(self):
        with sso_sequence(True, True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'auth_failed')

    def test_entry_relogin_counts_so_loop_does_not_relogin_again(self):
        with sso_sequence(True, False, True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'auth_failed')
        self.solver._recover_sso_login.assert_called_once()

    def test_processed_task_is_skipped(self):
        self.solver.processed_hashes.add(HASH)
        self.assertFalse(self.run_tab())
        self.solver.parser.parse_all.assert_not_called()

    def test_empty_direction_hash_uses_no_direction(self):
        self.solver._generate_content_hash_from_direction.return_value = 'empty'
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.processed_hashes, {'chapter|task|0|0|no_direction'})

    def test_publish_page_is_delegated(self):
        self.solver._is_publish_page.return_value = True
        for result in (False, True):
            with self.subTest(result=result):
                self.solver._process_publish_content.return_value = result
                self.assertEqual(self.run_tab(), result)
                self.assertEqual(bool(self.solver.processed_hashes), result)
        self.solver.parser.parse_all.assert_not_called()

    def test_low_score_redo_failure_stops(self):
        self.solver._prepare_selected_low_score_redo.return_value = False
        self.assertFalse(self.run_tab())
        self.solver.parser.parse_all.assert_not_called()

    def test_answer_api_reset_unless_prepared(self):
        self.run_tab()
        self.solver._answer_api_reset_tab.assert_called_once()
        self.solver._answer_api_reset_tab.reset_mock()
        self.solver.processed_hashes.clear()
        self.run_tab(api_prepared=True)
        self.solver._answer_api_reset_tab.assert_not_called()


class PagePreparationTests(PageFlowPathTests):
    def test_sso_mid_task_relogs_in_once_and_rereads_page(self):
        with sso_sequence(False, True, False):
            self.assertTrue(self.run_tab())
        self.solver._recover_sso_login.assert_called_once()
        self.solver.parser.parse_all.assert_called_once()

    def test_sso_mid_task_can_land_on_publish_page(self):
        self.solver._is_publish_page.side_effect = [False, True]
        self.solver._process_publish_content.return_value = True
        with sso_sequence(False, True, False):
            self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.processed_hashes, {HASH})
        self.solver.parser.parse_all.assert_not_called()

    def test_stop_in_loop(self):
        self.solver._should_stop.side_effect = [False, True]
        self.assertFalse(self.run_tab())
        self.solver.parser.parse_all.assert_not_called()

    def test_media_preprocess_failure_stops(self):
        for name in ('_preprocess_video_if_needed', '_preprocess_audio_if_needed'):
            with self.subTest(method=name):
                self.solver = solver_stub()
                getattr(self.solver, name).return_value = False
                self.assertFalse(self.run_tab())
                self.solver.parser.parse_all.assert_not_called()

    def test_official_coverage_only_preprocesses_video_without_asr(self):
        self.solver._answer_api_covers_current_page.return_value = True
        self.run_tab()
        self.assertTrue(self.solver._preprocess_video_if_needed.call_args_list[0].kwargs['skip_transcription'])
        self.assertIs(self.solver._preprocess_audio_if_needed.call_args_list[0].kwargs['skip_transcription'],
                      False)

    def test_record_only_page_skips_media_preprocess(self):
        self.solver._is_skipped_record_only_page.return_value = True
        self.run_tab()
        self.solver._skip_transcription.assert_not_called()


class ParsePageTests(PageFlowPathTests):
    def test_incomplete_parse_stops_and_tracks_coverage(self):
        self.solver.parser.incomplete = True
        self.assertFalse(self.run_tab())
        self.assertIn('coverage', self.solver._track_questions.call_args.kwargs)
        self.solver.executor.execute.assert_not_called()

    def test_reading_passage_wait_failure_stops(self):
        self.solver._wait_for_reading_passage.return_value = False
        self.assertFalse(self.run_tab())
        self.solver.executor.execute.assert_not_called()

    def test_same_signature_after_page_turn_stops(self):
        self.solver._find_next_question_button.side_effect = [object(), None]
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertFalse(self.run_tab())
        self.assertIn('未确认翻页', self.solver._track_question_coverage.call_args.args[0])

    def test_question_types_accumulate(self):
        self.solver._last_question_types = {QT.TEXT}
        self.run_tab()
        self.assertEqual(self.solver._last_question_types, {QT.TEXT, QT.SINGLE_CHOICE})


class SpecialHandlerTests(PageFlowPathTests):
    def handler(self, handles=True, only=None):
        handler = MagicMock()
        handler.can_handle.side_effect = lambda q: only is None or q.q_type == only
        handler.handle.return_value = handles
        self.solver.content_handlers = [handler]
        return handler

    def test_video_completes_task_without_answering(self):
        handler = self.handler()
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.VIDEO))
        self.assertTrue(self.run_tab())
        handler.set_active_tab.assert_called_once_with('task|0|0')
        self.assertEqual(self.solver.processed_hashes, {HASH})
        self.assertEqual(self.statuses(), [('第1页#1', 'done')])
        self.solver.executor.execute.assert_not_called()
        self.solver.executor.submit.assert_not_called()

    # 旧版播放器计分视频弹题页（如 Critical thinking skill）：底部有可用「提 交」，播完、答完弹题后要提交。
    def scored_video(self):
        handler = self.handler()
        self.solver._has_video_page_submit_button.return_value = True
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.VIDEO))
        return handler

    def test_scored_video_page_is_submitted_after_playback(self):
        handler = self.scored_video()
        with patch('unipus_helper.solver.page_flow._install_submit_network_hook') as hook:
            self.assertTrue(self.run_tab())
        handler.handle.assert_called_once()
        hook.assert_called_once_with(self.solver.driver)
        self.solver.executor.submit.assert_called_once()
        self.solver._wait_for_submit_complete.assert_called_once()
        self.assertEqual(self.solver.processed_hashes, {HASH})
        self.assertEqual(self.statuses(), [('第1页#1', 'done')])
        self.solver.executor.execute.assert_not_called()

    def test_scored_video_page_unconfirmed_submit_stays_retryable(self):
        self.scored_video()
        self.solver._wait_for_submit_complete.return_value = False
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'error')
        self.assertFalse(self.solver.processed_hashes)
        self.assertEqual(self.statuses(), [('第1页#1', 'filled')])

    def test_scored_video_page_submit_click_failure_does_not_wait(self):
        self.scored_video()
        self.solver.executor.submit.return_value = False
        self.assertFalse(self.run_tab())
        self.solver._wait_for_submit_complete.assert_not_called()
        self.assertEqual(self.solver._last_tab_outcome, 'error')
        self.assertFalse(self.solver.processed_hashes)

    def test_scored_video_page_in_homework_is_left_for_manual_submit(self):
        self.scored_video()
        self.solver._page_submit_override = MagicMock(return_value=MANUAL_SUBMIT)
        self.assertFalse(self.run_tab())
        self.solver._page_submit_override.assert_called_once()
        self.solver.executor.submit.assert_not_called()
        self.assertEqual(self.solver._last_tab_outcome, MANUAL_SUBMIT)
        self.assertFalse(self.solver.processed_hashes)
        self.assertEqual(self.statuses(), [('第1页#1', 'filled')])

    def test_scored_video_page_failed_playback_is_not_submitted(self):
        self.scored_video().handle.return_value = False
        self.assertFalse(self.run_tab())
        self.solver.executor.submit.assert_not_called()
        self.assertEqual(self.statuses(), [('第1页#1', 'unknown')])

    def test_discussion_board_needs_ai(self):
        self.handler()
        self.solver._ai_available.return_value = False
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.DISCUSSION_BOARD))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'skipped_no_ai')

    def test_discussion_board_posted_completes_task(self):
        self.handler()
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.DISCUSSION_BOARD))
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.processed_hashes, {HASH})

    def test_failed_handler_stops(self):
        self.handler(handles=False)
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.VIDEO))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'unknown')])

    def test_audio_is_played_then_other_questions_answered(self):
        self.handler(only=QT.AUDIO)
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.AUDIO), question(2))
        self.assertTrue(self.run_tab())
        self.solver.executor.execute.assert_called_once()
        self.assertEqual(self.solver.executor.execute.call_args.args[0].number, 2)

    def test_self_check_page_is_submitted_without_ai(self):
        self.handler()
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.SELF_CHECK))
        self.assertTrue(self.run_tab())
        self.solver.executor.submit.assert_called_once()
        self.solver.ai_client.ask.assert_not_called()
        self.assertEqual(self.statuses(), [('第1页#1', 'filled'), ('第1页#1', 'done')])

    def test_self_check_unconfirmed_submit_stops(self):
        self.handler()
        self.solver._wait_for_submit_complete.return_value = False
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.SELF_CHECK))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses()[-1], ('第1页#1', 'filled'))


class RecordQuestionTests(PageFlowPathTests):
    def record(self, number=1, **items):
        return question(number, QT.RECORD, record_items=[items or {'url': 'audio.mp3'}])

    def test_records_are_answered_then_page_submitted(self):
        self.solver.parser.parse_all.return_value = self.page(self.record())
        self.assertTrue(self.run_tab())
        self.solver.executor.execute.assert_called_once()
        self.assertEqual(self.solver.executor.execute.call_args.args[1], '')
        self.solver.executor.submit.assert_called_once()
        self.solver.ai_client.ask.assert_not_called()

    def test_unfinished_record_stops(self):
        self.solver.executor.execute.return_value = False
        self.solver.parser.parse_all.return_value = self.page(self.record())
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'unknown')])

    def test_record_without_tts_is_left_pending(self):
        self.solver._tts.return_value.enabled = False
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.ORAL_ALOUD))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'pending')])
        self.solver.executor.execute.assert_not_called()

    def test_record_script_needs_ai(self):
        self.solver._ai_available.return_value = False
        self.solver.parser.parse_all.return_value = self.page(self.record(url='', text=''))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'skipped_no_ai')

    def test_record_with_generated_script(self):
        self.solver._speaking_script_for.return_value = 'My script'
        self.solver.parser.parse_all.return_value = self.page(self.record(url='', text=''), directions='D')
        self.assertTrue(self.run_tab())
        self.solver._speaking_script_for.assert_called_once()
        self.assertEqual(self.solver._speaking_script_for.call_args.args[1], 'D')
        self.assertEqual(self.solver.executor.execute.call_args.args[1], 'My script')

    def test_self_submitting_records_need_no_submit_button(self):
        self.solver.executor.submit.return_value = False
        self.solver.parser.parse_all.return_value = self.page(question(1, QT.ORAL_ALOUD))
        self.assertTrue(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'done')])

    def test_vocabulary_tab_switch_rereads_page(self):
        self.solver._needs_vocabulary.return_value = True
        self.solver._harvest_from_vocabulary_tab.return_value = True
        self.solver.parser.parse_all.return_value = self.page(self.record())
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.parser.parse_all.call_count, 2)

    def test_vocabulary_tab_switch_drops_prefetch_for_remaining_questions(self):
        # 只有录音题需要词汇表：后面的 AI 题不会再切一次词汇页，丢弃预取只能发生在录音题这一步。
        self.solver._needs_vocabulary.side_effect = lambda qs: any(q.q_type == QT.RECORD for q in qs)
        self.solver._harvest_from_vocabulary_tab.return_value = True
        self.solver.parser.parse_all.return_value = self.page(self.record(), question(2))
        prefetch = MagicMock(materials=(), elapsed=0.0)
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='page-one'))
        prefetch.wait.assert_not_called()
        self.solver.ai_client.ask.assert_called_once()

    def test_vocabulary_tab_switch_failure_stops(self):
        self.solver._needs_vocabulary.return_value = True
        self.solver._harvest_from_vocabulary_tab.return_value = None
        self.solver.parser.parse_all.return_value = self.page(self.record())
        self.assertFalse(self.run_tab())
        self.solver.executor.execute.assert_not_called()

    def test_skipped_records_only_task_is_skipped_record(self):
        self.solver._skip_record_mode.return_value = 'all'
        self.solver.parser.parse_all.return_value = self.page(self.record())
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'skipped_record')
        self.assertEqual(self.statuses(), [('第1页#1', 'pending')])

    def test_skipped_records_after_answered_pages_finish_task(self):
        self.solver._skip_record_mode.return_value = 'all'
        self.two_pages(self.page(question(1)), self.page(self.record(2)))
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.processed_hashes, {HASH})


class NormalQuestionTests(PageFlowPathTests):
    def test_official_answers_fill_page_without_ai(self):
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
        self.solver._answer_api_page_answers.return_value = ['B']
        self.assertTrue(self.run_tab())
        self.solver.executor.execute.assert_called_once()
        self.assertEqual(self.solver.executor.execute.call_args.args[1], 'B')
        self.solver.ai_client.ask.assert_not_called()
        self.assertFalse(self.solver.executor._exact_official_mode)
        self.solver._question_screenshot.assert_called_once_with([])

    def test_official_answers_drop_prefetch(self):
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
        self.solver._answer_api_page_answers.return_value = ['B']
        prefetch = MagicMock(materials=(), elapsed=0.0)
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='page-one'))
        prefetch.wait.assert_not_called()

    def test_official_answers_skip_ai_context(self):
        # 官方答案填满整页就不再补材料，也不要求配置 AI。
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
        self.solver._answer_api_page_answers.return_value = ['B']
        self.solver._ai_available.return_value = False
        self.assertTrue(self.run_tab())
        self.solver._ensure_reading_context_for_ai.assert_not_called()
        self.assertEqual(self.solver._extract_passage.call_count, 1)  # 只有解析阶段那一次
        self.solver.ai_client.add_passage_if_new.assert_not_called()

    def test_abandoned_answer_api_is_not_used(self):
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=True)
        self.run_tab()
        self.solver._answer_api_page_answers.assert_not_called()

    def test_partial_official_answers_fall_back_to_ai(self):
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
        self.solver._answer_api_page_answers.return_value = ['B', '']
        self.solver.parser.parse_all.return_value = self.page(question(1), question(2))
        self.assertTrue(self.run_tab())
        self.solver.ai_client.ask.assert_called_once()
        self.assertEqual(self.solver.executor.execute.call_count, 3)

    def test_no_ai_marks_pending_and_skips(self):
        self.solver._ai_available.return_value = False
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'skipped_no_ai')
        self.assertEqual(self.statuses(), [('第1页#1', 'pending')])

    def test_refreshed_reading_context_rereads_and_drops_prefetch(self):
        self.solver._ensure_reading_context_for_ai.return_value = True
        prefetch = MagicMock(materials=(), elapsed=0.0)
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='page-one'))
        self.assertEqual(self.solver.parser.parse_all.call_count, 2)
        prefetch.wait.assert_not_called()
        self.solver.ai_client.ask.assert_called_once()

    def test_refreshed_page_that_is_incomplete_stops(self):
        self.solver._ensure_reading_context_for_ai.return_value = True
        self.solver.parser.parse_all.side_effect = [self.page(question(1)), self.page(question(1))]
        incomplete = iter([False, True])
        type(self.solver.parser).incomplete = property(lambda _: next(incomplete, True))
        self.addCleanup(delattr, type(self.solver.parser), 'incomplete')
        self.assertFalse(self.run_tab())
        self.solver.ai_client.ask.assert_not_called()

    def test_material_preprocess_failure_stops(self):
        self.solver._preprocess_video_if_needed.side_effect = [True, False]
        self.assertFalse(self.run_tab())
        self.solver.ai_client.ask.assert_not_called()

    def test_fallback_passage_is_added(self):
        self.solver._extract_passage.return_value = 'Passage'
        self.run_tab()
        self.solver.ai_client.add_passage_if_new.assert_called_with('Passage')

    def test_large_fill_uses_chunked_fill(self):
        self.solver._answer_chunked_fill.return_value = True
        self.solver.parser.parse_all.return_value = self.page(
            question(1, QT.FILL_IN, inputs=[object()] * 9), directions='D')
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver._answer_chunked_fill.call_args.args[1], 'D')
        self.solver.ai_client.ask.assert_not_called()
        self.solver.executor.execute.assert_not_called()

    def test_prefetched_answer_is_used(self):
        prefetch = MagicMock(materials=(), elapsed=1.0)
        prefetch.wait.return_value = '1. C'
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='page-one'))
        self.solver.ai_client.ask.assert_not_called()
        self.solver._extract_single_answer.assert_called_once_with('1. C', 1)

    def test_prefetch_ignored_when_signature_differs(self):
        prefetch = MagicMock(materials=(), elapsed=1.0)
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='other'))
        prefetch.wait.assert_not_called()
        self.solver.ai_client.ask.assert_called_once()

    def test_empty_prefetch_falls_back_to_ai(self):
        prefetch = MagicMock(materials=(), elapsed=1.0)
        prefetch.wait.return_value = None
        self.assertTrue(self.run_tab(prefetch=prefetch, prefetch_signature='page-one'))
        self.solver.ai_client.ask.assert_called_once()

    def test_retry_hint_asks_without_memory(self):
        self.solver._retry_hint = 'retry'
        self.solver.prompt_builder.build.return_value = 'PROMPT'
        with patch.object(m.AISolver, '_with_retry_answers', return_value='PROMPT+') as retry:
            self.assertTrue(self.run_tab())
        retry.assert_called_once_with(self.solver, 'PROMPT')
        self.assertEqual(self.solver.ai_client.ask.call_args.args[0], 'PROMPT+')
        self.assertIs(self.solver.ai_client.ask.call_args.kwargs['remember'], False)

    def test_empty_ai_response_stops(self):
        self.solver.ai_client.ask.return_value = ''
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'pending')])
        self.solver.executor.submit.assert_not_called()

    def test_sorting_answer_is_reordered_by_transcript(self):
        sorting = question(1, QT.SORTING, options=[m.Option('A', 'a', None), m.Option('B', 'b', None)])
        self.solver.parser.parse_all.return_value = self.page(sorting)
        self.solver.ai_client.ask.return_value = 'B A'
        self.solver.executor._parse_sorting_order.return_value = ['B', 'A']
        self.solver._reorder_sorting_by_transcript.return_value = ['A', 'B']
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.executor.execute.call_args.args[1], 'A B')

    def test_failed_write_is_repaired(self):
        self.solver.executor.execute.return_value = False
        self.solver.executor.last_text_write_failed = False
        self.solver.executor.last_dropdown_open_failed = False
        self.solver._repair_questions.return_value = 1
        self.assertTrue(self.run_tab())
        self.solver._repair_questions.assert_called_once()

    def test_unrepaired_write_stops(self):
        self.solver.executor.execute.return_value = False
        self.solver.executor.last_text_write_failed = False
        self.solver.executor.last_dropdown_open_failed = False
        self.solver._repair_questions.return_value = 0
        self.assertFalse(self.run_tab())
        self.solver.executor.submit.assert_not_called()


class SmallBranchTests(PageFlowPathTests):
    def test_loop_relogin_that_lands_on_sso_again_is_auth_failed(self):
        with sso_sequence(False, True, True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'auth_failed')

    def test_official_coverage_without_video_skips_preprocess(self):
        self.solver._answer_api_covers_current_page.return_value = True
        self.solver._has_video_on_page.return_value = False
        self.solver._has_audio_on_page.return_value = False
        self.run_tab()
        self.solver._preprocess_video_if_needed.assert_not_called()

    def test_record_without_script_is_left_pending(self):
        self.solver._speaking_script_for.return_value = ''
        self.solver.parser.parse_all.return_value = self.page(
            question(1, QT.RECORD, record_items=[{'url': '', 'text': ''}]))
        self.assertFalse(self.run_tab())
        self.assertEqual(self.statuses(), [('第1页#1', 'pending')])

    def test_official_answer_write_failure_falls_back_to_ai(self):
        self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
        self.solver._answer_api_page_answers.return_value = ['B']
        self.solver.executor.execute.side_effect = [False, True]
        self.assertTrue(self.run_tab())
        self.assertEqual(self.statuses()[0], ('第1页#1', 'unknown'))
        self.solver.ai_client.ask.assert_called_once()

    def test_vocabulary_for_ai_questions(self):
        self.solver._needs_vocabulary.return_value = True
        for switched, result, parses in ((None, False, 1), (False, True, 1), (True, True, 2)):
            with self.subTest(switched=switched):
                self.solver = solver_stub()
                self.solver._needs_vocabulary.return_value = True
                self.solver._harvest_from_vocabulary_tab.return_value = switched
                self.assertEqual(self.run_tab(), result)
                self.assertEqual(self.solver.parser.parse_all.call_count, parses)

    def test_question_without_answer_goes_to_repair(self):
        self.solver._extract_single_answer.return_value = ''
        self.solver._repair_questions.return_value = 1
        self.assertTrue(self.run_tab())
        self.assertEqual(self.solver._repair_questions.call_args.args[0][0].number, 1)
        self.solver.executor.execute.assert_not_called()


class StopAtEveryCheckpointTests(PageFlowPathTests):
    """从第 N 次 _should_stop() 起一直返回 True：结果必须是 False、不标记完成，且之后不再有任何页面动作。"""

    def watched(self):
        return (self.solver.parser.parse_all, self.solver.executor.execute, self.solver.executor.submit,
                self.solver.ai_client.ask, self.solver._repair_questions, self.solver._answer_chunked_fill,
                self.solver._speaking_script_for, WebDriverHelper.safe_click)

    def sweep(self, configure):
        self.solver = solver_stub()
        configure()
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertTrue(self.run_tab(), '不注入停止时这个场景必须能完成')
            total = self.solver._should_stop.call_count
        self.assertGreater(total, 3)
        for stop_at in range(1, total + 1):
            with self.subTest(stop_at=stop_at):
                self.solver = solver_stub()
                configure()
                with patch.object(WebDriverHelper, 'safe_click', return_value=True):
                    seen = {'calls': 0, 'snapshot': None}

                    def should_stop():
                        seen['calls'] += 1
                        if seen['calls'] >= stop_at:
                            if seen['snapshot'] is None:
                                seen['snapshot'] = [mock.call_count for mock in self.watched()]
                            return True
                        return False

                    self.solver._should_stop.side_effect = should_stop
                    self.assertFalse(self.run_tab())
                    self.assertEqual([mock.call_count for mock in self.watched()], seen['snapshot'])
                self.assertFalse(self.solver.processed_hashes)

    def test_single_page_answered_by_ai(self):
        self.sweep(lambda: None)

    def test_two_pages(self):
        self.sweep(lambda: self.two_pages(self.page(question(1)), self.page(question(2))))

    def test_records_and_ai_questions(self):
        def configure():
            self.solver._speaking_script_for.return_value = 'script'
            self.solver.parser.parse_all.return_value = self.page(
                question(1, QT.RECORD, record_items=[{'url': '', 'text': ''}]), question(2))
        self.sweep(configure)

    def test_official_answers_and_large_fill(self):
        def configure():
            self.solver.answer_api = SimpleNamespace(enabled=True, abandoned=False)
            self.solver._answer_api_page_answers.return_value = ['B', '']
            self.solver._answer_chunked_fill.return_value = True
            self.solver.parser.parse_all.return_value = self.page(
                question(1), question(2, QT.FILL_IN, inputs=[object()] * 9))
        self.sweep(configure)

    def test_special_handlers(self):
        def configure():
            handler = MagicMock()
            handler.can_handle.side_effect = lambda q: q.q_type in (QT.AUDIO, QT.SELF_CHECK)
            handler.handle.return_value = True
            self.solver.content_handlers = [handler]
            self.solver.parser.parse_all.return_value = self.page(
                question(1, QT.AUDIO), question(2, QT.SELF_CHECK), question(3))
        self.sweep(configure)


class PageTurnAndSubmitTests(PageFlowPathTests):
    def test_two_pages_are_answered_and_submitted(self):
        self.two_pages(self.page(question(1)), self.page(question(2)))
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.executor.execute.call_count, 2)
        self.solver.executor.submit.assert_called_once()
        self.assertIn('最后一页', self.solver._track_question_coverage.call_args.args[0])
        self.assertIn(('第1页#1', 'filled'), self.statuses())
        self.assertIn(('第2页#2', 'done'), self.statuses())

    def test_each_page_asks_ai_for_its_own_answer(self):
        # 第 2 页不能沿用第 1 页的 AI 回答。
        self.two_pages(self.page(question(1)), self.page(question(2)))
        self.solver.ai_client.ask.side_effect = ['1. A', '2. B']
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertTrue(self.run_tab())
        self.assertEqual(self.solver.ai_client.ask.call_count, 2)
        self.assertEqual([c.args for c in self.solver._extract_single_answer.call_args_list],
                         [('1. A', 1), ('2. B', 2)])

    def test_click_failure_stops(self):
        self.solver._find_next_question_button.return_value = object()
        with patch.object(WebDriverHelper, 'safe_click', return_value=False):
            self.assertFalse(self.run_tab())

    def test_page_limit_stops_after_fifty_pages(self):
        counter = itertools.count()
        self.solver._generate_questions_signature.side_effect = lambda _q: f'p{next(counter)}'
        self.solver._find_next_question_button.return_value = object()
        with patch.object(WebDriverHelper, 'safe_click', return_value=True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver.parser.parse_all.call_count, 50)

    def test_missing_submit_button_is_error(self):
        self.solver.executor.submit.return_value = False
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'error')
        self.assertEqual(self.statuses()[-1], ('第1页#1', 'filled'))

    def test_page_without_answer_widgets_is_skipped(self):
        self.solver.parser.parse_all.return_value = self.page()
        self.solver.parser.non_answer_containers = 2
        self.solver._page_needs_answer.return_value = False
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'skipped')

    def test_empty_page_is_error(self):
        self.solver.parser.parse_all.return_value = self.page()
        self.solver.parser.non_answer_containers = 0
        self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'error')

    def test_empty_page_after_sso_kick_relogs_in_and_retries(self):
        self.solver.parser.parse_all.side_effect = [self.page(), self.page(question(1))]
        with sso_sequence(False, False, True, False):
            self.assertTrue(self.run_tab())
        self.solver._recover_sso_login.assert_called_once()
        self.assertEqual(self.solver.parser.parse_all.call_count, 2)

    def test_empty_page_on_sso_after_relogin_is_auth_failed(self):
        self.solver.parser.parse_all.return_value = self.page()
        with sso_sequence(True, False, False, True):
            self.assertFalse(self.run_tab())
        self.assertEqual(self.solver._last_tab_outcome, 'auth_failed')

    def test_success_reports_and_marks_done(self):
        self.assertTrue(self.run_tab())
        self.solver._answer_api_report.assert_called_once()
        self.assertEqual(self.solver._last_tab_outcome, 'done')
        self.assertEqual(self.solver.processed_hashes, {HASH})
