"""写作/翻译题 iCorrect 异步提交确认（方案 docs/plans/2026-12-15_02_icorrect-submit-wait-and-diag-fix.md）。

- 离线：默认智能评测等待上限 120s、gradingCompleted + 结果页联合确认、超时诊断新旧字段兼容。
- 设置 UNIPUS_TEST_CHROMEDRIVER 后在无头 Chrome 里执行真实的提交网络钩子脚本：页面内用假
  XMLHttpRequest / fetch 回放 /submit 与 /grade/content 响应。钩子脚本出错会被 except 静默吞掉，只能这样验。
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import UnipusAI_Helper as m
from unipus_helper.page_waits import (
    _describe_submit_timeout_state, _install_submit_network_hook, _is_network_submit_confirmed,
    _read_submit_network_state,
)
from test_task_safety import solver_stub

OLD_KEYS_NET = {'reqCount': 3, 'inFlight': 0, 'gradingPending': True, 'submitSucceeded': False, 'lastError': ''}


def _net(**overrides):
    net = {'reqCount': 2, 'inFlight': 0, 'gradingPending': True, 'submitSucceeded': True, 'lastError': '',
           'submitReq': 1, 'gradeReq': 1, 'gradingCompleted': False, 'lastUrl': '/api/grade/content',
           'lastStatus': 200, 'lastSnippet': 'code=10 GradeStatus=0'}
    net.update(overrides)
    return net


def _script_router(net, dom=None):
    def run(script, *args):
        if '__unipusSubmitMonitor' in script:
            return net
        if 'btns' in script:
            return dom or {'btns': ['提 交[btn]'], 'modals': [], 'words': []}
        return ''
    return run


class SubmitWaitGradingTimeoutTests(unittest.TestCase):
    def test_default_grading_timeout_keeps_waiting_past_60s(self):
        solver = solver_stub()
        btn = object()
        solver._find_visible_submit_button.side_effect = [btn, btn, None]
        solver.driver.find_element.return_value.text = 'Please wait'
        solver.driver.execute_script.side_effect = _script_router(_net())
        out = io.StringIO()
        with patch.object(m.time, 'time', side_effect=[0, 10, 75, 80]), contextlib.redirect_stdout(out):
            self.assertTrue(m.AISolver._wait_for_submit_complete(solver))
        self.assertIn('延长等待上限至 120s', out.getvalue())
        solver.executor.submit.assert_not_called()

    def test_default_grading_timeout_gives_up_after_120s_with_diagnosis(self):
        solver = solver_stub()
        solver._find_visible_submit_button.return_value = object()
        solver.driver.find_element.return_value.text = 'Please wait'
        solver.driver.execute_script.side_effect = _script_router(_net())
        out = io.StringIO()
        with patch.object(m.time, 'time', side_effect=[0, 10, 121]), contextlib.redirect_stdout(out):
            self.assertFalse(m.AISolver._wait_for_submit_complete(solver))
        text = out.getvalue()
        self.assertIn('等待提交确认超时（120s）', text)
        self.assertIn('超时现场诊断: xhr(req=2, inFlight=0, grading=True) | submit=1, grade=1, ok=True, graded=False',
                      text)
        self.assertIn('last=200 /api/grade/content code=10 GradeStatus=0', text)
        solver.executor.submit.assert_not_called()

    def test_grading_completed_with_result_page_confirms_even_if_submit_button_stays(self):
        net = _net(gradingPending=False, submitSucceeded=False, gradingCompleted=True)
        for body, expected in (('继续学习 作答详情', True), ('Please wait', False)):
            with self.subTest(body=body):
                solver = solver_stub()
                solver._find_visible_submit_button.return_value = object()
                solver.driver.find_element.return_value.text = body
                solver.driver.execute_script.side_effect = _script_router(net)
                with patch.object(m.time, 'time', side_effect=[0, 0, 19, 19, 19]):
                    self.assertEqual(m.AISolver._wait_for_submit_complete(solver), expected)


class NetworkSubmitConfirmedTests(unittest.TestCase):
    def test_needs_finished_network_and_result_page(self):
        cases = (
            (_net(gradingPending=False), '作答详情', True),
            (_net(gradingPending=False, submitSucceeded=False, gradingCompleted=True), '继续学习', True),
            (dict(OLD_KEYS_NET, gradingPending=False, submitSucceeded=True), '继续学习', True),
            (_net(gradingPending=False), 'Please wait', False),
            (_net(gradingPending=True), '作答详情', False),
            (_net(gradingPending=False, inFlight=1), '作答详情', False),
            (_net(gradingPending=False, submitSucceeded=False, gradingCompleted=False), '作答详情', False),
            (None, '作答详情', False),
        )
        for net, body, expected in cases:
            with self.subTest(net=net, body=body):
                self.assertEqual(_is_network_submit_confirmed(net, body), expected)


class TimeoutDiagnosisTests(unittest.TestCase):
    def test_old_five_key_state_keeps_original_format(self):
        self.assertEqual(_describe_submit_timeout_state(None, OLD_KEYS_NET),
                         'xhr(req=3, inFlight=0, grading=True)')
        self.assertEqual(_describe_submit_timeout_state(None, dict(OLD_KEYS_NET, lastError='HTTP 500 /x')),
                         'xhr(req=3, inFlight=0, grading=True) | err=HTTP 500 /x')

    def test_extended_state_lists_counts_and_last_response(self):
        self.assertEqual(
            _describe_submit_timeout_state(None, _net(lastSnippet='code=5001 msg=grading busy')),
            'xhr(req=2, inFlight=0, grading=True) | submit=1, grade=1, ok=True, graded=False'
            ' | last=200 /api/grade/content code=5001 msg=grading busy')
        self.assertNotIn('last=', _describe_submit_timeout_state(
            None, _net(lastStatus=0, lastUrl='', lastSnippet='')))


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class SubmitNetworkHookBrowserTests(unittest.TestCase):
    """在真实 Chrome 里跑 _install_submit_network_hook 的脚本，页面内假 XHR / fetch 回放平台响应。"""

    FAKE_TRANSPORT = """
        class FakeXHR extends EventTarget {
            open(method, url) { this.url = url; }
            send() {
                const r = window.__nextResponse;
                this.status = r.status;
                this.responseType = '';
                this.responseText = r.body;
                setTimeout(() => this.dispatchEvent(new Event('loadend')), 0);
            }
        }
        window.XMLHttpRequest = FakeXHR;
        window.fetch = () => Promise.resolve(
            new Response(window.__nextResponse.body, {status: window.__nextResponse.status}));
    """

    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-submit-hook-')))
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', f'--user-data-dir={profile}', '--window-size=1000,700',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check'):
            options.add_argument(arg)
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        self.driver.get('data:text/html;charset=utf-8,<html><body><div id="app"></div></body></html>')
        self.driver.execute_script(self.FAKE_TRANSPORT)
        _install_submit_network_hook(self.driver)
        self.assertIsNotNone(_read_submit_network_state(self.driver), '钩子脚本没有装上（语法错误被吞掉了？）')

    def fire(self, url, status, body, via='xhr'):
        self.driver.execute_async_script("""
            const [url, status, body, via, done] = arguments;
            window.__nextResponse = {status, body};
            if (via === 'fetch') {
                fetch(url).then(r => r.text()).then(() => setTimeout(() => done(true), 30));
            } else {
                const xhr = new XMLHttpRequest();
                xhr.open('POST', url);
                xhr.send('{}');
                setTimeout(() => done(true), 30);
            }
        """, url, status, body, via)
        return _read_submit_network_state(self.driver)

    def test_icorrect_submit_then_grade_done_is_recognised(self):
        state = self.fire('https://ucontent.unipus.cn/course/api/submit?token=SECRET_TOKEN', 200,
                          '{"code":0,"data":{"icorrectId":"ic_123","GradeStatus":0}}')
        self.assertEqual((state['reqCount'], state['submitReq'], state['gradeReq']), (1, 1, 0))
        self.assertTrue(state['submitSucceeded'])
        self.assertTrue(state['gradingPending'])
        self.assertFalse(state['gradingCompleted'])

        state = self.fire('https://ucontent.unipus.cn/icorrect/grade/content?token=SECRET_TOKEN#x', 200,
                          '{"code":10,"data":{"icorrectId":"ic_123","GradeStatus":0}}')
        self.assertEqual((state['reqCount'], state['gradeReq']), (2, 1))
        self.assertTrue(state['gradingPending'])
        self.assertEqual(state['lastUrl'], '/icorrect/grade/content')
        self.assertNotIn('SECRET_TOKEN', state['lastUrl'])

        state = self.fire('https://ucontent.unipus.cn/icorrect/grade/content', 200,
                          '{"code":0,"data":{"icorrectId":"ic_123","GradeStatus":1,"score":88}}')
        self.assertEqual((state['reqCount'], state['gradeReq'], state['inFlight']), (3, 2, 0))
        self.assertFalse(state['gradingPending'])
        self.assertTrue(state['gradingCompleted'])
        self.assertTrue(state['submitSucceeded'])
        self.assertTrue(_is_network_submit_confirmed(state, '作答详情'))

    def test_escaped_json_grade_status_is_recognised(self):
        state = self.fire('/api/grade/content', 200,
                          '{"code":0,"data":"{\\"icorrectId\\":\\"ic_1\\",\\"GradeStatus\\":1}"}')
        self.assertTrue(state['gradingCompleted'])
        self.assertFalse(state['gradingPending'])

    def test_plain_submit_success_clears_pending(self):
        state = self.fire('/api/submit', 200, '{"code":0,"msg":"ok"}', via='fetch')
        self.assertTrue(state['submitSucceeded'])
        self.assertFalse(state['gradingPending'])
        self.assertEqual(state['lastSnippet'], 'code=0 msg=ok')

    def test_business_error_is_kept_for_diagnosis_only(self):
        essay = 'This essay body must never reach the log. ' * 20
        state = self.fire('/api/grade/content?sign=SECRET', 200,
                          '{"code":5001,"msg":"grading busy","data":{"content":"%s"}}' % essay, via='fetch')
        self.assertFalse(state['gradingCompleted'])
        self.assertEqual(state['lastStatus'], 200)
        self.assertIn('5001', state['lastSnippet'])
        self.assertIn('grading busy', state['lastSnippet'])
        self.assertNotIn('essay body', state['lastSnippet'])
        self.assertLessEqual(len(state['lastSnippet']), 100)
        diag = _describe_submit_timeout_state(None, state)
        self.assertIn('last=200 /api/grade/content code=5001 msg=grading busy', diag)
        self.assertNotIn('SECRET', diag)

    def test_http_error_stops_pending_and_records_error(self):
        self.fire('/api/submit', 200, '{"code":0,"data":{"icorrectId":"ic_9"}}')
        state = self.fire('/api/grade/content?token=SECRET', 500, 'Internal Server Error')
        self.assertFalse(state['gradingPending'])
        self.assertEqual(state['lastError'], 'HTTP 500 /api/grade/content')

    def test_non_target_requests_are_ignored(self):
        state = self.fire('/api/progress/report', 200, '{"code":0,"GradeStatus":1}')
        self.assertEqual(state['reqCount'], 0)
        self.assertFalse(state['gradingCompleted'])

    def test_timeout_diagnosis_reports_disabled_button_and_page_status(self):
        self.driver.execute_script("""
            document.getElementById('app').innerHTML =
                '<button class="btn disabled">\\u63d0 \\u4ea4</button><div>\\u8bc4\\u6d4b\\u4e2d</div>';
        """)
        diag = _describe_submit_timeout_state(self.driver, _read_submit_network_state(self.driver))
        self.assertIn("可见按钮=['提 交[btn disabled]:disabled']", diag)
        self.assertIn("页面状态=['评测中']", diag)


if __name__ == '__main__':
    unittest.main()
