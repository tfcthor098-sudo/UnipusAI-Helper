"""UnipusAI_Helper 配置解析、答案解析/匹配与官方答案对齐的离线单元测试。"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import UnipusAI_Helper as m
from unipus_helper import app_runtime
from unipus_helper.answer_api import AnswerCache, OfficialAnswerProvider
from unipus_helper.true_false import normalize_true_false


class ConfigAndTokenTests(unittest.TestCase):
    def setUp(self):
        self._orig_debug = app_runtime.DEBUG_MODE
        self.addCleanup(self._restore_debug)

    def _restore_debug(self):
        app_runtime.DEBUG_MODE = self._orig_debug

    def test_config_from_json_defaults_clamping_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "username": " alice ",
                        "password": "pw",
                        "api_key": "",
                        "base_url": "https://api.example/v1",
                        "model": "gpt-4o",
                        "answer_api_timeout": 999,
                        "answer_api_enabled": "false",
                        "debug_mode": False,
                    }
                ),
                encoding="utf-8",
            )
            cfg = m.Config.from_json(str(path))
            self.assertEqual(cfg.username, "alice")
            self.assertEqual(cfg.answer_api_timeout, 120.0)
            self.assertFalse(cfg.answer_api_enabled)
            self.assertFalse(cfg.ai_configured)

            path.write_text(
                json.dumps(
                    {
                        "username": "alice",
                        "password": "pw",
                        "api_key": "sk-1",
                        "base_url": "https://api.example/v1",
                        "model": "gpt-4o",
                        "answer_api_timeout": 1,
                    }
                ),
                encoding="utf-8",
            )
            cfg2 = m.Config.from_json(str(path))
            self.assertEqual(cfg2.answer_api_timeout, 5.0)
            self.assertTrue(cfg2.ai_configured)
            self.assertFalse(cfg2.answer_api_enabled)

            solver = m.AISolver.__new__(m.AISolver)
            solver.answer_api = OfficialAnswerProvider(cfg2)
            self.assertFalse(solver.answer_api.enabled)
            self.assertFalse(solver._answer_api_prepare())
            self.assertFalse(solver._answer_api_covers_current_page())
            self.assertIsNone(solver._answer_api_page_answers([object()]))
            self.assertIsNone(solver._answer_api_publish_answers([object()], 0))

            path.write_text(json.dumps({"score_threshold": 150}), encoding="utf-8")
            with self.assertRaises(ValueError):
                m.Config.from_json(str(path))

    def test_parse_auth_token_variants(self):
        jwt = "hdr.pay.sig"
        self.assertEqual(m._parse_auth_token(jwt), (None, jwt))
        self.assertEqual(m._parse_auth_token(f'"Bearer {jwt}"'), (None, jwt))
        self.assertEqual(
            m._parse_auth_token(json.dumps({"Authorization": f"Bearer {jwt}"})),
            (None, jwt),
        )
        self.assertEqual(
            m._parse_auth_token(json.dumps({"tokenInfo": {"jwt": jwt}})),
            (None, jwt),
        )
        legacy_obj = {"rt": "r", "jwt": jwt, "rtExpire": 1, "jwtExpire": 2}
        legacy_str, extracted = m._parse_auth_token(legacy_obj)
        self.assertEqual(extracted, jwt)
        self.assertEqual(json.loads(legacy_str), legacy_obj)
        self.assertEqual(m._parse_auth_token("not-a-jwt"), (None, None))


class AnswerExecutorParsingTests(unittest.TestCase):
    def setUp(self):
        self._stdout = io.StringIO()
        ctx = contextlib.redirect_stdout(self._stdout)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def test_parse_choice_letters(self):
        self.assertEqual(m.AnswerExecutor._parse_choice_letters("单选题: B.", list("ABCD")), ["B"])
        self.assertEqual(m.AnswerExecutor._parse_choice_letters("多选题：A, C、D", list("ABCD")), ["A", "C", "D"])
        self.assertEqual(m.AnswerExecutor._parse_choice_letters("E", list("ABCD")), [])
        self.assertEqual(m.AnswerExecutor._parse_choice_letters("Option A is right", list("ABCD")), [])

    def test_parse_banked_answer_and_split_numbered_answers(self):
        self.assertEqual(
            m.AnswerExecutor._parse_banked_answer("1. alpha 2. beta 3. gamma", 3),
            ["alpha", "beta", "gamma"],
        )
        self.assertEqual(
            m.AnswerExecutor._parse_banked_answer("选词填空：空1：3.14\n空2：2.5", 2),
            ["3.14", "2.5"],
        )
        self.assertEqual(
            m.AnswerExecutor._parse_banked_answer("Blank 1: look up Blank 2: carry on", 2),
            ["look up", "carry on"],
        )
        self.assertEqual(
            m.AnswerExecutor._parse_banked_answer("first\nsecond", 2),
            ["first", "second"],
        )

    def test_resolve_dropdown_choice(self):
        blank = {"options": ["/s/", "/z/", "/ɪz/"]}
        self.assertEqual(m.AnswerExecutor._resolve_dropdown_choice("/z/", blank), ("/z/", 1))
        self.assertEqual(m.AnswerExecutor._resolve_dropdown_choice("A", blank), ("/s/", 0))
        self.assertEqual(m.AnswerExecutor._resolve_dropdown_choice("C. /ɪz/", blank), ("/ɪz/", 2))
        self.assertEqual(m.AnswerExecutor._resolve_dropdown_choice("Z", blank), ("", 25))
        self.assertEqual(m.AnswerExecutor._resolve_dropdown_choice("custom", {"options": []}), ("custom", -1))

    def test_parse_matching_letters(self):
        self.assertEqual(
            m.AnswerExecutor._parse_matching_letters("1.A 2.C 3.B", 3, list("ABCD")),
            ["A", "C", "B"],
        )
        self.assertEqual(
            m.AnswerExecutor._parse_matching_letters("1A 2B 3D", 3, list("ABCD")),
            ["A", "B", "D"],
        )
        self.assertEqual(
            m.AnswerExecutor._parse_matching_letters("ABCD", 3, list("ABCDEF")),
            ["A", "B", "C"],
        )

    def test_match_to_option_inflections_and_phrases(self):
        ex = object.__new__(m.AnswerExecutor)
        self.assertEqual(ex._match_to_option("Apple", ["apple", "banana"], False), "apple")
        self.assertEqual(
            ex._match_to_option("Apple", ["apple", "banana"], False, allow_rewrite=False),
            "Apple",
        )
        self.assertEqual(ex._match_to_option("studies", ["study", "work"], False), "studies")
        self.assertEqual(ex._match_to_option("stopped", ["stop", "go"], False), "stopped")
        self.assertEqual(ex._match_to_option("taking", ["take", "give"], False), "taking")
        self.assertEqual(ex._match_to_option("advantage of", ["take advantage of"], True), "take advantage of")
        self.assertEqual(
            ex._match_to_option("take advantage of it", ["take advantage of"], True),
            "take advantage of it",
        )
        self.assertEqual(
            ex._match_to_option("having something to do with", ["have ... to do with"], True),
            "having something to do with",
        )


class VocabularyStoreTests(unittest.TestCase):
    def test_add_lookup_and_clear(self):
        store = m.VocabularyStore()
        self.assertTrue(store.add("abandon", "放弃；抛弃"))
        self.assertFalse(store.add("abandon", "放弃；抛弃"))
        self.assertEqual(store.lookup("放弃；抛弃"), "abandon")
        self.assertEqual(store.lookup("放弃"), "abandon")

        added = store.add_rows([
            {"en": "resilient.mp3", "zh": "有弹性的"},
            ["vivid", "生动的"],
            ["invalid", "no_cjk"],
        ])
        self.assertEqual(added, 2)
        self.assertEqual(store.lookup("有弹性的"), "resilient")
        self.assertEqual(store.lookup("生动的"), "vivid")
        self.assertEqual(len(store.prompt_lines()), 3)

        store.clear()
        self.assertEqual(len(store), 0)
        self.assertIsNone(store.lookup("放弃"))


class PublishParsingTests(unittest.TestCase):
    def test_normalize_true_false_standard_inputs(self):
        for raw, expected in (
            ("T", "T"),
            ("True", "T"),
            ("1. True", "T"),
            ("正确", "T"),
            ("对", "T"),
            ("√", "T"),
            ("F", "F"),
            ("False", "F"),
            ("2. FALSE", "F"),
            ("错误", "F"),
            ("错", "F"),
            ("×", "F"),
            ("不对", "F"),
            ("unclear", ""),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(m.PublishAnswerExecutor.normalize_true_false(raw), expected)
                self.assertEqual(normalize_true_false(raw), expected)

    def test_parse_link_and_sorting_orders(self):
        self.assertEqual(
            m.PublishAnswerExecutor._parse_link_answer("1. B 2-A 3: C 9. A 1. C", 3, 3),
            [(0, "B"), (1, "A"), (2, "C")],
        )
        ex = m.PublishAnswerExecutor(MagicMock(), stop_requested=threading.Event())
        self.assertEqual(ex._parse_sorting_order("1. D B A C", list("ABCD")), ["D", "B", "A", "C"])
        self.assertEqual(ex._parse_sorting_order("CBAD", list("ABCD")), ["C", "B", "A", "D"])
        self.assertEqual(ex._parse_sorting_order("A B", list("ABCD")), [])


class AnswerApiAlignmentTests(unittest.TestCase):
    def make_provider(self, items):
        with tempfile.TemporaryDirectory() as tmp:
            cache = AnswerCache(Path(tmp) / "cache.json", enabled=False)
            provider = OfficialAnswerProvider(cache=cache, log=lambda _msg: None)
        provider.items = items
        provider.active = True
        return provider

    def test_align_multi_blank_fill_and_dropdown(self):
        solver = object.__new__(m.AISolver)
        items = [
            {"answer": json.dumps({"children": [{"answers": ["alpha"]}, {"answers": ["beta"]}]})},
            {"answer": json.dumps({"children": [{"answers": ["B"]}, {"answers": ["A"]}]})},
        ]
        provider = self.make_provider(items)

        q_fill = m.Question(
            number=1,
            text="Fill",
            q_type=m.QuestionType.FILL_IN,
            element=None,
            inputs=[object(), object()],
            banked_blanks=[{"hint": ""}, {"hint": ""}],
        )
        matched = solver._answer_api_align(provider, [q_fill], group_index=0)
        self.assertEqual(matched, (0, ["1.alpha\n2.beta"]))

        q_dd = m.Question(
            number=1,
            text="Dropdown",
            q_type=m.QuestionType.DROPDOWN_SELECT,
            element=None,
            blank_count=2,
        )
        matched_dd = solver._answer_api_align(provider, [q_dd], group_index=1)
        self.assertEqual(matched_dd, (1, ["1.B\n2.A"]))

    def test_align_choice_sorting_and_link_match(self):
        solver = object.__new__(m.AISolver)
        items = [
            {"answer": json.dumps({"children": [{"answers": ["C"]}]})},
            {"answer": json.dumps({"children": [{"answers": ["A", "C"]}]})},
            {"answer": json.dumps({"children": [{"answers": ["B"]}, {"answers": ["A"]}, {"answers": ["C"]}]})},
            {"answer": json.dumps({"children": [{"answers": ["B"]}, {"answers": ["A"]}]})},
        ]
        provider = self.make_provider(items)

        q_single = m.Question(
            number=1, text="S", q_type=m.QuestionType.SINGLE_CHOICE, element=None,
            options=[m.Option("A", "x", None), m.Option("B", "y", None), m.Option("C", "z", None)],
        )
        self.assertEqual(solver._answer_api_align(provider, [q_single], group_index=0), (0, ["C"]))

        q_multi = m.Question(
            number=1, text="M", q_type=m.QuestionType.MULTIPLE_CHOICE, element=None,
            options=[m.Option("A", "x", None), m.Option("B", "y", None), m.Option("C", "z", None)],
        )
        self.assertEqual(solver._answer_api_align(provider, [q_multi], group_index=1), (1, ["A C"]))

        q_sort = m.Question(
            number=1, text="Sort", q_type=m.QuestionType.SORTING, element=None,
            options=[m.Option("A", "1", None), m.Option("B", "2", None), m.Option("C", "3", None)],
        )
        self.assertEqual(solver._answer_api_align(provider, [q_sort], group_index=2), (2, ["B A C"]))

        q_link = m.Question(
            number=1, text="Link", q_type=m.QuestionType.LINK_MATCH, element=None,
            link_items=[{"side": "right"}, {"side": "right"}, {"side": "left"}, {"side": "left"}],
        )
        self.assertEqual(solver._answer_api_align(provider, [q_link], group_index=3), (3, ["1.B 2.A"]))

    def test_align_rejects_subjective_group_and_mismatched_counts(self):
        solver = object.__new__(m.AISolver)
        items = [{"answer": json.dumps({"children": [{"answers": None}]})}]
        provider = self.make_provider(items)
        q_text = m.Question(
            number=1, text="Write", q_type=m.QuestionType.TEXT, element=None, inputs=[object()]
        )
        self.assertIsNone(solver._answer_api_align(provider, [q_text], group_index=0))
        self.assertIsNone(solver._answer_api_convert([q_text], [["a"], ["b"]]))



BUSINESS_LETTER = """Dear Ms. Nurul,

I am writing to confirm our bilateral meeting regarding our business cooperation and the latest textile orders. We have agreed to meet on December 15 at 10:00 a.m. at the office of Star Garment Co. Ltd., No. 88 Zhongshan Road, Shanghai, China.

Please feel free to contact me at +86 21 5555 1234 or sales@stargarment.com if you have any questions. I look forward to meeting with you.

Yours sincerely,  
Sales Manager  
Star Garment Co. Ltd."""


class TextAnswerExtractionTests(unittest.TestCase):
    """写作/简答题正文不能被 10:00、3.5、2:1、年份或作文内部分点误截断。"""

    def setUp(self):
        self._stdout = io.StringIO()
        ctx = contextlib.redirect_stdout(self._stdout)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    @staticmethod
    def _text_question(number=1, text="Write a letter to confirm the meeting."):
        return m.Question(number, text, m.QuestionType.TEXT, None, inputs=[object()])

    @staticmethod
    def _executor():
        executor = m.AnswerExecutor(MagicMock())
        executor._fill_text_input_verified = MagicMock(return_value=True)
        return executor

    def test_business_letter_with_time_is_not_truncated(self):
        answer = "简答题: 1. " + BUSINESS_LETTER
        self.assertGreater(len(BUSINESS_LETTER), 450)
        self.assertEqual(m.AnswerExecutor._extract_answer_by_number(answer, 1), BUSINESS_LETTER)

        for whole in (False, True):
            with self.subTest(whole_text_answer=whole):
                executor = self._executor()
                question = self._text_question()
                question.whole_text_answer = whole
                self.assertTrue(executor._fill_text(question, answer))
                written = executor._fill_text_input_verified.call_args.args[1]
                self.assertEqual(written, BUSINESS_LETTER)
                self.assertIn("10:00 a.m.", written)
                self.assertTrue(written.endswith("Star Garment Co. Ltd."))

    def test_numbers_inside_text_do_not_cut_answer(self):
        body = ("Sales rose 3.5 percent with a ratio of 2:1. The firm was founded in 2026. "
                "The office is open from 9:30 to 11:45 at No. 88.")
        for answer in (f"1. {body}", f"简答题：\n1. {body}", f"Blank 1: {body}"):
            with self.subTest(answer=answer[:12]):
                self.assertEqual(m.AnswerExecutor._extract_answer_by_number(answer, 1), body)
        self.assertEqual(m.AnswerExecutor._clean_direct_text_answer("10:00 is the time."),
                         "10:00 is the time.")
        self.assertEqual(m.AnswerExecutor._clean_direct_text_answer("3.5 percent"), "3.5 percent")
        self.assertEqual(m.AnswerExecutor._clean_direct_text_answer("简答题：\n1、 Hello"), "Hello")
        self.assertEqual(m.AnswerExecutor._clean_direct_text_answer("My voice文字作答: 1) Hi"), "Hi")

    def test_single_text_page_keeps_numbered_list_in_essay(self):
        essay = "Here are two reasons:\n1. First, it saves time.\n2. Second, it costs less."
        question = self._text_question()
        self.assertTrue(m.mark_whole_text_answer([question]))
        executor = self._executor()
        self.assertTrue(executor._fill_text(question, "简答题: 1. " + essay))
        self.assertEqual(executor._fill_text_input_verified.call_args.args[1], essay)

    def test_multi_text_page_still_splits_by_number(self):
        questions = [self._text_question(1), self._text_question(2)]
        self.assertFalse(m.mark_whole_text_answer(questions))
        response = "1. Meet at 10:00 a.m.\n2. Ratio is 2:1."
        written = []
        for question in questions:
            executor = self._executor()
            self.assertTrue(executor._fill_text(question, response))
            written.append(executor._fill_text_input_verified.call_args.args[1])
        self.assertEqual(written, ["Meet at 10:00 a.m.", "Ratio is 2:1."])
        self.assertEqual(m.AnswerExecutor._extract_answer_by_number("1. alpha 2. beta 3. gamma", 2), "beta")
        self.assertEqual(m.AnswerExecutor._extract_answer_by_number("1.A 2.B", 2), "B")

    def test_inline_next_number_ignored_when_answers_are_line_separated(self):
        extract = m.AnswerExecutor._extract_answer_by_number
        response = ("1. I read chapter 2. Then I wrote a summary.\n"
                    "2. The plan has 3) parts and ends in chapter 3.")
        self.assertEqual(extract(response, 1), "I read chapter 2. Then I wrote a summary.")
        self.assertEqual(extract(response, 2), "The plan has 3) parts and ends in chapter 3.")
        # 同一行挤在一起作答时仍按同行题号切分。
        self.assertEqual(extract("1. alpha 2. beta 3. gamma", 1), "alpha")
        self.assertEqual(extract("1. alpha 2. beta 3. gamma", 3), "gamma")
        # 混合格式：下一题不在行首、但后面还有更大的行首题号。
        mixed = "1. A 2. B\n3. C"
        self.assertEqual([extract(mixed, n) for n in (1, 2, 3)], ["A", "B", "C"])
        self.assertEqual(extract("简答题：1. Read chapter 2. first.\n简答题：2. Done.", 1),
                         "Read chapter 2. first.")

    def test_mark_whole_text_answer_only_for_single_input_text(self):
        multi_input = m.Question(1, "Fill", m.QuestionType.TEXT, None, inputs=[object(), object()])
        choice = m.Question(1, "Choose", m.QuestionType.SINGLE_CHOICE, None)
        voice = m.Question(1, "My voice", m.QuestionType.MY_VOICE_TEXT, None, inputs=[object()])
        self.assertFalse(m.mark_whole_text_answer([multi_input]))
        self.assertFalse(m.mark_whole_text_answer([choice]))
        self.assertTrue(m.mark_whole_text_answer([voice]))
        self.assertTrue(voice.whole_text_answer)

    def test_fill_in_answers_with_times_split_correctly(self):
        self.assertEqual(m.AnswerExecutor._split_numbered_answers("1. 10:00 2. 14:30", 2),
                         ["10:00", "14:30"])
        self.assertEqual(m.AnswerExecutor._parse_banked_answer("1. 10:00 2. 14:30", 2),
                         ["10:00", "14:30"])
        self.assertEqual(m.AnswerExecutor._parse_banked_answer("1. at 9:30\n2. 2:1", 2),
                         ["at 9:30", "2:1"])

    def test_truncation_warning_logged_for_single_answer(self):
        question = self._text_question()
        long_tail = " ".join(["word"] * 40)
        answer = f"1. Short start.\n1) {long_tail}"
        self.assertTrue(m.AnswerExecutor._warn_if_text_answer_truncated(question, answer, "Short start."))
        self.assertIn("请确认答案是否被截断", self._stdout.getvalue())
        multi = f"1. Short start.\n2. {long_tail}"
        self.assertFalse(m.AnswerExecutor._warn_if_text_answer_truncated(question, multi, "Short start."))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
