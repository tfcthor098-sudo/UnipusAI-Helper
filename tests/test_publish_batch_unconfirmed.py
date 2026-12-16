"""12-16 新版播放器批量处理 7 项未确认的回归测试（方案 docs/plans/2026-12-16_03_ipublish-batch-unconfirmed-fixes.md）。

离线部分用 MagicMock 覆盖流程分支；设置 UNIPUS_TEST_CHROMEDRIVER 后另跑无头 Chrome DOM 夹具，
校验词表发音音频识别、阅读材料块计数和单选题点击后的选中态校验。
"""
import contextlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch
from urllib.parse import quote

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException

from UnipusAI_Helper import (
    AISolver,
    Option,
    PromptBuilder,
    PublishAnswerExecutor,
    PublishQuestionParser,
    Question,
    QuestionType,
)
from unipus_helper.answer_executor import AnswerExecutor

HOME = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/20001217174'
TASK = 'https://ucontent.unipus.cn/_ipublishpc_default/pc.html?cid=1#/course-v3:abc/task'


class QuietTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        capture = contextlib.redirect_stdout(self.output)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)


class ImmediateWait:
    def __init__(self, driver, timeout, **kwargs):
        self.driver = driver

    def until(self, predicate):
        result = predicate(self.driver)
        if not result:
            raise TimeoutException()
        return result


# ---------------------------------------------------------------- 问题 1：目录点击未落位
class TaskPageEnterTests(QuietTests):
    def _solver(self, urls):
        solver = MagicMock(spec=AISolver)
        solver.driver = MagicMock()
        type(solver.driver).current_url = PropertyMock(side_effect=list(urls))
        solver.stop_requested = MagicMock()
        solver.stop_requested.wait.return_value = False
        solver.TASK_PAGE_ENTER_WAIT_SECONDS = 0
        return solver

    def _enter(self, solver, click_result='clicked'):
        with patch.object(AISolver, '_click_directory_task', return_value=click_result) as click:
            result = AISolver._wait_task_page_entered(solver, {}, 'Setting the scene', HOME)
        return result, click

    def test_left_directory_returns_without_reclick(self):
        result, click = self._enter(self._solver([TASK]))
        self.assertEqual(result, 'clicked')
        click.assert_not_called()

    def test_stuck_directory_reclicks_once_then_enters(self):
        result, click = self._enter(self._solver([HOME + '/', TASK]))
        self.assertEqual(result, 'clicked')
        click.assert_called_once()
        self.assertIn('重新点击一次', self.output.getvalue())

    def test_still_on_directory_after_reclick_is_error(self):
        result, click = self._enter(self._solver([HOME, HOME]))
        self.assertEqual(result, 'error')
        click.assert_called_once()
        self.assertIn('未能进入任务页', self.output.getvalue())

    def test_reclick_failure_is_passed_through(self):
        result, _ = self._enter(self._solver([HOME]), click_result='skipped')
        self.assertEqual(result, 'skipped')

    def test_non_string_url_from_stub_is_not_treated_as_directory(self):
        result, click = self._enter(self._solver([MagicMock()]))
        self.assertEqual(result, 'clicked')
        click.assert_not_called()


# ---------------------------------------------------------------- 问题 2/3：词表发音音频与阅读材料块
class PublishMediaTests(QuietTests):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.stop_requested = threading.Event()
        solver.publish_parser = MagicMock()
        solver.publish_parser.group_submitted.return_value = True
        solver._publish_scope = SimpleNamespace(title='Viewing and synthesizing')
        solver._publish_media_durations = {}
        solver._publish_scoped_groups = lambda states: states
        solver._should_stop = lambda: False
        return solver

    @staticmethod
    def _wrapper(wrapper_id, kind, media_items):
        wrapper = MagicMock(id=wrapper_id)
        wrapper.get_attribute.side_effect = {'data-lexical-node-type': kind}.get
        wrapper.find_elements.return_value = media_items
        return wrapper

    def _play(self, solver, wrappers, scripts):
        solver.driver.find_elements.return_value = wrappers
        solver.driver.execute_script.side_effect = scripts
        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('unipus_helper.solver.publish_flow.WebDriverWait', ImmediateWait):
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            return AISolver._publish_play_task_media(solver)

    def test_word_bank_pronunciations_are_skipped_and_recorded_as_short(self):
        solver = self._solver()
        video = MagicMock()
        video.get_property.return_value = 'https://media.invalid/main.mp4'
        wrappers = [self._wrapper('video-1', 'insert-video', [video])]
        wrappers += [self._wrapper(f'word-{i}', 'insert-audio', [MagicMock()]) for i in range(6)]
        scripts = [{'inGroup': False, 'pronunciation': False}, None, None, 245.5,
                   {'ended': True, 'error': False}, None]
        scripts += [{'inGroup': False, 'pronunciation': True}] * 6
        result = self._play(solver, wrappers, scripts)

        self.assertEqual(result, 1)
        self.assertEqual(solver._publish_media_durations['video-1'], 245.5)
        for i in range(6):
            self.assertEqual(solver._publish_media_durations[f'word-{i}'], 0.0)
            self.assertLessEqual(solver._publish_media_durations[f'word-{i}'], AISolver.PUBLISH_MIN_MATERIAL_SECONDS)
        self.assertEqual(solver._publish_skipped_pronunciation, 6)
        self.assertIn('已跳过 6 段词表/单词发音音频', self.output.getvalue())

    def test_player_error_while_loading_duration_fails_fast(self):
        solver = self._solver()
        wrappers = [self._wrapper('listen-1', 'insert-audio', [MagicMock()])]
        result = self._play(solver, wrappers, [None, None, None, -1, None])
        self.assertIsNone(result)
        self.assertIn('播放器报告错误', self.output.getvalue())

    def _timeout_after_video(self, short_line):
        solver = self._solver()
        video = MagicMock()
        video.get_property.return_value = 'https://media.invalid/main.mp4'
        wrappers = [self._wrapper('video-1', 'insert-video', [video]),
                    self._wrapper('audio-2', 'insert-audio', [])]   # <audio> 一直没出现 → 超时
        diag = {'readyState': 0, 'networkState': 2, 'error': None, 'host': 'cdn.example',
                'text': 'converge', 'shortLine': short_line}
        scripts = [None, None, None, 245.5, {'ended': True, 'error': False}, None,
                   None, None, diag]
        return solver, self._play(solver, wrappers, scripts)

    def test_short_word_audio_timeout_after_main_video_does_not_fail_task(self):
        solver, result = self._timeout_after_video(short_line=True)
        self.assertEqual(result, 1)
        self.assertEqual(solver._publish_media_durations['audio-2'], 0.0)
        self.assertIn('加载超时，所在行像单词发音，已跳过', self.output.getvalue())

    def test_real_audio_timeout_reports_stage_and_player_state(self):
        _, result = self._timeout_after_video(short_line=False)
        self.assertIsNone(result)
        log = self.output.getvalue()
        self.assertIn('媒体 2/2 (音频)播放失败（查找媒体标签）：超时 15 秒', log)
        self.assertIn('readyState=0 networkState=2', log)
        self.assertNotIn('播放失败: Message:', log)

    def _content_solver(self, *, videos, reading, pronunciations):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.publish_executor = MagicMock()
        solver._pending_reading_context = None
        solver._redo_current_attempt = False
        solver._should_stop = lambda: False
        solver._publish_prepare_scope = lambda name: True
        solver._answer_api_prepare = lambda name: False
        solver._answer_api_report = lambda: None
        solver._publish_process_quiz = lambda: None
        solver._publish_reveal_more_groups = lambda: False
        solver._publish_process_next_group = lambda: 'none'

        def play():
            solver._publish_skipped_pronunciation = pronunciations
            return videos
        solver._publish_play_task_media = play
        solver._publish_read_task = lambda: reading
        return solver

    def test_vocabulary_with_only_pronunciations_counts_as_browsed(self):
        solver = self._content_solver(videos=0, reading=0, pronunciations=126)
        self.assertTrue(solver._process_publish_content('Vocabulary'))
        self.assertIn('本任务正文已浏览', self.output.getvalue())

    def test_empty_task_is_still_unconfirmed(self):
        solver = self._content_solver(videos=0, reading=0, pronunciations=0)
        self.assertFalse(solver._process_publish_content('Setting the scene'))
        self.assertIn('当前任务没有可处理的题目或视频', self.output.getvalue())


# ---------------------------------------------------------------- 问题 4：测验题组失活重绑
class QuizRebindTests(QuietTests):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.stop_requested = threading.Event()
        solver.publish_parser = MagicMock(spec=PublishQuestionParser)
        solver.publish_executor = MagicMock(spec=PublishAnswerExecutor)
        solver.ai_client = MagicMock()
        solver._should_stop = lambda: False
        return solver

    @staticmethod
    def _choice(element=None):
        return Question(2, 'Which is right?', QuestionType.SINGLE_CHOICE, element or MagicMock(),
                        options=[Option('A', 'one', MagicMock()), Option('B', 'two', MagicMock())])

    def test_stale_question_is_rebound_and_retried_with_same_answer(self):
        solver = self._solver()
        old_group, new_group = MagicMock(), MagicMock()
        state = {'type': 'single_choice_group', 'kind': 'choice', 'element': old_group}
        groups = [{'type': 'rich_text_read_group', 'element': MagicMock()}, state]
        original, fresh = self._choice(), self._choice()
        solver.publish_parser.collect_groups.return_value = [
            {'type': 'rich_text_read_group', 'element': MagicMock()},
            {'type': 'single_choice_group', 'element': new_group},
        ]
        solver.publish_parser.parse_group.return_value = [fresh]
        solver.publish_executor.execute.side_effect = [StaleElementReferenceException('gone'), True]

        ok = AISolver._publish_quiz_fill_group(solver, groups, state, [original], [(original, 'B')], [None])

        self.assertTrue(ok)
        self.assertEqual(solver.publish_executor.execute.call_args_list,
                         [((original, 'B'),), ((fresh, 'B'),)])
        solver.publish_parser.parse_group.assert_called_once_with(new_group, 'single_choice_group', 1)
        solver.ai_client.ask.assert_not_called()

    def test_group_rebound_before_ai_can_be_rebound_again_while_filling(self):
        solver = self._solver()
        state = {'type': 'single_choice_group', 'element': MagicMock()}
        groups = [{'type': 'single_choice_group', 'element': MagicMock()}, state]
        first, second = MagicMock(), MagicMock()
        solver.publish_parser.collect_groups.side_effect = [
            [{'type': 'single_choice_group', 'element': MagicMock()}, {'type': 'single_choice_group', 'element': first}],
            [{'type': 'single_choice_group', 'element': MagicMock()}, {'type': 'single_choice_group', 'element': second}],
        ]
        solver.publish_parser.parse_group.side_effect = lambda group, *args: [self._choice()]
        state, questions = AISolver._publish_rebind_quiz_group(solver, groups, state, [self._choice()])
        self.assertIs(state['element'], first)
        solver.publish_executor.execute.side_effect = [StaleElementReferenceException('gone'), True]
        self.assertTrue(AISolver._publish_quiz_fill_group(solver, groups, state, questions, [(None, 'A')], [None]))
        self.assertEqual(solver.publish_parser.parse_group.call_args.args[0], second)

    def test_rebind_refuses_group_with_different_content(self):
        solver = self._solver()
        state = {'type': 'single_choice_group', 'element': MagicMock()}
        changed = Question(2, 'Another stem', QuestionType.SINGLE_CHOICE, MagicMock(),
                           options=[Option('A', 'one', MagicMock()), Option('B', 'two', MagicMock())])
        solver.publish_parser.collect_groups.return_value = [{'type': 'single_choice_group', 'element': MagicMock()}]
        solver.publish_parser.parse_group.return_value = [changed]
        solver.publish_executor.execute.side_effect = StaleElementReferenceException('gone')
        with patch.object(solver.stop_requested, 'wait', return_value=True):
            with self.assertRaises(StaleElementReferenceException):
                AISolver._publish_quiz_fill_group(solver, [state], state, [self._choice()],
                                                  [(None, 'B')], [None])
        solver.publish_executor.execute.assert_called_once()

    def test_connected_check_only_fails_on_explicit_detach(self):
        solver = self._solver()
        question = self._choice()
        solver.driver.execute_script.return_value = MagicMock()
        self.assertTrue(AISolver._publish_quiz_elements_connected(solver, MagicMock(), [question]))
        solver.driver.execute_script.return_value = False
        self.assertFalse(AISolver._publish_quiz_elements_connected(solver, MagicMock(), [question]))
        solver.driver.execute_script.side_effect = StaleElementReferenceException('gone')
        self.assertFalse(AISolver._publish_quiz_elements_connected(solver, MagicMock(), [question]))

    def test_single_translation_in_quiz_is_written_whole(self):
        solver = self._solver()
        question = Question(1, 'Translate the paragraph.', QuestionType.TEXT, MagicMock(), inputs=[MagicMock()])
        solver.publish_executor.execute.return_value = True
        state = {'type': 'translation_group', 'element': MagicMock()}
        self.assertTrue(AISolver._publish_quiz_fill_group(
            solver, [state], state, [question], [(question, 'Intro (1) a; (2) b.')], [None]))
        self.assertTrue(question.whole_text_answer)

    def test_answer_sheet_diag_groups_numbers_by_style(self):
        solver = self._solver()
        items = [[n, 'item'] for n in (*range(1, 9), *range(13, 26))]
        items += [[n, 'item done'] for n in (9, 10, 11, 12, 26)]
        solver.driver.execute_script.return_value = items
        diag = AISolver._publish_quiz_answer_sheet_diag(solver)
        self.assertIn('21 题 [1-8,13-25] 样式 item', diag)
        self.assertIn('5 题 [9-12,26] 样式 item done', diag)

    def test_progress_timeout_prints_answer_sheet_without_find_element(self):
        solver = self._solver()
        solver.driver.find_element.return_value = SimpleNamespace(text='答题卡共计 26 题 5 / 26')
        solver.driver.execute_script.return_value = [[1, 'a'], [9, 'a done']]
        AISolver._publish_wait_quiz_progress(solver, timeout=0)
        self.assertIn('答题卡明细：', self.output.getvalue())
        solver.driver.find_element.assert_called_once()


# ---------------------------------------------------------------- 问题 5 / 7：录音重绑与单题整段写入
class PublishGroupTests(QuietTests):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.stop_requested = threading.Event()
        solver.publish_executor = MagicMock(spec=PublishAnswerExecutor)
        solver.publish_parser = MagicMock(spec=PublishQuestionParser)
        solver.prompt_builder = PromptBuilder(SimpleNamespace(accumulated_passages=[]))
        solver.ai_client = MagicMock()
        solver.driver = MagicMock()
        solver._question_screenshot = lambda questions: None
        solver._requires_image_context = lambda questions: False
        solver._publish_group_in_scope = lambda group: True
        solver._publish_prepare_media = lambda group, **kwargs: True
        solver._publish_wait_group_rendered = lambda group, **kwargs: True
        solver._publish_processed_groups = set()
        solver._publish_submitted_count = lambda: 1
        solver._publish_group_index = lambda key: 0
        solver._skip_record_mode = lambda: 'off'
        solver._ai_available = lambda: True
        solver.publish_parser.unsupported = []
        solver.publish_parser.group_direction.return_value = ''
        solver.publish_parser.group_key.return_value = 'oral-1'
        solver.publish_parser.group_submitted.return_value = False
        solver.publish_executor.reveal_group.return_value = True
        solver.publish_executor.dismiss_rules_popup.return_value = False
        solver.publish_executor.find_submit_button.return_value = SimpleNamespace(
            text='提交', is_displayed=lambda: True)
        solver.publish_executor.submit.return_value = True
        solver.publish_executor.execute.return_value = True
        solver.publish_executor.publish_record_uploaded.return_value = False
        return solver

    @staticmethod
    def _oral(element):
        return Question(1, 'Talk about your smart home.', QuestionType.RECORD, element,
                        record_items=[{'url': '', 'text': ''}])

    def _answer_oral(self, solver, *, scoped):
        old_group, new_group = MagicMock(), MagicMock()
        original, fresh = self._oral(MagicMock()), self._oral(MagicMock())
        solver.publish_parser.parse_group.side_effect = [[original], [fresh]]
        solver.publish_parser._question_nodes.return_value = [original.element]
        solver.publish_parser.collect_groups.return_value = [{'element': new_group}]
        solver._publish_scope = MagicMock() if scoped else None
        solver._publish_scoped_groups = lambda states: states
        selected = []
        solver._publish_select_record_question = lambda group, question: selected.append((group, question)) or True
        solver.ai_client.ask.return_value = 'My smart home script.'
        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('UnipusAI_Helper.PublishPlayer.reset'), patch('UnipusAI_Helper.time.sleep'):
            context.return_value.enter.return_value = True
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = solver._publish_answer_group(old_group, 'oral_personal_state_group', 'oral-1')
        return result, original, fresh, new_group, selected

    def test_record_question_is_rebound_after_ai_script(self):
        solver = self._solver()
        result, original, fresh, new_group, selected = self._answer_oral(solver, scoped=True)
        self.assertEqual(result, 'submitted')
        solver.ai_client.ask.assert_called_once()
        solver.publish_executor.execute.assert_called_once_with(fresh, 'My smart home script.')
        self.assertEqual(selected[-1], (new_group, fresh))

    def test_unscoped_record_keeps_original_question(self):
        solver = self._solver()
        result, original, _, _, _ = self._answer_oral(solver, scoped=False)
        self.assertEqual(result, 'submitted')
        solver.publish_executor.execute.assert_called_once_with(original, 'My smart home script.')

    def test_single_short_answer_group_is_written_whole(self):
        solver = self._solver()
        solver._publish_scope = None
        question = Question(1, 'Explain the sentence structure.', QuestionType.TEXT, MagicMock(),
                            inputs=[MagicMock()])
        solver.publish_parser.parse_group.return_value = [question]
        solver.publish_parser._question_nodes.return_value = [question.element]
        answer = 'The sentence has two parts: (1) the main clause; (2) the relative clause.'
        solver.ai_client.ask.return_value = answer
        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context, \
                patch('UnipusAI_Helper.PublishPlayer.reset'), patch('UnipusAI_Helper.time.sleep'):
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            result = solver._publish_answer_group(MagicMock(), 'short_answer_group', 'sa-1')
        self.assertEqual(result, 'submitted')
        self.assertTrue(question.whole_text_answer)
        solver.publish_executor.execute.assert_called_once_with(question, answer)

    def test_inline_numbered_answers_still_split_for_multi_question_pages(self):
        # 方案里「同行题号排除开括号」未采纳：多题挤在一行的 (1) a (2) b 仍要按题号切开
        first = AnswerExecutor._extract_answer_by_number('(1) alpha (2) beta', 1)
        self.assertTrue(first.startswith('alpha'))
        self.assertNotIn('beta', first)


# ---------------------------------------------------------------- 无头 Chrome DOM 夹具
MEDIA_FIXTURE = '''<!doctype html><meta charset="utf-8"><body><div class="editor-content">
<p data-lexical-node-type="base-paragraph">Watch the video clip and complete the outline with what you hear.</p>
<div data-lexical-node-type="insert-video" id="v"><video></video></div>
<p data-lexical-node-type="base-paragraph">Word bank</p>
<p data-lexical-node-type="base-paragraph">artificial intelligence n. 人工智能
  <span data-lexical-node-type="insert-audio" id="a1"><audio></audio></span></p>
<p data-lexical-node-type="base-paragraph">silo <span data-lexical-node-type="insert-audio" id="a2"></span></p>
<div data-lexical-node-type="insert-audio" id="a3"></div>
<p data-lexical-node-type="base-paragraph">Listen to the recording and answer the questions.
  <span data-lexical-node-type="insert-audio" id="l1"></span></p>
<div data-lexical-node-type="insert-audio" id="l2"></div>
<div data-ipublish-question-group-type="fill_blanks_group"><span data-lexical-node-type="insert-audio" id="g1"></span></div>
<div data-lexical-node-type="insert-audio" id="a4"></div>
</div></body>'''

READING_FIXTURE = '''<!doctype html><meta charset="utf-8"><body><div class="editor-content">
<div data-ipublish-question-group-type="rich_text_read_group"><div class="editor-content">
  <p data-lexical-node-type="base-paragraph">Paragraph one of the passage.</p>
  <p data-lexical-node-type="base-paragraph">Paragraph two of the passage.</p></div></div>
<div data-ipublish-question-group-type="fill_blanks_group"><div class="editor-content">
  <p data-lexical-node-type="base-paragraph">Question paragraph.</p></div></div>
%s
</div></body>'''

CHOICE_FIXTURE = '''<!doctype html><meta charset="utf-8"><style>.row{padding:6px}</style><body>
<div class="q">
  <div class="strongListView_row__a1 row" id="rowA"><span class="strongItem_item__x1" id="A">A</span>
    <div class="editor-content">one</div></div>
  <div class="strongListView_row__a1 row" id="rowB"><span class="strongItem_item__x1" id="B">B</span>
    <div class="editor-content">two</div></div>
</div>
<script>
  const mode = '%s';
  document.querySelectorAll('.row').forEach(row => row.addEventListener('click', event => {
    if (mode === 'row' && event.target === row) {
      document.querySelectorAll('.strongItem_item__x1').forEach(item => item.className = 'strongItem_item__x1');
      row.querySelector('span').className = 'strongItem_item__x1 strongItem_seleActive__abc';
    }
  }));
</script></body>'''


# 12-16 晚复测的单元测试：点字母只会多出一个样式类（旧判定据此误认已选），平台只认整行点击并更新答题卡
QUIZ_CHOICE_FIXTURE = '''<!doctype html><meta charset="utf-8"><body>
<div id="card">答题卡共计 2 题 0/2</div>
<div class="q">
  <div class="strongListView_row__a1 row" id="rowA"><span class="strongItem_item__x1" id="A">A</span>
    <div class="editor-content">one</div></div>
  <div class="strongListView_row__a1 row" id="rowB"><span class="strongItem_item__x1" id="B">B</span>
    <div class="editor-content">two</div></div>
</div>
<script>
  const recordOnRow = '%s' === 'row';
  let answered = 0;
  document.querySelectorAll('.strongItem_item__x1').forEach(item => item.addEventListener('click', event => {
    item.classList.add('strongItem_pressed__z');
    event.stopPropagation();
  }));
  document.querySelectorAll('.row').forEach(row => row.addEventListener('click', event => {
    if (recordOnRow && event.target === row && !answered) {
      answered = 1;
      document.getElementById('card').textContent = '答题卡共计 2 题 1/2';
    }
  }));
</script></body>'''


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class PublishBrowserTests(QuietTests):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-batch-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--window-size=1200,900')
        options.add_argument('--no-first-run')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def load(self, html):
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))

    def probe(self, element_id, title=''):
        element = self.driver.find_element('id', element_id)
        return self.driver.execute_script(AISolver.PUBLISH_MEDIA_PROBE_JS, element, title)

    def test_media_probe_marks_only_word_bank_pronunciations(self):
        self.load(MEDIA_FIXTURE)
        expected = {'v': False, 'a1': True, 'a2': True, 'a3': True, 'l1': False, 'l2': False, 'a4': False}
        for element_id, pronunciation in expected.items():
            with self.subTest(element_id=element_id):
                self.assertEqual(self.probe(element_id),
                                 {'inGroup': False, 'pronunciation': pronunciation})
        self.assertEqual(self.probe('g1'), {'inGroup': True, 'pronunciation': False})
        self.assertTrue(self.probe('a4', 'Vocabulary')['pronunciation'])
        self.assertFalse(self.probe('v', 'Vocabulary')['pronunciation'])

    def _read_count(self, extra=''):
        self.load(READING_FIXTURE % extra)
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        solver.stop_requested = MagicMock()
        solver.stop_requested.wait.return_value = False
        solver._publish_scoped_groups = lambda states: states
        with patch('unipus_helper.solver.publish_flow.PublishFrameContext') as context:
            context.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            return AISolver._publish_read_task(solver)

    def test_reading_block_counts_once_and_answer_groups_never_count(self):
        self.assertEqual(self._read_count(), 1)
        self.assertEqual(self._read_count('<p data-lexical-node-type="base-paragraph">Free text.</p>'), 2)
        self.assertEqual(self._read_count('<table><tr><td>word 释义</td></tr></table>'), 2)

    def _executor(self, mode):
        self.load(CHOICE_FIXTURE % mode)
        executor = PublishAnswerExecutor(self.driver)
        option = Option('B', 'two', self.driver.find_element('id', 'B'))
        question = Question(1, 'Pick', QuestionType.SINGLE_CHOICE, self.driver.find_element('css selector', '.q'),
                            options=[Option('A', 'one', self.driver.find_element('id', 'A')), option])
        return executor, question

    def test_choice_falls_back_to_row_click_and_verifies_selection(self):
        executor, question = self._executor('row')
        self.assertTrue(executor.execute(question, 'B'))
        self.assertIn('seleActive', self.driver.find_element('id', 'B').get_attribute('class'))

    def test_choice_that_never_selects_reports_dom_and_fails(self):
        executor, question = self._executor('none')
        self.assertFalse(executor.execute(question, 'B'))
        self.assertIn('选项 B 点击后未确认选中', self.output.getvalue())
        self.assertIn('rowClass=strongListView_row__a1 row', self.output.getvalue())

    def _quiz_executor(self, mode):
        self.load(QUIZ_CHOICE_FIXTURE % mode)
        executor = PublishAnswerExecutor(self.driver)
        solver = object.__new__(AISolver)
        solver.driver = self.driver
        executor.choice_progress_reader = lambda: AISolver._publish_quiz_answered_count(solver)
        question = Question(1, 'Pick', QuestionType.SINGLE_CHOICE, self.driver.find_element('css selector', '.q'),
                            options=[Option('A', 'one', self.driver.find_element('id', 'A')),
                                     Option('B', 'two', self.driver.find_element('id', 'B'))])
        return executor, question

    def test_quiz_choice_trusts_answer_card_not_style_change(self):
        executor, question = self._quiz_executor('row')
        self.assertTrue(executor.execute(question, 'B'))
        self.assertEqual(self.driver.find_element('id', 'card').text, '答题卡共计 2 题 1/2')

    def test_quiz_choice_unrecorded_by_answer_card_fails_on_first_question(self):
        executor, question = self._quiz_executor('none')
        self.assertFalse(executor.execute(question, 'B'))
        self.assertIn('选项 B 点击后未确认选中', self.output.getvalue())
        self.assertIn('答题卡已答=0（点击前 0）', self.output.getvalue())
        # 不设答题卡读取器时（非测验页）仍沿用样式判定：多出的样式类视为已选
        executor.choice_progress_reader = None
        self.assertTrue(executor.execute(question, 'A'))


if __name__ == '__main__':
    unittest.main()
