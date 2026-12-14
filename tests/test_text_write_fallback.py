"""学习节奏逐字输入写作题后回读不一致：要留诊断、走兜底，且不再重新请求 AI。"""
from __future__ import annotations

import contextlib
import io
import threading
import unittest
from unittest.mock import MagicMock, patch

import UnipusAI_Helper as app
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.web_helper import WebDriverHelper
import test_legacy_question_progress as legacy


ESSAY = ("Dear Purchasing Team,\n\nDue to rising raw material costs, we will increase prices on "
         "selected food products. Orders received before that time will be honored at current "
         "prices.\n\nBest regards,  \nSales Manager")


class FakeTextarea:
    """页面上的写作框：逐字输入后内容被页面改动，键盘整段重输也被吞掉，只认 JS 同步。"""

    def __init__(self, value: str, maxlength=None):
        self.value = value
        self.maxlength = maxlength
        self.send_keys = MagicMock()

    def get_attribute(self, name):
        if name == 'value':
            return self.value
        if name == 'maxlength':
            return self.maxlength
        return None


class TypingModeFallbackTests(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        capture = contextlib.redirect_stdout(self.out)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        for target in (
            patch('unipus_helper.answer_executor.time.sleep'),
            patch.object(WebDriverHelper, 'ensure_focused', return_value=True),
            patch.object(WebDriverHelper, 'clear_input_verified', return_value=True),
            patch.object(WebDriverHelper, '_is_element_focused', return_value=True),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.executor = AnswerExecutor(MagicMock(), stop_requested=threading.Event())
        self.executor.typing_interval = 1 / 3

    def test_mismatch_after_typing_logs_diagnosis_and_syncs_by_js(self):
        inp = FakeTextarea(ESSAY[:40])

        def js_sync(driver, element, value, dispatch_blur=True):
            element.value = value

        with patch.object(WebDriverHelper, 'simulate_typing', return_value=True) as typing, \
                patch.object(WebDriverHelper, 'set_value_via_js', side_effect=js_sync) as js:
            self.assertTrue(self.executor._fill_text_input_verified(inp, ESSAY))

        self.assertEqual(typing.call_args.kwargs['char_interval'], 1 / 3)
        js.assert_called_once()
        log = self.out.getvalue()
        self.assertIn('逐字输入后回读不一致', log)
        self.assertIn('当前长度=40', log)
        self.assertIn('页面只保留了前 40 字', log)
        self.assertNotIn('文本写入校验失败', log)

    def test_stop_during_typing_returns_without_fallback(self):
        inp = FakeTextarea('')
        with patch.object(WebDriverHelper, 'simulate_typing', return_value=False), \
                patch.object(WebDriverHelper, 'set_value_via_js') as js:
            self.assertFalse(self.executor._fill_text_input_verified(inp, ESSAY))
        js.assert_not_called()
        self.assertNotIn('回读不一致', self.out.getvalue())

    def test_stop_after_typing_skips_fallback(self):
        inp = FakeTextarea(ESSAY[:40])
        self.executor.stop_requested.set()
        with patch.object(WebDriverHelper, 'simulate_typing', return_value=True), \
                patch.object(WebDriverHelper, 'set_value_via_js') as js:
            self.assertFalse(self.executor._fill_text_input_verified(inp, ESSAY))
        js.assert_not_called()

    def test_final_failure_reports_first_difference_and_marks_write_failure(self):
        changed = ESSAY.replace('honored', 'honoured')
        inp = FakeTextarea(changed, maxlength='2000')
        question = app.Question(1, 'Write', app.QuestionType.TEXT, None, inputs=[inp])
        question.whole_text_answer = True
        with patch.object(WebDriverHelper, 'simulate_typing', return_value=True), \
                patch.object(WebDriverHelper, 'set_value_via_js'):
            self.assertFalse(self.executor.execute(question, ESSAY))

        self.assertTrue(self.executor.last_text_write_failed)
        log = self.out.getvalue()
        self.assertIn('文本写入校验失败', log)
        self.assertIn('maxlength=2000', log)
        index = ESSAY.index('honored') + len('hono')
        self.assertIn(f'第 {index + 1} 字起不同', log)

        choice = app.Question(2, 'Choose', app.QuestionType.SINGLE_CHOICE, None)
        with patch.object(self.executor, '_fill_single_choice', return_value=False):
            self.executor.execute(choice, 'A')
        self.assertFalse(self.executor.last_text_write_failed)

    def test_empty_text_answer_is_not_a_write_failure(self):
        question = app.Question(1, 'Write', app.QuestionType.TEXT, None, inputs=[FakeTextarea('')])
        question.whole_text_answer = True
        self.assertFalse(self.executor.execute(question, '简答题: 1.'))
        self.assertFalse(self.executor.last_text_write_failed)


class TextDifferenceTests(unittest.TestCase):
    def test_classifies_common_mismatches(self):
        diff = AnswerExecutor._text_difference
        self.assertEqual(diff('', 'abc'), '输入框为空')
        self.assertIn('只有空格/换行不同', diff('Best regards,\nSales', 'Best regards,  \nSales'))
        self.assertIn('前 3 字', diff('Dea', 'Dear team'))
        self.assertIn("第 2 字起不同: 页面'aXc' / 答案'abc'", diff('aXc', 'abc'))
        self.assertEqual(diff('same', 'same'), '内容一致')


class TextWriteFailureSkipsAiRepairTests(legacy.LegacyQuestionProgressTests):
    def test_write_failure_is_not_sent_back_to_ai(self):
        question = app.Question(1, 'Write', app.QuestionType.TEXT, None, inputs=[object()])
        self.solver.parser.parse_all.return_value = ([question], '')
        self.solver.ai_client.ask.return_value = ESSAY

        def failed_write(q, ans):
            self.solver.executor.last_text_write_failed = True
            return False

        self.solver.executor.execute.side_effect = failed_write
        self.assertFalse(self.process())
        self.solver._repair_questions.assert_not_called()
        self.assertEqual(self.rows[('第1页', 0, 'Write')],
                         ('unknown', '答案写入输入框后校验不一致。'))
        self.solver.executor.submit.assert_not_called()

    def test_other_failures_still_go_to_ai_repair(self):
        self.solver.executor.execute.return_value = False
        self.solver._repair_questions.return_value = 0
        self.assertFalse(self.process())
        self.solver._repair_questions.assert_called_once()


# 只跑本文件新增的用例，避免把父类用例在这里重复执行一遍。
for _name in [n for n in dir(legacy.LegacyQuestionProgressTests) if n.startswith('test_')]:
    setattr(TextWriteFailureSkipsAiRepairTests, _name, None)


if __name__ == '__main__':
    unittest.main()
