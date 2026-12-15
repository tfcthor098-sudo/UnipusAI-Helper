"""OpenAICompatibleClient.isolated_context：多题组页面逐块作答时的上下文隔离与恢复。

用真实客户端（空配置时 enabled=False，不建 OpenAI 客户端）。material_messages 必须原地修改，
media.py / reading_context.py 用 `is` 判断上下文是否换过，所以每个用例都核对列表对象没变。
"""
from __future__ import annotations

import contextlib
import io
import unittest
from types import SimpleNamespace

from unipus_helper.ai_client import READING_LABEL, OpenAICompatibleClient, _context_hash

OUTER = 'Outer passage from an earlier page that must not leak into the block. ' * 3
BLOCK = 'Block passage that only this question block should see while answering. ' * 3
OTHER = 'Another reading passage loaded while answering inside the block. ' * 3
AUDIO = 'Conversation one transcript for the listening part of the page.'


class IsolatedContextTests(unittest.TestCase):
    def setUp(self):
        self.client = OpenAICompatibleClient(SimpleNamespace())
        self.assertFalse(self.client.enabled)
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__, None, None, None)
        self.client.add_passage_if_new(OUTER)
        self.client.add_audio_transcript_if_new(AUDIO)
        self.client.conversation_history = [{'role': 'user', 'content': 'q'}, {'role': 'assistant', 'content': 'a'}]
        self.materials = self.client.material_messages
        self.outer_materials = list(self.materials)
        self.outer_passages = set(self.client.accumulated_passages)
        self.outer_history = list(self.client.conversation_history)

    def joined(self):
        return '\n'.join(m['content'] for m in self.client.material_messages)

    def assert_outer_restored(self):
        self.assertIs(self.client.material_messages, self.materials)
        self.assertEqual(self.client.material_messages, self.outer_materials)
        self.assertEqual(self.client.accumulated_passages, self.outer_passages)
        self.assertEqual(self.client.conversation_history, self.outer_history)

    def test_passage_block_sees_only_its_passage_and_empty_history(self):
        with self.client.isolated_context(BLOCK):
            self.assertIs(self.client.material_messages, self.materials)
            self.assertEqual(self.client.conversation_history, [])
            self.assertEqual(len(self.materials), 2)
            self.assertIn(BLOCK, self.joined())
            self.assertNotIn(OUTER, self.joined())
            self.assertNotIn(AUDIO, self.joined())
            self.assertEqual(self.client.accumulated_passages, {_context_hash(BLOCK)})
        self.assert_outer_restored()

    def test_inject_false_clears_materials_without_adding_passage(self):
        with self.client.isolated_context(BLOCK, inject=False):
            self.assertIs(self.client.material_messages, self.materials)
            self.assertEqual(self.materials, [])
            self.assertEqual(self.client.accumulated_passages, set())
            self.assertEqual(self.client.conversation_history, [])
        self.assert_outer_restored()

    def test_no_passage_keeps_outer_materials(self):
        with self.client.isolated_context():
            self.assertIs(self.client.material_messages, self.materials)
            self.assertEqual(self.materials, self.outer_materials)
            self.assertEqual(self.client.conversation_history, [])
        self.assert_outer_restored()

    def test_history_written_inside_block_does_not_leak(self):
        with self.client.isolated_context(BLOCK):
            self.client.conversation_history.append({'role': 'user', 'content': 'block prompt'})
            # ask(remember=True) 超过 20 条时会给历史换新列表，退出时也要恢复
            self.client.conversation_history = self.client.conversation_history[-20:]
        self.assert_outer_restored()

    def test_transcript_added_inside_passage_block_is_kept_but_passages_are_not(self):
        late = 'Late transcript added while answering this block of questions.'
        with self.client.isolated_context(BLOCK):
            self.client.add_video_transcript_if_new(late)
            self.client.add_passage_if_new(OTHER)
        self.assertIs(self.client.material_messages, self.materials)
        self.assertEqual(self.materials[:len(self.outer_materials)], self.outer_materials)
        self.assertEqual(len(self.materials), len(self.outer_materials) + 2)
        self.assertIn(late, self.joined())
        self.assertNotIn(BLOCK, self.joined())
        self.assertNotIn(OTHER, self.joined())
        self.assertIn(_context_hash(late), self.client.accumulated_passages)
        self.assertNotIn(_context_hash(BLOCK), self.client.accumulated_passages)
        self.assertEqual(self.client.conversation_history, self.outer_history)

    def test_transcript_added_inside_block_without_passage_is_kept(self):
        late = 'Late transcript added while answering a listening block.'
        with self.client.isolated_context():
            self.client.add_audio_transcript_if_new(late)
        self.assertIs(self.client.material_messages, self.materials)
        self.assertEqual(self.materials[:len(self.outer_materials)], self.outer_materials)
        self.assertIn(late, self.joined())
        self.assertEqual(self.client.accumulated_passages, self.outer_passages | {_context_hash(late)})

    def test_exception_inside_block_still_restores(self):
        with self.assertRaises(RuntimeError):
            with self.client.isolated_context(BLOCK):
                self.client.conversation_history.append({'role': 'user', 'content': 'x'})
                raise RuntimeError('boom')
        self.assert_outer_restored()

    def test_early_return_inside_block_restores(self):
        def answer_block():
            with self.client.isolated_context(BLOCK):
                return False

        self.assertFalse(answer_block())
        self.assert_outer_restored()

    def test_reading_label_matches_message_prefix(self):
        self.assertTrue(self.outer_materials[0]['content'].startswith(f'【{READING_LABEL} '))
        self.assertFalse(self.outer_materials[2]['content'].startswith(f'【{READING_LABEL}'))


if __name__ == '__main__':
    unittest.main()
