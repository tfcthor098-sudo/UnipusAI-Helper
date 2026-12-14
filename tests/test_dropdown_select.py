"""下拉选择填空（DropdownSelectStrategy / _fill_dropdown_select）回归测试。

- 离线部分用 MagicMock 校验菜单检测、选项归一化匹配、单空重试与 _force_select_by_js 无副作用；
- 设置 UNIPUS_TEST_CHROMEDRIVER 后运行无头 Chrome DOM 夹具，复现旧版播放器 3 空
  .scoop-select-wrapper + body Portal 菜单的跨空串扰场景。
"""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import UnipusAI_Helper as m
import unipus_helper.executor.dropdown as dropdown_executor
import unipus_helper.page_scripts as page_scripts

OPTIONS = ['Date and venue', 'Purpose of the meeting', 'Contact information']
ANSWER = '1. Date and venue\n2. Purpose of the meeting\n3. Contact information'


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


class DropdownHelperTests(unittest.TestCase):
    def test_menu_detection_distinguishes_unavailable_from_empty(self):
        driver = MagicMock()
        driver.execute_script.return_value = MagicMock()
        self.assertIsNone(m._find_visible_dropdown_menus(driver))
        driver.execute_script.return_value = []
        self.assertEqual(m._find_visible_dropdown_menus(driver), [])
        shown, hidden = MagicMock(), MagicMock()
        shown.is_displayed.return_value = True
        hidden.is_displayed.return_value = False
        driver.execute_script.return_value = [shown, hidden]
        self.assertEqual(m._find_visible_dropdown_menus(driver), [shown])

    def test_visible_menu_selector_drops_broad_dropdown_li(self):
        self.assertNotIn('[class*="dropdown"] li', m.VISIBLE_DROPDOWN_MENU_SELECTOR)
        self.assertIn('.ant-dropdown:not(.ant-dropdown-hidden)', m.VISIBLE_DROPDOWN_MENU_SELECTOR)

    def test_option_matching_normalizes_whitespace_and_letters(self):
        def option(text, title=''):
            opt = MagicMock()
            opt.text = text
            opt.get_attribute.side_effect = lambda name: title if name == 'title' else text
            return opt

        options = [option('A. Date\n  and venue'), option('Purpose  of the\nmeeting'),
                   option('', title='Contact information')]
        pick = m.AnswerExecutor._pick_dropdown_option
        self.assertIs(pick(options, 'Purpose of the meeting', -1)[0], options[1])
        self.assertIs(pick(options, 'date and venue', -1)[0], options[0])
        self.assertIs(pick(options, 'Contact information', -1)[0], options[2])
        self.assertIs(pick(options, 'meeting', -1)[0], options[1])
        self.assertIs(pick(options, '', 2)[0], options[2])
        self.assertIsNone(pick(options, 'unrelated', -1)[0])

    def test_force_select_by_js_does_not_click_trigger(self):
        driver, wrapper = MagicMock(), MagicMock()
        driver.execute_script.return_value = 'react_onChange_triggered'
        wrapper.find_element.return_value.text = 'alpha'
        with quiet(), patch.object(m.time, 'sleep'):
            self.assertTrue(m.AnswerExecutor(driver)._force_select_by_js(wrapper, 'alpha'))
        script = driver.execute_script.call_args.args[0]
        self.assertNotIn("'click'", script)
        self.assertNotIn("'mousedown'", script)

    def test_transient_failure_is_retried_without_error_report(self):
        executor = m.AnswerExecutor(MagicMock())
        executor._force_select_by_js = MagicMock(return_value=False)
        executor._select_dropdown_blank_once = MagicMock(side_effect=[
            {'status': 'not_reflected', 'displayed': '点击选择', 'options': []},
            {'status': 'selected', 'displayed': 'alpha', 'options': []},
        ])
        question = m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, None,
                              banked_blanks=[{'element': MagicMock()}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True):
            self.assertTrue(executor._fill_dropdown_select(question, '1. alpha'))
        self.assertEqual(executor._select_dropdown_blank_once.call_count, 2)
        executor._force_select_by_js.assert_not_called()
        self.assertNotIn('视觉反馈异常', out.getvalue())

    def test_final_failure_reports_error_once_and_falls_back(self):
        executor = m.AnswerExecutor(MagicMock())
        executor._force_select_by_js = MagicMock(return_value=False)
        executor._select_dropdown_blank_once = MagicMock(return_value={
            'status': 'not_reflected', 'displayed': '点击选择', 'options': []})
        question = m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, None,
                              banked_blanks=[{'element': MagicMock()}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True):
            self.assertFalse(executor._fill_dropdown_select(question, '1. alpha'))
        self.assertEqual(executor._select_dropdown_blank_once.call_count,
                         m.AnswerExecutor.DROPDOWN_BLANK_ATTEMPTS)
        executor._force_select_by_js.assert_called_once()
        self.assertEqual(out.getvalue().count('视觉反馈异常'), 1)
        self.assertIn('诊断', out.getvalue())

    def test_force_select_by_js_never_fakes_display_text(self):
        # 2026-12-14 事故：脚本先把显示文字改成答案再回读，React 没选上也判成功，交了白卷得 0 分。
        driver, wrapper = MagicMock(), MagicMock()
        driver.execute_script.return_value = 'react_onChange_triggered'
        wrapper.find_element.return_value.text = '点击选择'
        with quiet(), patch.object(m.time, 'sleep'):
            self.assertFalse(m.AnswerExecutor(driver)._force_select_by_js(wrapper, 'Date and venue'))
        script = driver.execute_script.call_args.args[0]
        for forbidden in ('textContent =', 'innerHTML =', "classList.add('selected')"):
            self.assertNotIn(forbidden, script)

    def test_menu_detection_rescues_only_transparent_menus(self):
        driver = MagicMock()
        menu = MagicMock()
        menu.is_displayed.return_value = False
        for rescue, expected in (([0], [menu]), (MagicMock(), []), ([True], []), ([5], [])):
            with self.subTest(rescue=rescue):
                driver.execute_script.side_effect = [[menu], rescue]
                self.assertEqual(m._find_visible_dropdown_menus(driver), expected)

    def blank_question(self, wrapper=None):
        return m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, None,
                          banked_blanks=[{'element': wrapper if wrapper is not None else MagicMock()}])

    def test_final_readback_rejects_blank_reset_to_placeholder(self):
        for shown, expected in (('点击选择', False), ('Date and venue', True)):
            with self.subTest(shown=shown):
                executor = m.AnswerExecutor(MagicMock())
                executor._force_select_by_js = MagicMock(return_value=False)
                executor._select_dropdown_blank_once = MagicMock(return_value={
                    'status': 'selected', 'displayed': 'Date and venue', 'options': [],
                    'verify_text': 'Date and venue'})
                display = MagicMock()
                display.text = shown
                wrapper = MagicMock()
                wrapper.find_elements.return_value = [display]
                out = io.StringIO()
                with contextlib.redirect_stdout(out), \
                        patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True):
                    self.assertEqual(executor._fill_dropdown_select(
                        self.blank_question(wrapper), '1. Date and venue'), expected)
                self.assertEqual('最终回读校验失败' in out.getvalue(), not expected)

    def test_menu_that_never_opens_is_flagged_and_not_retried_by_ai(self):
        executor = m.AnswerExecutor(MagicMock())
        executor._force_select_by_js = MagicMock(return_value=False)
        executor._select_dropdown_blank_once = MagicMock(return_value={
            'status': 'menu_missing', 'displayed': '', 'options': [], 'detectable': True})
        with quiet(), patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True):
            self.assertFalse(executor.execute(self.blank_question(), '1. alpha'))
        self.assertTrue(executor.last_dropdown_open_failed)
        executor._select_dropdown_blank_once.return_value = {
            'status': 'option_missing', 'displayed': '', 'options': []}
        with quiet(), patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True):
            self.assertFalse(executor.execute(self.blank_question(), '1. alpha'))
        self.assertFalse(executor.last_dropdown_open_failed)

    def test_dropdown_filling_runs_inside_window_guard(self):
        driver = MagicMock()
        executor = m.AnswerExecutor(driver)
        executor._select_dropdown_blank_once = MagicMock(return_value={
            'status': 'selected', 'displayed': 'alpha', 'options': []})
        with quiet(), patch.object(dropdown_executor, '_dismiss_open_dropdowns', return_value=True), \
                patch.object(dropdown_executor.window_guard, 'allow_interaction') as guard:
            self.assertTrue(executor._fill_dropdown_select(self.blank_question(), '1. alpha'))
        guard.assert_called_once_with(driver)
        guard.return_value.__enter__.assert_called_once()


FIXTURE = '''<!doctype html><meta charset="utf-8">
<style>
body { margin: 0; padding: 40px; font: 14px sans-serif; }
.row { height: 200px; }
.scoop-select-wrapper { display: inline-block; }
.ant-dropdown-trigger { display: inline-block; width: 220px; padding: 6px; border: 1px solid #999; cursor: pointer; }
.ant-dropdown { position: absolute; background: #fff; border: 1px solid #333; z-index: 10; }
.ant-dropdown-hidden { display: none; }
.ant-dropdown-menu { list-style: none; margin: 0; padding: 4px 0; width: 240px; }
.ant-dropdown-menu-item { padding: 6px 10px; }
</style>
<div id="q" class="question">
  <div class="row"><p>The meeting notice covers the
    <span class="scoop-select-wrapper" id="w1"><span class="ant-dropdown-trigger" data-idx="1"><span class="user-answer-text">点击选择</span></span></span>.</p></div>
  <div class="row"><p>It also states the
    <span class="scoop-select-wrapper" id="w2"><span class="ant-dropdown-trigger" data-idx="2"><span class="user-answer-text">点击选择</span></span></span>.</p></div>
  <div class="row"><p>Finally it lists the
    <span class="scoop-select-wrapper" id="w3"><span class="ant-dropdown-trigger" data-idx="3"><span class="user-answer-text">点击选择</span></span></span>.</p></div>
</div>
<div class="other-dropdown" style="display:none"><ul><li class="junk">Date and venue</li></ul></div>
<div class="ant-dropdown ant-dropdown-hidden" id="stale"><ul class="ant-dropdown-menu"><li class="ant-dropdown-menu-item">Purpose of the meeting</li></ul></div>
<script>
window.events = [];
window.ignoreFirstClick = {1: true};
window.sticky = {};
const OPTIONS = ['Date and venue', 'Purpose of the meeting', 'Contact<br>   information'];
const menus = {};
[1, 2, 3].forEach((i) => {
  const menu = document.createElement('div');
  menu.className = 'ant-dropdown ant-dropdown-hidden';
  menu.id = 'menu' + i;
  menu.innerHTML = '<ul class="ant-dropdown-menu">' +
    OPTIONS.map((o) => '<li class="ant-dropdown-menu-item">' + o + '</li>').join('') + '</ul>';
  document.body.appendChild(menu);
  menus[i] = menu;
  menu.querySelectorAll('li').forEach((li) => li.addEventListener('click', () => {
    document.querySelector('#w' + i + ' .user-answer-text').textContent =
      li.textContent.replace(/\\s+/g, ' ').trim();
    window.events.push('select' + i);
    close(i);
  }));
});
function isOpen(i) { return !menus[i].classList.contains('ant-dropdown-hidden'); }
function close(i) { menus[i].classList.add('ant-dropdown-hidden'); }
function open(i) {
  const r = document.querySelector('#w' + i).getBoundingClientRect();
  menus[i].style.left = (r.left + window.scrollX) + 'px';
  menus[i].style.top = (r.bottom + window.scrollY + 2) + 'px';
  menus[i].classList.remove('ant-dropdown-hidden');
}
document.querySelectorAll('.ant-dropdown-trigger').forEach((t) => t.addEventListener('click', () => {
  const i = Number(t.dataset.idx);
  window.events.push('trigger' + i);
  if (window.ignoreFirstClick[i]) { window.ignoreFirstClick[i] = false; return; }
  isOpen(i) ? close(i) : open(i);
}));
// AntD 风格：点击菜单与自身触发器以外的地方关闭菜单；ESC 不处理。
document.addEventListener('mousedown', (e) => {
  [1, 2, 3].forEach((i) => {
    if (!isOpen(i) || window.sticky[i]) return;
    if (menus[i].contains(e.target)) return;
    if (document.querySelector('#w' + i).contains(e.target)) return;
    close(i);
  });
}, true);
</script>'''


# 菜单不套 .ant-dropdown、直接挂在自定义 Portal 里（显隐只靠 display），可选「悬停才打开」。
PORTAL_FIXTURE = '''<!doctype html><meta charset="utf-8">
<style>
body { margin: 0; padding: 40px; font: 14px sans-serif; }
.row { height: 200px; }
.scoop-select-wrapper { display: inline-block; }
.trg { display: inline-block; width: 220px; padding: 6px; border: 1px solid #999; }
.custom-portal { position: absolute; background: #fff; border: 1px solid #333; z-index: 10; display: none; }
.custom-portal ul { list-style: none; margin: 0; padding: 4px 0; width: 240px; }
.custom-portal li { padding: 6px 10px; }
</style>
<div id="q" class="question">
  <div class="row"><p>The notice covers the
    <span class="scoop-select-wrapper" id="w1"><span class="trg" data-idx="1"><span class="user-answer-text">点击选择</span></span></span>.</p></div>
  <div class="row"><p>It also states the
    <span class="scoop-select-wrapper" id="w2"><span class="trg" data-idx="2"><span class="user-answer-text">点击选择</span></span></span>.</p></div>
</div>
<script>
window.events = [];
const OPTIONS = ['Date and venue', 'Purpose of the meeting', 'Contact information'];
const menus = {};
[1, 2].forEach((i) => {
  const menu = document.createElement('div');
  menu.className = 'custom-portal';
  menu.id = 'menu' + i;
  menu.innerHTML = '<ul class="__LIST_CLASS__">' +
    OPTIONS.map((o) => '<li class="ant-dropdown-menu-item">' + o + '</li>').join('') + '</ul>';
  document.body.appendChild(menu);
  menus[i] = menu;
  menu.querySelectorAll('li').forEach((li) => li.addEventListener('click', () => {
    document.querySelector('#w' + i + ' .user-answer-text').textContent = li.textContent.trim();
    window.events.push('select' + i);
    menu.style.display = 'none';
  }));
});
function open(i) {
  const r = document.querySelector('#w' + i).getBoundingClientRect();
  menus[i].style.left = (r.left + window.scrollX) + 'px';
  menus[i].style.top = (r.bottom + window.scrollY + 2) + 'px';
  menus[i].style.display = 'block';
}
document.querySelectorAll('.trg').forEach((t) => t.addEventListener('__OPEN_EVENT__', () => {
  window.events.push('__OPEN_EVENT__' + t.dataset.idx);
  open(Number(t.dataset.idx));
}));
document.addEventListener('mousedown', (e) => {
  [1, 2].forEach((i) => {
    if (menus[i].contains(e.target) || document.querySelector('#w' + i).contains(e.target)) return;
    menus[i].style.display = 'none';
  });
}, true);
</script>'''


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class DropdownBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-dropdown-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--window-size=1200,900')
        options.add_argument('--disable-background-networking')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def setUp(self):
        self.load(FIXTURE)

    def load(self, html):
        html = html.replace('点击选择', '&#28857;&#20987;&#36873;&#25321;')
        self.driver.get('data:text/html;charset=utf-8,' + quote(html))

    def by_id(self, element_id):
        return self.driver.find_element(m.By.ID, element_id)

    def displayed(self):
        return [self.by_id(f'w{i}').find_element(m.By.CSS_SELECTOR, '.user-answer-text').text
                for i in (1, 2, 3)]

    def open_menus(self):
        return self.driver.execute_script(
            "return [1,2,3].filter(i => !document.getElementById('menu' + i)"
            ".classList.contains('ant-dropdown-hidden'));")

    def test_parse_closes_peeked_menu_then_fills_every_blank(self):
        container = self.by_id('q')
        with quiet():
            question = m.DropdownSelectStrategy().parse(container, self.driver, 1)
        self.assertEqual(question.banked_options, OPTIONS)
        self.assertEqual(len(question.banked_blanks), 3)
        # 首次点击被夹具吞掉，说明已自动切换备选点击策略；ESC 无效时靠点击空白处关闭。
        self.assertEqual(self.open_menus(), [])
        self.assertEqual(self.driver.execute_script('return window.events;'), ['trigger1', 'trigger1'])

        executor = m.AnswerExecutor(self.driver)
        executor._force_select_by_js = MagicMock(return_value=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(executor._fill_dropdown_select(question, ANSWER))
        self.assertEqual(self.displayed(), OPTIONS)
        self.assertEqual(self.open_menus(), [])
        executor._force_select_by_js.assert_not_called()
        self.assertNotIn('视觉反馈异常', out.getvalue())
        self.assertNotIn('未找到选项', out.getvalue())

    def test_stuck_open_menu_of_blank1_is_not_used_for_blank2(self):
        self.driver.execute_script("window.ignoreFirstClick = {}; window.sticky[1] = true; open(1);")
        blanks = [{'element': self.by_id('w2'), 'options': []},
                  {'element': self.by_id('w3'), 'options': []}]
        question = m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, self.by_id('q'),
                              banked_blanks=blanks)
        executor = m.AnswerExecutor(self.driver)
        executor._force_select_by_js = MagicMock(return_value=False)
        with quiet():
            self.assertTrue(executor._fill_dropdown_select(
                question, '1. Purpose of the meeting\n2. Contact information'))
        self.assertEqual(self.displayed(), ['点击选择', OPTIONS[1], OPTIONS[2]])
        events = self.driver.execute_script('return window.events;')
        self.assertNotIn('select1', events)
        executor._force_select_by_js.assert_not_called()

    def test_hidden_menu_leftovers_are_not_treated_as_open(self):
        self.assertEqual(m._find_visible_dropdown_menus(self.driver), [])
        self.driver.execute_script('open(2);')
        menus = m._find_visible_dropdown_menus(self.driver)
        self.assertEqual(len(menus), 1)
        self.assertEqual(menus[0].find_element(m.By.XPATH, '..').get_attribute('id'), 'menu2')
        self.assertTrue(m._dismiss_open_dropdowns(self.driver))
        self.assertEqual(self.open_menus(), [])

    def install_fiber(self, updates_display):
        # 模拟 React Fiber：父节点带 onChange；updates_display=False 时调用后页面毫无变化（事故现场）。
        self.driver.execute_script("""
            window.onChangeCalls = [];
            const update = arguments[0];
            document.querySelectorAll('.scoop-select-wrapper').forEach((w) => {
              const t = w.querySelector('.ant-dropdown-trigger');
              t['__reactFiber$mock'] = {memoizedProps: {}, return: {memoizedProps: {onChange: (v) => {
                window.onChangeCalls.push(v);
                if (update) w.querySelector('.user-answer-text').textContent = v;
              }}, return: null}};
            });
        """, updates_display)

    def test_force_select_without_react_rerender_is_rejected(self):
        self.install_fiber(updates_display=False)
        executor = m.AnswerExecutor(self.driver)
        with quiet():
            self.assertFalse(executor._force_select_by_js(self.by_id('w1'), 'Date and venue'))
        self.assertEqual(self.displayed()[0], '点击选择')
        self.assertEqual(self.driver.execute_script('return window.onChangeCalls;'), ['Date and venue'])

        self.install_fiber(updates_display=True)
        with quiet():
            self.assertTrue(executor._force_select_by_js(self.by_id('w1'), 'Date and venue'))
        self.assertEqual(self.displayed()[0], 'Date and venue')

    def test_unopenable_menus_never_let_blank_page_through(self):
        # 触发器没有任何监听（菜单永远打不开），兜底的 onChange 也不生效：整题必须判失败，不能提交。
        self.driver.execute_script(
            "document.querySelectorAll('.ant-dropdown-trigger').forEach((t) => t.replaceWith(t.cloneNode(true)));")
        self.install_fiber(updates_display=False)
        question = m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, self.by_id('q'),
                              banked_blanks=[{'element': self.by_id('w1'), 'options': OPTIONS}])
        executor = m.AnswerExecutor(self.driver)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(page_scripts, 'DROPDOWN_OPEN_WAIT_SECONDS', 0.2):
            self.assertFalse(executor.execute(question, '1. Date and venue'))
        self.assertTrue(executor.last_dropdown_open_failed)
        self.assertEqual(self.displayed()[0], '点击选择')
        self.assertIn('诊断 DOM: wrapper=span.scoop-select-wrapper', out.getvalue())
        self.assertIn('未真正选上', out.getvalue())

    def test_menu_stuck_at_opacity_zero_is_still_found_and_used(self):
        # 最小化窗口里进场动画停在首帧：菜单已展开（display:block、有尺寸），但 opacity 为 0。
        self.driver.execute_script("""
            window.ignoreFirstClick = {};
            document.querySelectorAll('.ant-dropdown').forEach((d) => {
              d.style.opacity = '0';
              d.classList.add('slide-up-enter', 'slide-up-enter-active');
            });
        """)
        with quiet():
            question = m.DropdownSelectStrategy().parse(self.by_id('q'), self.driver, 1)
        self.assertEqual(question.banked_options, OPTIONS)
        executor = m.AnswerExecutor(self.driver)
        executor._force_select_by_js = MagicMock(return_value=False)
        with quiet():
            self.assertTrue(executor._fill_dropdown_select(question, ANSWER))
        self.assertEqual(self.displayed(), OPTIONS)
        executor._force_select_by_js.assert_not_called()

    def test_leaving_menu_is_treated_as_closed(self):
        self.driver.execute_script("open(2); document.getElementById('menu2').classList.add('slide-up-leave', 'slide-up-leave-active');")
        self.assertEqual(m._find_visible_dropdown_menus(self.driver), [])

    def test_parse_reads_visibility_hidden_options_without_opening_menu(self):
        self.driver.execute_script("""
            document.querySelectorAll('.scoop-select-wrapper').forEach((w) => {
              const d = document.createElement('div');
              d.setAttribute('style', 'visibility: hidden; height: 0; overflow: hidden');
              d.innerHTML = ['Date and venue', 'Purpose of the meeting', 'Contact information']
                .map((o) => '<i>' + o + '</i>').join('');
              w.appendChild(d);
            });
        """)
        with quiet():
            question = m.DropdownSelectStrategy().parse(self.by_id('q'), self.driver, 1)
        self.assertEqual(question.banked_options, OPTIONS)
        self.assertEqual([b['options'] for b in question.banked_blanks], [OPTIONS] * 3)
        self.assertEqual(self.driver.execute_script('return window.events;'), [])
        self.assertEqual(self.open_menus(), [])

    def portal_blanks(self):
        return m.Question(1, 'Select', m.QuestionType.DROPDOWN_SELECT, self.by_id('q'),
                          banked_blanks=[{'element': self.by_id('w1'), 'options': []},
                                         {'element': self.by_id('w2'), 'options': []}])

    def test_menus_outside_ant_dropdown_shell_are_found_and_used(self):
        for list_class in ('ant-dropdown-menu', 'opt-list'):
            with self.subTest(list_class=list_class):
                self.load(PORTAL_FIXTURE.replace('__LIST_CLASS__', list_class)
                          .replace('__OPEN_EVENT__', 'click'))
                self.assertEqual(m._find_visible_dropdown_menus(self.driver), [])
                self.driver.execute_script('open(1);')
                menus = m._find_visible_dropdown_menus(self.driver)
                self.assertEqual(len(menus), 1)
                self.assertEqual(menus[0].tag_name, 'ul')
                self.assertTrue(m._dismiss_open_dropdowns(self.driver))

                executor = m.AnswerExecutor(self.driver)
                executor._force_select_by_js = MagicMock(return_value=False)
                with quiet():
                    self.assertTrue(executor._fill_dropdown_select(
                        self.portal_blanks(), '1. Purpose of the meeting\n2. Contact information'))
                self.assertEqual([self.by_id(f'w{i}').find_element(m.By.CSS_SELECTOR, '.user-answer-text').text
                                  for i in (1, 2)], OPTIONS[1:])
                executor._force_select_by_js.assert_not_called()

    def test_hover_triggered_menu_opens_and_is_used(self):
        self.load(PORTAL_FIXTURE.replace('__LIST_CLASS__', 'ant-dropdown-menu')
                  .replace('__OPEN_EVENT__', 'mouseenter'))
        trigger = m._resolve_dropdown_trigger(self.by_id('w1'))
        self.assertEqual(trigger.get_attribute('class'), 'user-answer-text')
        self.driver.execute_script(m.DISPATCH_HOVER_JS, trigger)
        self.assertEqual(len(m._find_visible_dropdown_menus(self.driver)), 1)
        self.assertTrue(m._dismiss_open_dropdowns(self.driver))

        executor = m.AnswerExecutor(self.driver)
        executor._force_select_by_js = MagicMock(return_value=False)
        with quiet():
            self.assertTrue(executor._fill_dropdown_select(
                self.portal_blanks(), '1. Date and venue\n2. Purpose of the meeting'))
        self.assertEqual([self.by_id(f'w{i}').find_element(m.By.CSS_SELECTOR, '.user-answer-text').text
                          for i in (1, 2)], OPTIONS[:2])
        executor._force_select_by_js.assert_not_called()


if __name__ == '__main__':  # pragma: no cover
    unittest.main()
