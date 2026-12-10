import contextlib
import io
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from unipus_helper.question_progress import QuestionProgress

from selenium.common.exceptions import InvalidSessionIdException, StaleElementReferenceException, TimeoutException

from UnipusAI_Helper import (
    AISolver,
    Option,
    PromptBuilder,
    PublishAnswerExecutor,
    PublishPlayer,
    PublishQuestionParser,
    Question,
    QuestionType,
)


class QuietQuizTests(unittest.TestCase):
    def setUp(self):
        capture = contextlib.redirect_stdout(io.StringIO())
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)


class PromptTextDirectionTests(QuietQuizTests):
    def _builder(self):
        return PromptBuilder(SimpleNamespace(accumulated_passages=[]))

    def test_chinese_to_english_translation_prompt(self):
        builder = self._builder()
        q = Question(
            number=1,
            text='中国在绿色能源领域取得了显著进展。',
            q_type=QuestionType.TEXT,
            element=None,
            directions='Translate the following passage into English.',
        )
        prompt = builder.build([q])
        self.assertIn('翻译成英文', prompt)
        self.assertIn('不要保留中文原文或题号', prompt)

    def test_english_to_chinese_ignores_into_english_in_stem(self):
        builder = self._builder()
        q = Question(
            number=1,
            text='The classic novel was first translated into English in 1920.',
            q_type=QuestionType.TEXT,
            element=None,
            directions='Translate the following passage into Chinese.',
        )
        prompt = builder.build([q])
        self.assertIn('翻译成中文', prompt)
        self.assertNotIn('翻译成英文', prompt)

    def test_non_translation_question_with_into_english_is_not_misclassified(self):
        builder = self._builder()
        q = Question(
            number=1,
            text='When was the classic novel translated into English?',
            q_type=QuestionType.TEXT,
            element=None,
            directions='Answer the following question briefly.',
        )
        prompt = builder.build([q])
        self.assertIn('如果不是翻译题，那么只用英文回答', prompt)
        self.assertNotIn('翻译题：', prompt)

    def test_generic_translation_direction_falls_back_by_cjk_presence(self):
        builder = self._builder()
        en_q = Question(
            number=1,
            text='Science advances through careful observation.',
            q_type=QuestionType.TEXT,
            element=None,
            directions='Translation',
        )
        zh_q = Question(
            number=1,
            text='请把这句话翻一下。',
            q_type=QuestionType.TEXT,
            element=None,
            directions='Translation',
        )
        self.assertIn('翻译成中文', builder.build([en_q]))
        self.assertIn('请按题目指示完成翻译', builder.build([zh_q]))

    def test_multi_item_translation_keeps_numbering_instruction(self):
        builder = self._builder()
        q1 = Question(number=1, text='第一句。', q_type=QuestionType.TEXT, element=None)
        q2 = Question(number=2, text='第二句。', q_type=QuestionType.TEXT, element=None)
        prompt = builder.build([q1, q2], global_directions='汉译英')
        self.assertIn('请按题号分别编号输出', prompt)
        self.assertNotIn('不要保留中文原文或题号', prompt)


class BlankSlicingAndGroupPromptTests(QuietQuizTests):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.stop_requested = threading.Event()
        solver.publish_executor = MagicMock(spec=PublishAnswerExecutor)
        solver.publish_parser = MagicMock(spec=PublishQuestionParser)
        solver.prompt_builder = PromptBuilder(SimpleNamespace(accumulated_passages=[]))
        solver.ai_client = MagicMock()
        solver._question_screenshot = lambda questions: None
        solver._requires_image_context = lambda questions: False
        solver._publish_group_in_scope = lambda group: True
        solver._publish_prepare_media = lambda group, **kwargs: True
        solver._publish_wait_group_rendered = lambda group, **kwargs: True
        solver._publish_processed_groups = set()
        solver.driver = MagicMock()
        solver.publish_executor.reveal_group.return_value = True
        solver.publish_executor.dismiss_rules_popup.return_value = False
        solver.publish_executor.find_submit_button.return_value = SimpleNamespace(
            text='提交', is_displayed=lambda: True
        )
        solver.publish_executor.submit.return_value = True
        solver.publish_executor.execute.return_value = True
        return solver

    def test_first_question_slices_multi_question_blank_response(self):
        solver = self._solver()
        q1 = Question(
            number=1,
            text='(1) is important.',
            q_type=QuestionType.FILL_IN,
            element=None,
            blank_count=1,
        )
        q2 = Question(
            number=2,
            text='He has (1) and (2).',
            q_type=QuestionType.FILL_IN,
            element=None,
            blank_count=2,
        )
        self.assertEqual(
            solver._publish_answer_text(q1, '1.practice 2.patience 3.focus', 0, total_blanks=3),
            '1.practice',
        )
        prepared = solver._publish_prepare_answers([q1, q2], '1.practice 2.patience 3.focus')
        self.assertEqual(prepared, [(q1, '1.Practice'), (q2, '1.patience 2.focus')])

    def test_numbered_fill_parser_requires_every_blank_once_in_order(self):
        parser = AISolver._parse_numbered_fill_answers
        self.assertEqual(parser('1. solar\n2. wind', 2), ['solar', 'wind'])
        self.assertIsNone(parser('Please provide the mind-map labels.', 2))
        self.assertIsNone(parser('1. solar\n1. wind', 2))
        self.assertIsNone(parser('1. solar', 2))
        self.assertIsNone(parser('Solar energy includes 1.5 GW.\n2. wind', 2))

    def test_fill_request_holds_when_model_reports_missing_context(self):
        solver = self._solver()
        solver._should_stop = lambda: False
        solver._publish_fill_source = lambda *args, **kwargs: ('', '')
        solver._publish_build_group_prompt = lambda *args, **kwargs: 'Complete all eight blanks.'
        solver._question_screenshot = lambda questions: None
        solver._requires_image_context = lambda questions: False
        solver._publish_hold_for_review = MagicMock()
        solver.ai_client.ask.return_value = '缺少题目上下文：没有读取到思维导图节点。'
        question = Question(
            number=1, text='Eight blanks', q_type=QuestionType.FILL_IN,
            element=MagicMock(), inputs=[MagicMock() for _ in range(8)], blank_count=8,
        )

        result = solver._publish_prepare_ai_items(
            MagicMock(), [question], '', [None], group_type='fill_blanks_group'
        )

        self.assertIsNone(result)
        solver._publish_hold_for_review.assert_called_once()
        self.assertIn('没有读取到思维导图节点', solver._publish_hold_for_review.call_args.args[1])
        self.assertIn('8', solver.ai_client.ask.call_args.args[0])

    def test_publish_ai_item_uses_redo_answers_without_persisting_them(self):
        solver = self._solver()
        solver._should_stop = lambda: False
        solver._publish_build_group_prompt = lambda *args, **kwargs: 'Answer this group.'
        solver._publish_prepare_answers = lambda questions, response, **kwargs: [(questions[0], response)]
        solver._publish_redo_group_key = 'group-1'
        solver.publish_parser.group_key.return_value = 'group-1'
        question = Question(number=1, text='Q', q_type=QuestionType.SINGLE_CHOICE, element=MagicMock())
        solver.ai_client.ask.return_value = 'A'

        with patch.object(AISolver, '_with_retry_answers',
                           return_value='Answer this group. Prior answer: A.', create=True) as add_hint:
            prepared = solver._publish_prepare_ai_items(
                MagicMock(), [question], '', [None], group_type='single_choice_group'
            )

        self.assertEqual(prepared, [(question, 'A')])
        add_hint.assert_called_once_with(solver, 'Answer this group.')
        self.assertEqual(solver.ai_client.ask.call_args.args[0], 'Answer this group. Prior answer: A.')
        self.assertFalse(solver.ai_client.ask.call_args.kwargs['remember'])

    def test_publish_answer_group_passes_total_blanks_for_first_question(self):
        solver = self._solver()
        task = {}
        solver._question_progress = QuestionProgress(task)
        group = MagicMock()
        q1 = Question(
            number=1,
            text='We need (1) today.',
            q_type=QuestionType.FILL_IN,
            element=MagicMock(),
            inputs=[MagicMock()],
            blank_count=1,
        )
        q2 = Question(
            number=2,
            text='She chose (1) and (2).',
            q_type=QuestionType.FILL_IN,
            element=MagicMock(),
            inputs=[MagicMock(), MagicMock()],
            blank_count=2,
        )
        solver.publish_parser.unsupported = []
        solver.publish_parser.group_direction.return_value = 'Choose words from the bank.'
        solver.publish_parser.parse_group.return_value = [q1, q2]
        solver.publish_parser._question_nodes.return_value = [q1.element, q2.element]
        solver._ai_available = lambda: True
        solver.ai_client.ask.return_value = '1.courage 2.wisdom 3.effort'
        solver._publish_submitted_count = lambda: 1
        solver._publish_group_index = lambda key: 0

        with patch('UnipusAI_Helper.PublishPlayer.reset'), \
                patch('unipus_helper.solver.publish_flow.PublishFrameContext') as ctx:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            outcome = solver._publish_answer_group(group, 'fill_blanks_choice_group', 'g1')

        self.assertEqual(outcome, 'submitted')
        details, _ = task['_question_progress']
        self.assertEqual([detail['status'] for detail in details], ['done', 'done'])
        self.assertEqual(
            solver.publish_executor.execute.call_args_list,
            [
                ((q1, '1.courage'),),
                ((q2, '1.wisdom 2.effort'),),
            ],
        )

    def test_publish_rebinds_replaced_fill_group_after_ai_without_requesting_again(self):
        for group_type in ('fill_blanks_group', 'fill_blanks_choice_group'):
            with self.subTest(group_type=group_type):
                self._check_fill_group_replacement(group_type)

    def test_publish_does_not_fill_if_reloaded_question_changed(self):
        self._check_fill_group_replacement('fill_blanks_group', changed=True)

    def test_publish_does_not_fill_after_switching_tasks(self):
        self._check_fill_group_replacement('fill_blanks_group', switched=True)

    def _check_fill_group_replacement(self, group_type, *, changed=False, switched=False):
        solver = self._solver()
        original_group, new_group = MagicMock(), MagicMock()
        original = Question(1, 'We need (1).', QuestionType.FILL_IN, MagicMock(),
                            inputs=[MagicMock()], blank_count=1)
        fresh = Question(1, 'Choose (1).' if changed else original.text, QuestionType.FILL_IN,
                         MagicMock(), inputs=[MagicMock()], blank_count=1)
        solver._publish_group_in_scope = AISolver._publish_group_in_scope.__get__(solver)
        solver._publish_scope_url = 'https://example.test/course-v3:unit/first'
        solver.driver.current_url = solver._publish_scope_url
        solver._publish_scope = MagicMock(title='Sample exercise')
        replaced = False

        def select(driver, states):
            if replaced and any(state['element'] is original_group for state in states):
                raise StaleElementReferenceException('old iframe element')
            return states

        def respond(*args, **kwargs):
            nonlocal replaced
            replaced = True
            if switched:
                solver.driver.current_url = 'https://example.test/course-v3:unit/second'
            return '1. practice'

        solver._publish_scope.select.side_effect = select
        solver._ai_available = lambda: True
        solver.ai_client.ask.side_effect = respond
        solver.publish_parser.unsupported = []
        solver.publish_parser.collect_groups.return_value = [{'element': new_group}]
        solver.publish_parser.group_key.return_value = 'fill-group-1'
        solver.publish_parser.group_submitted.return_value = False
        solver.publish_parser.group_direction.return_value = ''
        solver.publish_parser.parse_group.side_effect = [[original], [fresh]]
        solver.publish_parser._question_nodes.return_value = [original.element]

        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('UnipusAI_Helper.time.sleep'):
            context.return_value.enter.return_value = True
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = solver._publish_answer_group(original_group, group_type, 'fill-group-1')

        solver.ai_client.ask.assert_called_once()
        if changed or switched:
            self.assertFalse(result)
            solver.publish_executor.execute.assert_not_called()
            solver.publish_executor.submit.assert_not_called()
        else:
            self.assertEqual(result, 'submitted')
            solver.publish_executor.execute.assert_called_once_with(fresh, '1.practice')
            self.assertIs(solver.publish_executor.submit.call_args.args[0], new_group)


    def test_tenth_blank_failure_is_reported_as_partial_not_submitted(self):
        solver = self._solver()
        task = {}
        solver._question_progress = QuestionProgress(task)
        question = Question(number=1, text='A ten-blank item', q_type=QuestionType.FILL_IN,
                            element=MagicMock(), inputs=[MagicMock() for _ in range(10)], blank_count=10)
        group = MagicMock()
        solver.publish_parser.unsupported = []
        solver.publish_parser.group_direction.return_value = 'Fill the blanks.'
        solver.publish_parser.parse_group.return_value = [question]
        solver.publish_parser._question_nodes.return_value = [question.element]
        solver._ai_available = lambda: True
        solver.ai_client.ask.return_value = ' '.join(f'{index}. word' for index in range(1, 11))
        executor = PublishAnswerExecutor(solver.driver)
        with patch.object(executor, '_fill_text_input_verified', side_effect=[True] * 9 + [False]):
            def execute_and_record(item, answer):
                result = executor.execute(item, answer)
                solver.publish_executor._verified_input_count = executor._verified_input_count
                return result

            solver.publish_executor.execute.side_effect = execute_and_record
            outcome = solver._publish_answer_group(group, 'fill_blanks_group', 'g1')

        self.assertFalse(outcome)
        solver.publish_executor.submit.assert_not_called()
        details, _ = task['_question_progress']
        self.assertEqual(details[0]['status'], 'partial')
        self.assertIn('9/10 个空', details[0]['detail'])
        self.assertIn('第 10 空', details[0]['detail'])


class ExistingAnswerDetectionTests(QuietQuizTests):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.publish_executor = MagicMock(spec=PublishAnswerExecutor)
        return solver

    def test_detects_selected_options_and_inputs(self):
        solver = self._solver()
        q_choice = Question(
            number=1,
            text='Choose one',
            q_type=QuestionType.SINGLE_CHOICE,
            element=None,
            options=[Option('A', 'yes', None, is_selected=True)],
        )
        self.assertTrue(solver._publish_quiz_has_existing_answer([q_choice]))

        inp_empty = MagicMock()
        inp_empty.get_attribute.return_value = '   '
        q_empty = Question(number=1, text='Q', q_type=QuestionType.FILL_IN, element=None, inputs=[inp_empty])
        self.assertFalse(solver._publish_quiz_has_existing_answer([q_empty]))

        inp_filled = MagicMock()
        inp_filled.get_attribute.return_value = 'hello'
        q_filled = Question(number=1, text='Q', q_type=QuestionType.TEXT, element=None, inputs=[inp_filled])
        self.assertTrue(solver._publish_quiz_has_existing_answer([q_filled]))

    def test_dropdown_placeholders_do_not_false_positive_and_select_is_checked(self):
        solver = self._solver()
        for placeholder in ('请选择', '请选择...', 'Please select', 'Select one', '--- Choose ---'):
            with self.subTest(placeholder=placeholder):
                blank = MagicMock()
                blank.find_elements.return_value = []
                trigger = MagicMock()
                trigger.text = placeholder
                solver.publish_executor._dropdown_blanks.return_value = [blank]
                solver.publish_executor._dropdown_trigger.return_value = trigger
                q_dd = Question(number=1, text='(1)', q_type=QuestionType.DROPDOWN_SELECT, element=MagicMock())
                self.assertFalse(solver._publish_quiz_has_existing_answer([q_dd]))

        # Non-placeholder trigger value => True
        blank_answered = MagicMock()
        blank_answered.find_elements.return_value = []
        trigger_answered = MagicMock()
        trigger_answered.text = 'significant'
        solver.publish_executor._dropdown_blanks.return_value = [blank_answered]
        solver.publish_executor._dropdown_trigger.return_value = trigger_answered
        q_dd = Question(number=1, text='(1)', q_type=QuestionType.DROPDOWN_SELECT, element=MagicMock())
        self.assertTrue(solver._publish_quiz_has_existing_answer([q_dd]))

        # Native <select> value => True when non-placeholder
        sel = MagicMock()
        sel.get_attribute.return_value = 'optionA'
        blank_sel = MagicMock()
        blank_sel.find_elements.side_effect = lambda by, css: [sel] if css == 'select' else []
        solver.publish_executor._dropdown_blanks.return_value = [blank_sel]
        solver.publish_executor._dropdown_trigger.return_value = None
        self.assertTrue(solver._publish_quiz_has_existing_answer([q_dd]))

    def test_link_match_detects_existing_edges(self):
        solver = self._solver()
        group = MagicMock()
        q_link = Question(
            number=1,
            text='1. Left',
            q_type=QuestionType.LINK_MATCH,
            element=group,
            group=group,
        )
        solver.publish_executor._link_edge_count.return_value = 0
        self.assertFalse(solver._publish_quiz_has_existing_answer([q_link]))
        solver.publish_executor._link_edge_count.return_value = 2
        self.assertTrue(solver._publish_quiz_has_existing_answer([q_link]))


class PublishQuizFlowTests(QuietQuizTests):
    def test_result_score_reads_only_explicit_final_score(self):
        cases = [('最终得分：0 分', 0.0), ('最终得分\n89.25 分', 89.2), ('答题卡共计 5 题 5/5', None),
                 ('最终得分：9 / 10', None), ('最终得分：9 分 / 10', None),
                 ('最终得分：102', None), ('最终得分：等待评分', None)]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(AISolver._parse_quiz_result_score(text), expected)

    def _build_solver(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.publish_parser = MagicMock(spec=PublishQuestionParser)
        solver.publish_executor = MagicMock(spec=PublishAnswerExecutor)
        solver.ai_client = MagicMock()
        solver.prompt_builder = PromptBuilder(SimpleNamespace(accumulated_passages=[]))
        solver.stop_requested = threading.Event()
        solver._last_tab_outcome = ''
        solver._publish_scoped_groups = lambda groups: groups
        solver._publish_prepare_media = lambda element: True
        solver._question_screenshot = lambda questions: None
        solver._requires_image_context = lambda questions: False
        solver._ai_available = lambda: True
        solver.publish_executor.execute.return_value = True
        solver.publish_executor._link_edge_count.return_value = 0
        return solver

    def _setup_quiz_entry_mocks(self, solver, body_texts):
        link = MagicMock()
        cover = MagicMock()
        link.find_elements.return_value = [cover]
        frame = MagicMock()
        submit_btn = MagicMock()
        confirm_btn = MagicMock()

        def driver_find_elements(by, value):
            if value == '[data-lexical-node-type="quiz-paper-link"]':
                return [link]
            if value == '[class*="acknowledge_btn__"]':
                return []
            if value == AISolver.QUIZ_SUBMIT_XPATH:
                return [submit_btn]
            return []

        solver.driver.find_elements.side_effect = driver_find_elements
        body_iter = iter(body_texts)
        solver.driver.find_element.side_effect = lambda by, value: SimpleNamespace(
            text=next(body_iter)
        )
        return frame, confirm_btn

    def test_quiz_skips_early_when_ai_unavailable(self):
        solver = self._build_solver()
        solver._ai_available = lambda: False
        link = MagicMock()
        solver.driver.find_elements.return_value = [link]

        with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                patch('UnipusAI_Helper.WebDriverHelper.safe_click') as safe_click:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = solver._publish_process_quiz()

        self.assertFalse(result)
        self.assertEqual(solver._last_tab_outcome, 'skipped_no_ai')
        safe_click.assert_not_called()

    def test_completed_unit_quiz_distinguishes_unavailable_and_unconfirmed_redo(self):
        for redo_result, expected_outcome in ((False, 'redo_unavailable'),
                                              (None, 'redo_unconfirmed')):
            with self.subTest(redo_result=redo_result):
                self._assert_completed_unit_quiz_redo_state(redo_result, expected_outcome)

    def _assert_completed_unit_quiz_redo_state(self, redo_result, expected_outcome):
        solver = self._build_solver()
        solver._redo_current_attempt = True
        solver._prepare_completed_task_redo = MagicMock(return_value=redo_result)
        solver._quiz_result_score = None
        frame, _ = self._setup_quiz_entry_mocks(solver, ['最终得分：20 分'])
        find_elements = solver.driver.find_elements.side_effect
        solver.driver.find_elements.side_effect = lambda by, value: (
            [frame] if value == 'iframe[src*="/learner/testing/"]' else find_elements(by, value)
        )

        with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True), \
                patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            wait_results = iter([True, frame, '最终得分：20 分'])
            wait_cls.return_value.until.side_effect = lambda predicate: next(wait_results)
            result = solver._publish_process_quiz()

        self.assertFalse(result)
        self.assertEqual(solver._quiz_result_score, 20.0)
        self.assertEqual(solver._last_tab_outcome, expected_outcome)
        solver._prepare_completed_task_redo.assert_called_once_with()
        solver.ai_client.ask.assert_not_called()

    def test_quiz_result_requires_final_score_when_editable_questions_remain(self):
        self.assertIsNone(AISolver._parse_quiz_result_score('再次作答'))
        self.assertEqual(AISolver._parse_quiz_result_score('最终得分：20'), 20.0)

    def test_mixed_quiz_passages_scoping_and_submission(self):
        solver = self._build_solver()
        task = {}
        solver._question_progress = QuestionProgress(task)
        frame, confirm_btn = self._setup_quiz_entry_mocks(
            solver,
            ['未作答', '答题卡共计 5 题 4 / 5', '答题卡共计 5 题 5 / 5', '最终得分：100'],
        )

        read_1 = {'type': 'rich_text_read_group', 'kind': 'skip', 'element': MagicMock()}
        choice_state = {'type': 'single_choice_group', 'kind': 'choice', 'element': MagicMock()}
        read_2 = {'type': 'rich_text_read_group', 'kind': 'skip', 'element': MagicMock()}
        fill_state = {'type': 'fill_blanks_choice_group', 'kind': 'fill', 'element': MagicMock()}
        dd_state = {'type': 'fill_blanks_dropdown_group', 'kind': 'dropdown', 'element': MagicMock()}
        tf_state = {'type': 'true_false_group', 'kind': 'true_false', 'element': MagicMock()}
        trans_state = {'type': 'translation_group', 'kind': 'text', 'element': MagicMock()}

        groups = [read_1, choice_state, read_2, fill_state, dd_state, tf_state, trans_state]
        solver.publish_parser.collect_groups.return_value = groups

        def collect_passages(gs):
            out = []
            for item in gs:
                if item is read_1:
                    out.append('Passage One ' * 10)
                elif item is read_2:
                    out.append('Passage Two ' * 10)
            return out

        solver.publish_parser.collect_passages.side_effect = collect_passages

        q_choice = Question(
            number=1, text='Q1', q_type=QuestionType.SINGLE_CHOICE, element=MagicMock(),
            options=[Option('A', 'optA', MagicMock()), Option('B', 'optB', MagicMock())],
        )
        inp_fill_1, inp_fill_2 = MagicMock(), MagicMock()
        inp_fill_1.get_attribute.return_value = ''
        inp_fill_2.get_attribute.return_value = ''
        q_fill_1 = Question(
            number=1, text='(1) is key.', q_type=QuestionType.FILL_IN, element=MagicMock(),
            inputs=[inp_fill_1], blank_count=1,
        )
        q_fill_2 = Question(
            number=2, text='We value (1).', q_type=QuestionType.FILL_IN, element=MagicMock(),
            inputs=[inp_fill_2], blank_count=1,
        )
        dd_blank = MagicMock()
        dd_blank.find_elements.return_value = []
        dd_trigger = MagicMock()
        dd_trigger.text = 'Please select'
        solver.publish_executor._dropdown_blanks.return_value = [dd_blank]
        solver.publish_executor._dropdown_trigger.return_value = dd_trigger
        solver.publish_executor.collect_dropdown_options.return_value = ['alpha', 'beta']
        q_dd = Question(
            number=1, text='Pick (1).', q_type=QuestionType.DROPDOWN_SELECT,
            element=MagicMock(), blank_count=1,
        )
        q_tf = Question(
            number=1, text='TF stem', q_type=QuestionType.TRUE_FALSE, element=MagicMock(),
            options=[Option('T', 'True', MagicMock()), Option('F', 'False', MagicMock())],
        )
        area = MagicMock()
        area.get_attribute.return_value = ''
        q_trans = Question(
            number=1, text='人工智能正在改变世界。', q_type=QuestionType.TEXT,
            element=MagicMock(), inputs=[area],
        )

        group_questions = {
            choice_state['element']: [q_choice],
            fill_state['element']: [q_fill_1, q_fill_2],
            dd_state['element']: [q_dd],
            tf_state['element']: [q_tf],
            trans_state['element']: [q_trans],
        }
        solver.publish_parser.parse_group.side_effect = lambda el, gtype, start: group_questions[el]
        solver.publish_parser._question_nodes.side_effect = lambda el: [q.element for q in group_questions[el]]
        solver.publish_parser.group_direction.side_effect = lambda el: (
            'Translate into English.' if el is trans_state['element'] else 'Directions'
        )

        passages_per_ask = []
        current_passages = []

        def fake_reset(label=''):
            current_passages.clear()

        def fake_add_passage(text):
            current_passages.append(text)

        answers_iter = iter([
            '1.A',
            '1.trust 2.honesty',
            '1.alpha',
            '1.T',
            'Artificial intelligence is changing the world.',
        ])

        def fake_ask(prompt, **kwargs):
            passages_per_ask.append(list(current_passages))
            return next(answers_iter)

        solver.ai_client.force_reset.side_effect = fake_reset
        solver.ai_client.add_passage_if_new.side_effect = fake_add_passage
        solver.ai_client.ask.side_effect = fake_ask

        wait_results = iter([True, frame, True, confirm_btn, '最终得分：100'])
        with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True), \
                patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls, \
                patch.object(solver.stop_requested, 'wait', return_value=False) as wait_progress:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            wait_cls.return_value.until.side_effect = lambda pred: next(wait_results)
            result = solver._publish_process_quiz()

        self.assertTrue(result)
        self.assertEqual(solver._quiz_result_score, 100.0)
        details, _ = task['_question_progress']
        self.assertEqual([detail['status'] for detail in details], ['done'] * 6)
        self.assertEqual(details[-1]['label'], '第 5 组 · 第 1 题')
        wait_progress.assert_called_once_with(0.25)
        # 5 question groups asked; passage 1 scoped to choice, passage 2 to fill/dd/tf, none to translation
        self.assertEqual(
            passages_per_ask,
            [
                ['Passage One ' * 10],
                ['Passage Two ' * 10],
                ['Passage Two ' * 10],
                ['Passage Two ' * 10],
                [],
            ],
        )
        # Dropdown prompt included collected candidate options
        dd_prompt = solver.ai_client.ask.call_args_list[2].args[0]
        self.assertIn('alpha / beta', dd_prompt)
        # Fill group sliced question 1 and normalized sentence-initial capitalization
        self.assertEqual(
            solver.publish_executor.execute.call_args_list,
            [
                ((q_choice, 'A'),),
                ((q_fill_1, '1.Trust'),),
                ((q_fill_2, '1.honesty'),),
                ((q_dd, '1.alpha'),),
                ((q_tf, 'T'),),
                ((q_trans, 'Artificial intelligence is changing the world.'),),
            ],
        )

    def test_prescan_rejects_unsupported_and_mismatched_fill_without_ai_calls(self):
        for scenario in ('unsupported', 'mismatched_fill'):
            with self.subTest(scenario=scenario):
                solver = self._build_solver()
                frame, _ = self._setup_quiz_entry_mocks(solver, ['未作答'])
                if scenario == 'unsupported':
                    groups = [{'type': 'custom_unknown_group', 'kind': 'unknown', 'element': MagicMock()}]
                    solver.publish_parser.collect_groups.return_value = groups
                    solver.publish_parser._kind_from_questions.return_value = 'unknown'
                else:
                    el = MagicMock()
                    groups = [{'type': 'fill_blanks_group', 'kind': 'fill', 'element': el}]
                    solver.publish_parser.collect_groups.return_value = groups
                    inp = MagicMock()
                    inp.get_attribute.return_value = ''
                    q_bad = Question(
                        number=1, text='(1) and (2)', q_type=QuestionType.FILL_IN,
                        element=MagicMock(), inputs=[inp], blank_count=2,
                    )
                    solver.publish_parser.parse_group.return_value = [q_bad]
                    solver.publish_parser._question_nodes.return_value = [q_bad.element]

                wait_results = iter([True, frame, True])
                with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                        patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True), \
                        patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls:
                    ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
                    wait_cls.return_value.until.side_effect = lambda pred: next(wait_results)
                    result = solver._publish_process_quiz()

                self.assertFalse(result)
                solver.ai_client.ask.assert_not_called()
                solver.publish_executor.execute.assert_not_called()

    def test_link_match_with_multiple_nodes_does_not_fail_node_count_check(self):
        solver = self._build_solver()
        frame, confirm_btn = self._setup_quiz_entry_mocks(
            solver,
            ['未作答', '答题卡共计 1 题 1 / 1', '最终得分：100'],
        )
        el = MagicMock()
        solver.publish_parser.collect_groups.return_value = [
            {'type': 'text_match_group', 'kind': 'link_match', 'element': el}
        ]
        q_link = Question(
            number=1, text='1. Item', q_type=QuestionType.LINK_MATCH,
            element=el, group=el,
        )
        solver.publish_parser.parse_group.return_value = [q_link]
        solver.publish_parser._question_nodes.return_value = [MagicMock(), MagicMock()]
        solver.publish_parser.group_direction.return_value = 'Match items'
        solver.ai_client.ask.return_value = '1.A'

        wait_results = iter([True, frame, True, confirm_btn, '最终得分：100'])
        with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True), \
                patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            wait_cls.return_value.until.side_effect = lambda pred: next(wait_results)
            result = solver._publish_process_quiz()

        self.assertTrue(result)
        solver.publish_executor.execute.assert_called_once_with(q_link, '1.A')

    def test_progress_timeout_never_looks_for_submit_button(self):
        for progress_text, expected_detail in (
            ('正在更新', '未能识别已答题数和总题数'),
            ('答题卡共计 2 题 1/2', '最后识别到已答 1/2'),
            ('答题卡共计 2 题 1/1', '答题卡共计 2 题'),
            ('答题卡共计 0 题 0/0', '最后识别到已答 0/0'),
        ):
            with self.subTest(progress_text=progress_text):
                solver = self._build_solver()
                task = {}
                solver._question_progress = QuestionProgress(task)
                frame, _ = self._setup_quiz_entry_mocks(solver, ['未作答', progress_text])
                group = MagicMock()
                question = Question(number=1, text='Q1', q_type=QuestionType.SINGLE_CHOICE,
                                    element=MagicMock(), options=[Option('A', 'optA', MagicMock())])
                solver.publish_parser.collect_groups.return_value = [
                    {'type': 'single_choice_group', 'kind': 'choice', 'element': group}
                ]
                solver.publish_parser.parse_group.return_value = [question]
                solver.publish_parser._question_nodes.return_value = [question.element]
                solver.publish_parser.group_direction.return_value = 'Choose one'
                solver.ai_client.ask.return_value = 'A'
                output = io.StringIO()

                with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                        patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True) as safe_click, \
                        patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls, \
                        patch.object(solver, '_publish_wait_quiz_progress',
                                     side_effect=lambda: AISolver._publish_wait_quiz_progress(solver, timeout=0)), \
                        contextlib.redirect_stdout(output):
                    ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
                    wait_cls.return_value.until.side_effect = [True, frame, True]
                    result = solver._publish_process_quiz()

                self.assertFalse(result)
                details, coverage = task['_question_progress']
                self.assertEqual([detail['status'] for detail in details], ['filled'])
                self.assertIn('测试未提交', coverage)
                solver.publish_executor.execute.assert_called_once_with(question, 'A')
                safe_click.assert_called_once()
                self.assertNotIn(AISolver.QUIZ_SUBMIT_XPATH,
                                 [call.args[1] for call in solver.driver.find_elements.call_args_list])
                self.assertIn('等待答题卡更新超时', output.getvalue())
                self.assertIn(expected_detail, output.getvalue())

    def test_progress_retries_stale_page_text(self):
        solver = self._build_solver()
        solver.driver.find_element.side_effect = [
            StaleElementReferenceException(), SimpleNamespace(text='答题卡共计 2 题\n2 / 2'),
        ]
        output = io.StringIO()
        with patch.object(solver.stop_requested, 'wait', return_value=False), contextlib.redirect_stdout(output):
            self.assertTrue(solver._publish_wait_quiz_progress())
        self.assertEqual(solver.driver.find_element.call_count, 2)
        self.assertIn('答题卡确认已答 2/2', output.getvalue())

    def test_progress_wait_stops_without_reading_again(self):
        solver = self._build_solver()
        solver.driver.find_element.return_value = SimpleNamespace(text='答题卡共计 5 题 4 / 5')

        def request_stop(_delay):
            solver.stop_requested.set()
            return True

        output = io.StringIO()
        with patch.object(solver.stop_requested, 'wait', side_effect=request_stop), contextlib.redirect_stdout(output):
            self.assertFalse(solver._publish_wait_quiz_progress())
        solver.driver.find_element.assert_called_once()
        self.assertIn('已停止检查', output.getvalue())

    def test_progress_invalid_session_is_not_retried(self):
        solver = self._build_solver()
        solver.driver.find_element.side_effect = InvalidSessionIdException()
        with patch.object(solver.stop_requested, 'wait') as wait_progress:
            with self.assertRaises(InvalidSessionIdException):
                solver._publish_wait_quiz_progress()
        solver.driver.find_element.assert_called_once()
        wait_progress.assert_not_called()

    def _submit_solver(self, body_texts, dialog_steps, confirm_timeout=0.0, result_timeout=5.0):
        solver = self._build_solver()
        solver.QUIZ_CONFIRM_TIMEOUT = confirm_timeout
        solver.QUIZ_RESULT_TIMEOUT = result_timeout
        submit_btn = MagicMock()
        solver.driver.find_elements.side_effect = lambda by, value: (
            [submit_btn] if value == AISolver.QUIZ_SUBMIT_XPATH else []
        )
        texts = iter(body_texts)
        solver.driver.find_element.side_effect = lambda by, value: SimpleNamespace(text=next(texts, ''))
        steps = iter(dialog_steps)
        solver.driver.execute_script.side_effect = lambda *args: next(steps, None)
        return solver, submit_btn

    def _run_submit(self, solver, frame):
        output = io.StringIO()
        with patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True) as safe_click, \
                patch.object(solver.stop_requested, 'wait', return_value=False), \
                contextlib.redirect_stdout(output):
            result = solver._publish_submit_quiz(frame)
        return result, output.getvalue(), safe_click

    def test_submit_confirms_dialog_inside_quiz_frame(self):
        solver, submit_btn = self._submit_solver(
            ['作答中', '最终得分：88'],
            [{'kind': 'confirm', 'text': '确定提交吗？', 'button': '确定'}],
        )
        frame = MagicMock()
        result, output, safe_click = self._run_submit(solver, frame)

        self.assertEqual(result, '最终得分：88')
        safe_click.assert_called_once_with(solver.driver, submit_btn)
        solver.driver.switch_to.parent_frame.assert_not_called()
        self.assertIn('测试页点击确认「确定」', output)

    def test_submit_confirms_dialog_in_parent_document(self):
        solver, _ = self._submit_solver(
            ['作答中', '最终得分：90'],
            [None, {'kind': 'confirm', 'text': '确定提交吗？', 'button': '确定'}],
        )
        frame = MagicMock()
        result, output, _ = self._run_submit(solver, frame)

        self.assertEqual(result, '最终得分：90')
        solver.driver.switch_to.parent_frame.assert_called_once_with()
        solver.driver.switch_to.frame.assert_called_once_with(frame)
        self.assertIn('外层页面点击确认', output)

    def test_submit_without_confirm_dialog_reports_instead_of_raising(self):
        solver, _ = self._submit_solver(['作答中'], [None, {'kind': 'modal', 'text': '答题卡'}])
        result, output, _ = self._run_submit(solver, MagicMock())

        self.assertEqual(result, '')
        self.assertIn('未出现确认弹窗', output)
        self.assertIn('答题卡', output)

    def test_submit_stops_on_platform_validation_message(self):
        solver, _ = self._submit_solver(
            ['作答中'], [{'kind': 'validation', 'text': '还有 1 题未作答'}], confirm_timeout=5.0,
        )
        result, output, _ = self._run_submit(solver, MagicMock())

        self.assertEqual(result, '')
        self.assertIn('平台提示未答完', output)
        solver.driver.switch_to.parent_frame.assert_not_called()

    def test_submit_missing_button_does_not_click(self):
        solver, _ = self._submit_solver(['作答中'], [])
        solver.driver.find_elements.side_effect = lambda by, value: []
        result, output, safe_click = self._run_submit(solver, MagicMock())

        self.assertEqual(result, '')
        safe_click.assert_not_called()
        self.assertIn('未找到测试提交按钮', output)

    def test_quiz_timeout_error_prints_exception_type_without_stacktrace(self):
        solver = self._build_solver()
        frame, _ = self._setup_quiz_entry_mocks(solver, ['未作答'])
        solver.publish_parser.collect_groups.side_effect = TimeoutException(
            '', stacktrace=['chromedriver!GetHandleVerifier'])
        output = io.StringIO()
        with patch('unipus_helper.solver.publish_quiz.PublishFrameContext') as ctx, \
                patch('UnipusAI_Helper.WebDriverHelper.safe_click', return_value=True), \
                patch('unipus_helper.solver.publish_quiz.WebDriverWait') as wait_cls, \
                contextlib.redirect_stdout(output):
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            wait_cls.return_value.until.side_effect = [True, frame, True]
            result = solver._publish_process_quiz()

        self.assertFalse(result)
        self.assertIn('单元测试处理失败: TimeoutException', output.getvalue())
        self.assertNotIn('Stacktrace', output.getvalue())


if __name__ == '__main__':
    unittest.main()
