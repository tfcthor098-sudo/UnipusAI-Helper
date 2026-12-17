"""D 组交互工具：按 snapshot_interactive 的 ref 点击、填写，滚动与按键（1b）。

- ref 形如 ``e{epoch}_{idx}``，epoch 不是最近一次快照就返回 ``stale_ref``；
- 点击前在浏览器里采集元素文字/属性/所在弹窗，交给 ``guards.check_click_allowed``（作业页禁止提交、全局禁止退出登录）；
- 全程在 ``browser_op`` + ``command_timeout`` + ``pause_popup_watcher`` 内；真正点击/按键时再包 ``window_guard.allow_interaction``。
"""
import contextlib
import re
import time
from typing import Any, Dict, Iterator, Tuple

from unipus_helper.mcp import guards
from unipus_helper.mcp.dom_snapshot import REF_ATTR, check_frame, frame_scope
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager

ACTION_TIMEOUT = 30
SETTLE_SECONDS = 0.6
MAX_FILL_CHARS = 5000
REF_PATTERN = re.compile(r'^e(\d+)_(\d+)$')
TEXT_INPUT_TYPES = frozenset({'', 'text', 'search', 'number', 'tel', 'url', 'email'})
SCROLL_ACTIONS = ('scroll_down', 'scroll_up', 'scroll_top', 'scroll_bottom', 'press_key')
STALE_HINT = '重新调用 snapshot_interactive 获取最新 ref。'

DIALOG_SELECTOR = '[class*="modal-wrap"], [role="dialog"], [class*="modal-confirm"]'

# 护栏要的信息：元素本身、原生点击实际会落到的中心点子元素，以及它们最近的按钮祖先（点到按钮里的 span 也能认出按钮）
# 的文字与属性，和所在可见弹窗的正文。中心点检查防止「点大容器、中心恰好压在提交按钮上」绕过护栏。
GUARD_INFO_JS = r"""
const [el, DIALOG] = arguments;
const vis = e => !!e && !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
const BTN = 'button, [role="button"], a, div.ok, div.cancel, .btn-wrap > *';
el.scrollIntoView({block: 'center', inline: 'nearest'});
const r = el.getBoundingClientRect();
let hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
if (!hit || hit === el || !el.contains(hit)) hit = null;
const nodes = [];
for (const n of [el, hit]) {
  if (!n) continue;
  if (!nodes.includes(n)) nodes.push(n);
  const b = n.closest(BTN);
  if (b && !nodes.includes(b)) nodes.push(b);
}
const pick = f => nodes.map(f).filter(Boolean).map(v => String(v).slice(0, 80));
let root = null;
for (const n of nodes) { root = n.closest(DIALOG); if (root) break; }
while (root && root.parentElement && root.parentElement.closest(DIALOG)) root = root.parentElement.closest(DIALOG);
const inDialog = !!root && vis(root);
let dialogText = '';
if (inDialog) {
  const msg = root.querySelector('.msg-content, .icon-text, .load-text');
  dialogText = ((msg && msg.innerText) || root.innerText || '').trim().slice(0, 300);
}
return {
  tag: el.tagName.toLowerCase(),
  texts: pick(n => (n.innerText || n.textContent || n.value || '').slice(0, 80)),
  aria_labels: pick(n => n.getAttribute('aria-label')),
  titles: pick(n => n.getAttribute('title')),
  classes: pick(n => typeof n.className === 'string' ? n.className : ''),
  ids: pick(n => n.id),
  in_dialog: inDialog, dialog_text: dialogText,
  is_ok_button: nodes.some(n => n.tagName !== 'BUTTON' && n.classList.contains('ok')),
};
"""

STATE_JS = r"""
const [el, DIALOG] = arguments;
const vis = e => !!e && !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
const flag = name => el.hasAttribute(name) ? el.getAttribute(name) === 'true' : null;
const toggle = el.tagName === 'INPUT' && /^(radio|checkbox)$/i.test(el.type);
const inner = toggle ? null : el.querySelector('input[type="radio"], input[type="checkbox"]');
const cls = typeof el.className === 'string' ? el.className : '';
const dialogs = [...document.querySelectorAll(DIALOG)].filter(vis)
  .map(d => (d.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120)).filter(Boolean);
return {
  connected: el.isConnected,
  checked: toggle ? el.checked : (inner ? inner.checked : flag('aria-checked')),
  selected: el.tagName === 'OPTION' ? el.selected : (flag('aria-selected')
    ?? /(^|\s)(active|selected|checked|is-checked)(\s|$)/.test(cls)),
  dialogs,
};
"""

DISPATCH_CLICK_JS = r"""
const el = arguments[0];
const opts = {bubbles: true, cancelable: true, view: window};
['mouseover', 'mousedown', 'mouseup', 'click'].forEach(ev => el.dispatchEvent(new MouseEvent(ev, opts)));
return true;
"""

FIELD_INFO_JS = r"""
const el = arguments[0];
return {tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
        editable: el.isContentEditable, disabled: !!el.disabled, readonly: !!el.readOnly,
        value: el.isContentEditable ? el.innerText : String(el.value ?? '')};
"""

# React 受控输入：用原型上的原生 value setter 写入，再派发 input/change，框架才会同步内部状态。
FILL_JS = r"""
const [el, value] = arguments;
el.focus();
if (el.isContentEditable) {
  el.innerText = value;
  el.dispatchEvent(new InputEvent('input', {bubbles: true}));
  return el.innerText;
}
const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
el.dispatchEvent(new Event('input', {bubbles: true}));
el.dispatchEvent(new Event('change', {bubbles: true}));
return el.value;
"""

# 页面常在内层 div 里滚动：窗口本身滚不动时，找视口内最大的可滚动容器。
SCROLL_JS = r"""
const [action, amount] = arguments;
const root = document.scrollingElement || document.documentElement;
const scrollable = el => {
  const s = getComputedStyle(el);
  return /(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 1 && el.clientHeight > 50;
};
let target = root, label = 'window';
if (root.scrollHeight <= innerHeight + 1) {
  const boxes = [...document.querySelectorAll('body *')].filter(scrollable)
    .sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight);
  if (boxes.length) {
    target = boxes[0];
    label = target.tagName.toLowerCase() + (target.id ? '#' + target.id : '')
      + (typeof target.className === 'string' && target.className ? '.' + target.className.trim().split(/\s+/)[0] : '');
  }
}
const view = target === root ? innerHeight : target.clientHeight;
if (action === 'scroll_down') target.scrollBy(0, amount);
else if (action === 'scroll_up') target.scrollBy(0, -amount);
else if (action === 'scroll_top') target.scrollTo(0, 0);
else if (action === 'scroll_bottom') target.scrollTo(0, target.scrollHeight);
const top = Math.round(target.scrollTop), height = Math.round(target.scrollHeight);
const percent = height > view ? Math.round(100 * top / (height - view)) : 100;
return {target: label, scroll_y: top, scroll_height: height, view_height: Math.round(view),
        percent: Math.max(0, Math.min(100, percent))};
"""

ACTIVE_ELEMENT_JS = r"""
const el = document.activeElement;
if (!el || el === document.body) return null;
return {tag: el.tagName.toLowerCase(), text: (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 60),
        ref: el.getAttribute(arguments[0])};
"""


def parse_ref(session: McpSessionManager, ref: str) -> str:
    value = str(ref or '').strip()
    match = REF_PATTERN.match(value)
    if not match:
        raise McpToolError('bad_ref', f'ref 格式不对：{value[:20]!r}，应形如 e3_12。', hint=STALE_HINT)
    if int(match.group(1)) != session.snapshot_epoch:
        raise McpToolError('stale_ref', f'{value} 属于旧快照（当前快照编号 {session.snapshot_epoch}）。', hint=STALE_HINT)
    return value


@contextlib.contextmanager
def ref_scope(driver, frame: str, ref: str) -> Iterator[Tuple[str, Any]]:
    """进入 ref 所在文档并产出 (frame, element)。frame=auto 先找 iPublish iframe，找不到再找顶层。"""
    from selenium.webdriver.common.by import By
    selector = f'[{REF_ATTR}="{ref}"]'
    tried = set()
    for candidate in ([frame] if frame != 'auto' else ['auto', 'top']):
        with frame_scope(driver, candidate) as entered:
            if entered in tried:
                continue
            tried.add(entered)
            found = driver.find_elements(By.CSS_SELECTOR, selector)
            if found:
                yield entered, found[0]
                return
    raise McpToolError('stale_ref', f'页面上已找不到 {ref}（页面可能已重新渲染）。', hint=STALE_HINT)


def _page_result(driver) -> Dict[str, Any]:
    url = driver.current_url or ''
    return {'url': guards.redact_value(url), 'page_kind': guards.classify_page(url)}


def _top_dialogs(driver):
    try:
        return driver.execute_script(
            "const vis = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';"
            "return [...document.querySelectorAll(arguments[0])].filter(vis)"
            ".map(d => (d.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 120)).filter(Boolean);",
            DIALOG_SELECTOR) or []
    except Exception:
        return []


def _do_click(driver, element) -> str:
    from selenium.common.exceptions import StaleElementReferenceException
    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});", element)
        element.click()
        return 'native'
    except StaleElementReferenceException as exc:
        raise McpToolError('stale_ref', '元素在点击前被重新渲染了。', hint=STALE_HINT) from exc
    except Exception:
        try:
            driver.execute_script(DISPATCH_CLICK_JS, element)
        except StaleElementReferenceException as exc:
            raise McpToolError('stale_ref', '元素在点击前被重新渲染了。', hint=STALE_HINT) from exc
        return 'js_events'


def _read_state(driver, element) -> Dict[str, Any]:
    try:
        return driver.execute_script(STATE_JS, element, DIALOG_SELECTOR) or {}
    except Exception:
        return {'connected': False, 'dialogs': []}


def _click_in_scope(driver, frame: str, ref: str, top_url: str) -> Dict[str, Any]:
    from unipus_helper import window_guard
    with ref_scope(driver, frame, ref) as (entered, element):
        info = driver.execute_script(GUARD_INFO_JS, element, DIALOG_SELECTOR) or {}
        info['url'] = top_url
        guards.check_click_allowed(info)
        before = _read_state(driver, element)
        with window_guard.allow_interaction(driver):
            method = _do_click(driver, element)
            time.sleep(SETTLE_SECONDS)
        after = _read_state(driver, element)
    return {'frame': entered, 'method': method, 'tag': info.get('tag'), 'before': before, 'after': after}


def click_ref(session: McpSessionManager, ref: str, frame: str = 'auto', expect_change: bool = False) -> Dict[str, Any]:
    frame = check_frame(frame)
    ref = parse_ref(session, ref)
    from unipus_helper import window_guard
    from unipus_helper.web_helper import command_timeout, pause_popup_watcher
    with session.browser_op() as driver, command_timeout(driver, ACTION_TIMEOUT), pause_popup_watcher(driver):
        url_before = driver.current_url or ''
        handles_before = list(driver.window_handles)
        top_before = _top_dialogs(driver)
        clicked = _click_in_scope(driver, frame, ref, url_before)
        new_handles = [h for h in driver.window_handles if h not in handles_before]
        if new_handles:
            window_guard.switch_to_window(driver, new_handles[-1])
        page = _page_result(driver)
        top_after = _top_dialogs(driver) if clicked['frame'] == 'publish' else []
        url_after = driver.current_url or ''
    before, after = clicked['before'], clicked['after']
    seen = set(before.get('dialogs') or []) | set(top_before)
    new_dialogs = [text for text in (after.get('dialogs') or []) + top_after if text not in seen]
    replaced = not after.get('connected', False)
    changes = {
        'checked': not replaced and before.get('checked') != after.get('checked'),
        'selected': not replaced and before.get('selected') != after.get('selected'),
        'url': url_after != url_before,
        'new_window': bool(new_handles),
        'new_dialog': bool(new_dialogs),
        'element_replaced': replaced,
    }
    result = {'ok': True, 'ref': ref, 'frame': clicked['frame'], 'tag': clicked['tag'], 'method': clicked['method'],
              'checked': after.get('checked'), 'selected': after.get('selected'),
              'changed': [name for name, flag in changes.items() if flag], **page}
    if new_dialogs:
        result['dialog'] = new_dialogs[0]
    if expect_change and not result['changed']:
        result['warning'] = '点击后没有观察到选中态、地址、弹窗或窗口变化；可截图确认是否点中。'
    if changes['url'] or changes['new_window'] or replaced:
        result['hint'] = '页面已变化，' + STALE_HINT
    return result


def _fill_with_keys(driver, element, field: Dict[str, Any], value: str) -> bool:
    """原生 setter 没生效时回退：clear + send_keys。input 里的换行换成空格，绝不发送 Enter。"""
    from unipus_helper import window_guard
    if field['tag'] == 'input':
        value = re.sub(r'[\r\n]+', ' ', value)
    elif '\n' in value or '\r' in value:
        return False
    with window_guard.allow_interaction(driver):
        element.clear()
        element.send_keys(value)
    return True


def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def fill_ref(session: McpSessionManager, ref: str, text: str, clear: bool = True, frame: str = 'auto') -> Dict[str, Any]:
    frame = check_frame(frame)
    ref = parse_ref(session, ref)
    text = str(text if text is not None else '')
    if len(text) > MAX_FILL_CHARS:
        raise McpToolError('text_too_long', f'一次最多填写 {MAX_FILL_CHARS} 个字符。')
    from unipus_helper.web_helper import command_timeout, pause_popup_watcher
    with session.browser_op() as driver, command_timeout(driver, ACTION_TIMEOUT), pause_popup_watcher(driver):
        with ref_scope(driver, frame, ref) as (entered, element):
            field = driver.execute_script(FIELD_INFO_JS, element) or {}
            fillable = field.get('editable') or field.get('tag') == 'textarea' or (
                field.get('tag') == 'input' and field.get('type') in TEXT_INPUT_TYPES)
            if not fillable:
                raise McpToolError('not_fillable', f"{ref} 是 {field.get('tag')}[{field.get('type') or ''}]，不是可填写的文本框。",
                                   hint='单选/复选请用 click_ref；密码框不允许填写。')
            if field.get('disabled') or field.get('readonly'):
                raise McpToolError('not_fillable', f'{ref} 当前是禁用或只读状态。')
            value = text if clear else str(field.get('value') or '') + text
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
            actual = driver.execute_script(FILL_JS, element, value)
            method = 'native_setter'
            if _norm(actual) != _norm(value) and not field.get('editable'):
                if _fill_with_keys(driver, element, field, value):
                    method = 'send_keys'
                    actual = driver.execute_script(FIELD_INFO_JS, element).get('value')
            page = _page_result(driver)
    matched = _norm(actual) == _norm(value)
    result = {'ok': True, 'ref': ref, 'frame': entered, 'method': method, 'matched': matched,
              'actual_value': str(actual or '')[:300], **page}
    if not matched:
        result['warning'] = '回读的值与要填写的不一致（输入框可能限制了格式或长度）；可截图确认。'
    return result


def scroll_and_key(session: McpSessionManager, action: str, amount: int = 500, key: str = '',
                   frame: str = 'auto') -> Dict[str, Any]:
    frame = check_frame(frame)
    action = str(action or '').strip().lower()
    if action not in SCROLL_ACTIONS:
        raise McpToolError('bad_action', f'action 只能是 {"/".join(SCROLL_ACTIONS)}。')
    amount = max(50, min(5000, int(amount or 500)))
    if action == 'press_key':
        guards.check_key_allowed('', key)  # 键名不认识时先报 bad_key，不必碰浏览器；作业页限制在下面按真实地址再查
    from unipus_helper.web_helper import command_timeout, pause_popup_watcher
    with session.browser_op() as driver, command_timeout(driver, ACTION_TIMEOUT), pause_popup_watcher(driver):
        top_url = driver.current_url or ''
        key_name = guards.check_key_allowed(top_url, key) if action == 'press_key' else None
        with frame_scope(driver, frame) as entered:
            if key_name:
                _press(driver, key_name)
                time.sleep(SETTLE_SECONDS)
                focus = driver.execute_script(ACTIVE_ELEMENT_JS, REF_ATTR)
            else:
                focus = None
            position = driver.execute_script(SCROLL_JS, 'none' if key_name else action, amount) or {}
        page = _page_result(driver)
    result = {'ok': True, 'action': action, 'frame': entered, **position, **page}
    if key_name:
        result.update({'key': key_name, 'focused': focus})
    return result


def _press(driver, key_name: str) -> None:
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.keys import Keys
    from unipus_helper import window_guard
    keys = {'Enter': Keys.ENTER, 'Escape': Keys.ESCAPE, 'Tab': Keys.TAB, 'Space': Keys.SPACE,
            'ArrowUp': Keys.ARROW_UP, 'ArrowDown': Keys.ARROW_DOWN, 'ArrowLeft': Keys.ARROW_LEFT,
            'ArrowRight': Keys.ARROW_RIGHT, 'PageUp': Keys.PAGE_UP, 'PageDown': Keys.PAGE_DOWN,
            'Home': Keys.HOME, 'End': Keys.END}
    with window_guard.allow_interaction(driver):
        ActionChains(driver).send_keys(keys[key_name]).perform()
