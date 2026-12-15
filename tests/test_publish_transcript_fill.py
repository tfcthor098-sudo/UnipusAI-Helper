import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from selenium.common.exceptions import JavascriptException

from UnipusAI_Helper import AISolver, Config, Question, QuestionType
from unipus_helper.question_progress import QuestionProgress
from unipus_helper.transcript_fill import verify_evidence_response


ANSWERS = ['used up', 'inexpensive and accessible', 'solar', 'transport power',
           'electrical energy network', 'infrastructure', 'lightweight',
           'adding cost', 'chemical energy', 'optimistic']
QUOTES = [
    'Fossil fuels will be used up within a century.',
    'Renewable energy must become inexpensive and accessible.',
    'We can generate electricity using solar energy.',
    'We still have to transport power over long distances.',
    'That calls for a connected electrical energy network.',
    'Changing the infrastructure would help.',
    'Engineers can build lightweight batteries.',
    'Can they transport more without adding cost?',
    'Sunlight can be converted into chemical energy.',
    'There is reason to be optimistic.',
]
TRANSCRIPT = '\n'.join(QUOTES)


def response_items():
    return [dict(blank=number, answer=answer, quote=quote)
            for number, (answer, quote) in enumerate(zip(ANSWERS, QUOTES), 1)]


class PublishTranscriptFillTests(unittest.TestCase):
    def setUp(self):
        self.solver = object.__new__(AISolver)
        solver = self.solver
        solver.stop_requested = threading.Event()
        config_dir = self.enterContext(tempfile.TemporaryDirectory())
        config_file = Path(config_dir) / 'config.json'
        config_file.write_text(json.dumps({'username': 'fixture', 'password': 'test-only',
                                           'target_accuracy': 90}), encoding='utf-8')
        solver.config = Config.from_json(config_file)
        solver.driver = MagicMock()
        solver.ai_client = MagicMock()
        solver.video_handler = SimpleNamespace(transcriber=MagicMock())
        solver._publish_scope = SimpleNamespace(start_anchor='current', block_only=False,
                                                title='Viewing and synthesizing', select=MagicMock())
        solver._publish_scope.select.side_effect = lambda driver, states: [
            state for state in states if state['element'].id != 'outside'
        ]
        solver._publish_media_durations = {'video': 262, 'cue': 1}
        self.group = MagicMock(id='group')
        self.group.find_elements.return_value = []
        self.video = self._wrapper('video')
        self.cue = self._wrapper('cue')
        self.outside = self._wrapper('outside')
        solver.driver.find_elements.return_value = [self.video, self.cue, self.outside]
        solver.driver.execute_script.return_value = True
        solver.driver.execute_async_script.return_value = TRANSCRIPT
        solver._publish_build_group_prompt = MagicMock(return_value='Fill in ten blanks.')
        solver._question_screenshot = MagicMock(return_value=None)
        solver._requires_image_context = MagicMock(return_value=False)
        solver._publish_wait_group_rendered = MagicMock(return_value=True)
        solver._publish_group_in_scope = MagicMock(return_value=True)
        solver._publish_processed_groups = set()
        solver._publish_submitted_count = MagicMock(return_value=0)
        solver._publish_group_index = MagicMock(return_value=0)
        solver.publish_executor = MagicMock()
        solver.publish_executor.dismiss_rules_popup.return_value = False
        solver.publish_executor.find_submit_button.return_value = None
        solver.publish_parser = MagicMock()
        solver.publish_parser.unsupported = []
        solver.publish_parser.collect_groups.return_value = [{'element': self.group}]
        solver.publish_parser.group_key.return_value = 'group'
        solver.publish_parser.group_submitted.return_value = False
        solver.publish_parser.group_direction.return_value = 'Watch the video and complete the notes.'
        self.question = Question(number=1, text='They will be (1) within a century.', q_type=QuestionType.FILL_IN,
                                 element=MagicMock(), inputs=[MagicMock() for _ in ANSWERS], blank_count=len(ANSWERS))
        solver.publish_parser.parse_group.return_value = [self.question]
        solver.publish_parser._question_nodes.return_value = [self.question.element]
        self.task = {}
        solver._question_progress = QuestionProgress(self.task)
        solver.ai_client.ask.return_value = json.dumps(response_items())

    @staticmethod
    def _wrapper(identifier):
        media = MagicMock()
        media.get_property.return_value = f'https://media.invalid/{identifier}.mp4'
        wrapper = MagicMock(id=identifier)
        wrapper.find_elements.return_value = [media]
        wrapper.get_attribute.side_effect = {'data-lexical-node-type': 'insert-video', 'data-video-url': ''}.get
        return wrapper

    def _run_group(self):
        with patch('UnipusAI_Helper.PublishPlayer.reset'), patch('UnipusAI_Helper.time.sleep'), \
                patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context:
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            context.return_value.enter.return_value = True
            return self.solver._publish_answer_group(self.group, 'fill_blanks_group', 'group')

    def _assert_held(self, reason):
        self.assertFalse(self._run_group())
        self.solver.publish_executor.execute.assert_not_called()
        self.solver.publish_executor.submit.assert_not_called()
        rows, _ = self.task['_question_progress']
        self.assertIn('待人工确认', rows[0]['detail'])
        self.assertIn(reason, rows[0]['detail'])

    def test_task_video_captions_reach_model_and_all_ten_answers_are_written_unchanged(self):
        self.assertEqual(self._run_group(), 'submitted')
        self.assertIn(TRANSCRIPT, self.solver.ai_client.ask.call_args.args[0])
        self.solver.publish_executor.execute.assert_called_once_with(
            self.question, ' '.join(f'{number}.{answer}' for number, answer in enumerate(ANSWERS, 1)))
        self.solver.video_handler.transcriber.transcribe.assert_not_called()
        self.cue.find_elements.assert_not_called()
        self.outside.find_elements.assert_not_called()

    def test_fallback_transcribes_when_captions_are_unavailable(self):
        self.solver.driver.execute_async_script.return_value = ''
        self.solver.video_handler.transcriber.transcribe.return_value = TRANSCRIPT
        self.assertEqual(self._run_group(), 'submitted')
        self.solver.video_handler.transcriber.transcribe.assert_called_once_with(
            'https://media.invalid/video.mp4', language='en')

    def test_missing_captions_and_transcription_hold_before_asking(self):
        self.solver.driver.execute_async_script.return_value = ''
        self.solver.video_handler.transcriber.transcribe.return_value = ''
        self._assert_held('转写未成功')
        self.solver.ai_client.ask.assert_not_called()

    def test_caption_reader_error_still_tries_transcription(self):
        self.solver.driver.execute_async_script.side_effect = JavascriptException('captions unavailable')
        self.solver.video_handler.transcriber.transcribe.return_value = TRANSCRIPT
        self.assertEqual(self._run_group(), 'submitted')
        self.solver.video_handler.transcriber.transcribe.assert_called_once()

    def test_explicit_media_task_without_video_does_not_guess(self):
        self.solver.driver.find_elements.return_value = [self.cue, self.outside]
        self._assert_held('找不到可明确关联')
        self.solver.ai_client.ask.assert_not_called()

    def test_ambiguous_media_hold_before_asking(self):
        self.solver.driver.find_elements.return_value = [self.video, self._wrapper('other')]
        self._assert_held('多个候选媒体')
        self.solver.ai_client.ask.assert_not_called()

    def test_short_pronunciation_clip_after_video_is_not_a_candidate(self):
        # 实测 Unit 4 Viewing and synthesizing：288 秒视频后跟 8 段 1~2.53 秒的单词发音音频
        self.solver._publish_media_durations = {'video': 288.75, 'cue': 2.53}
        self.solver.driver.find_elements.return_value = [self.video, self.cue]
        self.assertEqual(self._run_group(), 'submitted')
        self.cue.find_elements.assert_not_called()

    def test_unknown_duration_media_still_counts_as_ambiguous(self):
        self.solver._publish_media_durations = {'video': 288.75}
        self.solver.driver.find_elements.return_value = [self.video, self._wrapper('unplayed')]
        self._assert_held('多个候选媒体')

    def test_pre_viewing_title_without_media_does_not_hold(self):
        self.solver._publish_scope.title = 'Pre-viewing'
        self.solver.driver.find_elements.return_value = []
        self.assertEqual(self.solver._publish_fill_source(
            self.group, 'Complete the sentences with the words in the box.', True), ('', ''))
        self.solver._publish_scope.title = 'Viewing and synthesizing'
        self.assertIn('找不到可明确关联', self.solver._publish_fill_source(
            self.group, 'Complete the sentences with the words in the box.', True)[1])

    def test_group_media_takes_precedence_over_task_media(self):
        inline = self._wrapper('inline')
        self.group.find_elements.return_value = [inline]
        self.assertEqual(self._run_group(), 'submitted')
        self.solver.driver.find_elements.assert_not_called()
        inline.find_elements.assert_called_once()

    def test_unverifiable_quote_blocks_entire_group(self):
        items = response_items()
        items[3] = dict(blank=4, answer='transmit it', quote='We must transmit it across continents.')
        self.solver.ai_client.ask.return_value = json.dumps(items)
        self._assert_held('第 4 空引用的内容不在音视频原文中')

    def test_verifier_does_not_accept_synonyms_or_excess_words(self):
        answer = json.dumps([dict(blank=1, answer='grid', quote=QUOTES[4])])
        self.assertIn('连续词语', verify_evidence_response(answer, TRANSCRIPT, 1)[1])
        answer = json.dumps([dict(blank=1, answer=ANSWERS[4], quote=QUOTES[4])])
        self.assertIn('词数', verify_evidence_response(answer, TRANSCRIPT, 1, 'Use no more than two words.')[1])
