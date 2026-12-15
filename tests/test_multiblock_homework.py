"""「我的作业」多题组页面（一页平铺多个独立大题块）回归测试。

复现 2026-12-14「阅读5-Book 1」：30 题只认出最后 10 道单选、AI 拿到的是另一篇文章。
- 离线部分用 solver_stub 固定逐块流程：全量预解析、按块隔离材料与对话、任一块没认全就不问 AI 不提交；
- 设置 UNIPUS_TEST_CHROMEDRIVER 后用无头 Chrome 跑真实 DOM 夹具（unipus-test-layout + 4 个大题块）。

2026-12-15 复现：1~10 题选词填空外层是 .question-abs-material-banked-cloze（没有 .question-basic），
整块被漏掉、题卡 1~10 全空。READING_PAGE 第 1 块按平台真实 DOM 搭建（词库 div.option + React Portal 空位）。
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import quote

import UnipusAI_Helper as m
from unipus_helper.ai_client import OpenAICompatibleClient
from unipus_helper.executor.choice import ChoiceFillMixin
from unipus_helper.parser_base import question_block_scope
from unipus_helper.prompt_builder import PromptBuilder
from unipus_helper.question_parser import QuestionParser
from unipus_helper.solver.page_flow import PageFlowMixin
from unipus_helper.solver.multi_block import _block_directions, _passage_embedded
from test_task_safety import QuietTests, solver_stub

QT = m.QuestionType

FRIEND = ('Friendship and health. ' * 20).strip()
INSURANCE = ('An insurance company once told its customers about risk. ' * 6).strip()
LEADERSHIP = ('Leadership is about listening before deciding anything. ' * 6).strip()
TRANSCRIPT = '【听力音频转写 1】\n\nConversation one transcript.\n\n请理解以上内容，等待后续问题。'


class FakeAI(OpenAICompatibleClient):
    """真实的材料/对话上下文（含 isolated_context），只替换 ask：记下当时的材料和对话历史，不发请求。"""

    def __init__(self):
        super().__init__(SimpleNamespace())  # 空配置：enabled=False，不建 OpenAI 客户端
        self.enabled = True
        self.asks = []

    def add_transcript(self, text, digest):
        self.accumulated_passages.add(digest)
        self.material_messages.append({'role': 'user', 'content': text})
        self.material_messages.append({'role': 'assistant', 'content': '我已理解音频转写。'})

    def ask(self, prompt, **_):
        self.asks.append({
            'materials': '\n'.join(msg['content'] for msg in self.material_messages),
            'history': list(self.conversation_history),
        })
        self.conversation_history.append({'role': 'user', 'content': prompt})
        return '1. A\n2. B\n3. C\n4. D\n5. A'


def choices(count, prefix):
    return [m.Question(i, f'{i}.{prefix} question {i}?', QT.SINGLE_CHOICE, None,
                       options=[m.Option('A', 'a', None), m.Option('B', 'b', None)]) for i in range(1, count + 1)]


class MultiBlockFlowTests(QuietTests):
    def setUp(self):
        super().setUp()
        self.solver = solver_stub()
        self.solver._track_questions.side_effect = (
            lambda questions, location, **_: [f'{location}#{q.number}' for q in questions])
        self.ai = FakeAI()
        self.solver.ai_client = self.ai
        self.solver.prompt_builder.build.return_value = 'prompt'
        self.solver._wait_for_reading_passage.return_value = True
        self.solver._answer_chunked_fill.return_value = True
        self.submit = MagicMock(return_value=True)
        self.solver._page_submit_override = self.submit

    def setup_page(self, blocks, labels=None, passages=None, incomplete_block=None):
        """blocks: [(block, questions)]；labels 与之一一对应；passages: {block: 本块材料}。"""
        parser = self.solver.parser
        parser.find_question_blocks.return_value = [block for block, _ in blocks]
        data = dict(blocks)

        def parse_block(block):
            parser.incomplete = block is incomplete_block
            return list(data[block]), ''

        parser.parse_block.side_effect = parse_block
        labels = labels or [f'{i}题' for i in range(1, len(blocks) + 1)]
        parser.block_label.side_effect = lambda _driver, _block, index: labels[index - 1]
        passages = passages or {}
        self.solver._extract_passage.side_effect = lambda root=None: passages.get(root, '')

    def run_tab(self):
        return m.AISolver._process_current_tab_content(self.solver, 'homework', 'task', 0, 0)

    def reading_page(self, incomplete_block=None):
        b1, b2, b3, b4 = (object() for _ in range(4))
        banked_material = 'Banked passage text for cloze. ' * 6
        banked = m.Question(1, f'选词填空（10个空）\n【全文】{banked_material}', QT.BANKED_CLOZE, None,
                            inputs=[object() for _ in range(10)])
        matching = m.Question(1, f'【题目要求】Match.\n{FRIEND}', QT.PARAGRAPH_MATCH, None,
                              inputs=[object() for _ in range(10)])
        self.setup_page(
            [(b1, [banked]), (b2, [matching]), (b3, choices(5, 'insurance')), (b4, choices(5, 'leadership'))],
            labels=['1~10题', '11~20题', '21~25题', '26~30题'],
            passages={b1: banked_material.strip(), b2: FRIEND, b3: INSURANCE, b4: LEADERSHIP},
            incomplete_block=incomplete_block and {'b3': b3}[incomplete_block],
        )
        return b1, b2, b3, b4

    def test_reading_homework_four_blocks_isolated_materials_and_all_30_questions(self):
        stale = 'Stale passage from an earlier page that must not leak into any block. ' * 3
        self.ai.add_passage_if_new(stale)
        outer = list(self.ai.material_messages)
        self.reading_page()
        executed_before_submit = []
        self.submit.side_effect = lambda: executed_before_submit.append(
            (self.solver.executor.execute.call_count, self.solver._answer_chunked_fill.call_count)) or True

        self.assertTrue(self.run_tab())

        # 选词填空 10 空走分块填空，其余 3 块各问一次 AI，没有编号冲突
        self.solver._answer_chunked_fill.assert_called_once()
        self.assertEqual(len(self.ai.asks), 3)
        matching_ask, insurance_ask, leadership_ask = self.ai.asks
        self.assertNotIn(FRIEND, matching_ask['materials'])  # 题干已内嵌全文，不重复塞
        self.assertIn(INSURANCE, insurance_ask['materials'])
        self.assertNotIn(FRIEND, insurance_ask['materials'])
        self.assertNotIn(LEADERSHIP, insurance_ask['materials'])
        self.assertIn(LEADERSHIP, leadership_ask['materials'])
        self.assertNotIn(INSURANCE, leadership_ask['materials'])
        self.assertNotIn(FRIEND, leadership_ask['materials'])
        self.assertTrue(all(ask['history'] == [] for ask in self.ai.asks))
        self.assertTrue(all(stale not in ask['materials'] for ask in self.ai.asks))
        # 4 块全部填完才提交一次：段落匹配 1 次 + 单选 10 次 + 分块填空 1 次
        self.assertEqual(executed_before_submit, [(11, 1)])
        # 不走整页解析与整页材料兜底，外层上下文复原
        self.solver.parser.parse_all.assert_not_called()
        self.assertTrue(all('root' in call.kwargs for call in self.solver._extract_passage.call_args_list))
        self.assertEqual(self.ai.material_messages, outer)
        self.assertEqual(len(self.ai.accumulated_passages), 1)
        self.assertEqual(self.ai.conversation_history, [])
        locations = [call.args[1] for call in self.solver._track_questions.call_args_list]
        self.assertEqual(locations, ['第1页·1~10题', '第1页·11~20题', '第1页·21~25题', '第1页·26~30题'])
        # 原卷题号范围写进本块指示，AI 能对上「本组从 1 开始」
        directions = [call.args[1] for call in self.solver.prompt_builder.build.call_args_list]
        self.assertIn('原卷第 21~25 题', directions[1])

    def test_unparsed_block_aborts_fail_fast_without_ai_or_submit(self):
        self.reading_page(incomplete_block='b3')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertFalse(self.run_tab())
        self.assertIn('第 3/4 大题（21~25题）未能完整解析', output.getvalue())
        self.assertEqual(self.ai.asks, [])
        self.submit.assert_not_called()
        self.solver.executor.execute.assert_not_called()
        self.solver._answer_chunked_fill.assert_not_called()
        self.solver._wait_for_reading_passage.assert_not_called()
        coverage = [call.kwargs.get('coverage') for call in self.solver._track_questions.call_args_list]
        self.assertEqual(coverage, ['本页有大题块未能识别，列表不完整。'])

    def test_block_write_failure_stops_before_submit(self):
        self.reading_page()
        self.solver.executor.execute.side_effect = lambda q, ans: q.q_type != QT.SINGLE_CHOICE or q.number != 3
        self.solver._repair_questions.return_value = 0
        self.assertFalse(self.run_tab())
        self.submit.assert_not_called()
        self.assertEqual(len(self.ai.asks), 2)  # 第 3 大题失败后不再问第 4 大题

    def test_listening_homework_multiblock_preserves_audio_transcripts(self):
        self.ai = FakeAI()
        self.ai.add_transcript(TRANSCRIPT, 'audio-1')
        self.solver.ai_client = self.ai
        blocks = [(object(), choices(3, 'one')), (object(), choices(4, 'two')), (object(), choices(3, 'three'))]
        self.setup_page(blocks, labels=['1~3题', '4~7题', '8~10题'])

        self.assertTrue(self.run_tab())

        self.assertEqual(len(self.ai.asks), 3)
        self.assertTrue(all(TRANSCRIPT in ask['materials'] for ask in self.ai.asks))
        self.assertEqual(self.solver.executor.execute.call_count, 10)
        self.submit.assert_called_once()
        self.assertIn(TRANSCRIPT, self.ai.material_messages[0]['content'])
        self.assertEqual(self.ai.accumulated_passages, {'audio-1'})

    def test_transcript_added_inside_passage_block_is_kept_but_passage_is_not(self):
        b1, b2 = object(), object()
        self.setup_page([(b1, choices(2, 'read')), (b2, choices(2, 'listen'))],
                        passages={b1: INSURANCE})

        def transcribe(*_args, **_kwargs):
            if 'audio-late' not in self.ai.accumulated_passages:
                self.ai.add_transcript(TRANSCRIPT, 'audio-late')
            return True

        self.solver._preprocess_audio_if_needed.side_effect = transcribe
        self.assertTrue(self.run_tab())
        first, second = self.ai.asks
        self.assertIn(INSURANCE, first['materials'])
        self.assertIn(TRANSCRIPT, second['materials'])
        self.assertNotIn(INSURANCE, second['materials'])
        self.assertEqual(self.ai.accumulated_passages, {'audio-late'})

    def test_single_block_page_keeps_legacy_path_and_location(self):
        self.solver.parser.find_question_blocks.return_value = []
        self.solver._extract_passage.return_value = ''
        self.solver.parser.parse_all.return_value = ([m.Question(1, 'Q1', QT.SINGLE_CHOICE, None)], '')
        self.assertTrue(self.run_tab())
        self.solver.parser.parse_block.assert_not_called()
        self.assertEqual(self.solver._track_questions.call_args_list[0].args[1], '第1页')

    def test_find_page_blocks_ignores_mock_and_short_results(self):
        for value in (MagicMock(), [object()], (), None):
            self.solver.parser.find_question_blocks.return_value = value
            self.assertEqual(self.solver._find_page_blocks(), [])
        blocks = [object(), object()]
        self.solver.parser.find_question_blocks.return_value = tuple(blocks)
        self.assertEqual(self.solver._find_page_blocks(), blocks)


class BlockHelperTests(unittest.TestCase):
    def test_block_directions_adds_range_note_only_for_numbered_labels(self):
        self.assertEqual(_block_directions('Read.', '第2大题'), 'Read.')
        self.assertIn('原卷第 4~7 题', _block_directions('', '4~7题'))
        self.assertTrue(_block_directions('Listen.', '4~7题').startswith('Listen.\n'))

    def test_passage_embedded_requires_every_question_to_contain_passage(self):
        passage = 'Alpha   beta\ngamma ' * 20
        embedded = m.Question(1, 'x ' + ' '.join(passage.split()), QT.PARAGRAPH_MATCH, None)
        plain = m.Question(2, 'Which is true?', QT.SINGLE_CHOICE, None)
        self.assertTrue(_passage_embedded(passage, [embedded]))
        self.assertFalse(_passage_embedded(passage, [embedded, plain]))
        self.assertFalse(_passage_embedded('', [embedded]))


class BankedClozeChunkTests(QuietTests):
    """10 空选词填空拆成两批作答：第 2 批空号、已用词提示、写入词库原词。"""

    WORDS = ['abandon', 'benefit', 'capture', 'decline', 'eager', 'feature', 'genuine', 'harsh',
             'impose', 'justify', 'keen', 'launch']

    def banked(self, directions=''):
        blanks = [{'index': i, 'context': f'Sentence {i + 1} has a ____ here.', 'input': object()}
                  for i in range(10)]
        return m.Question(1, '选词填空（10个空）\n【全文】Passage text.', QT.BANKED_CLOZE, None,
                          inputs=[b['input'] for b in blanks], banked_blanks=blanks,
                          banked_options=list(self.WORDS), directions=directions)

    def test_prompt_numbers_blanks_by_original_index(self):
        q = self.banked()
        sub = m.Question(1, q.text, QT.BANKED_CLOZE, None, inputs=q.inputs[8:],
                         banked_blanks=q.banked_blanks[8:], banked_options=q.banked_options)
        lines = PromptBuilder(SimpleNamespace(accumulated_passages=[]))._build_banked_cloze(sub)
        text = '\n'.join(lines)
        self.assertIn('空9: Sentence 9 has', text)
        self.assertIn('空10: Sentence 10 has', text)
        self.assertNotIn('空1:', text)
        self.assertNotIn('空2:', text)

    def run_chunked(self, q, responses):
        solver = object.__new__(m.AISolver)
        solver.stop_requested = MagicMock(is_set=MagicMock(return_value=False))
        solver._should_stop = lambda: False
        solver.ai_client = MagicMock(material_messages=[])
        solver.ai_client.ask.side_effect = responses
        solver.prompt_builder = MagicMock()
        solver.prompt_builder.build.return_value = 'prompt'
        solver._question_screenshot = lambda questions: None
        executor = MagicMock(_exact_official_mode=False)
        executor._strip_given_prefix.side_effect = lambda hint, answer: answer
        executor._fill_text_input_verified.return_value = True
        executor._match_to_option.side_effect = (
            lambda *args, **kwargs: ChoiceFillMixin._match_to_option(executor, *args, **kwargs))
        solver.executor = executor
        with contextlib.redirect_stdout(io.StringIO()):
            ok = solver._answer_chunked_fill(q)
        return ok, solver

    def test_second_batch_gets_used_words_and_answers_are_normalized(self):
        first = '\n'.join(f'{i}. {word}' for i, word in enumerate(self.WORDS[:8], 1))
        ok, solver = self.run_chunked(self.banked(), [first, '9. Impose.\n10. JUSTIFY'])
        self.assertTrue(ok)
        prompts = [call.args[0] for call in solver.ai_client.ask.call_args_list]
        self.assertNotIn('【已用答案】', prompts[0])
        self.assertIn('【已用答案】', prompts[1])  # directions 为空也要提示
        self.assertIn('abandon', prompts[1])
        written = [call.args[1] for call in solver.executor._fill_text_input_verified.call_args_list]
        self.assertEqual(written, self.WORDS[:10])

    def test_plain_fill_in_without_only_once_gets_no_used_words(self):
        q = self.banked()
        q.q_type = QT.FILL_IN
        first = '\n'.join(f'{i}. word{i}' for i in range(1, 9))
        ok, solver = self.run_chunked(q, [first, '9. x\n10. y'])
        self.assertTrue(ok)
        self.assertNotIn('【已用答案】', solver.ai_client.ask.call_args_list[1].args[0])
        solver.executor._match_to_option.assert_not_called()


class Node:
    """_extract_passage 用到的最小元素：按选择器返回子元素，video / 音频壳 / 文字材料单独标记。"""

    def __init__(self, text='', children=None, video=False, audio_shell=False, text_wrapper=False):
        self.text = text
        self.children = children or {}
        self.flags = {'video': video, '.audio-material-wrapper': audio_shell,
                      '.text-material-wrapper': text_wrapper}

    def find_elements(self, _by, selector):
        if selector in self.flags and not self.children.get(selector):
            return [object()] if self.flags[selector] else []
        return list(self.children.get(selector, []))


def extract(scope, root=None):
    return PageFlowMixin._extract_passage(SimpleNamespace(driver=scope), root=root)


class ExtractPassageTests(unittest.TestCase):
    def test_single_passage_is_returned_verbatim(self):
        inner = Node(FRIEND)
        page = Node(children={'.question-common-abs-material': [Node(FRIEND + '  ')],
                              '.text-material-wrapper': [inner]})
        self.assertEqual(extract(page), FRIEND)

    def test_collects_all_unique_passages_when_unscoped(self):
        page = Node(children={'.question-common-abs-material': [
            Node(FRIEND), Node('short'), Node(INSURANCE * 2, video=True), Node(LEADERSHIP * 2)]})
        self.assertEqual(extract(page), FRIEND + '\n\n---\n\n' + LEADERSHIP * 2)

    def test_longer_passage_replaces_contained_fragment(self):
        page = Node(children={'.text-material-wrapper': [Node(FRIEND)],
                              '.reading-passage': [Node('Title\n' + FRIEND)]})
        self.assertEqual(extract(page), 'Title\n' + FRIEND)

    def test_scoped_skips_audio_shell_and_uses_lower_threshold(self):
        short = 'A ninety character passage inside one block of the homework page, long enough now.'
        block = Node(children={'.question-common-abs-material': [
            Node('点击开始播放 ' * 30, audio_shell=True), Node(short)]})
        self.assertEqual(extract(Node(), root=block), short)
        self.assertEqual(extract(Node(children={'.question-common-abs-material': [Node(short)]})), '')


# ---------------- 无头 Chrome 真实 DOM 夹具 ----------------

def option_html(letter, text):
    return (f'<div class="option isNotReview"><span class="caption">{letter}.</span>'
            f'<div class="component-htmlview content">{text}</div></div>')


def choice_html(number, title):
    options = ''.join(option_html(letter, f'{title} option {letter}') for letter in 'ABCD')
    return (f'<div class="question-common-abs-reply"><div class="question-common-abs-choice">'
            f'<div class="component-htmlview ques-title">{number}.{title}?</div>'
            f'<div class="option-wrap">{options}</div></div></div>')


def block_html(qid, label, direction, material, reply, audio=False):
    audio_html = '<audio src="about:blank"></audio>' if audio else ''
    return (f'<span class="order-{qid}-{label}">{label}.</span>'
            f'<div class="question-basic question-abs-question ques-{qid}"><div class="layout-container ">'
            f'<div class="layout-direction-container"><div class="component-htmlview">{direction}</div></div>'
            f'<div class="layoutBody-container vertical has-material has-reply">'
            f'<div class="layout-material-container"><div class="question-common-abs-material">{audio_html}'
            f'{material}</div></div>'
            f'<div class="layout-reply-container">{reply}</div></div></div></div>')


def page_html(blocks):
    return ('<html><body><div class="question-common-abs-question-container">'
            '<section class="unipus-test-layout pc-container"><section class="unipus-test-layout content-wrap">'
            '<main class="unipus-test-layout-content pc-content-container"><div class="question-wrap">'
            + ''.join(blocks) +
            '</div></main><aside class="slide-wrap"></aside></section></section></div></body></html>')


WORDS = ['abandon', 'benefit', 'capture', 'decline', 'eager', 'feature', 'genuine', 'harsh',
         'impose', 'justify', 'keen', 'launch', 'modest', 'notion', 'obtain']
BANKED_SENTENCES = ''.join(
    f'<p>Sentence {i} of the cloze passage has a blank <span class="fe-scoop"><input type="text"></span> here.</p>'
    for i in range(1, 11))
# 词库选项用 span：div.option 会让 VocabularyTestStrategy 逐个等 5 秒找 caption（既有行为，与本测试无关）。
BANKED_REPLY = '<div class="option-wrapper">' + ''.join(
    f'<span class="option">{chr(65 + i)}) {word}</span>' for i, word in enumerate(WORDS)) + '</div>'
PARAGRAPHS = ''.join(
    f'<p>{chr(65 + i)}) Paragraph {chr(65 + i)} talks about friendship and health in detail number {i}.</p>'
    for i in range(10))
FRIEND_MATERIAL = f'<div class="component-htmlview"><p>Friendship and Health</p>{PARAGRAPHS}</div>'
MATCH_REPLY = '<div class="question-common-abs-textmatch">' + ''.join(
    f'<div class="input-wrapper"><div class="component-htmlview">{i}. Statement {i} about friends.</div>'
    f'<input class="textbox"></div>' for i in range(1, 11)) + '</div>'
# 平台选词填空（AbsMaterialBankedCloze）：外层没有 .question-basic；词库 div.option 默认 opacity:0，
# 旁边是同文字的 .option-placeholder；空位里的输入框由 React Portal 挂进 .fe-scoop，含隐藏的从 0 起编的题号。
CLOZE_WORDS = ['abandoning', 'process', 'cordially', 'drain', 'eventually', 'fragile', 'gradually', 'hollow',
               'immense', 'joint', 'kindle', 'linger', 'mortal', 'nurture', 'overwhelm']
# 10 个空分布在 6 段里，有的段落有两个空。
CLOZE_PARAGRAPHS = [[0], [1, 2], [3], [4, 5], [6, 7], [8, 9]]


def material_banked_cloze_html(qid, label, option_style='opacity: 0;'):
    words = ''.join(
        f'<div class="option-wrapper"><div class="option" data-rbd-draggable-id="options-{i}" '
        f'style="{option_style}">{word}</div><div class="option-placeholder">{word}</div></div>'
        for i, word in enumerate(CLOZE_WORDS))
    paragraphs = ''.join(
        '<p>' + ' and then '.join(f'Cloze sentence part {n + 1} goes <span class="fe-scoop" data-scoop-index="{n}">'
                                  f'</span> onwards' for n in blanks) + '.</p>'
        for blanks in CLOZE_PARAGRAPHS)
    return (f'<span class="order-{qid}-{label}">{label}.</span>'
            f'<div class="question-abs-material-banked-cloze question-abs-question ques-{qid}">'
            '<div class="layout-container "><div class="layout-divider"></div>'
            '<div class="layoutBody-container has-material has-reply"><div class="content-wrapper">'
            f'<div class="question-material-banked-cloze-reply clearfix">{words}</div>'
            f'<div class="reply-wrapper no-material"><div class="question-material-banked-cloze-scoop">{paragraphs}'
            '</div></div></div></div></div></div>')


# Portal 挂载：<div> 不能直接写进 <p> 的 HTML（解析器会提前闭合 <p>），只能像 React 一样用 DOM API 插入。
MOUNT_SCOOPS_JS = """
    document.querySelectorAll('.question-material-banked-cloze-scoop .fe-scoop').forEach(function (scoop) {
        var make = function (tag, cls) { var el = document.createElement(tag); if (cls) el.className = cls; return el; };
        var wrapper = make('span', 'scoop-wrapper');
        var number = make('span', 'question-number');
        number.style.display = 'none';
        number.textContent = scoop.getAttribute('data-scoop-index') + '.';
        var inputWrapper = make('span', 'input-wrapper');
        var comp = make('div', 'comp-abs-input');
        comp.appendChild(make('div', 'placeholder'));
        var input = make('input');
        input.value = '';
        comp.appendChild(input);
        inputWrapper.appendChild(comp);
        wrapper.appendChild(number);
        wrapper.appendChild(inputWrapper);
        scoop.appendChild(wrapper);
    });
"""

INSURANCE_HTML = '<p>' + 'An insurance company once told its customers about risk. ' * 4 + '</p>'
LEADERSHIP_HTML = '<p>' + 'Leadership is about listening before deciding anything. ' * 4 + '</p>'
CHOICE_DIRECTION = 'Directions: Read the passage and choose the best answer to each question.'

READING_PAGE = page_html([
    material_banked_cloze_html('101', '1~10'),
    block_html('102', '11~20', 'Directions: Identify the paragraph from which the information is derived.',
               FRIEND_MATERIAL, MATCH_REPLY),
    block_html('103', '21~25', CHOICE_DIRECTION, INSURANCE_HTML,
               ''.join(choice_html(i, f'What does the author say about insurance {i}') for i in range(1, 6))),
    block_html('104', '26~30', CHOICE_DIRECTION, LEADERSHIP_HTML,
               ''.join(choice_html(i, f'What does the author say about leadership {i}') for i in range(1, 6))),
])


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class MultiBlockBrowserTests(QuietTests):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-multiblock-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--window-size=1200,900')
        options.add_argument('--disable-background-networking')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def load(self, html):
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))
        self.driver.execute_script(MOUNT_SCOOPS_JS)
        return QuestionParser(self.driver)

    def test_reading_homework_blocks_parse_in_dom_order_with_isolated_passages(self):
        parser = self.load(READING_PAGE)
        blocks = parser.find_question_blocks()
        self.assertEqual(len(blocks), 4)
        labels = [QuestionParser.block_label(self.driver, block, i) for i, block in enumerate(blocks, 1)]
        self.assertEqual(labels, ['1~10题', '11~20题', '21~25题', '26~30题'])

        parsed = []
        for block in blocks:
            questions, directions = parser.parse_block(block)
            self.assertFalse(parser.incomplete)
            parsed.append((questions, directions))

        banked, matching, insurance, leadership = (questions for questions, _ in parsed)
        self.assertEqual([q.q_type for q in banked], [QT.BANKED_CLOZE])
        self.assertEqual(len(banked[0].inputs), 10)
        self.assertEqual(banked[0].banked_options, CLOZE_WORDS)
        self.assertEqual([q.q_type for q in matching], [QT.PARAGRAPH_MATCH])
        self.assertEqual(len(matching[0].inputs), 10)
        for letter in 'ABCDEFGHIJ':
            self.assertIn(f'Paragraph {letter} talks about friendship', matching[0].text)
        self.assertEqual(matching[0].banked_options, list('ABCDEFGHIJ'))
        self.assertEqual([q.q_type for q in insurance], [QT.SINGLE_CHOICE] * 5)
        self.assertEqual([q.q_type for q in leadership], [QT.SINGLE_CHOICE] * 5)
        self.assertIn('insurance', insurance[0].text)
        self.assertEqual(parsed[2][1], CHOICE_DIRECTION)
        self.assertEqual(sum(len(q.inputs) or 1 for questions, _ in parsed for q in questions), 30)

        solver = SimpleNamespace(driver=self.driver)
        passages = [PageFlowMixin._extract_passage(solver, root=block) for block in blocks]
        self.assertNotIn('Friendship', passages[0])  # 选词填空全文在题干【全文】里，块内不会串进别的文章
        self.assertIn('Friendship and Health', passages[1])
        self.assertIn('insurance company', passages[2])
        self.assertNotIn('Leadership', passages[2])
        self.assertNotIn('friendship', passages[2])
        self.assertIn('Leadership is about', passages[3])
        self.assertNotIn('insurance', passages[3])

    def test_material_banked_cloze_block_text_and_blank_contexts(self):
        parser = self.load(READING_PAGE)
        block = parser.find_question_blocks()[0]
        (q,), _ = parser.parse_block(block)
        self.assertFalse(parser.incomplete)
        material = q.text.split('【全文】', 1)[1].split('\n', 1)[0]
        for n in (1, 2, 3, 10):
            self.assertIn(f'【空{n}】', material)
        self.assertNotIn('【空11】', material)
        self.assertTrue(material.startswith('Cloze sentence part 1 goes 【空1】'), material[:80])
        for word in ('abandoning', 'overwhelm'):
            self.assertNotIn(word, material)  # 词库不再重复拼进全文
        self.assertNotIn('abandoning abandoning', q.text)
        self.assertEqual(len(q.banked_blanks), 10)
        for blank in q.banked_blanks:
            self.assertIsNone(re.search(r'\d\.\s*(?:____|【空)', blank['context']), blank['context'])
            self.assertEqual(blank['context'].count('____'), 1, blank['context'])
        second = q.banked_blanks[1]['context']
        self.assertIn('part 2 goes ____ onwards', second)
        self.assertIn('part 3 goes 【空3】 onwards', second)
        self.assertIn('part 3 goes ____', q.banked_blanks[2]['context'])

        inner = block.find_element(m.By.CSS_SELECTOR, '.layoutBody-container')
        self.assertEqual(question_block_scope(self.driver, inner), block)

    def test_visible_word_bank_options_do_not_stall_parsing(self):
        # div.option 可见时词汇题策略曾逐个等 5 秒找 caption：15 个选项卡 10 分钟。
        parser = self.load(page_html([
            material_banked_cloze_html('601', '1~10', option_style='opacity: 1;'),
            block_html('602', '11~12', CHOICE_DIRECTION, INSURANCE_HTML, choice_html(1, 'Why') + choice_html(2, 'How')),
        ]))
        block = parser.find_question_blocks()[0]
        started = time.monotonic()
        questions, _ = parser.parse_block(block)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual([q.q_type for q in questions], [QT.BANKED_CLOZE])
        self.assertEqual(len(questions[0].inputs), 10)

    def test_non_basic_question_types_are_detected_as_blocks(self):
        def abs_block(qid, label, kind, reply):
            return (f'<span class="order-{qid}-{label}">{label}.</span>'
                    f'<div class="{kind} question-abs-question ques-{qid}"><div class="layout-container ">'
                    f'<div class="layoutBody-container has-reply"><div class="layout-reply-container">{reply}'
                    '</div></div></div></div>')

        parser = self.load(page_html([
            abs_block('701', '1~2', 'question-abs-basic-scoop-content', choice_html(1, 'Why') + choice_html(2, 'How')),
            abs_block('702', '3~4', 'question-sequence', choice_html(1, 'Where') + choice_html(2, 'When')),
            block_html('703', '5~6', CHOICE_DIRECTION, INSURANCE_HTML, choice_html(1, 'Who') + choice_html(2, 'What')),
        ]))
        blocks = parser.find_question_blocks()
        labels = [QuestionParser.block_label(self.driver, block, i) for i, block in enumerate(blocks, 1)]
        self.assertEqual(labels, ['1~2题', '3~4题', '5~6题'])
        # 只有 1 个 .question-basic 时，策略也要能拿到非 Basic 题块作为查找范围，不能退回整页。
        for block in blocks:
            inner = block.find_element(m.By.CSS_SELECTOR, '.layout-reply-container')
            self.assertEqual(question_block_scope(self.driver, inner), block)

    def test_single_non_basic_block_page_is_not_split(self):
        parser = self.load(page_html([material_banked_cloze_html('801', '1~10')]))
        self.assertEqual(parser.find_question_blocks(), [])
        inner = self.driver.find_element(m.By.CSS_SELECTOR, '.layoutBody-container')
        self.assertIsNone(question_block_scope(self.driver, inner))
        questions, _ = parser.parse_all()
        self.assertEqual([q.q_type for q in questions], [QT.BANKED_CLOZE])
        self.assertFalse(parser.incomplete)

    def test_whole_page_parse_flags_uncovered_blocks(self):
        # 原来的 bug：整页解析被选择题短路，只认出 10 道单选，却没标记不完整。
        parser = self.load(READING_PAGE)
        questions, _ = parser.parse_all()
        self.assertEqual(len(questions), 10)
        self.assertTrue(parser.incomplete)

    def test_unscoped_extract_passage_keeps_every_article(self):
        self.load(READING_PAGE)
        passage = PageFlowMixin._extract_passage(SimpleNamespace(driver=self.driver))
        for text in ('Friendship and Health', 'insurance company', 'Leadership is about'):
            self.assertIn(text, passage)

    def test_block_without_supported_strategy_is_incomplete(self):
        parser = self.load(READING_PAGE)
        parser.strategies = [s for s in parser.strategies
                             if type(s).__name__ not in ('ParagraphMatchingStrategy', 'TextInputStrategy',
                                                         'FillInStrategy', 'GenericReplyStrategy')]
        block = parser.find_question_blocks()[1]
        questions, _ = parser.parse_block(block)
        self.assertEqual(questions, [])
        self.assertTrue(parser.incomplete)

    def test_paragraph_matching_p_tags_and_ol_layouts(self):
        parser = self.load(READING_PAGE)
        block = parser.find_question_blocks()[1]
        from unipus_helper.parser_strategies import ParagraphMatchingStrategy
        material = ParagraphMatchingStrategy._paragraph_material(self.driver, block)
        self.assertIn('Paragraph J talks about friendship', material['text'])
        self.assertTrue(material['text'].startswith('Friendship and Health'))

        ol_material = ('<div class="component-htmlview"><p>Title Here</p><ol>'
                       '<li>First paragraph.</li><li>Second paragraph.</li><li>Third paragraph.</li></ol></div>')
        parser = self.load(page_html([
            block_html('201', '1~10', 'Identify the paragraph.', ol_material, MATCH_REPLY),
            block_html('202', '11~15', CHOICE_DIRECTION, INSURANCE_HTML, choice_html(1, 'Why')),
        ]))
        block = parser.find_question_blocks()[0]
        material = ParagraphMatchingStrategy._paragraph_material(self.driver, block)
        self.assertEqual(material['letters'], ['A', 'B', 'C'])
        self.assertEqual(material['text'].splitlines()[:2], ['Title Here', 'A. First paragraph.'])

    def test_banked_cloze_falls_back_to_comp_abs_input(self):
        sentences = ''.join(
            f'<p>Line {i} needs <span class="comp-abs-input"><input type="text"></span> a word.</p>'
            for i in range(1, 4))
        parser = self.load(page_html([
            block_html('301', '1~3', 'Select one word for each blank.',
                       f'<div class="component-htmlview">{sentences}</div>', BANKED_REPLY),
            block_html('302', '4~5', CHOICE_DIRECTION, INSURANCE_HTML, choice_html(1, 'Why') + choice_html(2, 'How')),
        ]))
        questions, _ = parser.parse_block(parser.find_question_blocks()[0])
        self.assertEqual([q.q_type for q in questions], [QT.BANKED_CLOZE])
        self.assertEqual(len(questions[0].inputs), 3)
        self.assertEqual(len(questions[0].banked_blanks), 3)
        self.assertIn('Line 2 needs', questions[0].banked_blanks[1]['context'])

    def test_standard_choice_reading_passage_not_misclassified_as_listening(self):
        parser = self.load(page_html([
            block_html('401', '1~2', 'Listen to the conversation and choose the best answer.', '',
                       choice_html(1, 'Where') + choice_html(2, 'When'), audio=True),
            block_html('402', '3~4', CHOICE_DIRECTION, INSURANCE_HTML,
                       choice_html(1, 'Why') + choice_html(2, 'How')),
        ]))
        listening, reading = parser.find_question_blocks()
        self.assertEqual({q.q_type for q in parser.parse_block(listening)[0]}, {QT.LISTENING_CHOICE})
        self.assertEqual({q.q_type for q in parser.parse_block(reading)[0]}, {QT.SINGLE_CHOICE})

    def test_single_block_page_is_not_split(self):
        parser = self.load(page_html([
            block_html('501', '1~2', CHOICE_DIRECTION, INSURANCE_HTML, choice_html(1, 'Why') + choice_html(2, 'How')),
        ]))
        self.assertEqual(parser.find_question_blocks(), [])
        questions, _ = parser.parse_all()
        self.assertEqual(len(questions), 2)
        self.assertFalse(parser.incomplete)

    def test_generic_layout_fallback_needs_multiple_materials_or_mixed_widgets(self):
        def layout(material, reply):
            return ('<div class="layout-container"><div class="layoutBody-container has-material has-reply">'
                    f'<div class="question-common-abs-material">{material}</div>'
                    f'<div class="layout-reply-container">{reply}</div></div></div>')

        mixed = ('<html><body>' + layout('', choice_html(1, 'Why')) + layout(
            f'<div class="component-htmlview">{BANKED_SENTENCES}</div>', BANKED_REPLY) + '</body></html>')
        self.assertEqual(len(self.load(mixed).find_question_blocks()), 2)

        same_type = ('<html><body>' + layout(INSURANCE_HTML, choice_html(1, 'Why'))
                     + layout('', choice_html(2, 'How')) + '</body></html>')
        self.assertEqual(self.load(same_type).find_question_blocks(), [])


if __name__ == '__main__':
    unittest.main()
