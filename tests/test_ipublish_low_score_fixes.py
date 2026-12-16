"""新版播放器（iPublish）低分/0 分根因修复回归（方案 docs/plans/2026-12-16_04）。

1. 填空首字母只在确凿英文句首时补大写（Synonyms 8 空被全员改大写导致 0 分）。
2. 新版提交后在 iframe 题组标题栏轮询读分，接回低分自动重做闭环。
3. 重做入口脚本识别 iPublish「答案」卡片并去掉嵌套节点重复（需 UNIPUS_TEST_CHROMEDRIVER）。
4. Whisper 本地转写的原文允许音近纠偏，官方字幕仍逐词严格核验。
5. 停止后仍保留勾选的已完成低分任务不丢重做标记。
"""
import json
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By

import UnipusAI_Helper as m
from UnipusAI_Helper import AISolver
from unipus_helper.publish.frame import PublishTaskScope
from unipus_helper.text_rules import blank_starts_sentence
from unipus_helper.transcript_fill import build_evidence_prompt, verify_evidence_response
from unipus_helper.workbench_controller import WorkbenchController
from test_task_safety import solver_stub


class FillCapitalizationTests(unittest.TestCase):
    def capitalize(self, text, value):
        return AISolver._capitalize_sentence_initial_answers(text, [value])[0]

    def test_synonym_and_vocabulary_layouts_keep_model_lowercase(self):
        for text in ('1. fascinated: (1)', '1. (1) fascinated', '1. (1) — very interested',
                     '1. (1) (para. 1)', '1. very interested.\n(1)', 'fascinated | (1)',
                     'They were puzzled; (1)', 'They were puzzled; (1) is the word.',
                     'Cars run in an (1) or hybrid car.', 'It is common, e.g. (1) is common.',
                     'See para. (1)', 'Made in the U.S. (1) is great.', 'Synonym: (1) means curious.'):
            with self.subTest(text=text):
                self.assertEqual(self.capitalize(text, 'intrigued'), 'intrigued')

    def test_real_sentence_initial_blanks_are_capitalized(self):
        for text in ('1. (1) is a form of carbon.', 'Engineers face challenges. (1) helps solve them.',
                     '(1) is key.', '(1) and (2) are essential.', 'He said so! (1) is true.',
                     '(a) (1) is great.', '(1), engineers built it.'):
            with self.subTest(text=text):
                self.assertEqual(self.capitalize(text, 'graphite'), 'Graphite')

    def test_model_capitals_are_never_lowered(self):
        self.assertEqual(AISolver._capitalize_sentence_initial_answers(
            'Cars in (1) and (2) run well.', ['China', 'AI']), ['China', 'AI'])

    def test_synonyms_log_case_stays_lowercase(self):
        # 实测日志：8 空 AI 全小写，旧逻辑写入时全部变成首字母大写
        answers = ['intrigued', 'flawlessly', 'variable', 'vexing', 'facilitated', 'cripple',
                   'rigorous', 'coupled with']
        text = '\n'.join(f'{i}. word {i}.\n({i})' for i in range(1, 9))
        self.assertEqual(AISolver._capitalize_sentence_initial_answers(text, answers), answers)
        self.assertFalse(blank_starts_sentence(text, '(9)'))


class PublishAttemptScoreTests(unittest.TestCase):
    def solver(self, results):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.stop_requested = threading.Event()
        solver._should_stop = lambda: False
        solver._quiz_result_score = None
        solver._is_publish_page = lambda: True
        solver._publish_scope = PublishTaskScope(document_url='doc', start_anchor='anchor')
        solver._read_publish_scope_score = MagicMock(side_effect=results)
        solver._read_task_score = MagicMock(return_value=None)
        return solver

    def test_polls_iframe_group_score_until_it_appears(self):
        solver = self.solver([(None, '1 个计分题组中只有 0 个显示了分数'), (66.7, '')])
        with patch.object(solver.stop_requested, 'wait', return_value=False) as wait:
            self.assertEqual(solver._read_current_attempt_score(), 66.7)
        wait.assert_called_once_with(0.5)
        solver._read_task_score.assert_not_called()

    def test_final_detail_returns_none_without_waiting(self):
        solver = self.solver([(None, '任务范围内没有计分题组')])
        with patch.object(solver.stop_requested, 'wait', return_value=False) as wait:
            self.assertIsNone(solver._read_current_attempt_score())
        wait.assert_not_called()

    def test_gives_up_after_deadline(self):
        solver = self.solver(lambda: (None, '1 个计分题组中只有 0 个显示了分数'))
        solver.PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS = 0
        self.assertIsNone(solver._read_current_attempt_score())
        self.assertEqual(solver._read_publish_scope_score.call_count, 1)

    def test_old_player_still_reads_top_page_score(self):
        solver = self.solver([])
        solver._is_publish_page = lambda: False
        solver._read_task_score.return_value = 90.0
        self.assertEqual(solver._read_current_attempt_score(), 90.0)
        solver._read_publish_scope_score.assert_not_called()

    def test_batch_low_publish_score_triggers_redo_and_records_new_score(self):
        solver = solver_stub()
        solver.config = SimpleNamespace(answer_api_enabled=False, score_threshold=80)
        solver._is_publish_page.return_value = True
        solver._publish_scope = PublishTaskScope(document_url='doc', start_anchor='anchor')
        solver._quiz_result_score = None
        solver.PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS = 0
        solver._last_question_types = {m.QuestionType.FILL_IN}
        solver._read_publish_scope_score.side_effect = [(0.0, ''), (100.0, '')]
        solver._score_is_abnormal.side_effect = lambda score: score < 80
        tab = {'id': 'task-0', 'l1_title': 'Synonyms', 'display': 'Synonyms', 'is_scored': True}
        retry_flags = []
        solver._process_selected_tab.side_effect = lambda tab, *_: retry_flags.append(
            bool(tab.get('_low_score_retry'))) or 'done'

        self.assertTrue(m.AISolver.process_selected_tabs(solver, [tab]))

        self.assertEqual(retry_flags, [False, True])
        self.assertEqual(tab['score'], 100.0)
        self.assertFalse(tab['score_abnormal'])

    def test_task_entry_clears_previous_publish_scope(self):
        solver = solver_stub()
        solver._publish_scope = PublishTaskScope(document_url='doc', start_anchor='old')
        solver._should_stop.return_value = True
        m.AISolver._process_selected_tab(solver, {'l1_title': 'x'}, 0, 1, '', '')
        self.assertEqual(solver._publish_scope, PublishTaskScope(document_url='doc', start_anchor='old'))
        solver._should_stop.return_value = False
        solver._ensure_active_window.return_value = False
        with self.assertRaises(Exception):
            m.AISolver._process_selected_tab(solver, {'l1_title': 'x'}, 0, 1, '', '')
        self.assertIsNone(solver._publish_scope)


ASR_TEXT = ("Getting energy is sustainable and then you're a mentally friendly matter.\n"
            'We still have to transport power over long distances.\n'
            'That calls for a connected electrical energy network.')


def verify(answer, quote, *, from_asr=True, direction=''):
    response = json.dumps([dict(blank=1, answer=answer, quote=quote)])
    return verify_evidence_response(response, ASR_TEXT, 1, direction, from_asr=from_asr)


class FillAliasTests(unittest.TestCase):
    """12-16 晚 Technical vocabulary 三次 66.7：第 2 空三次都填 hydraulic fracturing (fracking)。"""

    def test_parenthetical_alias_is_dropped_keeping_main_term(self):
        for raw in ('hydraulic fracturing (fracking)', 'hydraulic fracturing(fracking)',
                    'hydraulic fracturing（fracking）'):
            with self.subTest(raw=raw), patch('builtins.print'):
                self.assertEqual(AISolver._drop_fill_alias(raw, 2), 'hydraulic fracturing')

    def test_plain_and_non_alias_parentheses_stay(self):
        for raw in ('generator', 'Fahrenheit', 'CO(2)', '(be) able to', 'a (b) c', 'running out'):
            with self.subTest(raw=raw):
                self.assertEqual(AISolver._drop_fill_alias(raw, 1), raw)


class AsrEvidenceTests(unittest.TestCase):
    def test_asr_homophone_correction_is_accepted(self):
        # 情况 A：quote 原样摘抄语音识别错词，answer 纠正；情况 B：quote 也一并纠正
        for quote in ("sustainable and then you're a mentally friendly matter",
                      'sustainable and environmentally friendly manner'):
            with self.subTest(quote=quote):
                self.assertEqual(verify('environmentally friendly', quote),
                                 ('1. environmentally friendly', ''))
                self.assertNotEqual(verify('environmentally friendly', quote, from_asr=False)[1], '')

    def test_asr_mode_still_blocks_fabrication_synonyms_and_word_limits(self):
        self.assertIn('不在音视频原文中', verify('transmit it', 'We must transmit it across continents.')[1])
        self.assertIn('连续词语', verify('grid', 'That calls for a connected electrical energy network.')[1])
        self.assertNotEqual(verify('grid', 'That calls for a connected grid.')[1], '')
        self.assertIn('词数', verify('environmentally friendly', 'sustainable and environmentally friendly manner',
                                    direction='Use no more than one word.')[1])

    def test_inflected_answer_of_quoted_words_is_accepted(self):
        """12-16 晚：Unit 3 Viewing and synthesizing 第 1 空答 running out、引文 will run out of oil，被当成改写整组拒交。"""
        source = 'According to present estimates, at this rate will run out of oil and gas in 50 years or so.'
        quote = 'will run out of oil and gas in 50 years or so'

        def check(answer, *, from_asr=True):
            response = json.dumps([dict(blank=1, answer=answer, quote=quote)])
            return verify_evidence_response(response, source, 1, '', from_asr=from_asr)

        for from_asr in (True, False):
            with self.subTest(from_asr=from_asr):
                self.assertEqual(check('running out', from_asr=from_asr), ('1. running out', ''))
        from unipus_helper.transcript_fill import _inflection_key
        for left, right in (('running', 'run'), ('studied', 'study'), ('places', 'place'), ('making', 'make'),
                            ('stopped', 'stop'), ('processes', 'process'), ('uses', 'use')):
            self.assertEqual(_inflection_key(left), _inflection_key(right), (left, right))
        # 同义替换、换词仍拦截
        self.assertIn('连续词语', check('exhausting', from_asr=False)[1])
        self.assertIn('连续词语', check('run short', from_asr=False)[1])
        self.assertIn('连续词语', check('running low', from_asr=False)[1])

    def test_prompt_mentions_asr_only_for_transcription(self):
        self.assertNotIn('语音识别', build_evidence_prompt('Q', 'text', 1))
        self.assertIn('语音识别', build_evidence_prompt('Q', 'text', 1, from_asr=True))


class AsrFallbackIntegrationTests(unittest.TestCase):
    def test_transcribed_source_with_homophone_error_is_submitted(self):
        solver = object.__new__(AISolver)
        solver.stop_requested = threading.Event()
        solver._should_stop = lambda: False
        solver.driver = MagicMock()
        solver.driver.execute_async_script.return_value = ''
        solver.video_handler = SimpleNamespace(transcriber=MagicMock())
        solver.video_handler.transcriber.transcribe.return_value = ASR_TEXT
        media = MagicMock()
        media.get_property.return_value = 'https://media.example/video.mp4'
        wrapper = MagicMock()
        wrapper.get_attribute.side_effect = lambda name: 'insert-video' if name == 'data-lexical-node-type' else None
        wrapper.find_elements.return_value = [media]
        group = MagicMock()
        group.find_elements.return_value = [wrapper]
        solver.publish_executor = MagicMock()
        solver.publish_executor.play_material.return_value = True
        solver._publish_build_group_prompt = lambda *args, **kwargs: 'PROMPT'
        solver._publish_redo_group_key = 'other'
        solver.publish_parser = MagicMock()
        solver._question_screenshot = lambda questions: None
        solver._requires_image_context = lambda questions: False
        solver.ai_client = MagicMock()
        solver.ai_client.ask.return_value = json.dumps([dict(
            blank=1, answer='environmentally friendly',
            quote='sustainable and environmentally friendly manner')])
        solver._publish_hold_for_review = MagicMock()
        question = m.Question(number=1, text='in a sustainable and (1) manner.',
                              q_type=m.QuestionType.FILL_IN, element=MagicMock())

        items = solver._publish_prepare_ai_items(group, [question], 'Watch the video.', ['k'],
                                                 group_type='fill_blanks_group')

        solver._publish_hold_for_review.assert_not_called()
        self.assertEqual(items, [(question, '1.environmentally friendly')])
        self.assertIn('语音识别', solver.ai_client.ask.call_args.args[0])


def answer_question(index, answer, folded=False):
    nested = (f'<div class="q-answer-and-analysis_editorViewNoEditor__LTQHg">{answer}</div>')
    for cls in ('q-answer-and-analysis_translation-answer__GawRl', 'q-answer-and-analysis_answersViewContent__Jcu+3',
                'q-answer-and-analysis_answersView__0lAYj', 'q-answer-and-analysis_answerBlockviewBox__TILIa'):
        nested = f'<div class="{cls}">{nested}</div>'
    body_style = ' style="display:none"' if folded else ''
    return f'''<div data-question-id="q{index}"><div class="view-parsing-answer_questionBox__lni1E">
        <p>{index}. ________ (中文提示 {index}) rest of sentence {index}.</p>
        <div class="view-parsing-answer_question-value__CAIdc">My earlier answer {index}</div></div>
        <div class="q-answer-and-analysis_answersBlockView__GJygv">
        <section class="q-answer-and-analysis_answerBlockviewWrap__QoRM6">
        <div class="i-card-block-view_i-card-block-content__yMwqp">
        <div class="i-card-block-view_i-card-block-header__s8GDP">
        <div class="i-card-block-view_i-card-block-title__kMJMv">答案</div></div>
        <div class="i-card-block-view_i-card-block-body__IV7RG"{body_style}>{nested}</div>
        </div></section></div></div>'''


ANSWERS = ['The government is exploring the feasibility of', 'Following safety protocols',
           'has been in the works for years', 'We should invest in hydropower',
           'While clean energy has been growing by leaps and bounds',
           'because they are intermittent energy sources']


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class PublishAnswerHintBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-hint-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--no-first-run')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def run_redo(self, body):
        html = ('<!doctype html><meta charset="utf-8"><script>window.clicked = [];'
                'document.addEventListener("click", e => window.clicked.push(e.target.id));</script>'
                + re.sub(r'[^\x00-\x7f]', lambda match: f'&#{ord(match.group())};', body))
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        solver.stop_requested = Mock()
        solver._retry_hint = ''
        roots = [self.driver.find_element(By.ID, 'group')]
        self.assertIs(solver._prepare_completed_task_redo(roots=roots), True)
        self.assertEqual(self.driver.execute_script('return window.clicked;'), ['redo'])
        return solver._retry_hint

    def test_publish_answer_cards_are_extracted_once_per_question(self):
        questions = ''.join(answer_question(i, answer, folded=i == 6) for i, answer in enumerate(ANSWERS, 1))
        hint = self.run_redo(f'<div id="group" data-ipublish-question-group-type="translation_group">'
                             f'<button id="redo">重新作答</button>{questions}</div>')
        for index, answer in enumerate(ANSWERS, 1):
            with self.subTest(index=index):
                self.assertEqual(hint.count(answer), 1)
                self.assertIn(f'第{index}题答案: {answer}', hint)
        self.assertNotIn('My earlier answer', hint)
        self.assertNotIn('答案\n', hint)

    def test_page_without_answer_cards_keeps_empty_hint(self):
        hint = self.run_redo('<div id="group"><button id="redo">重新作答</button>'
                             '<div data-question-id="q1"><p>1. 答案不在这里</p></div></div>')
        self.assertEqual(hint, '')

    def test_legacy_answer_label_with_colon_is_recognized_without_duplicates(self):
        hint = self.run_redo('<div id="group"><button id="redo">重新作答</button>'
                             '<div class="analysis-box"><div class="analysis-inner">'
                             '<div class="analysis-text">答案：B</div></div></div></div>')
        self.assertEqual(hint, '答案：B')


class RedoFlagRetentionTests(unittest.TestCase):
    def test_still_selected_task_keeps_redo_flag_after_batch(self):
        solver = Mock()
        solver._should_stop.return_value = False
        driver = Mock()
        driver.execute_async_script.return_value = {'units': []}
        controller = WorkbenchController(driver=driver, solver=solver)
        kept = {'id': 'kept', 'l1_title': 'Viewing', 'display': 'Viewing', 'status': 'done',
                'score': 0, 'redo_requested': True}
        finished = {'id': 'finished', 'l1_title': 'Synonyms', 'display': 'Synonyms', 'status': 'done',
                    'score': 0, 'redo_requested': True}
        controller._tasks = [kept, finished]
        controller._selected = {'kept', 'finished'}

        def batch(tasks, **kwargs):
            kwargs['on_task_done'](finished)
            return True

        solver.process_selected_tabs.side_effect = batch
        controller._run_operation('run')

        self.assertEqual(controller._selected, {'kept'})
        self.assertTrue(kept['redo_requested'])
        self.assertNotIn('redo_requested', finished)
        self.assertNotIn('_batch_initially_completed', kept)


if __name__ == '__main__':
    unittest.main()
