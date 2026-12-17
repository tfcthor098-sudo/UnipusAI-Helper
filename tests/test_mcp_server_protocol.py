"""MCP 1a/1b/1c：协议注册（工具名、说明、Schema、只读标注）与 stdio 子进程握手冒烟。未安装 mcp SDK 时跳过。"""
import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAS_MCP = importlib.util.find_spec('mcp') is not None
READ_ONLY_TOOLS = {'list_accounts', 'get_session_status', 'get_job_status', 'screenshot_page', 'snapshot_interactive'}


@unittest.skipUnless(HAS_MCP, '未安装 mcp SDK（pip install -r requirements-mcp.txt）')
class ProtocolRegistrationTests(unittest.TestCase):
    def setUp(self):
        from unipus_helper.mcp.server import create_server
        from unipus_helper.mcp.session import McpSessionManager
        from unipus_helper.mcp.stdio_guard import LogSink
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = McpSessionManager(accounts_path=tmp / 'accounts.json', sink=LogSink())
        self.server = create_server(self.session)

    def call(self, coro_factory):
        from mcp import Client

        async def run():
            async with Client(self.server) as client:
                return await coro_factory(client)

        return asyncio.run(run())

    def test_tools_registered_with_descriptions_schemas_and_annotations(self):
        from unipus_helper.mcp.server import TOOL_NAMES, TOOL_NAMES_1B, TOOL_NAMES_1C
        tools = self.call(lambda c: c.list_tools()).tools
        names = [tool.name for tool in tools]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(TOOL_NAMES))
        self.assertEqual(len(names), 22)
        self.assertTrue(set(TOOL_NAMES_1B) | set(TOOL_NAMES_1C) <= set(names))
        for tool in tools:
            with self.subTest(tool=tool.name):
                self.assertTrue((tool.description or '').strip())
                self.assertEqual(tool.input_schema.get('type'), 'object')
                self.assertEqual(bool(tool.annotations.read_only_hint), tool.name in READ_ONLY_TOOLS)
        close = [tool for tool in tools if tool.name == 'close_browser'][0]
        self.assertTrue(close.annotations.destructive_hint)

    def test_errors_come_back_as_structured_json(self):
        async def calls(client):
            results = []
            for name, args in (('navigate_url', {'url': 'javascript:alert(1)'}), ('get_job_status', {'job_id': 'j404'}),
                               ('screenshot_page', {}), ('login_account', {}), ('click_ref', {'ref': 'e9_1'}),
                               ('fill_ref', {'ref': 'bad', 'text': 'x'}),
                               ('scroll_and_key', {'action': 'press_key', 'key': 'F5'}),
                               ('start_task_job', {'task_id': 't001'}),
                               ('submit_answer', {'job_id': 'j404', 'request_id': 'q1', 'text': 'A'}),
                               ('get_job_status', {'job_id': 'j404', 'full_context': True})):
                result = await client.call_tool(name, args)
                results.append(json.loads(result.content[0].text))
            return results

        codes = [item['error_code'] for item in self.call(calls)]
        self.assertEqual(codes, ['url_not_allowed', 'unknown_job', 'not_logged_in', 'no_accounts', 'stale_ref',
                                 'bad_ref', 'bad_key', 'unknown_task', 'unknown_job', 'unknown_job'])

    def test_two_prompts_registered(self):
        from unipus_helper.mcp.server import PROMPT_NAMES

        async def calls(client):
            listed = await client.list_prompts()
            solve = await client.get_prompt('unipus_solve_unit', {'unit_hint': 'Unit 3', 'answer_source': 'external'})
            rescue = await client.get_prompt('unipus_rescue_current_page', {})
            return listed, solve, rescue

        listed, solve, rescue = self.call(calls)
        self.assertEqual({p.name for p in listed.prompts}, set(PROMPT_NAMES))
        text = solve.messages[0].content.text
        self.assertIn('「Unit 3」', text)
        self.assertIn('submit_answer', text)
        self.assertIn('手动', text)
        self.assertIn('click_ref', rescue.messages[0].content.text)


@unittest.skipUnless(HAS_MCP, '未安装 mcp SDK（pip install -r requirements-mcp.txt）')
class StdioHandshakeSmokeTests(unittest.TestCase):
    def test_initialize_list_and_call_over_real_stdio(self):
        """真实子进程：stdout 每一行都必须是 JSON-RPC 帧，不能混进任何业务输出。"""
        from mcp_types import LATEST_PROTOCOL_VERSION
        frames = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': LATEST_PROTOCOL_VERSION, 'capabilities': {},
                'clientInfo': {'name': 'unittest', 'version': '0'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
             'params': {'name': 'get_session_status', 'arguments': {}}},
        ]
        payload = ''.join(json.dumps(frame) + '\n' for frame in frames).encode()
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        proc = subprocess.Popen([sys.executable, '-m', 'unipus_helper.mcp', '--transport', 'stdio'], cwd=ROOT,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        started = time.monotonic()
        responses = {}
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
            while len(responses) < 3:
                line = proc.stdout.readline()
                if not line:
                    break
                message = json.loads(line)  # 混入非 JSON 杂音会在这里失败
                if 'id' in message:
                    responses[message['id']] = message
                    if message['id'] == 1:
                        self.handshake_seconds = time.monotonic() - started
            proc.stdin.close()
            rest = proc.stdout.read()
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
        stderr = proc.stderr.read().decode('utf-8', 'replace')
        proc.stdout.close()
        proc.stderr.close()
        self.assertEqual(sorted(responses), [1, 2, 3], stderr[-2000:])
        for line in rest.splitlines():
            json.loads(line)
        self.assertEqual(responses[1]['result']['serverInfo']['name'], 'unipus-helper')
        self.assertGreaterEqual(len(responses[2]['result']['tools']), 22)
        status = json.loads(responses[3]['result']['content'][0]['text'])
        self.assertEqual((status['ok'], status['logged_in']), (True, False))
        self.assertLess(self.handshake_seconds, 15)
        self.assertIn('MCP 已启动', stderr)
        print(f'\n[stdio 冒烟] initialize 耗时 {self.handshake_seconds:.2f}s', file=sys.stderr)


if __name__ == '__main__':
    unittest.main()
