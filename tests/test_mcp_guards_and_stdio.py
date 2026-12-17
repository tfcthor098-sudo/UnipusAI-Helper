"""MCP 1a：stdio 守卫（stdout 只留给协议、stdin 不被业务读取）、脱敏与安全护栏纯函数。"""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from unipus_helper.mcp import guards
from unipus_helper.mcp.stdio_guard import LogSink, _LineWriter, redact

ROOT = Path(__file__).resolve().parents[1]

GUARD_CHILD = textwrap.dedent(r"""
    import os, subprocess, sys, logging
    from unipus_helper.mcp import stdio_guard
    wire = stdio_guard.install()
    stdio_guard.configure_logging(sys.argv[1])
    print('噪声-print')
    sys.stdout.write('噪声-write\n')
    logging.getLogger('UCampusBot').info('噪声-logger password=hunter2')
    os.write(1, b'noise-fd1\n')
    subprocess.run([sys.executable, '-c', 'print("noise-child")'])
    try:
        leaked = input()
    except EOFError:
        leaked = '<EOF>'
    frame = os.read(wire.stdin_fd, 100).decode().strip()
    os.write(wire.stdout_fd, f'WIRE {frame} input={leaked}\n'.encode())
""")


class StdioGuardTests(unittest.TestCase):
    def test_stdout_carries_only_protocol_bytes(self):
        """反证：把 install() 换成空操作时，噪声会出现在 stdout，input() 会读走协议帧。"""
        import tempfile
        with tempfile.TemporaryDirectory() as log_dir:
            proc = subprocess.run([sys.executable, '-c', GUARD_CHILD, log_dir], cwd=ROOT,
                                  input=b'FRAME-1\n', capture_output=True, timeout=60)
            logs = ''.join(p.read_text(encoding='utf-8') for p in Path(log_dir).glob('mcp_*.log'))
        self.assertEqual(proc.returncode, 0, proc.stderr.decode('utf-8', 'replace'))
        self.assertEqual(proc.stdout, b'WIRE FRAME-1 input=<EOF>\n')
        err = proc.stderr.decode('utf-8', 'replace')
        for marker in ('噪声-print', '噪声-write', '噪声-logger', 'noise-fd1', 'noise-child'):
            self.assertIn(marker, err)
        self.assertNotIn('hunter2', err)
        self.assertIn('噪声-print', logs)
        self.assertNotIn('hunter2', logs)

    def test_line_writer_buffers_partial_lines_and_ring_tail(self):
        sink = LogSink(maxlen=3)
        writer = _LineWriter(sink)
        writer.write('a')
        self.assertEqual(sink.tail(), [])
        writer.write('b\nc\n')
        writer.write('tail')
        writer.flush()
        mark = sink.mark()
        writer.write('d\ne\n')
        self.assertEqual(sink.tail(), ['tail', 'd', 'e'])
        self.assertEqual(sink.tail(since=mark), ['d', 'e'])

    def test_debug_lines_skip_ring(self):
        sink = LogSink()
        sink.emit('visible')
        sink.emit('hidden', debug=True)
        self.assertEqual(sink.tail(), ['visible'])


class RedactTests(unittest.TestCase):
    def test_redacts_secrets(self):
        cases = {
            'password=hunter2 ok': 'hunter2',
            '"api_key": "sk-abcdefghijklmnop"': 'sk-abcdefghijklmnop',
            'Authorization: Bearer abc.def.ghi': 'abc.def.ghi',
            'jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.c2lnbmF0dXJl': 'eyJhbGciOiJIUzI1NiJ9',
            'url?token=XYZ123&x=1': 'XYZ123',
        }
        for text, secret in cases.items():
            with self.subTest(text=text):
                self.assertNotIn(secret, redact(text))

    def test_keeps_ordinary_text(self):
        self.assertEqual(redact('max_tokens=32768 已发送'), 'max_tokens=32768 已发送')

    def test_redact_value_masks_sensitive_keys(self):
        data = guards.redact_value({'username': 'u', 'password': 'p', 'nested': [{'token': 't', 'x': 'api_key=k'}]})
        self.assertEqual(data['password'], '***')
        self.assertEqual(data['nested'][0]['token'], '***')
        self.assertNotIn('=k', data['nested'][0]['x'])
        self.assertEqual(data['username'], 'u')


class UrlGuardTests(unittest.TestCase):
    def test_allows_unipus_hosts(self):
        for url in ('https://ucloud.unipus.cn/home', 'https://ucontent.unipus.cn/x', 'http://sso.unipus.cn/a',
                    'https://unipus.cn/'):
            with self.subTest(url=url):
                self.assertTrue(guards.is_allowed_unipus_url(url))

    def test_rejects_other_hosts_and_schemes(self):
        for url in ('https://evil.com', 'https://unipus.cn.evil.com/', 'https://evilunipus.cn/',
                    'javascript:alert(1)', 'file:///C:/x', 'https://user:pw@ucloud.unipus.cn/', '', None):
            with self.subTest(url=url):
                self.assertFalse(guards.is_allowed_unipus_url(url))

    def test_homework_answer_page(self):
        self.assertTrue(guards.is_homework_answer_page('https://ucloud.unipus.cn/app/homework/my-homework/do/1'))
        self.assertFalse(guards.is_homework_answer_page('https://ucloud.unipus.cn/app/homework/my-homework'))
        self.assertFalse(guards.is_homework_answer_page('https://evil.com/app/homework/my-homework/do/1'))

    def test_classify_page(self):
        cases = {
            'https://ucloud.unipus.cn/home': 'home',
            'https://ucloud.unipus.cn/app/cmgt/resource-detail/123': 'directory',
            'https://ucloud.unipus.cn/app/cmgt/my-course': 'course_list',
            'https://ucloud.unipus.cn/app/homework/my-homework/do/9': 'homework',
            'https://ucloud.unipus.cn/app/homework/my-homework': 'homework_list',
            'https://sso.unipus.cn/sso/login': 'sso',
            'https://ucontent.unipus.cn/_explorationpc_default/pc.html?cid=1#/course-v2:x/u1/': 'explorationpc',
            'https://ucontent.unipus.cn/publishpc_default/index.html#/x': 'ipublish',
            'https://example.com/': 'other',
            '': 'blank',
        }
        for url, kind in cases.items():
            with self.subTest(url=url):
                self.assertEqual(guards.classify_page(url), kind)


if __name__ == '__main__':
    unittest.main()
