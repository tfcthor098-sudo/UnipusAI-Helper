import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from UnipusAI_Helper import AISolver, Config, Question, QuestionType
from unipus_helper.native_ui import ConfigEditor


class NoLiveScoreControlTests(unittest.TestCase):
    def _legacy_config(self, raw_target=90):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / 'config.json'
        path.write_text(json.dumps({
            'username': 'fixture-user', 'password': 'test-only',
            'target_accuracy': raw_target, 'score_threshold': 90,
            'record_score_threshold': 70,
        }), encoding='utf-8')
        return path

    def test_legacy_target_no_longer_changes_real_score_threshold(self):
        solver = object.__new__(AISolver)
        solver.config = Config.from_json(self._legacy_config())
        solver._last_question_types = {QuestionType.FILL_IN}
        self.assertTrue(solver._score_is_abnormal(85))
        self.assertFalse(solver._score_is_abnormal(90))
        solver._last_question_types = {QuestionType.RECORD}
        self.assertFalse(solver._score_is_abnormal(85))
        self.assertTrue(solver._score_is_abnormal(69))

    def test_legacy_setting_is_ignored_then_removed_on_explicit_ui_save(self):
        path = self._legacy_config(raw_target='outdated-value')
        self.assertEqual(Config.from_json(path).score_threshold, 90)
        self.assertIn('target_accuracy', json.loads(path.read_text(encoding='utf-8')))
        editor = ConfigEditor(path)
        editor.save({})
        self.assertTrue(editor.completed)
        self.assertNotIn('target_accuracy', json.loads(path.read_text(encoding='utf-8')))

    def test_legacy_chunked_fill_does_not_change_answers_at_old_90_target(self):
        solver = object.__new__(AISolver)
        solver.config = Config.from_json(self._legacy_config())
        solver.stop_requested = threading.Event()
        solver.ai_client = MagicMock()
        solver.prompt_builder = MagicMock()
        solver.prompt_builder.build.return_value = 'Complete the notes.'
        solver._question_screenshot = lambda questions: None
        solver.executor = MagicMock()
        solver.executor._strip_given_prefix.side_effect = lambda hint, answer: answer
        solver.executor._fill_text_input_verified.return_value = True
        words = ['depleted', 'work', 'solar', 'transmit it', 'grid', 'rules',
                 'rechargeable', 'losing it', 'liquid fuels', 'optimistic']
        solver.ai_client.ask.side_effect = [
            '\n'.join(f'{index}. {answer}' for index, answer in enumerate(words[:8], 1)),
            '\n'.join(f'{index}. {answer}' for index, answer in enumerate(words[8:], 9)),
        ]
        question = Question(number=1, text='Notes', q_type=QuestionType.FILL_IN,
                            element=None, inputs=[object() for _ in words])
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            self.assertTrue(solver._answer_chunked_fill(question))
        self.assertEqual([call.args[1] for call in solver.executor._fill_text_input_verified.call_args_list], words)
        self.assertNotIn('刻意错答', captured.getvalue())


if __name__ == '__main__':
    unittest.main()
