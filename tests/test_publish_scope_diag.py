"""新版播放器任务范围确认失败：等待期间补关学习规则弹窗、失败时输出一行现场诊断。"""
import io
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from UnipusAI_Helper import AISolver
from unipus_helper.publish.frame import PublishTaskScope


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class PrepareScopeFailureTests(unittest.TestCase):
    def _solver(self):
        solver = MagicMock(spec=AISolver)
        solver.driver = MagicMock()
        solver.stop_requested = MagicMock()
        solver._should_stop.return_value = False
        solver._on_sso_login_page.return_value = False
        solver._publish_current_url.return_value = 'https://ucontent.unipus.cn/x#/course-v3:c/courseware/u4'
        solver._last_tab_outcome = ''
        solver.publish_executor = MagicMock()
        return solver

    def _run(self, solver, find_frame=None):
        clock = _Clock()

        def wait(seconds):
            clock.now += seconds
            return False

        solver.stop_requested.wait.side_effect = wait
        out = io.StringIO()
        with patch('unipus_helper.solver.publish_flow.time.monotonic', clock), \
                patch('unipus_helper.solver.publish_flow.PublishPlayer.find_frame', return_value=find_frame), \
                patch('unipus_helper.solver.publish_flow.PublishTaskScope.diagnose',
                      return_value='top=complete iframes=0[]') as diagnose, redirect_stdout(out):
            result = AISolver._publish_prepare_scope(solver, 'Learning objectives', timeout=10)
        return result, out.getvalue(), diagnose

    def test_missing_iframe_retries_popup_and_prints_diagnosis(self):
        solver = self._solver()
        result, out, diagnose = self._run(solver)
        self.assertFalse(result)
        self.assertIn('无法确认当前任务范围：无法定位内容 iframe', out)
        self.assertIn('任务范围现场诊断：top=complete iframes=0[]', out)
        diagnose.assert_called_once_with(solver.driver, 'Learning objectives')
        # 10 秒等待里每 2 秒补关一次弹窗，不是每 0.2 秒一次
        calls = solver.publish_executor.dismiss_rules_popup.call_count
        self.assertGreaterEqual(calls, 3)
        self.assertLessEqual(calls, 6)

    def test_stopped_run_does_not_diagnose(self):
        solver = self._solver()
        solver._should_stop.side_effect = [False, True, True, True]
        result, out, diagnose = self._run(solver)
        self.assertFalse(result)
        diagnose.assert_not_called()
        self.assertNotIn('现场诊断', out)

    def test_popup_dismiss_error_does_not_break_wait(self):
        solver = self._solver()
        solver.publish_executor.dismiss_rules_popup.side_effect = RuntimeError('boom')
        result, out, _ = self._run(solver)
        self.assertFalse(result)
        self.assertIn('无法定位内容 iframe', out)


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class ScopeDiagnoseBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-scope-diag-')))
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', f'--user-data-dir={profile}', '--window-size=1000,700',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check'):
            options.add_argument(arg)
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)
        cls.tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-scope-pages-')))

    def _page(self, name, html):
        path = self.tmp / name
        path.write_text('<html><body>' + html + '</body></html>', encoding='utf-8', newline='\n')
        return path.as_uri()

    def test_no_iframe_reports_frame_none_and_rules_modal(self):
        url = self._page('top.html', '<div class="ant-modal" role="dialog">本单元学习规则 我知道了</div>')
        self.driver.get(url)
        diag = PublishTaskScope.diagnose(self.driver, 'Learning objectives')
        self.assertIn('modal=1', diag)
        self.assertIn('iframes=0', diag)
        self.assertIn('frame=none', diag)

    def test_anchor_missing_but_title_heading_present(self):
        inner = self._page('chapter.html',
                           '<h2 data-lexical-node-anchor="AAA">Learning objectives</h2><p>x</p>'
                           '<h2 data-lexical-node-anchor="BBB">Unlocking the topic</h2>')
        outer = self._page('outer.html', f'<iframe id="ipublish-pc-book-easy-iframe" src="{inner}#ZZZ" '
                                         'style="width:600px;height:400px"></iframe>')
        self.driver.get(outer)
        diag = PublishTaskScope.diagnose(self.driver, 'Learning Objectives')
        self.assertIn('modal=0', diag)
        self.assertIn('iframes=1', diag)
        self.assertIn('anchor=ZZZ byId=0', diag)
        self.assertIn('samePath=1', diag)
        self.assertIn('lexAnchors=2 heads=2', diag)
        self.assertIn("titleHits=['H2:AAA']", diag)
        # 诊断结束后回到顶层文档
        self.assertTrue(self.driver.execute_script('return window === window.top'))


if __name__ == '__main__':
    unittest.main()
