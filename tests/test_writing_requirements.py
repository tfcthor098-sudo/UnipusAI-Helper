"""写作题：识别与字数要求、提示词不再要求「简洁」、写入前字数不足先扩写、清理 Markdown。"""
from __future__ import annotations

import contextlib
import io
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import UnipusAI_Helper as app
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.parser_strategies import GenericReplyStrategy
from unipus_helper.prompt_builder import PromptBuilder
from unipus_helper.vocabulary import VocabularyStore
from unipus_helper.writing_rules import (
    count_english_words, detect_writing_genre, extract_word_range, strip_markdown, writing_requirement,
)
from test_task_safety import QuietTests, solver_stub


DIRECTIONS = "Write a business announcement based on the following information."
TASK_TEXT = (f"【题目要求】{DIRECTIONS}\n\n【原文/材料】Raw material costs have risen. "
             "New prices take effect at 9:00 a.m. Kazakhstan time (UTC+5) on July 1, 2024.")
SHORT_ANSWER = """简答题: 1. **Notice of Price Increase**
Dear Purchasing Team,
Due to rising raw material costs, we will increase the prices of selected products. The new price list will take effect at 9:00 a.m. Kazakhstan time (UTC+5) on July 1, 2024. Orders received before that time will be fulfilled at current prices.
Please see the attached price list for details. Thank you for your understanding and continued partnership.
Best regards,
Li Wei
Sales Manager, Sunrise Foods China"""


def essay(words: int) -> str:
    return "Dear Purchasing Team,\n\n" + " ".join(["detail"] * (words - 3)) + "\n\nSales Manager"


def writing_question(text: str = TASK_TEXT) -> app.Question:
    question = app.Question(1, text, app.QuestionType.TEXT, None, inputs=[object()],
                            directions=DIRECTIONS)
    question.whole_text_answer = True
    return question


class WordRangeTests(unittest.TestCase):
    def test_extracts_common_requirements(self):
        cases = {
            "Write 120-150 words.": (120, 150),
            "between 100 and 130 words": (100, 130),
            "Write at least 150 words.": (150, 200),
            "no less than 120 words": (120, 170),
            "Write more than 120 words": (120, 170),
            "an email of about 120 words": (120, 150),
            "a 200-word report": (200, 250),
            "不少于100词": (100, 150),
            "150词左右": (150, 188),
            "no more than 200 words": (150, 200),
            "not more than 80 words": (60, 80),
            "100词以内": (75, 100),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(extract_word_range(text), expected)

    def test_ignores_unrelated_numbers(self):
        self.assertIsNone(extract_word_range("Orders received before July 1, 2024 at 9:00 a.m."))
        self.assertIsNone(extract_word_range("My voice: 500字符以内"))


class WritingRequirementTests(unittest.TestCase):
    def test_business_announcement_uses_default_length(self):
        requirement = writing_requirement(TASK_TEXT, DIRECTIONS)
        self.assertEqual((requirement.min_words, requirement.max_words, requirement.explicit),
                         (200, 250, False))

    def test_explicit_word_count_wins(self):
        requirement = writing_requirement("Write an email of about 120 words to your client.")
        self.assertEqual((requirement.min_words, requirement.explicit), (120, True))

    def test_short_writing_uses_shorter_default(self):
        requirement = writing_requirement("Write a short message to your colleague.")
        self.assertEqual((requirement.min_words, requirement.max_words), (80, 120))

    def test_summary_translation_and_plain_questions_stay_short(self):
        self.assertIsNone(writing_requirement(
            "Summarize the video.\n请根据视频/音频内容用英文写 3-4 句总结，直接输出正文。",
            "Summarize the video."))
        self.assertIsNone(writing_requirement("Write a summary in 3-4 sentences."))
        self.assertIsNone(writing_requirement("Translate the letter into Chinese.",
                                              "Translate the letter into Chinese."))
        self.assertIsNone(writing_requirement("Answer the following questions.",
                                              "Answer the following questions."))

    def test_material_mentioning_translation_does_not_block_writing(self):
        text = TASK_TEXT + " Our translation services remain unchanged."
        self.assertIsNotNone(writing_requirement(text, DIRECTIONS))

    def test_detects_writing_genre_and_ignores_passage_noise(self):
        self.assertEqual(writing_requirement(TASK_TEXT, DIRECTIONS).genre, "practical")
        self.assertEqual(writing_requirement("Write an email of about 120 words to your client.").genre, "practical")
        self.assertEqual(writing_requirement("Write a 150-word essay about AI.").genre, "essay")
        self.assertEqual(writing_requirement("请根据提示写一篇不少于120词的作文").genre, "essay")
        self.assertEqual(writing_requirement("Write a short review of a movie you watched.").genre, "narrative")
        self.assertEqual(writing_requirement("Write at least 150 words on this topic.").genre, "general")
        # 材料正文里偶然提到 letter / story 时，不应覆盖题干指示里的 essay
        self.assertEqual(
            detect_writing_genre(
                "Passage: She wrote a letter and told a story about her trip.",
                "Write an essay of at least 150 words discussing the passage.",
            ),
            "essay",
        )


class WordCountAndMarkdownTests(unittest.TestCase):
    def test_count_is_not_above_platform_count(self):
        body = AnswerExecutor._clean_direct_text_answer(SHORT_ANSWER)
        self.assertLessEqual(count_english_words(strip_markdown(body)), 77)
        self.assertGreater(count_english_words(strip_markdown(body)), 60)

    def test_strips_markdown_and_word_count_lines(self):
        self.assertEqual(
            strip_markdown("**Notice of Price Increase**\n\n## Details\nPlease use `code`.\n\nWord count: 152"),
            "Notice of Price Increase\n\nDetails\nPlease use code.")
        self.assertEqual(strip_markdown("Best regards,  \nSales Manager"), "Best regards,  \nSales Manager")


class PromptTests(unittest.TestCase):
    def builder(self, vocab_store=None):
        return PromptBuilder(SimpleNamespace(accumulated_passages=set()), vocab_store=vocab_store)

    def test_writing_prompt_requires_length_and_drops_concise(self):
        prompt = self.builder().build([writing_question()], DIRECTIONS)
        self.assertIn("1. 【写作题】", prompt)
        self.assertIn("正文不少于 200 个英文单词", prompt)
        self.assertIn("目标 200-250 词", prompt)
        self.assertIn("写作题: 1.完整正文", prompt)
        self.assertIn("不要用 Markdown", prompt)
        self.assertIn("按英文应用文规范分段", prompt)
        self.assertIn("语言地道通顺", prompt)
        self.assertIn("CET-6", prompt)
        self.assertIn("定语/状语从句", prompt)
        self.assertIn("去模板化与用词", prompt)
        self.assertIn("严禁编造材料里没有给出的人名、公司名、邮箱、网址或电话号码", prompt)
        self.assertIn("实质内容应占正文 80% 以上", prompt)
        self.assertNotIn("简洁", prompt)
        self.assertNotIn("简答题: 1.", prompt)

    def test_writing_prompt_adapts_structure_hint_by_genre(self):
        essay_q = app.Question(1, "Write an essay of 150 words about online learning.",
                               app.QuestionType.TEXT, None, inputs=[object()])
        essay_prompt = self.builder().build([essay_q], "")
        self.assertIn("开篇切题亮明观点", essay_prompt)
        self.assertNotIn("简洁", essay_prompt)

        review_q = app.Question(1, "Write a review of your favorite book.",
                                app.QuestionType.TEXT, None, inputs=[object()])
        review_prompt = self.builder().build([review_q], "")
        self.assertIn("按时间或体验顺序展开具体细节", review_prompt)

        general_q = app.Question(1, "Write at least 150 words on this topic.",
                                 app.QuestionType.TEXT, None, inputs=[object()])
        general_prompt = self.builder().build([general_q], "")
        self.assertIn("按题目情境分 2-3 个自然段展开", general_prompt)

    def test_writing_page_uses_optional_vocab_hint_while_fill_keeps_strict_rule(self):
        store = VocabularyStore()
        store.add("implement", "实施；贯彻")
        store.add("sustainable", "可持续的")

        # 带中文标签的写作题（含【题目要求】）和纯英文写作题都只用「仅供自然选用」，不强制塞词
        for q, dirs in (
            (writing_question(), DIRECTIONS),
            (app.Question(1, "Write an essay of 150 words about green energy.",
                          app.QuestionType.TEXT, None, inputs=[object()]), ""),
        ):
            prompt = self.builder(vocab_store=store).build([q], dirs)
            self.assertIn("【本单元参考词汇（仅供自然选用）】", prompt)
            self.assertIn("implement", prompt)
            self.assertIn("不要为了塞词牺牲句子通顺度", prompt)
            self.assertNotIn("用词必须取自表里的英文写法", prompt)

        # 非写作的中文括注填空题仍保留严格照表用词的要求
        fill_q = app.Question(1, "We should ___ (实施) the plan.", app.QuestionType.FILL_IN, None, inputs=[object()])
        fill_prompt = self.builder(vocab_store=store).build([fill_q], "")
        self.assertIn("【Vocabulary 对照表", fill_prompt)
        self.assertIn("用词必须取自表里的英文写法", fill_prompt)

    def test_plain_text_question_keeps_short_answer_prompt(self):
        question = app.Question(1, "Why did prices rise?", app.QuestionType.TEXT, None, inputs=[object()])
        prompt = self.builder().build([question], "Answer the following questions.")
        self.assertIn("【简答题】", prompt)
        self.assertIn("简洁准确", prompt)
        self.assertIn("简答题: 1.答案内容", prompt)
        self.assertNotIn("写作题", prompt)

    def test_mixed_page_lists_both_formats(self):
        writing = app.Question(1, "Write an email of about 120 words to the client.",
                               app.QuestionType.TEXT, None, inputs=[object()])
        short = app.Question(2, "Why did prices rise?", app.QuestionType.TEXT, None, inputs=[object()])
        prompt = self.builder().build([writing, short], "")
        self.assertIn("写作题: 1.完整正文", prompt)
        self.assertIn("简答题: 1.答案内容", prompt)


class InputHintTests(unittest.TestCase):
    def test_collects_placeholder_and_word_lines_not_already_known(self):
        textarea = MagicMock()
        textarea.get_attribute.return_value = "Please write at least 150 words."
        container = MagicMock()
        container.text = ("Write a business announcement.\nPrice list\n"
                          "Word count: 0\n字数要求：120-150词\nSubmit")
        hint = GenericReplyStrategy._input_hint(container, textarea, "Write a business announcement.")
        self.assertEqual(hint, "Please write at least 150 words.；Word count: 0；字数要求：120-150词")

    def test_no_hint_when_nothing_matches(self):
        textarea = MagicMock()
        textarea.get_attribute.return_value = ""
        container = MagicMock()
        container.text = "Write a business announcement.\nSubmit"
        self.assertEqual(GenericReplyStrategy._input_hint(container, textarea, ""), "")


class FillTextMarkdownTests(unittest.TestCase):
    def test_markdown_is_removed_before_writing(self):
        executor = AnswerExecutor(MagicMock())
        executor._fill_text_input_verified = MagicMock(return_value=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(executor._fill_text(writing_question(), "写作题: 1. **Notice**\n\nDear Team,"))
        self.assertEqual(executor._fill_text_input_verified.call_args.args[1], "Notice\n\nDear Team,")


class EnsureWritingLengthTests(QuietTests):
    def setUp(self):
        super().setUp()
        self.solver = solver_stub()
        self.solver.prompt_builder.build.return_value = "PROMPT"

    def ensure(self, question, answer):
        return app.AISolver._ensure_writing_length(self.solver, question, answer, DIRECTIONS)

    def test_long_enough_answer_is_kept(self):
        answer = "写作题: 1. " + essay(210)
        self.assertEqual(self.ensure(writing_question(), answer), answer)
        self.solver.ai_client.ask.assert_not_called()

    def test_short_answer_is_expanded_before_writing(self):
        longer = "写作题: 1. " + essay(215)
        self.solver.ai_client.ask.return_value = longer
        self.assertEqual(self.ensure(writing_question(), SHORT_ANSWER), longer)
        call = self.solver.ai_client.ask.call_args
        self.assertFalse(call.kwargs['remember'])
        self.assertIn("【扩写要求】", call.args[0])
        self.assertIn("少于要求的 200 词", call.args[0])
        self.assertIn("整篇自然重写衔接", call.args[0])
        self.assertIn("高阶商务/学术词汇", call.args[0])
        self.assertIn("严禁编造材料里没有的人名、公司名、邮箱、网址或电话号码", call.args[0])
        self.assertIn("Dear Purchasing Team,", call.args[0])
        self.assertNotIn("**", call.args[0])

    def test_173_word_default_writing_triggers_expansion_to_200_plus(self):
        # 复现 2026-12-16 Unit 2 实测 173 词内容仅 3.0 星：默认下限提到 200 后应先扩写再写入
        draft_173 = "写作题: 1. " + essay(171)  # essay(n) 含称呼 3 词 + 落款 2 词，总计 n+2 词
        expanded = "写作题: 1. " + essay(220)
        self.solver.ai_client.ask.return_value = expanded
        self.assertEqual(self.ensure(writing_question(), draft_173), expanded)
        self.assertEqual(self.solver.ai_client.ask.call_count, 1)
        self.assertIn("只有 173 个英文单词，少于要求的 200 词", self.solver.ai_client.ask.call_args.args[0])

    def test_keeps_longest_version_when_still_short(self):
        self.solver.ai_client.ask.side_effect = [essay(110), essay(100)]
        self.assertEqual(self.ensure(writing_question(), SHORT_ANSWER), essay(110))
        self.assertEqual(self.solver.ai_client.ask.call_count, 2)

    def test_non_writing_or_split_answers_are_untouched(self):
        plain = app.Question(1, "Why did prices rise?", app.QuestionType.TEXT, None, inputs=[object()])
        plain.whole_text_answer = True
        self.assertEqual(app.AISolver._ensure_writing_length(self.solver, plain, "Costs rose.", ""),
                         "Costs rose.")
        split = writing_question()
        split.whole_text_answer = False
        self.assertEqual(self.ensure(split, SHORT_ANSWER), SHORT_ANSWER)
        self.solver.ai_client.ask.assert_not_called()

    def test_page_flow_writes_expanded_answer(self):
        longer = essay(215)
        self.solver.parser.parse_all.return_value = ([writing_question()], DIRECTIONS)
        self.solver.ai_client.ask.side_effect = [SHORT_ANSWER, longer]
        self.assertTrue(app.AISolver._process_current_tab_content(self.solver, 'chapter', 'task', 0, 0))
        self.assertEqual(self.solver.executor.execute.call_args.args[1], longer)


if __name__ == '__main__':
    unittest.main()
