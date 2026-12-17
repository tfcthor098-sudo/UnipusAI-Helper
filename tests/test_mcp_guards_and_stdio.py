"""MCP 1a/1b：stdio 守卫（stdout 只留给协议、stdin 不被业务读取）、脱敏与安全护栏纯函数（含点击/按键拦截）。"""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from unipus_helper.mcp import guards
from unipus_helper.mcp.results import McpToolError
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


HOMEWORK_URL = 'https://ucloud.unipus.cn/app/homework/my-homework/do/42'
COURSE_URL = 'https://ucontent.unipus.cn/_explorationpc_default/pc.html?cid=1#/course-v2:x/u1/'


def click_info(url=HOMEWORK_URL, text='', aria='', title='', cls='', id_='', dialog='', ok=False):
    return {'url': url, 'texts': [text] if text else [], 'aria_labels': [aria] if aria else [],
            'titles': [title] if title else [], 'classes': [cls] if cls else [], 'ids': [id_] if id_ else [],
            'in_dialog': bool(dialog), 'dialog_text': dialog, 'is_ok_button': ok}


class ClickGuardTests(unittest.TestCase):
    def assertBlocked(self, info, code='blocked_by_homework_guard'):
        with self.assertRaises(McpToolError) as ctx:
            guards.check_click_allowed(info)
        self.assertEqual(ctx.exception.code, code)

    def test_homework_submit_buttons_blocked_even_with_spaces(self):
        """反证：check_click_allowed 不先去空白时，「提 交」会被放行，本用例失败。"""
        for text in ('提 交', '提交', '交 卷', '确认提交', ' 提交作业 ', '继续\n提交'):
            with self.subTest(text=text):
                self.assertBlocked(click_info(text=text))

    def test_homework_icon_button_by_aria_title_or_class(self):
        self.assertBlocked(click_info(aria='提交'))
        self.assertBlocked(click_info(title='交 卷'))
        self.assertBlocked(click_info(cls='ant-btn btn-submit'))
        self.assertBlocked(click_info(id_='submitBtn'))

    def test_homework_confirm_dialog_ok_blocked(self):
        for dialog in ('确定要提交吗？', '提交后将无法修改，确认提交吗', '还有2道题没有作答，确定提交吗？'):
            with self.subTest(dialog=dialog):
                self.assertBlocked(click_info(text='确 定', dialog=dialog, cls='ok', ok=True))
                self.assertBlocked(click_info(text='确定', dialog=dialog))

    def test_homework_cancel_and_answers_allowed(self):
        guards.check_click_allowed(click_info(text='取 消', dialog='确定要提交吗？', cls='cancel'))
        guards.check_click_allowed(click_info(text='返回作答', dialog='还有2道题没有作答，确定提交吗？'))
        guards.check_click_allowed(click_info(text='A. He wants to submit the report.'))
        guards.check_click_allowed(click_info(text='下一题'))
        # 提交成功 / 被拒提示里的「确定」只是关掉提示
        guards.check_click_allowed(click_info(text='确 定', dialog='提交成功', ok=True))

    def test_submit_allowed_outside_homework(self):
        guards.check_click_allowed(click_info(url=COURSE_URL, text='提 交', cls='btn-submit'))
        guards.check_click_allowed(click_info(url=COURSE_URL, text='确 定', dialog='确定要提交吗？', ok=True))

    def test_logout_blocked_everywhere(self):
        for info in (click_info(url=COURSE_URL, text='退出登录'), click_info(url=COURSE_URL, text='退 出'),
                     click_info(url=COURSE_URL, aria='注销账号'), click_info(url=COURSE_URL, cls='header-logout'),
                     click_info(text='解绑手机号')):
            with self.subTest(info=info):
                self.assertBlocked(info, 'blocked_dangerous_action')
        guards.check_click_allowed(click_info(url=COURSE_URL, text='退出全屏'))


class KeyGuardTests(unittest.TestCase):
    def test_homework_page_only_allows_navigation_keys(self):
        for key in ('Enter', 'enter', 'Return', 'Space', ' ', 'PageDown'):
            with self.subTest(key=key):
                with self.assertRaises(McpToolError) as ctx:
                    guards.check_key_allowed(HOMEWORK_URL, key)
                self.assertEqual(ctx.exception.code, 'blocked_by_homework_guard')
        for key, name in (('Escape', 'Escape'), ('esc', 'Escape'), ('Tab', 'Tab'), ('down', 'ArrowDown')):
            self.assertEqual(guards.check_key_allowed(HOMEWORK_URL, key), name)

    def test_other_pages_allow_common_keys_and_reject_unknown(self):
        for key, name in (('Enter', 'Enter'), ('space', 'Space'), ('Page_Down', 'PageDown'), ('End', 'End')):
            self.assertEqual(guards.check_key_allowed(COURSE_URL, key), name)
        for key in ('F5', 'ctrl+w', 'a', ''):
            with self.subTest(key=key):
                with self.assertRaises(McpToolError) as ctx:
                    guards.check_key_allowed(COURSE_URL, key)
                self.assertEqual(ctx.exception.code, 'bad_key')


if __name__ == '__main__':
    unittest.main()
