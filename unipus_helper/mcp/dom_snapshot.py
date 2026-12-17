"""D 组只读视觉工具：可交互元素快照（e{epoch}_{idx} 编号）与 Set-of-Mark 标注截图。

- ``frame="auto"`` 时检测到 iPublish iframe 就在 ``PublishFrameContext`` 内快照与标注，退出时恢复顶层文档；
- 截图用 CDP ``Page.captureScreenshot``（始终截顶层视口，iframe 内的角标会一起渲染），宽度缩放到 ≤ 1440px；
- 全程包在 ``pause_popup_watcher`` + ``window_guard.allow_capture`` + ``command_timeout`` 里，角标在 finally 中清除。
"""
import base64
import contextlib
from typing import Any, Dict, Iterator

from unipus_helper.mcp import guards
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager

REF_ATTR = 'data-unipus-mcp-ref'
SOM_BOX_ID = '__unipus_mcp_som'
MAX_IMAGE_WIDTH = 1440
MAX_FULL_PAGE_HEIGHT = 8000
CAPTURE_TIMEOUT = 30
FRAMES = ('auto', 'top', 'publish')

SNAPSHOT_JS = r"""
const [epoch, maxElements, ATTR] = arguments;
document.querySelectorAll('[' + ATTR + ']').forEach(el => el.removeAttribute(ATTR));
const clean = t => (t || '').replace(/\s+/g, ' ').trim();
const SELECTOR = ['a[href]', 'button', 'input:not([type="hidden"])', 'textarea', 'select', 'summary', 'label',
  '[role="button"]', '[role="radio"]', '[role="checkbox"]', '[role="option"]', '[role="tab"]', '[role="menuitem"]',
  '[role="combobox"]', '[role="link"]', '[role="switch"]', '[contenteditable="true"]', '[contenteditable=""]',
  '[onclick]', '[tabindex]:not([tabindex="-1"])', 'video', 'audio', '.option'].join(',');
const CONTAINERS = 'a[href],button,label,[role="button"],[role="radio"],[role="checkbox"],[role="option"],'
  + '[role="tab"],[role="menuitem"],.option';
const vw = innerWidth, vh = innerHeight;
const formControl = el => /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable;
const toggle = el => el.tagName === 'INPUT' && /^(radio|checkbox)$/i.test(el.type);
const box = el => {
  const r = el.getBoundingClientRect();
  if (r.width < 2 || r.height < 2) return null;
  const s = getComputedStyle(el);
  if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity) === 0) return null;
  return r;
};
const picked = [], chosen = new Set();
for (const el of document.querySelectorAll(SELECTOR)) {
  const r = box(el);
  if (!r) continue;
  if (!formControl(el) || toggle(el)) {
    // 嵌在 label/选项里的单选、复选框不单独编号：点外层即可，外层会报告它的选中状态
    const outer = el.parentElement && el.parentElement.closest(CONTAINERS);
    if (outer && chosen.has(outer)) continue;
  }
  chosen.add(el);
  picked.push({el, r, view: r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw});
}
picked.sort((a, b) => Number(b.view) - Number(a.view));
const flag = (el, name) => el.hasAttribute(name) ? el.getAttribute(name) === 'true' : null;
const items = picked.slice(0, maxElements).map((p, i) => {
  const el = p.el, ref = 'e' + epoch + '_' + (i + 1);
  el.setAttribute(ATTR, ref);
  const type = (el.getAttribute('type') || '').toLowerCase();
  const cls = typeof el.className === 'string' ? el.className : '';
  let value = null;
  if (formControl(el)) {
    value = type === 'password' ? '***' : (el.isContentEditable ? clean(el.innerText) : String(el.value || ''));
    value = value.slice(0, 200);
  }
  const checkable = toggle(el);
  const inner = checkable ? null : el.querySelector('input[type="radio"], input[type="checkbox"]');
  return {
    ref, tag: el.tagName.toLowerCase(), type: type || null, role: el.getAttribute('role'),
    text: clean(el.innerText || el.textContent).slice(0, 120) || null,
    aria_label: clean(el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('alt')) || null,
    value, placeholder: el.getAttribute('placeholder'),
    checked: checkable ? el.checked : (inner ? inner.checked : flag(el, 'aria-checked')),
    selected: el.tagName === 'OPTION' ? el.selected : (flag(el, 'aria-selected')
      ?? (/(^|\s)(active|selected|checked|is-checked)(\s|$)/.test(cls) || null)),
    disabled: (el.disabled || el.getAttribute('aria-disabled') === 'true') || null,
    in_viewport: p.view,
    rect: [Math.round(p.r.left), Math.round(p.r.top), Math.round(p.r.width), Math.round(p.r.height)],
  };
});
const body = clean(document.body ? document.body.innerText : '');
return {items, total: picked.length, title: document.title, url: location.href,
        scroll: [Math.round(scrollY), Math.round(document.documentElement.scrollHeight), vh],
        text_head: body.slice(0, 400), text_tail: body.length > 800 ? body.slice(-300) : ''};
"""

ANNOTATE_JS = r"""
const [ATTR, BOX, fullPage] = arguments;
const old = document.getElementById(BOX);
if (old) old.remove();
const box = document.createElement('div');
box.id = BOX;
box.style.cssText = 'position:absolute;left:0;top:0;width:0;height:0;z-index:2147483647;pointer-events:none;';
let count = 0;
for (const el of document.querySelectorAll('[' + ATTR + ']')) {
  const r = el.getBoundingClientRect();
  if (!fullPage && (r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth)) continue;
  const x = r.left + scrollX, y = r.top + scrollY;
  const frame = document.createElement('div');
  frame.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${r.width}px;height:${r.height}px;`
    + 'outline:2px solid #d0021b;';
  const tag = document.createElement('div');
  tag.textContent = el.getAttribute(ATTR);
  tag.style.cssText = `position:absolute;left:${x}px;top:${Math.max(0, y - 14)}px;font:bold 11px/13px monospace;`
    + 'color:#fff;background:#d0021b;padding:0 2px;border-radius:2px;white-space:nowrap;';
  box.append(frame, tag);
  count += 1;
}
document.documentElement.appendChild(box);
return count;
"""

CLEAR_JS = "const box = document.getElementById(arguments[0]); if (box) box.remove(); return !!box;"


def check_frame(frame: str) -> str:
    value = str(frame or 'auto').strip().lower()
    if value not in FRAMES:
        raise McpToolError('bad_frame', f'frame 只能是 {"/".join(FRAMES)}。')
    return value


@contextlib.contextmanager
def frame_scope(driver, frame: str = 'auto') -> Iterator[str]:
    """进入要操作的文档：top 或 iPublish 内容 iframe；产出实际进入的是哪一个。"""
    from unipus_helper.publish.frame import PublishFrameContext, PublishPlayer
    frame = check_frame(frame)
    has_publish = frame != 'top' and PublishPlayer.find_frame(driver) is not None
    if frame == 'publish' and not has_publish:
        raise McpToolError('no_publish_frame', '当前页面没有新版播放器（iPublish）内容 iframe。', hint='改用 frame="top"。')
    if not has_publish:
        PublishPlayer.reset(driver)
        yield 'top'
        return
    with PublishFrameContext(driver) as context:
        if not context.entered:
            raise McpToolError('frame_enter_failed', '没能进入新版播放器 iframe。', hint='稍后重试，或改用 frame="top"。')
        yield 'publish'


def _compact_item(item: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in item.items() if value is not None and value != ''}


def take_snapshot(session: McpSessionManager, driver, frame: str, max_elements: int) -> Dict[str, Any]:
    epoch = session.next_snapshot_epoch()
    limit = max(10, min(300, int(max_elements or 120)))
    with frame_scope(driver, frame) as entered:
        data = driver.execute_script(SNAPSHOT_JS, epoch, limit, REF_ATTR) or {}
    data['items'] = [_compact_item(item) for item in data.get('items') or []]
    data.update({'epoch': epoch, 'frame': entered, 'url': guards.redact_value(data.get('url') or '')})
    return data


def snapshot_interactive(session: McpSessionManager, frame: str = 'auto', max_elements: int = 120) -> Dict[str, Any]:
    check_frame(frame)
    from unipus_helper.web_helper import command_timeout
    with session.browser_op(read_only=True) as driver:
        with command_timeout(driver, CAPTURE_TIMEOUT):
            data = take_snapshot(session, driver, frame, max_elements)
    data['ok'] = True
    data['hint'] = 'ref 只在本次快照有效；页面变化后重新调用 snapshot_interactive。rect 是所在文档视口内的坐标。'
    return data


def _capture(driver, full_page: bool, quality: int):
    metrics = driver.execute_cdp_cmd('Page.getLayoutMetrics', {})
    viewport = metrics.get('cssVisualViewport') or metrics.get('visualViewport') or {}
    content = metrics.get('cssContentSize') or metrics.get('contentSize') or {}
    if full_page:
        x, y = 0, 0
        width = content.get('width') or viewport.get('clientWidth')
        height = min(content.get('height') or viewport.get('clientHeight'), MAX_FULL_PAGE_HEIGHT)
    else:
        x, y = viewport.get('pageX', 0), viewport.get('pageY', 0)
        width, height = viewport.get('clientWidth'), viewport.get('clientHeight')
    width, height = float(width or 1280), float(height or 800)
    ratio = float(driver.execute_script('return window.devicePixelRatio || 1') or 1)
    scale = min(1.0, MAX_IMAGE_WIDTH / (width * ratio))
    shot = driver.execute_cdp_cmd('Page.captureScreenshot', {
        'format': 'jpeg', 'quality': max(30, min(95, int(quality or 80))),
        'captureBeyondViewport': bool(full_page),
        'clip': {'x': x, 'y': y, 'width': width, 'height': height, 'scale': scale},
    })
    size = [round(width * ratio * scale), round(height * ratio * scale)]
    return base64.b64decode(shot.get('data') or ''), size


def capture_page(session: McpSessionManager, driver, frame: str, annotate: bool, full_page: bool,
                 quality: int) -> Dict[str, Any]:
    from unipus_helper import window_guard
    from unipus_helper.web_helper import pause_popup_watcher
    meta: Dict[str, Any] = {'annotated': bool(annotate)}
    legend = []
    with pause_popup_watcher(driver), window_guard.allow_capture(driver):
        if annotate:
            snapshot = take_snapshot(session, driver, frame, 120)
            meta.update({'epoch': snapshot['epoch'], 'frame': snapshot['frame']})
            legend = [{key: item[key] for key in ('ref', 'tag', 'text', 'aria_label', 'value') if key in item}
                      for item in snapshot['items'] if item.get('in_viewport') or full_page]
            with frame_scope(driver, frame):
                meta['labels_drawn'] = driver.execute_script(ANNOTATE_JS, REF_ATTR, SOM_BOX_ID, bool(full_page))
        try:
            image, size = _capture(driver, full_page, quality)
        finally:
            if annotate:
                with frame_scope(driver, frame):
                    driver.execute_script(CLEAR_JS, SOM_BOX_ID)
        url = driver.current_url or ''
    meta.update({'size': size, 'url': guards.redact_value(url), 'page_kind': guards.classify_page(url)})
    if annotate:
        meta['legend'] = legend
    return {'image': image, 'meta': meta}


def screenshot_page(session: McpSessionManager, frame: str = 'auto', annotate: bool = True,
                    full_page: bool = False, quality: int = 80) -> Dict[str, Any]:
    check_frame(frame)
    from unipus_helper.web_helper import command_timeout
    with session.browser_op(read_only=True) as driver:
        with command_timeout(driver, CAPTURE_TIMEOUT):
            shot = capture_page(session, driver, frame, annotate, full_page, quality)
    if not shot['image']:
        raise McpToolError('capture_failed', '截图返回了空数据。', hint='浏览器可能卡住，可稍后重试或 close_browser 后重新登录。')
    shot['meta']['ok'] = True
    return shot
