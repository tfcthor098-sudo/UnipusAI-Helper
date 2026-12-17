"""MCP 1a/1b：可交互元素快照、Set-of-Mark 标注截图，以及按 ref 点击/填写/滚动/按键
（设置 UNIPUS_TEST_CHROMEDRIVER 后在无头 Chrome 里跑真实 DOM）。

1c 补：外部作答借用浏览器后恢复 solver 所在的 iPublish iframe、extract_page_context 的旧版/新版分流、
transcribe_page_media 读字幕或交给本地转写。
离线部分只校验参数、frame 与 ref 检查；浏览器部分覆盖可见性过滤、编号、iPublish iframe、截图有效且角标零残留，
点击回读选中态、React 受控输入、ref 过期、作业护栏（夹具地址无法伪造成作业页，改为替换 is_homework_answer_page）。
"""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from unipus_helper.mcp import dom_actions, dom_snapshot, guards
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


# React 受控输入的简化模拟：实例上的 value setter 会同步「跟踪值」，input 事件里只有原生值与跟踪值不同才算变化。
# 直接 el.value = x 会让两者相同、框架收不到变化；必须走原型上的原生 setter。夹具里不能出现井号（data: 地址会截断）。
ACTION_FIXTURE = """
<label class="option" id="optA"><input type="radio" name="q1" value="A"> <span>A. apple</span></label>
<label class="option"><input type="radio" name="q1" value="B"> <span>B. banana</span></label>
<input id="react" placeholder="受控输入">
<textarea id="essay" placeholder="作文"></textarea>
<div contenteditable="true" id="rich" style="min-height:20px">old</div>
<input type="password" id="pw" placeholder="密码">
<button id="plain">什么都不做</button>
<button id="gone">会被移除</button>
<script>
window.reactState = null;
const el = document.getElementById('react');
const desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
let tracker = '';
Object.defineProperty(el, 'value', {configurable: true, get() { return desc.get.call(this); },
  set(v) { tracker = String(v); desc.set.call(this, v); }});
el.addEventListener('input', () => { const now = desc.get.call(el); if (now !== tracker) { tracker = now; window.reactState = now; } });
</script>
"""

# 仿作业作答页：「提 交」按钮、整块可聚焦的底栏（文字不是「提交」，但中心压在提交按钮上）、确认提交弹窗（div.ok / div.cancel）。
HOMEWORK_FIXTURE = """
<script>window.clicks = [];</script>
<div id="bar" tabindex="0"
  style="position:relative;width:300px;height:60px;display:flex;align-items:center;justify-content:center">
  <span style="position:absolute;left:4px;top:4px">已答 3/5 题</span>
  <button id="submit" onclick="window.clicks.push('submit')">提 交</button>
</div>
<label class="option"><input type="radio" name="h1"> <span>A. answer</span></label>
<div class="ant-modal-wrap" role="dialog">
  <div class="msg-content">确定要提交吗？</div>
  <div class="btn-wrap">
    <div class="ok" role="button" onclick="window.clicks.push('ok')">确 定</div>
    <div class="cancel" role="button" onclick="window.clicks.push('cancel')">取 消</div>
  </div>
</div>
"""

SCROLL_FIXTURE = """
<div id="pane" style="height:300px;overflow:auto"><div style="height:2000px">长内容</div></div>
<button id="first">第一个</button><button id="second">第二个</button>
"""

PUBLISH_RADIO = """
<p>外层壳页面</p>
<iframe id="ipublish-pc-book-easy-iframe" style="width:600px;height:300px"
  srcdoc="<div data-ipublish-question-group-type='choice'><label class='option'><input type='radio' name='p'> B. iframe 选项</label></div>"></iframe>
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

    def test_ref_format_and_epoch_checked_before_browser(self):
        session = McpSessionManager(sink=LogSink())
        session.snapshot_epoch = 3
        for ref, code in (('e2_1', 'stale_ref'), ('x1', 'bad_ref'), ('e3_1"]', 'bad_ref')):
            with self.subTest(ref=ref):
                with self.assertRaises(McpToolError) as ctx:
                    dom_actions.click_ref(session, ref)
                self.assertEqual(ctx.exception.code, code)
        with self.assertRaises(McpToolError) as ctx:
            dom_actions.fill_ref(session, 'e3_1', 'x')
        self.assertEqual(ctx.exception.code, 'not_logged_in')
        with self.assertRaises(McpToolError) as ctx:
            dom_actions.scroll_and_key(session, 'jump')
        self.assertEqual(ctx.exception.code, 'bad_action')


class ChromeFixture(unittest.TestCase):
    """无头 Chrome 公共夹具（本身没有用例）。"""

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


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class DomSnapshotBrowserTests(ChromeFixture):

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



@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class DomActionBrowserTests(ChromeFixture):
    def refs(self, body=None, frame='auto'):
        if body is not None:
            self.load(body)
        data = dom_snapshot.snapshot_interactive(self.session, frame=frame)
        found = {}
        for ref, el_id in self.driver.execute_script(
                "return [...document.querySelectorAll('[data-unipus-mcp-ref]')].map(e => [e.getAttribute("
                "'data-unipus-mcp-ref'), e.id])") if data['frame'] == 'top' else []:
            if el_id:
                found[el_id] = ref
        return data, found

    def test_click_label_reports_checked(self):
        _, refs = self.refs(ACTION_FIXTURE)
        result = dom_actions.click_ref(self.session, refs['optA'], expect_change=True)
        self.assertTrue(result['ok'])
        self.assertTrue(result['checked'])
        self.assertIn('checked', result['changed'])
        self.assertNotIn('warning', result)
        self.assertTrue(self.driver.execute_script("return document.querySelector('input[value=A]').checked"))

    def test_click_without_change_warns_when_expected(self):
        _, refs = self.refs(ACTION_FIXTURE)
        result = dom_actions.click_ref(self.session, refs['plain'], expect_change=True)
        self.assertEqual(result['changed'], [])
        self.assertIn('warning', result)

    def test_fill_react_controlled_input(self):
        """反证：把 FILL_JS 换成 el.value = value 时，window.reactState 仍为 null。"""
        _, refs = self.refs(ACTION_FIXTURE)
        result = dom_actions.fill_ref(self.session, refs['react'], 'went')
        self.assertEqual((result['matched'], result['actual_value'], result['method']), (True, 'went', 'native_setter'))
        self.assertEqual(self.driver.execute_script('return window.reactState'), 'went')
        appended = dom_actions.fill_ref(self.session, refs['react'], ' home', clear=False)
        self.assertEqual(appended['actual_value'], 'went home')
        essay = dom_actions.fill_ref(self.session, refs['essay'], 'line1\nline2')
        self.assertTrue(essay['matched'])
        rich = dom_actions.fill_ref(self.session, refs['rich'], '新内容')
        self.assertEqual((rich['matched'], rich['actual_value']), (True, '新内容'))

    def test_fill_rejects_radio_and_password(self):
        _, refs = self.refs(ACTION_FIXTURE)
        for ref in (refs['optA'], refs['pw']):
            with self.assertRaises(McpToolError) as ctx:
                dom_actions.fill_ref(self.session, ref, 'x')
            self.assertEqual(ctx.exception.code, 'not_fillable')
        self.assertEqual(self.driver.execute_script("return document.getElementById('pw').value"), '')

    def test_stale_refs(self):
        data, refs = self.refs(ACTION_FIXTURE)
        self.driver.execute_script("document.getElementById('gone').remove()")
        with self.assertRaises(McpToolError) as ctx:
            dom_actions.click_ref(self.session, refs['gone'])
        self.assertEqual(ctx.exception.code, 'stale_ref')
        dom_snapshot.snapshot_interactive(self.session)
        with self.assertRaises(McpToolError) as ctx:
            dom_actions.click_ref(self.session, refs['plain'])
        self.assertEqual(ctx.exception.code, 'stale_ref')

    def test_click_inside_publish_iframe(self):
        data, _ = self.refs(PUBLISH_RADIO)
        self.assertEqual(data['frame'], 'publish')
        result = dom_actions.click_ref(self.session, data['items'][0]['ref'])
        self.assertEqual((result['frame'], result['checked']), ('publish', True))
        self.driver.switch_to.default_content()

    def test_guard_info_from_dom_blocks_homework_submit(self):
        """直接用 GUARD_INFO_JS 采集夹具元素信息，交给 check_click_allowed（地址换成作业作答页）。
        反证：去掉 GUARD_INFO_JS 的中心点命中检查时，点底栏 [id=bar] 会被放行。"""
        self.load(HOMEWORK_FIXTURE)

        def info(selector):
            el = self.driver.find_element('css selector', selector)
            data = self.driver.execute_script(dom_actions.GUARD_INFO_JS, el, dom_actions.DIALOG_SELECTOR)
            data['url'] = 'https://ucloud.unipus.cn/app/homework/my-homework/do/1'
            return data

        for selector in ('[id=submit]', '[id=bar]', 'div.ok'):
            with self.subTest(selector=selector):
                with self.assertRaises(McpToolError) as ctx:
                    guards.check_click_allowed(info(selector))
                self.assertEqual(ctx.exception.code, 'blocked_by_homework_guard')
        guards.check_click_allowed(info('div.cancel'))
        guards.check_click_allowed(info('label.option'))

    def test_click_ref_on_homework_page_never_fires_submit(self):
        self.load(HOMEWORK_FIXTURE)
        items = dom_snapshot.snapshot_interactive(self.session)['items']
        by_text = {item.get('text'): item['ref'] for item in items}
        by_text['底栏'] = [item['ref'] for item in items if '已答' in (item.get('text') or '')][0]
        with patch.object(guards, 'is_homework_answer_page', return_value=True):
            for text in ('提 交', '确 定', '底栏'):
                with self.subTest(text=text):
                    with self.assertRaises(McpToolError) as ctx:
                        dom_actions.click_ref(self.session, by_text[text])
                    self.assertEqual(ctx.exception.code, 'blocked_by_homework_guard')
            with self.assertRaises(McpToolError):
                dom_actions.scroll_and_key(self.session, 'press_key', key='Enter')
            cancel = dom_actions.click_ref(self.session, by_text['取 消'])
            self.assertTrue(cancel['ok'])
        self.assertEqual(self.driver.execute_script('return window.clicks'), ['cancel'])

    def test_scroll_inner_pane_and_press_tab(self):
        self.load(SCROLL_FIXTURE)
        down = dom_actions.scroll_and_key(self.session, 'scroll_down', amount=400)
        self.assertEqual(down['target'], 'div' + chr(35) + 'pane')
        self.assertEqual(down['scroll_y'], 400)
        bottom = dom_actions.scroll_and_key(self.session, 'scroll_bottom')
        self.assertEqual(bottom['percent'], 100)
        top = dom_actions.scroll_and_key(self.session, 'scroll_top')
        self.assertEqual((top['scroll_y'], top['percent']), (0, 0))
        self.driver.execute_script("document.getElementById('first').focus()")
        key = dom_actions.scroll_and_key(self.session, 'press_key', key='Tab')
        self.assertEqual((key['key'], key['focused']['text']), ('Tab', '第二个'))



MEDIA_PAGE = """
<video id="v" src="https://127.0.0.1:9/lesson.mp4" width="320" height="180"></video>
<script>
const track = document.getElementById('v').addTextTrack('subtitles', 'English', 'en');
track.addCue(new VTTCue(0, 1, 'Hello there.'));
track.addCue(new VTTCue(1, 2, 'Welcome to unit one.'));
</script>
"""


def _question(number, text, letters=('A', 'B')):
    from unipus_helper.question_models import Option, Question, QuestionType
    return Question(number=number, text=text, q_type=QuestionType.SINGLE_CHOICE, element=None,
                    options=[Option(letter=l, text=f'option {l}', element=None) for l in letters],
                    directions='Choose the best answer.')


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class PageToolsBrowserTests(ChromeFixture):
    def test_preserve_frame_returns_solver_into_publish_iframe(self):
        """反证：不包 preserve_frame 时，快照的 frame_scope 会把 solver 留在顶层、深度清零。"""
        from unipus_helper.mcp.session import preserve_frame
        from unipus_helper.publish.frame import PublishPlayer, _get_publish_iframe_depth, _set_publish_iframe_depth
        self.load(PUBLISH_PAGE)
        self.driver.switch_to.frame(PublishPlayer.find_frame(self.driver))
        _set_publish_iframe_depth(self.driver, 1)
        try:
            with preserve_frame(self.driver):
                dom_snapshot.take_snapshot(self.session, self.driver, 'top', 50)
            self.assertTrue(self.driver.execute_script('return window !== window.top;'))
            self.assertEqual(_get_publish_iframe_depth(self.driver), 1)
            self.assertIn('iframe 内按钮', self.driver.execute_script('return document.body.innerText'))
        finally:
            PublishPlayer.reset(self.driver)

    def test_extract_page_context_legacy_and_publish(self):
        from unipus_helper.mcp import tools_page
        legacy = SimpleNamespace(parse_all=lambda: ([_question(1, 'What is the main idea?')], 'Passage ' * 20),
                                 incomplete=False)
        publish = SimpleNamespace(unsupported=[], collect_groups=lambda: [
            {'element': None, 'type': 'single_choice_group', 'kind': 'choice', 'visible': True}],
            parse_group=lambda element, kind, start: [_question(start, 'iframe question')],
            collect_passages=lambda groups: ['Publish passage ' * 10])
        self.session.solver = SimpleNamespace(stop_requested=threading.Event(), parser=legacy, publish_parser=publish)
        self.load(FIXTURE)
        data = tools_page.extract_page_context(self.session)
        self.assertEqual((data['player_type'], data['question_count'], data['media']), ('explorationpc', 1, []))
        self.assertEqual(data['questions'][0]['options'][1], {'letter': 'B', 'text': 'option B'})
        self.assertEqual(data['questions'][0]['type'], 'SINGLE_CHOICE')
        self.assertEqual(data['directions'], 'Choose the best answer.')
        self.load(PUBLISH_PAGE)
        data = tools_page.extract_page_context(self.session)
        self.assertEqual((data['player_type'], data['questions'][0]['text']), ('ipublish', 'iframe question'))
        self.assertTrue(data['passages'][0].startswith('Publish passage'))
        self.assertFalse(self.driver.execute_script('return window !== window.top;'))

    def test_transcribe_prefers_captions_then_local_whisper(self):
        from unipus_helper.mcp import tools_page
        from unipus_helper.solver.publish_flow import PublishFlowMixin
        urls = []
        transcriber = SimpleNamespace(transcribe=lambda url, language='en': urls.append(url) or 'whisper text')
        self.session.solver = SimpleNamespace(stop_requested=threading.Event(),
                                              PUBLISH_CAPTIONS_SCRIPT=PublishFlowMixin.PUBLISH_CAPTIONS_SCRIPT,
                                              video_handler=SimpleNamespace(transcriber=transcriber))
        self.load(MEDIA_PAGE)
        data = tools_page.transcribe_page_media(self.session, wait_seconds=20)
        self.assertEqual(data['result']['source'], 'subtitle', data)
        self.assertEqual(data['result']['text'], 'Hello there.\nWelcome to unit one.')
        self.assertEqual(urls, [])
        forced = tools_page.transcribe_page_media(self.session, force=True, wait_seconds=20)['result']
        self.assertEqual((forced['source'], forced['text']), ('whisper', 'whisper text'))
        self.assertEqual(urls, ['https://127.0.0.1:9/lesson.mp4'])
        self.load(FIXTURE)
        none = tools_page.transcribe_page_media(self.session, wait_seconds=20)
        self.assertEqual(none['error_code'], 'no_media')


if __name__ == '__main__':
    unittest.main()
