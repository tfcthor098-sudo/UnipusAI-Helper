import unittest
from unittest.mock import MagicMock, patch

import UnipusAI_Helper as app
from test_task_safety import QuietTests, solver_stub


class LegacyQuestionProgressTests(QuietTests):
    def setUp(self):
        super().setUp()
        self.solver = solver_stub()
        self.rows = {}
        self.coverage = []
        self.solver._track_questions = MagicMock(side_effect=self.track_questions)
        self.solver._track_question = MagicMock(side_effect=self.update_question)
        self.solver._track_question_coverage = MagicMock(side_effect=self.coverage.append)

    def track_questions(self, questions, location, *, coverage=None):
        if coverage:
            self.coverage.append(coverage)
        keys = [(location, index, question.text) for index, question in enumerate(questions)]
        for key in keys:
            self.rows.setdefault(key, ('pending', ''))
        return keys

    def update_question(self, key, status, detail=''):
        self.rows[key] = (status, detail)

    def process(self):
        return app.AISolver._process_current_tab_content(self.solver, 'chapter', 'task', 0, 0)

    @staticmethod
    def question(number, label):
        return app.Question(number, label, app.QuestionType.SINGLE_CHOICE, None)

    def test_incomplete_parse_keeps_seen_questions_without_submitting(self):
        self.solver.parser.incomplete = True
        self.assertFalse(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'Choose')][0], 'pending')
        self.assertIn('列表不完整', self.coverage[-1])
        self.solver.executor.execute.assert_not_called()
        self.solver.executor.submit.assert_not_called()

    def test_filled_and_failed_questions_remain_distinct(self):
        first = self.question(1, 'First')
        second = self.question(2, 'Second')
        self.solver.parser.parse_all.return_value = ([first, second], '')
        self.solver.executor.execute.side_effect = [True, False]
        self.solver._repair_questions.return_value = 0
        self.assertFalse(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'First')][0], 'filled')
        self.assertEqual(self.rows[('第1页', 1, 'Second')][0], 'unknown')
        self.solver.executor.submit.assert_not_called()

    def test_submission_timeout_does_not_mark_question_done(self):
        self.solver._wait_for_submit_complete.return_value = False
        self.assertFalse(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'Choose')], ('filled', '已填写，未确认提交。'))
        self.solver.executor.submit.assert_called_once_with()

    def test_repaired_question_is_marked_done_only_after_confirming_submit(self):
        self.solver.executor.execute.side_effect = [False, True]
        self.solver._repair_questions.side_effect = lambda *args, **kwargs: app.AISolver._repair_questions(
            self.solver, *args, **kwargs
        )

        def submit():
            self.assertEqual(self.rows[('第1页', 0, 'Choose')][0], 'filled')
            return True

        self.solver.executor.submit.side_effect = submit
        self.assertTrue(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'Choose')][0], 'done')

    def test_turning_page_is_not_submission_confirmation(self):
        self.solver.parser.parse_all.side_effect = [
            ([self.question(1, 'Page one')], ''),
            ([self.question(1, 'Page two')], ''),
        ]
        self.solver._generate_questions_signature.side_effect = ['first-page', 'second-page']
        self.solver._find_next_question_button.side_effect = [object(), None]
        self.solver._wait_for_content_change.return_value = True
        with patch.object(app.WebDriverHelper, 'safe_click', return_value=True):
            self.assertTrue(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'Page one')], ('filled', '已填写；翻页前未确认本页提交。'))
        self.assertEqual(self.rows[('第2页', 0, 'Page two')][0], 'done')

    def test_chunked_fill_reports_verified_partial_count(self):
        input_count = 9
        question = app.Question(
            1, 'Multiple blanks', app.QuestionType.FILL_IN, None,
            inputs=[object() for _ in range(input_count)],
            banked_blanks=[{} for _ in range(input_count)],
        )
        self.solver.parser.parse_all.return_value = ([question], '')
        self.solver._answer_chunked_fill.side_effect = lambda *args, **kwargs: app.AISolver._answer_chunked_fill(
            self.solver, *args, **kwargs
        )
        self.solver.ai_client.ask.side_effect = ['1. one\n2. two', '9. nine']
        self.solver._parse_numbered_map.side_effect = app.AISolver._parse_numbered_map
        self.solver.executor._fill_text_input_verified.side_effect = [True, True, False]
        self.assertFalse(self.process())
        self.assertEqual(self.rows[('第1页', 0, 'Multiple blanks')], ('partial', '已校验 2/9 空。'))
        self.solver.executor.submit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
