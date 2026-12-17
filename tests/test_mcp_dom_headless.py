"""MCP 1a：可交互元素快照与 Set-of-Mark 标注截图（设置 UNIPUS_TEST_CHROMEDRIVER 后在无头 Chrome 里跑真实 DOM）。

离线部分只校验参数与 frame 检查；浏览器部分覆盖可见性过滤、编号、iPublish iframe、截图有效且角标零残留。
"""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from unipus_helper.mcp import dom_snapshot
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager
from unipus_helper.mcp.stdio_guard import LogSink

FIXTURE = """
<h1>Unit 1 Reading</h1>
<p>Choose the best answer.</p>
<label class="option"><input type="radio" name="q1" value="A"> <span>A. apple</span></label>
<label class="option"><input type="radio" name="q1" value="B"> <span>B. banana</span></label>
<input id="blank" placeholder="填空">
<input type="password" value="secret-pw">
<select id="pick"><option>one</option><option>two</option></select>
<div role="button" aria-label="播放音频">▶</div>
<button style="display:none">隐藏按钮</button>
<button style="visibility:hidden">不可见按钮</button>
<div style="height:1600px"></div>
<button id="far">页面底部按钮</button>
"""

PUBLISH_PAGE = """
<p>外层壳页面</p>
<iframe id="ipublish-pc-book-easy-iframe" style="width:600px;height:300px"
  srcdoc="<div data-ipublish-question-group-type='choice'><button>iframe 内按钮</button></div>"></iframe>
"""


class FrameArgumentTests(unittest.TestCase):
    def test_rejects_unknown_frame(self):
        with self.assertRaises(McpToolError) as ctx:
            dom_snapshot.snapshot_interactive(McpSessionManager(sink=LogSink()), frame='weird')
        self.assertEqual(ctx.exception.code, 'bad_frame')

    def test_requires_login(self):
        with self.assertRaises(McpToolError) as ctx:
            dom_snapshot.screenshot_page(McpSessionManager(sink=LogSink()))
        self.assertEqual(ctx.exception.code, 'not_logged_in')


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class DomSnapshotBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-mcp-dom-')))
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', f'--user-data-dir={profile}', '--window-size=1000,700',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check'):
            options.add_argument(arg)
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        self.session = McpSessionManager(sink=LogSink())
        self.session.driver = self.driver
        self.session.solver = type('Solver', (), {'stop_requested': threading.Event()})()

    def load(self, body):
        self.driver.switch_to.default_content()
        self.driver.get('data:text/html;charset=utf-8,<html><body>' + body + '</body></html>')

    def test_snapshot_collects_visible_controls_with_epoch_refs(self):
        self.load(FIXTURE)
        data = dom_snapshot.snapshot_interactive(self.session)
        texts = [' '.join(str(item.get(k) or '') for k in ('text', 'aria_label', 'placeholder')) for item in data['items']]
        self.assertTrue(any('A. apple' in t for t in texts))
        self.assertTrue(any('播放音频' in t for t in texts))
        self.assertTrue(any('填空' in t for t in texts))
        self.assertNotIn('隐藏按钮', ' '.join(texts))
        self.assertNotIn('不可见按钮', ' '.join(texts))
        self.assertNotIn('secret-pw', str(data['items']))  # 夹具的 data: 地址里本来就有源码，只看元素列表
        self.assertIn('***', [item.get('value') for item in data['items'] if item.get('type') == 'password'])
        epoch = data['epoch']
        self.assertTrue(all(item['ref'].startswith(f'e{epoch}_') for item in data['items']))
        # 视口内的元素排在前面，页面底部按钮仍被收录但标记为视口外
        far = [item for item in data['items'] if item.get('text') == '页面底部按钮'][0]
        self.assertFalse(far['in_viewport'])
        self.assertEqual(data['items'][-1]['ref'], far['ref'])
        # 单选框嵌在 label.option 里时只收 label（避免同一选项两个编号），label 报告内部单选框的选中态；文本框单独收录
        self.assertEqual(sum(1 for item in data['items'] if item.get('type') == 'radio'), 0)
        options = [item for item in data['items'] if item['tag'] == 'label']
        self.assertEqual([item.get('checked') for item in options], [False, False])
        self.assertTrue(any(item['tag'] == 'input' and item.get('placeholder') == '填空' for item in data['items']))
        refs = self.driver.execute_script(
            "return [...document.querySelectorAll('[data-unipus-mcp-ref]')].map(e => e.getAttribute('data-unipus-mcp-ref'))")
        self.assertEqual(sorted(refs), sorted(item['ref'] for item in data['items']))
        second = dom_snapshot.snapshot_interactive(self.session)
        self.assertEqual(second['epoch'], epoch + 1)
        stale = self.driver.execute_script(f"return document.querySelectorAll('[data-unipus-mcp-ref^=\"e{epoch}_\"]').length")
        self.assertEqual(stale, 0)

    def test_annotated_screenshot_is_valid_and_leaves_no_badges(self):
        """反证：去掉 finally 里的 CLEAR_JS 时，页面会残留 __unipus_mcp_som。"""
        self.load(FIXTURE)
        shot = dom_snapshot.screenshot_page(self.session, annotate=True)
        self.assertTrue(shot['image'].startswith(b'\xff\xd8'))
        self.assertGreater(shot['meta']['labels_drawn'], 3)
        self.assertLessEqual(shot['meta']['size'][0], dom_snapshot.MAX_IMAGE_WIDTH)
        self.assertTrue(all(item['ref'].startswith('e') for item in shot['meta']['legend']))
        self.assertNotIn('页面底部按钮', str(shot['meta']['legend']))
        self.assertFalse(self.driver.execute_script("return !!document.getElementById('__unipus_mcp_som')"))

    def test_badges_are_cleared_even_when_capture_fails(self):
        self.load(FIXTURE)
        with patch.object(dom_snapshot, '_capture', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                dom_snapshot.screenshot_page(self.session, annotate=True)
        self.assertFalse(self.driver.execute_script("return !!document.getElementById('__unipus_mcp_som')"))

    def test_full_page_screenshot_without_annotation(self):
        self.load(FIXTURE)
        shot = dom_snapshot.screenshot_page(self.session, annotate=False, full_page=True)
        self.assertTrue(shot['image'].startswith(b'\xff\xd8'))
        self.assertGreater(shot['meta']['size'][1], 1000)
        self.assertNotIn('legend', shot['meta'])

    def test_publish_iframe_is_entered_automatically(self):
        self.load(PUBLISH_PAGE)
        data = dom_snapshot.snapshot_interactive(self.session, frame='auto')
        self.assertEqual(data['frame'], 'publish')
        self.assertEqual([item.get('text') for item in data['items']], ['iframe 内按钮'])
        top = dom_snapshot.snapshot_interactive(self.session, frame='top')
        self.assertEqual(top['frame'], 'top')
        self.assertNotIn('iframe 内按钮', str(top['items']))
        shot = dom_snapshot.screenshot_page(self.session, annotate=True)
        self.assertEqual(shot['meta']['frame'], 'publish')
        self.driver.switch_to.default_content()
        frame = self.driver.find_element('css selector', 'iframe')
        self.driver.switch_to.frame(frame)
        self.assertFalse(self.driver.execute_script("return !!document.getElementById('__unipus_mcp_som')"))
        self.driver.switch_to.default_content()

    def test_publish_frame_required_but_missing(self):
        self.load(FIXTURE)
        with self.assertRaises(McpToolError) as ctx:
            dom_snapshot.snapshot_interactive(self.session, frame='publish')
        self.assertEqual(ctx.exception.code, 'no_publish_frame')


if __name__ == '__main__':
    unittest.main()
