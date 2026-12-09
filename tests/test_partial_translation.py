import contextlib
import io
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from UnipusAI_Helper import (
    AnswerExecutor,
    PromptBuilder,
    Question,
    QuestionType,
    partial_translation_blanks,
    trim_partial_translation_answer,
)

# 取自 Unit 3 / Reading 2 / Language in use 的真实题干与旧版整句作答
ITEMS = [
    ("1. ________________ (政府正在探索······的可行性) implementing new policies to promote "
     "the use of renewable energy.",
     "The government is exploring the feasibility of implementing new policies to promote "
     "the use of renewable energy.",
     "The government is exploring the feasibility of"),
    ("2. ________________ (遵循安全惯例) is essential to prevent accidents during the extraction "
     "of fossil fuels.",
     "Following safety protocols is essential to prevent accidents during the extraction of fossil fuels.",
     "Following safety protocols"),
    ("3. A nationwide campaign to promote solar rooftops, which aims to boost renewable energy "
     "adoption, ________________(已经筹备多年了).",
     "A nationwide campaign to promote solar rooftops, which aims to boost renewable energy "
     "adoption, has been in the works for years.",
     "has been in the works for years"),
    ("5. ______________ (尽管清洁能源一直发展迅猛), fossil fuels still provide the vast majority "
     "of the world's energy.",
     "Although clean energy has been developing rapidly, fossil fuels still provide the vast "
     "majority of the world's energy.",
     "Although clean energy has been developing rapidly"),
    ("6. In order for solar and wind energy to become mainstream energy solutions, we have to "
     "solve the issue of energy storage, _____________(因为它们是间歇性能源).",
     "In order for solar and wind energy to become mainstream energy solutions, we have to solve "
     "the issue of energy storage, because they are intermittent sources of energy.",
     "because they are intermittent sources of energy"),
]

DIRECTION = 'Complete the sentences by translating the Chinese in parentheses into English.'


class PartialTranslationDetectionTests(unittest.TestCase):
    def test_detects_blank_with_chinese_hint(self):
        blanks = partial_translation_blanks(ITEMS[0][0])
        self.assertEqual(len(blanks), 1)
        self.assertEqual(blanks[0]['left'], '')
        self.assertTrue(blanks[0]['right'].startswith('implementing new policies'))
        self.assertEqual(blanks[0]['hint'], '政府正在探索······的可行性')

    def test_plain_translation_is_not_partial(self):
        self.assertEqual(partial_translation_blanks('中国在绿色能源领域取得了显著进展。'), [])
        self.assertEqual(partial_translation_blanks('Science advances through observation.'), [])

    def test_blank_without_chinese_hint_is_not_partial(self):
        self.assertEqual(partial_translation_blanks('The answer is ______ in the text.'), [])


class PartialTranslationTrimTests(unittest.TestCase):
    def test_full_sentence_answers_are_trimmed_to_blank(self):
        for text, full, expected in ITEMS:
            with self.subTest(text=text[:20]):
                self.assertEqual(trim_partial_translation_answer(text, full), expected)

    def test_blank_only_answer_is_kept(self):
        text = ITEMS[3][0]
        self.assertEqual(
            trim_partial_translation_answer(text, 'While clean energy has been growing by leaps and bounds'),
            'While clean energy has been growing by leaps and bounds',
        )
        self.assertEqual(
            trim_partial_translation_answer(ITEMS[4][0], 'because they are intermittent energy sources.'),
            'because they are intermittent energy sources',
        )

    def test_sentence_initial_blank_is_capitalized(self):
        self.assertEqual(
            trim_partial_translation_answer(ITEMS[1][0], 'following safety protocols'),
            'Following safety protocols',
        )

    def test_echoed_chinese_hint_is_removed(self):
        self.assertEqual(
            trim_partial_translation_answer(ITEMS[2][0], 'has been in the works for years (已经筹备多年了)'),
            'has been in the works for years',
        )

    def test_non_partial_question_answer_untouched(self):
        answer = 'China has made remarkable progress in green energy.'
        self.assertEqual(trim_partial_translation_answer('中国在绿色能源领域取得了显著进展。', answer), answer)


class PartialTranslationPromptTests(unittest.TestCase):
    def test_prompt_asks_for_blank_only(self):
        builder = PromptBuilder(SimpleNamespace(accumulated_passages=[]))
        questions = [
            Question(number=i, text=text, q_type=QuestionType.TEXT, element=None, inputs=[object()])
            for i, (text, _, _) in enumerate(ITEMS, 1)
        ]
        prompt = builder.build(questions, DIRECTION)
        self.assertIn('补全句子翻译题', prompt)
        self.assertIn('只输出横线处要填的英文', prompt)
        self.assertNotIn('把原文完整翻译成英文', prompt)


class PartialTranslationFillTests(unittest.TestCase):
    def test_fill_text_submits_only_blank_part(self):
        executor = object.__new__(AnswerExecutor)
        executor.driver = MagicMock()
        written = []
        executor._fill_text_input_verified = lambda inp, ans: written.append(ans) or True
        text, full, expected = ITEMS[0]
        q = Question(number=1, text=text, q_type=QuestionType.TEXT, element=None, inputs=[MagicMock()])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(executor._fill_text(q, f'简答题: 1. {full}'))
        self.assertEqual(written, [expected])

    def test_exact_official_mode_is_not_trimmed(self):
        executor = object.__new__(AnswerExecutor)
        executor.driver = MagicMock()
        executor._exact_official_mode = True
        written = []
        executor._fill_text_input_verified = lambda inp, ans: written.append(ans) or True
        text = ITEMS[1][0]
        q = Question(number=1, text=text, q_type=QuestionType.TEXT, element=None, inputs=[MagicMock()])
        with contextlib.redirect_stdout(io.StringIO()):
            executor._fill_text(q, '1. following safety protocols')
        self.assertEqual(written, ['following safety protocols'])


if __name__ == '__main__':
    unittest.main()
