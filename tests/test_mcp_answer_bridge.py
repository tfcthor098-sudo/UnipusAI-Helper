"""MCP 1c：外部作答桥。用真实 OpenAICompatibleClient.ask() + McpAnswerBridge，验证挂起/提交/停止/超时、
上下文只下发一次、截图随附、借用浏览器的线程约束，以及 job 结束后恢复原客户端。"""
import contextlib
import io
import threading
import time
import unittest
from types import SimpleNamespace

from unipus_helper.ai_client import OpenAICompatibleClient
from unipus_helper.mcp import answer_bridge, tools_task
from unipus_helper.mcp.answer_bridge import BridgeTimeout, McpAnswerBridge, attach_request
from unipus_helper.mcp.jobs import JobRunner
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.stdio_guard import LogSink

PNG = b'\x89PNG\r\n\x1a\nfake-image'


def make_client():
    client = OpenAICompatibleClient(SimpleNamespace(api_key='', base_url='', model='', max_tokens=1024,
                                                   temperature=0.2))
    client.add_passage_if_new('A long reading passage about renewable energy and climate. ' * 3)
    return client


class Harness:
    """一个运行中的 job + 换入了 bridge 的真实 ai_client；ask() 在 job 线程里调用。"""

    def __init__(self, timeout=answer_bridge.DEFAULT_TIMEOUT):
        self.runner = JobRunner(LogSink())
        self.session = SimpleNamespace(answer_bridge=None, jobs=self.runner)
        self.client = make_client()
        self.original = (self.client.client, self.client.enabled)
        self.stop = threading.Event()
        self.results = []
        self.ready = threading.Event()
        self.timeout = timeout

    def start(self, asks):
        def work(job):
            solver = SimpleNamespace(ai_client=self.client)
            job.on_stop(self.stop.set)
            with tools_task.external_answers(self.session, job, solver, 'external') as bridge:
                bridge.timeout = self.timeout
                self.bridge = bridge
                self.ready.set()
                for prompt, shot in asks:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.results.append(self.client.ask(prompt, retry_count=1, stop_requested=self.stop,
                                                            screenshot=shot))
            return {'answers': list(self.results)}

        self.job = self.runner.start('task', work, 'test')
        self.ready.wait(5)
        return self.job

    def status(self, full=False, wait=5):
        return attach_request(self.session, self.runner.wait(self.job.id, wait), full)

    def final(self, timeout=10):
        deadline = time.monotonic() + timeout
        while not self.job.finished and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.runner.snapshot(self.job)

    def wait_state(self, state, timeout=5):
        deadline = time.monotonic() + timeout
        while self.job.state != state and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.job.state


class AnswerBridgeTests(unittest.TestCase):
    def test_ask_suspends_until_submit_and_restores_client(self):
        h = Harness()
        h.start([('Q1: choose A or B', None)])
        self.assertEqual(h.wait_state('awaiting_answer'), 'awaiting_answer')
        started = time.monotonic()
        data = h.status(wait=10)  # awaiting_answer 时立即返回，不等满 wait_seconds
        self.assertLess(time.monotonic() - started, 2)
        request = data['request']
        self.assertEqual(data['request_id'], request['request_id'])
        self.assertIn('Q1: choose A or B', request['prompt'])
        self.assertIn('英语教学助手', request['system']['content'])
        self.assertTrue(any('renewable energy' in (m['content'] or '') for m in request['context']))
        tools_task.submit_answer(h.session, h.job.id, request['request_id'], 'B')
        self.assertNotEqual(h.job.state, 'awaiting_answer')  # 提交后立即离开等待状态
        final = h.final()
        self.assertEqual(final['state'], 'done')
        self.assertEqual(final['result']['answers'], ['B'])
        self.assertEqual(h.client.conversation_history[-1], {'role': 'assistant', 'content': 'B'})
        self.assertEqual((h.client.client, h.client.enabled), h.original)
        self.assertIsNone(h.session.answer_bridge)

    def test_stale_request_and_no_pending_job(self):
        h = Harness()
        h.start([('Q1', None)])
        h.wait_state('awaiting_answer')
        with self.assertRaises(McpToolError) as ctx:
            tools_task.submit_answer(h.session, h.job.id, 'q999', 'x')
        self.assertEqual(ctx.exception.code, 'stale_request')
        request_id = h.status()['request']['request_id']
        tools_task.submit_answer(h.session, h.job.id, request_id, 'A')
        h.final()
        with self.assertRaises(McpToolError) as ctx:
            tools_task.submit_answer(h.session, h.job.id, request_id, 'A')
        self.assertEqual(ctx.exception.code, 'stale_request')

    def test_stop_wakes_pending_request_and_ask_returns_none(self):
        """反证：create() 不检查停止标记时，stop_job 要等满超时，5 秒内停不下来。"""
        h = Harness()
        h.start([('Q1', None)])
        h.wait_state('awaiting_answer')
        stopped = h.runner.stop(h.job.id, 5)
        self.assertTrue(stopped['stopped_in_time'])
        self.assertEqual(stopped['state'], 'stopped')
        self.assertEqual(h.results, [None])
        self.assertEqual((h.client.client, h.client.enabled), h.original)

    def test_timeout_makes_ask_fail_like_a_dead_endpoint(self):
        h = Harness(timeout=0.3)
        h.start([('Q1', None)])
        final = h.final()
        self.assertEqual(final['state'], 'done')
        self.assertEqual(final['result']['answers'], [None])
        bridge = McpAnswerBridge(h.runner, h.job, timeout=0.05)
        h.job.stop_event.clear()
        with self.assertRaises(BridgeTimeout):
            bridge.create(model='m', messages=[{'role': 'user', 'content': 'x'}])

    def test_context_sent_once_then_only_hash_unless_full_context(self):
        h = Harness()
        h.start([('Q1', None), ('Q2', PNG)])
        h.wait_state('awaiting_answer')
        first = h.status()['request']
        tools_task.submit_answer(h.session, h.job.id, first['request_id'], 'A')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            data = h.status()
            if data.get('request', {}).get('request_id') not in (None, first['request_id']):
                break
            time.sleep(0.02)
        second = data['request']
        self.assertIn('Q2', second['prompt'])
        self.assertIsNone(second['system']['content'])
        self.assertEqual(second['system']['hash'], first['system']['hash'])
        passage = [m for m in second['context'] if m['hash'] in {c['hash'] for c in first['context']}]
        self.assertTrue(passage and all(m['content'] is None for m in passage))
        # 新增的对话历史（Q1/A）第一次出现，完整给出
        self.assertIn('Q1', [m['content'] for m in second['context'] if m['content']][0])
        self.assertEqual(second['image'], PNG)
        full = h.status(full=True)['request']
        self.assertIn('英语教学助手', full['system']['content'])
        tools_task.submit_answer(h.session, h.job.id, second['request_id'], 'C')
        self.assertEqual(h.final()['result']['answers'], ['A', 'C'])

    def test_request_image_becomes_image_content(self):
        try:
            from unipus_helper.mcp.server import _with_request_image
        except ImportError:
            self.skipTest('未安装 mcp SDK')
        content = _with_request_image({'state': 'awaiting_answer', 'request': {'request_id': 'q1', 'image': PNG}})
        self.assertIsInstance(content, list)
        self.assertIn('见随附图片', content[0])
        self.assertEqual(content[1].data, PNG)
        plain = {'state': 'running'}
        self.assertIs(_with_request_image(plain), plain)

    def test_borrow_only_while_owner_thread_waits_and_answer_waits_for_borrow(self):
        """预取线程在等回答时主线程可能还在操作页面，不能借用；主线程拿到回答要等借用结束。
        反证：去掉 create() 里等待借用结束的循环时，主线程在借用期间就返回，本用例失败。"""
        runner = JobRunner(LogSink())
        hold = threading.Event()
        job = runner.start('t', lambda j: hold.wait(10), 'x')
        bridge = McpAnswerBridge(runner, job, timeout=20)
        self.addCleanup(hold.set)
        self.addCleanup(bridge.cancel)  # 断言失败时也唤醒挂起的线程，进程才能退出
        bridge.bind_owner()  # 主线程 = 本测试线程
        prefetch = threading.Thread(target=lambda: bridge.create(model='', messages=[{'role': 'user', 'content': 'p'}]),
                                    daemon=True)
        prefetch.start()
        time.sleep(0.1)
        with self.assertRaises(McpToolError) as ctx:
            with bridge.borrow_browser():
                pass
        self.assertEqual(ctx.exception.code, 'busy')
        returned = []
        owner = threading.Thread(target=lambda: returned.append(
            bridge.create(model='', messages=[{'role': 'user', 'content': 'main'}])), daemon=True)
        bridge._owner = None
        owner.start()
        time.sleep(0.1)
        bridge._owner = owner.ident
        with bridge.borrow_browser():
            main_id = [r for r in bridge._pending.values() if r.thread == owner.ident][0].id
            bridge.submit(main_id, 'answer')
            time.sleep(0.3)
            self.assertEqual(returned, [])  # 借用未结束，主线程不能返回
        owner.join(3)
        self.assertEqual(returned[0].choices[0].message.content, 'answer')
        bridge.cancel()
        prefetch.join(3)
        hold.set()


if __name__ == '__main__':
    unittest.main()
