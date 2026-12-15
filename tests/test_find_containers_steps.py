"""QuestionParser._find_containers 的步骤表（整理方案 05 第 5 项）。

步骤顺序就是优先级：前面的步骤找到容器就返回，后面的题型不会再被识别。离线用假元素固定：
- 表里的顺序（调换任意两步都会失败）；
- 循环按表走、第一步找到就返回并打印原来的说明文字，讨论板只在整页时检查；
- 几步自带的条件：独立选择题要 ≥2 道、选词填空按块时退回 _scoped_candidates、纯视频跳过带题目的容器。
"""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest.mock import patch

from unipus_helper.question_parser import QuestionParser
from unipus_helper.web_helper import WebDriverHelper

EXPECTED_ORDER = [
    'role_play', 'vocab_read_aloud', 'oral_aloud', 'video_dub', 'record', 'checklist', 'reading',
    'sequence', 'choice', 'banked_cloze', 'self_check', 'pure_video', 'layout_container',
    'fallback', 'reply_fallback',
]


class FakeEl:
    def __init__(self, name, children=None, displayed=True, parent=None):
        self.name = name
        self.children = children or {}
        self.displayed = displayed
        self.parent = parent

    def __repr__(self):
        return self.name

    def is_displayed(self):
        return self.displayed

    def find_elements(self, _by, selector):
        return list(self.children.get(selector, []))

    def find_element(self, _by, _xpath):
        if self.parent is None:
            raise RuntimeError('no parent')
        return self.parent


def make_parser(driver=None):
    parser = QuestionParser.__new__(QuestionParser)
    parser.driver = driver or FakeEl('driver')
    parser._is_discussion_board_page = lambda: False
    return parser


def run_quiet(func, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = func(*args)
    return result, out.getvalue()


class StepTableTests(unittest.TestCase):
    def test_step_order_is_pinned(self):
        names = [name for name, _method, _message in QuestionParser.CONTAINER_STEPS]
        self.assertEqual(names, EXPECTED_ORDER, '步骤顺序就是优先级，改顺序要同时更新这里和 CODEBASE_GUIDE 的步骤表')

    def test_every_step_method_exists_and_takes_root(self):
        for name, method, _message in QuestionParser.CONTAINER_STEPS:
            with self.subTest(step=name):
                self.assertEqual(method, f'_containers_{name}')
                self.assertTrue(callable(getattr(QuestionParser, method, None)))

    def test_first_matching_step_wins_and_prints_its_message(self):
        """每一步都和它后面所有步骤同时命中时，只返回它自己的结果。"""
        for index, (name, _method, message) in enumerate(QuestionParser.CONTAINER_STEPS):
            with self.subTest(step=name):
                parser = make_parser()
                calls = []
                for later_index, (later, method, _msg) in enumerate(QuestionParser.CONTAINER_STEPS):
                    found = [f'{later}-a', f'{later}-b'] if later_index >= index else []
                    setattr(parser, method, lambda root, found=found, later=later: calls.append(later) or found)
                result, printed = run_quiet(parser._find_containers)
                self.assertEqual(result, [f'{name}-a', f'{name}-b'])
                self.assertEqual(calls, EXPECTED_ORDER[:index + 1])
                expected = f"     {message.format(n=2)}\n" if message else ''
                self.assertEqual(printed, expected)

    def test_nothing_found_returns_empty_list(self):
        parser = make_parser()
        for _name, method, _message in QuestionParser.CONTAINER_STEPS:
            setattr(parser, method, lambda root: [])
        self.assertEqual(run_quiet(parser._find_containers)[0], [])

    def test_root_is_passed_to_every_step(self):
        parser = make_parser()
        seen = []
        for _name, method, _message in QuestionParser.CONTAINER_STEPS:
            setattr(parser, method, lambda root: seen.append(root) or [])
        block = FakeEl('block')
        run_quiet(parser._find_containers, block)
        self.assertEqual(seen, [block] * len(EXPECTED_ORDER))

    def test_discussion_board_checked_only_for_whole_page(self):
        parser = make_parser()
        parser._is_discussion_board_page = lambda: True
        parser._containers_role_play = lambda root: ['role']
        result, printed = run_quiet(parser._find_containers)
        self.assertEqual(result, [])
        self.assertIn('检测到讨论板页面，跳过', printed)
        result, _ = run_quiet(parser._find_containers, FakeEl('block'))
        self.assertEqual(result, ['role'])


class StepConditionTests(unittest.TestCase):
    CHOICE = '.question-common-abs-reply > .question-common-abs-choice'

    def test_choice_needs_at_least_two_and_dedups_replies(self):
        reply = FakeEl('reply')
        one = make_parser(FakeEl('driver', {self.CHOICE: [FakeEl('c1', parent=reply)]}))
        self.assertEqual(one._containers_choice(None), [])
        other = FakeEl('reply2')
        many = make_parser(FakeEl('driver', {self.CHOICE: [
            FakeEl('c1', parent=reply), FakeEl('c2', parent=reply), FakeEl('c3', parent=other)]}))
        self.assertEqual(many._containers_choice(None), [reply, other])
        block = FakeEl('block', {self.CHOICE: [FakeEl('c1', parent=reply), FakeEl('c2', parent=other)]})
        self.assertEqual(one._containers_choice(block), [reply, other])

    def test_banked_cloze_in_block_falls_back_to_scoped_candidates(self):
        banked = FakeEl('banked', {'.option-wrapper .option': ['o'], '.fe-scoop, .comp-abs-input input': ['i']})
        no_blanks = FakeEl('no-blanks', {'.option-wrapper .option': ['o']})
        hidden = FakeEl('hidden', dict(banked.children), displayed=False)
        parser = make_parser()
        parser._scoped_candidates = lambda root, selector: [banked, no_blanks, hidden]
        with patch.object(WebDriverHelper, 'safe_find_elements', return_value=[]) as safe:
            self.assertEqual(parser._containers_banked_cloze(FakeEl('block')), [banked])
            self.assertEqual(parser._containers_banked_cloze(None), [])
        self.assertEqual(safe.call_args_list[1].kwargs, {})  # 整页不传 parent，也不退回 _scoped_candidates

    def test_pure_video_skips_containers_with_questions(self):
        with_question = FakeEl('with-question', {
            '.question-common-abs-choice, .question-inputbox, .option, .fe-scoop': ['q']})
        bare = FakeEl('bare')
        parser = make_parser()
        with patch.object(WebDriverHelper, 'safe_find_elements', return_value=[with_question, bare]):
            self.assertEqual(parser._containers_pure_video(None), [bare])
        with patch.object(WebDriverHelper, 'safe_find_elements', return_value=[with_question]):
            self.assertEqual(parser._containers_pure_video(None), [])

    def test_record_and_reading_keep_no_arg_call_for_whole_page(self):
        parser = make_parser()
        parser._find_record_containers = lambda: ['record']
        parser._find_reading_question_containers = lambda: ['reading']
        self.assertEqual(parser._containers_record(None), ['record'])
        self.assertEqual(parser._containers_reading(None), ['reading'])
        block = FakeEl('block')
        parser._find_record_containers = lambda root: [root]
        parser._find_reading_question_containers = lambda root: [root]
        self.assertEqual(parser._containers_record(block), [block])
        self.assertEqual(parser._containers_reading(block), [block])


if __name__ == '__main__':
    unittest.main()
