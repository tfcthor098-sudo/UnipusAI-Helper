"""注入课程页面执行的 JavaScript 片段，以及围绕这些片段的页面元素小工具。

拆分第 1 步搬入 UCampusBot 用到的两段；第 2 步搬入下拉菜单、选中态/可见性判断、
词汇卡、录音按钮与状态、页面得分等脚本和辅助函数（原样搬运）。
"""
import json
import re
import time
from typing import Any, List, Optional, Tuple

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys


# 关键细节：录音器开始拉流后的前 ~0.6 秒必丢块并把丢失部分补成静音，
# 所以参考音频前面要垫 LEAD_PAD 秒静音（实测 0.8s 时逐词满分）。
RECORD_MIC_BOOTSTRAP_JS = r"""
(function () {
  if (window.__ucRec) { return; }
  const md = navigator.mediaDevices || (navigator.mediaDevices = {});
  const api = { buf: null, ctx: null, pad: 0.8, calls: 0, dur: 0, srcDur: 0, maxDur: 0 };
  api.ctxOf = function () {
    const ctx = api.ctx || (api.ctx = new AudioContext());
    try { ctx.resume(); } catch (e) {}
    return ctx;
  };
  api.silent = function () {
    return api.ctxOf().createMediaStreamDestination().stream;
  };
  api.stream = function () {
    const ctx = api.ctxOf();
    if (!api.buf) { return ctx.createMediaStreamDestination().stream; }
    const padSec = api.pad || 0;
    const sr = api.buf.sampleRate;

    let srcFrames = api.buf.length;
    if (api.maxDur > 0 && srcFrames > Math.round(api.maxDur * sr)) {
      srcFrames = Math.round(api.maxDur * sr);
    }
    const frames = srcFrames + Math.round(padSec * sr);
    const buf = ctx.createBuffer(api.buf.numberOfChannels, frames, sr);
    const fade = Math.min(Math.round(0.25 * sr), Math.floor(srcFrames / 4));
    for (let c = 0; c < api.buf.numberOfChannels; c++) {
      const src = api.buf.getChannelData(c);
      const dst = buf.getChannelData(c);
      dst.set(src.subarray(0, srcFrames), Math.round(padSec * sr));
      for (let i = 0; i < fade; i++) {
        dst[frames - 1 - i] *= i / fade;
      }
    }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const dest = ctx.createMediaStreamDestination();
    src.connect(dest);
    src.start();
    api.calls += 1;
    api.dur = buf.duration;
    return dest.stream;
  };
  md.getUserMedia = function () { return Promise.resolve(api.stream()); };
  md.getDisplayMedia = md.getDisplayMedia || function () { return Promise.resolve(api.silent()); };
  window.__ucRec = api;
})();
"""

BACKGROUND_GUARD_JS = r"""
(function () {
  if (typeof window === 'undefined' || window.__ucBgGuard) { return; }
  const guard = { installed: true, rafFallbackActive: false };
  window.__ucBgGuard = guard;

  const docProto = (typeof Document !== 'undefined' && Document.prototype) || null;
  const docTarget = docProto || (typeof document !== 'undefined' ? document : null);
  const defineGetter = function (target, prop, value) {
    if (!target) { return; }
    try {
      Object.defineProperty(target, prop, { configurable: true, get: function () { return value; } });
    } catch (_) {}
  };
  defineGetter(docTarget, 'hidden', false);
  defineGetter(docTarget, 'webkitHidden', false);
  defineGetter(docTarget, 'visibilityState', 'visible');
  defineGetter(docTarget, 'webkitVisibilityState', 'visible');
  if (docTarget) {
    try {
      Object.defineProperty(docTarget, 'hasFocus', {
        configurable: true,
        writable: true,
        value: function hasFocus() { return true; }
      });
    } catch (_) {}
  }

  const stopVisibility = function (e) {
    if (e && typeof e.stopImmediatePropagation === 'function') {
      e.stopImmediatePropagation();
    }
  };
  const stopWindowBlur = function (e) {
    if (e && e.target === window && typeof e.stopImmediatePropagation === 'function') {
      e.stopImmediatePropagation();
    }
  };
  if (typeof window.addEventListener === 'function') {
    window.addEventListener('visibilitychange', stopVisibility, true);
    window.addEventListener('webkitvisibilitychange', stopVisibility, true);
    window.addEventListener('blur', stopWindowBlur, true);
  }
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', stopVisibility, true);
    document.addEventListener('webkitvisibilitychange', stopVisibility, true);
  }

  const origSetTimeout = typeof window.setTimeout === 'function' ? window.setTimeout.bind(window) : setTimeout;
  const origClearTimeout = typeof window.clearTimeout === 'function' ? window.clearTimeout.bind(window) : clearTimeout;
  const origRaf = typeof window.requestAnimationFrame === 'function' ? window.requestAnimationFrame.bind(window) : null;
  const origCancelRaf = typeof window.cancelAnimationFrame === 'function' ? window.cancelAnimationFrame.bind(window) : null;
  const now = function () {
    return (typeof performance !== 'undefined' && typeof performance.now === 'function')
      ? performance.now()
      : Date.now();
  };

  if (origRaf || typeof origSetTimeout === 'function') {
    const pending = new Map();
    let nextId = 1;
    let probePending = false;
    let lastProbe = 0;
    let probeRafId = null;
    let probeTimerId = null;

    const runEntry = function (id, cb, ts) {
      const entry = pending.get(id);
      if (!entry) { return; }
      pending.delete(id);
      if (entry.rafId !== null && origCancelRaf) {
        try { origCancelRaf(entry.rafId); } catch (_) {}
      }
      if (entry.timerId !== null) {
        try { origClearTimeout(entry.timerId); } catch (_) {}
      }
      if (typeof cb === 'function') {
        cb(typeof ts === 'number' ? ts : now());
      }
    };

    const maybeProbeNative = function () {
      if (!origRaf || probePending) { return; }
      const t = Date.now();
      if (t - lastProbe < 2000) { return; }
      lastProbe = t;
      probePending = true;
      let settled = false;
      probeTimerId = origSetTimeout(function () {
        if (settled) { return; }
        settled = true;
        probePending = false;
        probeTimerId = null;
        if (probeRafId !== null && origCancelRaf) {
          try { origCancelRaf(probeRafId); } catch (_) {}
        }
        probeRafId = null;
      }, 50);
      probeRafId = origRaf(function () {
        if (settled) { return; }
        settled = true;
        if (probeTimerId !== null) {
          try { origClearTimeout(probeTimerId); } catch (_) {}
          probeTimerId = null;
        }
        probePending = false;
        probeRafId = null;
        guard.rafFallbackActive = false;
      });
    };

    window.requestAnimationFrame = function requestAnimationFrame(cb) {
      const id = nextId++;
      const entry = { rafId: null, timerId: null };
      pending.set(id, entry);
      if (guard.rafFallbackActive || !origRaf) {
        if (origRaf) { maybeProbeNative(); }
        entry.timerId = origSetTimeout(function () { runEntry(id, cb, now()); }, 16);
        return id;
      }
      entry.timerId = origSetTimeout(function () {
        guard.rafFallbackActive = true;
        lastProbe = Date.now();
        runEntry(id, cb, now());
      }, 80);
      entry.rafId = origRaf(function (ts) {
        runEntry(id, cb, ts);
      });
      return id;
    };

    window.cancelAnimationFrame = function cancelAnimationFrame(id) {
      const entry = pending.get(id);
      if (!entry) { return; }
      pending.delete(id);
      if (entry.rafId !== null && origCancelRaf) {
        try { origCancelRaf(entry.rafId); } catch (_) {}
      }
      if (entry.timerId !== null) {
        try { origClearTimeout(entry.timerId); } catch (_) {}
      }
    };
  }

  const wrapAudioContext = function (name) {
    const Orig = window[name];
    if (typeof Orig !== 'function' || Orig.__ucBgWrapped) { return; }
    const Wrapped = function () {
      const ctx = new Orig(...arguments);
      try {
        if (ctx && typeof ctx.addEventListener === 'function' && typeof ctx.resume === 'function') {
          let lastResume = 0;
          ctx.addEventListener('statechange', function () {
            if (ctx.state === 'suspended') {
              const t = Date.now();
              if (t - lastResume >= 200) {
                lastResume = t;
                try {
                  const res = ctx.resume();
                  if (res && typeof res.catch === 'function') { res.catch(function () {}); }
                } catch (_) {}
              }
            }
          });
        }
      } catch (_) {}
      return ctx;
    };
    Wrapped.prototype = Orig.prototype;
    try { Object.setPrototypeOf(Wrapped, Orig); } catch (_) {}
    Wrapped.__ucBgWrapped = true;
    window[name] = Wrapped;
  };
  wrapAudioContext('AudioContext');
  wrapAudioContext('webkitAudioContext');
})();
"""


CLOZE_DROPDOWN_PLACEHOLDER = '点击选择'
DROPDOWN_TRIGGER_SELECTOR = (
    '.scoop-select-wrapper, .ant-select, .ant-select-selector, '
    '.ant-dropdown-trigger, [role="combobox"], select'
)

DROPDOWN_TRIGGER_JS = """
const root = arguments[0];
const SEL = %s;
const LABEL = %s;
const visible = (el) => el && el.getClientRects && el.getClientRects().length > 0;
const byText = [];
const seen = new Set();
const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
let node;
while ((node = walker.nextNode())) {
    if ((node.textContent || '').indexOf(LABEL) < 0) continue;
    let el = node.parentElement;
    let picked = null;
    for (let i = 0; i < 4 && el && el !== root; i++) {
        if (el.matches('a,button,[role="button"],[role="combobox"],[class*="select"],[class*="dropdown"],[tabindex]')) {
            picked = el;
            break;
        }
        el = el.parentElement;
    }
    const target = picked || node.parentElement;
    if (visible(target) && !seen.has(target)) { seen.add(target); byText.push(target); }
}
if (byText.length) return byText;
const bySelector = [];
root.querySelectorAll(SEL).forEach(function (el) {
    if (visible(el) && !seen.has(el)) { seen.add(el); bySelector.push(el); }
});
return bySelector;
""" % (json.dumps(DROPDOWN_TRIGGER_SELECTOR, ensure_ascii=False),
       json.dumps(CLOZE_DROPDOWN_PLACEHOLDER, ensure_ascii=False))


def find_dropdown_triggers(driver, root):
    try:
        return driver.execute_script(DROPDOWN_TRIGGER_JS, root) or []
    except Exception:
        return []


def has_visible_dropdown(driver, root) -> bool:
    return bool(find_dropdown_triggers(driver, root))


# 只认「当前真正可见」的下拉菜单容器；不再用 [class*="dropdown"] li 这种会命中隐藏残留节点的宽选择器。
# 旧版播放器的菜单可能不套 .ant-dropdown（自定义 Portal）或放在 Popover 里，也要认得出来；
# 宽容器（.ant-dropdown 本身、Popover 内容、[role="menu"]）里必须有选项才算菜单。
VISIBLE_DROPDOWN_MENU_SELECTOR = (
    '.ant-dropdown:not(.ant-dropdown-hidden) .ant-dropdown-menu, '
    '.ant-dropdown:not(.ant-dropdown-hidden), '
    '.ant-dropdown-menu, '
    '.ant-select-dropdown:not(.ant-select-dropdown-hidden), '
    '.ant-popover:not(.ant-popover-hidden) .ant-popover-inner-content, '
    '[role="listbox"], [role="menu"]'
)
DROPDOWN_OPTION_SELECTOR = (
    '.ant-dropdown-menu-item, .ant-select-item-option, [role="option"], li[class*="option"]'
)
# 反向回溯只认明确的下拉选项类名；不认 li[class*="option"]，选择题的选项也常这样命名。
DROPDOWN_STRICT_OPTION_SELECTOR = '.ant-dropdown-menu-item, .ant-select-item-option, [role="option"]'
DROPDOWN_INNER_TRIGGER_SELECTOR = '.ant-dropdown-trigger, .ant-select-selector, [role="combobox"]'
DROPDOWN_OPEN_WAIT_SECONDS = 1.5
DROPDOWN_POLL_SECONDS = 0.15

# arguments: [0] 菜单选择器，[1] 选项选择器，[2] 反向回溯用的明确选项选择器。
# 不看 opacity：浏览器最小化时进场动画会停在首帧 opacity: 0，菜单其实已经展开；
# 正在播放退场动画（*-leave / *-leave-active）的菜单视为已关闭。
VISIBLE_DROPDOWN_MENUS_JS = r"""
const MENU_SEL = arguments[0], OPT_SEL = arguments[1], STRICT_OPT_SEL = arguments[2];
const HIDDEN = /(^|\s)(ant-dropdown-hidden|ant-select-dropdown-hidden|ant-popover-hidden)(\s|$)/;
const LEAVING = /(^|\s)[\w-]+-leave(-start|-active)?(\s|$)/;
const cls = (n) => (typeof n.className === 'string' ? n.className : (n.getAttribute('class') || ''));
const visible = (el) => {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
        const c = cls(n);
        if (HIDDEN.test(c) || LEAVING.test(c)) return false;
        const cs = getComputedStyle(n);
        if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    }
    const r = el.getBoundingClientRect();
    return el.getClientRects().length > 0 && r.width > 0 && r.height > 0;
};
const STRICT_MENU = '.ant-dropdown-menu, .ant-select-dropdown, [role="listbox"]';
const LI_MENU = '.ant-dropdown, .ant-popover-inner-content';
const hasOptions = (el) => Array.from(el.querySelectorAll(OPT_SEL)).some(visible)
    || (el.matches(LI_MENU) && Array.from(el.querySelectorAll('li')).some(visible));
const found = [];
document.querySelectorAll(MENU_SEL).forEach((el) => {
    if (found.includes(el) || !visible(el)) return;
    if (!el.matches(STRICT_MENU) && !hasOptions(el)) return;
    found.push(el);
});
if (!found.length) {
    // 反向回溯：页面上有可见的下拉选项，但外层容器不是上面任何一种。
    const BOX = 'ul, ol, [role="menu"], [role="listbox"], [class*="dropdown"], [class*="menu"], '
        + '[class*="popover"], [class*="select"]';
    document.querySelectorAll(STRICT_OPT_SEL).forEach((opt) => {
        const parent = opt.parentElement;
        if (!parent || !visible(opt)) return;
        const box = parent.closest(BOX) || parent;
        if (!found.includes(box)) found.push(box);
    });
}
// 互相嵌套时只留最内层：.ant-dropdown 里有 .ant-dropdown-menu 时取后者，选项都在它里面。
return found.filter((el) => !found.some((other) => other !== el && el.contains(other)));
"""

# Selenium 的 is_displayed() 把 opacity: 0 的元素判为不可见。只返回「仅因透明」而被判不可见的元素下标，
# 用于最小化窗口里进场动画停在首帧时把菜单/选项找回来。
OPACITY_ONLY_HIDDEN_JS = r"""
const out = [];
Array.from(arguments[0] || []).forEach((el, i) => {
    let transparent = false;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
        const cs = getComputedStyle(n);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        if (parseFloat(cs.opacity) < 0.01) transparent = true;
    }
    const r = el.getBoundingClientRect();
    if (transparent && el.getClientRects().length > 0 && r.width > 0 && r.height > 0) out.push(i);
});
return out;
"""

# 与触发器距离最近的菜单排在前面（多个新菜单并存时用于绑定当前空）。
NEAREST_DROPDOWN_MENU_JS = r"""
const t = arguments[0].getBoundingClientRect();
const tx = t.left + t.width / 2, ty = t.top + t.height / 2;
const dist = (el) => {
    const r = el.getBoundingClientRect();
    const dx = Math.max(r.left - tx, 0, tx - r.right);
    const dy = Math.max(r.top - ty, 0, ty - r.bottom);
    return dx * dx + dy * dy;
};
return Array.from(arguments[1]).sort((a, b) => dist(a) - dist(b));
"""

# 在页面左上角非交互区域派发一次完整点击，用于关闭不响应 ESC 的 AntD 下拉菜单。
DISMISS_DROPDOWN_JS = r"""
const menus = Array.from(arguments[0] || []);
const isInteractive = (el) => !el || el === document.documentElement ? false :
    !!el.closest('a,button,input,textarea,select,label,[role="button"],[role="combobox"],'
                 + '[role="option"],[role="listbox"],[class*="select"],[class*="dropdown"],[tabindex]');
let target = document.body;
const points = [[2, 2], [window.innerWidth - 3, 2], [2, window.innerHeight - 3],
                [window.innerWidth - 3, window.innerHeight - 3]];
for (const [x, y] of points) {
    const el = document.elementFromPoint(x, y);
    if (el && !isInteractive(el) && !menus.some((m) => m.contains(el))) { target = el; break; }
}
const opts = {bubbles: true, cancelable: true, view: window, clientX: 2, clientY: 2, button: 0};
['mousedown', 'mouseup', 'click'].forEach((type) => target.dispatchEvent(new MouseEvent(type, opts)));
return true;
"""

# 后台窗口里原生点击失灵时的兜底：对触发器（优先内部的 .user-answer-text）派发一次完整的指针 + 鼠标点击。
DISPATCH_CLICK_JS = r"""
const trigger = arguments[0];
const target = trigger.querySelector('.user-answer-text') || trigger;
const r = target.getBoundingClientRect();
const base = {bubbles: true, cancelable: true, view: window, button: 0,
              clientX: r.left + r.width / 2, clientY: r.top + r.height / 2};
const P = window.PointerEvent || MouseEvent;
const pointer = {pointerId: 1, pointerType: 'mouse', isPrimary: true};
const fire = (Ctor, type, extra) => {
    const opts = Object.assign({}, base, extra);
    try { target.dispatchEvent(new Ctor(type, opts)); }
    catch (_) { target.dispatchEvent(new MouseEvent(type, opts)); }
};
fire(P, 'pointerdown', Object.assign({buttons: 1}, pointer));
fire(MouseEvent, 'mousedown', {buttons: 1});
fire(P, 'pointerup', Object.assign({buttons: 0}, pointer));
fire(MouseEvent, 'mouseup', {buttons: 0});
fire(MouseEvent, 'click', {buttons: 0});
return true;
"""

# 悬停触发型菜单（AntD <Dropdown trigger={['hover']}>）：模拟鼠标从窗口外移到触发器上。
# over 冒泡一次（React 的 onMouseEnter 由它合成），enter 从外到内逐层派发（原生 enter 不冒泡）。
DISPATCH_HOVER_JS = r"""
const trigger = arguments[0];
const target = trigger.querySelector('.user-answer-text') || trigger;
const r = target.getBoundingClientRect();
const base = {cancelable: true, view: window, relatedTarget: null,
              clientX: r.left + r.width / 2, clientY: r.top + r.height / 2};
const P = window.PointerEvent || MouseEvent;
const pointer = {pointerId: 1, pointerType: 'mouse', isPrimary: true};
const chain = [];
for (let n = target; n && n.nodeType === 1 && n !== document.body && chain.length < 4; n = n.parentElement) {
    chain.unshift(n);
}
const fire = (el, Ctor, type, extra) => {
    const opts = Object.assign({}, base, extra);
    try { el.dispatchEvent(new Ctor(type, opts)); }
    catch (_) { el.dispatchEvent(new MouseEvent(type, opts)); }
};
fire(target, P, 'pointerover', Object.assign({bubbles: true}, pointer));
chain.forEach((n) => fire(n, P, 'pointerenter', Object.assign({bubbles: false}, pointer)));
fire(target, MouseEvent, 'mouseover', {bubbles: true});
chain.forEach((n) => fire(n, MouseEvent, 'mouseenter', {bubbles: false}));
fire(target, MouseEvent, 'mousemove', {bubbles: true});
return true;
"""


# 打不开/选不中时的现场快照：wrapper、trigger 的类名与尺寸，页面上下拉相关节点的数量与前几个样本，
# 用来区分「根本没展开」和「展开了但选择器/透明度没对上」。
DROPDOWN_DIAGNOSE_JS = r"""
const wrapper = arguments[0], trigger = arguments[1];
const cls = (n) => String((typeof n.className === 'string' ? n.className : n.getAttribute('class')) || '').trim();
const brief = (n) => {
    if (!n || n.nodeType !== 1) return '无';
    const c = cls(n).split(/\s+/).filter(Boolean).slice(0, 3).join('.');
    const r = n.getBoundingClientRect();
    return n.tagName.toLowerCase() + (c ? '.' + c : '') + '(' + Math.round(r.width) + 'x' + Math.round(r.height) + ')';
};
const HIDDEN = /(^|\s)[\w-]*-hidden(\s|$)/;
const nodes = Array.from(document.querySelectorAll(
    '.ant-dropdown, .ant-dropdown-menu, .ant-select-dropdown, .ant-popover, [class*="dropdown"], .ant-dropdown-menu-item'
)).filter((n) => !n.matches('.ant-dropdown-trigger') && !n.closest('.scoop-select-wrapper'));
const shown = nodes.filter((n) => !HIDDEN.test(cls(n)) && !n.closest('[class*="-hidden"]'));
const sample = (n) => {
    const cs = getComputedStyle(n);
    const text = (n.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 20);
    return brief(n) + ' d=' + cs.display + ' v=' + cs.visibility + ' o=' + cs.opacity + " '" + text + "'";
};
const picked = (shown.length ? shown : nodes).slice(0, 3).map(sample);
return 'wrapper=' + brief(wrapper) + ' trigger=' + brief(trigger) + '；下拉相关节点 ' + nodes.length
    + ' 个（非 hidden ' + shown.length + ' 个）' + (picked.length ? '；样本: ' + picked.join(' | ') : '');
"""


def _rescue_transparent(driver, elements: List[Any]) -> List[Any]:
    """从 is_displayed() 为 False 的元素里找回「只是 opacity: 0」的那些；查不了时返回空列表。"""
    if driver is None or not elements:
        return []
    try:
        indices = driver.execute_script(OPACITY_ONLY_HIDDEN_JS, elements)
    except Exception:
        return []
    if not isinstance(indices, list):
        return []
    return [elements[i] for i in indices
            if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(elements)]


def _find_visible_dropdown_menus(driver) -> Optional[List[Any]]:
    """返回当前真正可见的下拉菜单；浏览器无法执行检测脚本时返回 None（与「没有菜单」区分）。"""
    try:
        menus = driver.execute_script(VISIBLE_DROPDOWN_MENUS_JS, VISIBLE_DROPDOWN_MENU_SELECTOR,
                                      DROPDOWN_OPTION_SELECTOR, DROPDOWN_STRICT_OPTION_SELECTOR)
    except Exception:
        return None
    if not isinstance(menus, list):
        return None
    visible, hidden = [], []
    for menu in menus:
        try:
            (visible if menu.is_displayed() else hidden).append(menu)
        except Exception:
            continue
    if not visible and hidden:
        # 检测脚本已排除隐藏/退场/零尺寸；Selenium 仍说不可见，多半是进场动画停在 opacity: 0。
        visible = _rescue_transparent(driver, hidden)
    return visible


def _resolve_dropdown_trigger(wrapper):
    """下拉空真正响应点击的元素：优先内部触发器，其次显示文字，最后才是外层容器本身。"""
    for selector in (DROPDOWN_INNER_TRIGGER_SELECTOR, '.user-answer-text'):
        try:
            found = wrapper.find_elements(By.CSS_SELECTOR, selector)
        except Exception:
            continue
        if isinstance(found, list) and found:
            return found[0]
    return wrapper


def _dismiss_open_dropdowns(driver, timeout: float = 0.6) -> bool:
    """关闭所有可见下拉菜单：先发 ESC，仍未关闭则点击页面空白处。返回是否已无可见菜单。"""
    menus = _find_visible_dropdown_menus(driver)
    if not menus:
        return True
    try:
        ActionChains(driver).send_keys(Keys.ESCAPE).perform()
    except Exception:
        pass
    time.sleep(DROPDOWN_POLL_SECONDS)
    menus = _find_visible_dropdown_menus(driver)
    if not menus:
        return True
    try:
        driver.execute_script(DISMISS_DROPDOWN_JS, menus)
    except Exception:
        pass
    deadline = time.monotonic() + timeout
    while True:
        menus = _find_visible_dropdown_menus(driver)
        if not menus:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(DROPDOWN_POLL_SECONDS)


def _wait_new_dropdown_menu(driver, trigger, before: List[Any],
                            timeout: Optional[float] = None):
    """等待点击后新出现的可见菜单；有多个时取离触发器最近的。超时返回 None；timeout=0 只查一次。"""
    if timeout is None:
        timeout = DROPDOWN_OPEN_WAIT_SECONDS
    deadline = time.monotonic() + timeout
    while True:
        menus = _find_visible_dropdown_menus(driver)
        if menus is None:
            return None
        fresh = [menu for menu in menus if menu not in before]
        if len(fresh) == 1:
            return fresh[0]
        if fresh:
            try:
                ordered = driver.execute_script(NEAREST_DROPDOWN_MENU_JS, trigger, fresh)
            except Exception:
                ordered = None
            return ordered[0] if isinstance(ordered, list) and ordered else fresh[0]
        if time.monotonic() >= deadline:
            return None
        time.sleep(DROPDOWN_POLL_SECONDS)


def _open_dropdown_for_trigger(driver, trigger, scroll_target=None):
    """打开 trigger 对应的下拉菜单并返回该菜单；打不开或无法检测时返回 None。

    依次尝试 trigger.click()、ActionChains 点击、JS 指针/鼠标点击、JS 悬停（hover 触发型菜单），
    任一策略弹出新菜单即停。换下一种方式前先确认菜单仍未出现，免得把动画慢、刚展开的菜单再点一次关掉。
    """
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
            scroll_target if scroll_target is not None else trigger)
    except Exception:
        pass
    time.sleep(DROPDOWN_POLL_SECONDS)
    _dismiss_open_dropdowns(driver)
    before = _find_visible_dropdown_menus(driver)
    if before is None:
        return None
    openers = (
        lambda: trigger.click(),
        lambda: ActionChains(driver).move_to_element(trigger).click().perform(),
        lambda: driver.execute_script(DISPATCH_CLICK_JS, trigger),
        lambda: driver.execute_script(DISPATCH_HOVER_JS, trigger),
    )
    for index, opener in enumerate(openers):
        if index:
            menu = _wait_new_dropdown_menu(driver, trigger, before, timeout=0)
            if menu is not None:
                return menu
        try:
            opener()
        except Exception:
            # 这种方式本身报错（如元素不可交互），不空等，直接换下一种。
            continue
        menu = _wait_new_dropdown_menu(driver, trigger, before)
        if menu is not None:
            return menu
        if _find_visible_dropdown_menus(driver) is None:
            return None
    return None


def _normalize_option_text(text: str) -> str:
    return re.sub(r'\s+', ' ', (text or '').replace('\u00a0', ' ')).strip().casefold()


def _visible_dropdown_options(menu, driver=None) -> List[Any]:
    """菜单里的可见选项；传入 driver 时，进场动画停在 opacity: 0 的选项也算可见。"""
    try:
        options = menu.find_elements(By.CSS_SELECTOR, DROPDOWN_OPTION_SELECTOR)
    except Exception:
        return []
    visible, hidden = [], []
    for option in options if isinstance(options, list) else []:
        try:
            if option in visible or option in hidden:
                continue
            (visible if option.is_displayed() else hidden).append(option)
        except Exception:
            continue
    if not visible and hidden:
        visible = _rescue_transparent(driver, hidden)
    return visible


def _dropdown_option_label(option) -> str:
    for getter in (lambda: option.text, lambda: option.get_attribute('title'),
                   lambda: option.get_attribute('textContent')):
        try:
            value = getter()
        except Exception:
            continue
        if isinstance(value, str) and value.strip():
            return re.sub(r'\s+', ' ', value.replace('\u00a0', ' ')).strip()
    return ''


_SELECTED_NEGATED_CLASS_RE = re.compile(
    r'(?:^|[\s_-])(?:unselected|deselected|unselect|not[\s_-]?selected|non[\s_-]?selected|'
    r'inactive|unchecked|selectable|noselect)(?:$|[\s_-])',
    re.I,
)
_SELECTED_STRICT_CLASS_RE = re.compile(
    r'(?:^|[\s_-])(?:selected|is[\s_-]?selected|checked|is[\s_-]?checked)(?:$|[\s_-])',
    re.I,
)
_SELECTED_ACTIVE_CLASS_RE = re.compile(
    r'(?:^|[\s_-])(?:active|is[\s_-]?active)(?:$|[\s_-])',
    re.I,
)
_SELECTED_SELE_TOKEN_RE = re.compile(r'(?:^|[\s_-])sele(?:$|[\s_-])', re.I)
_SELECTED_SELECT_TOKEN_RE = re.compile(r'(?:^|[\s_-])select(?:$|[\s_-])', re.I)
_SELECT_WIDGET_CLASS_RE = re.compile(
    r'(?:^|[\s_-])(?:ant|el|mui|rc|scoop|dropdown|wrapper|selector|menu|trigger|box|input|control|container|list)(?:$|[\s_-])',
    re.I,
)


def _is_selected_css_classes(classes: str, *, include_active: bool = False,
                             include_sele_token: bool = False,
                             include_select_token: bool = False) -> bool:
    """按 CSS 类名边界判断选项是否选中，避免把 unselected / selectable / not_selected 误判为已选。"""
    raw = str(classes or '').strip()
    if not raw:
        return False
    for token in raw.split():
        # 将 camelCase / CSS Module 哈希后缀拆分（如 strongItem_seleActive__abc -> strong item_sele active abc）
        parts = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', token).replace('__', ' ').lower()
        if _SELECTED_NEGATED_CLASS_RE.search(parts):
            continue
        if _SELECTED_STRICT_CLASS_RE.search(parts):
            return True
        if include_active and _SELECTED_ACTIVE_CLASS_RE.search(parts):
            return True
        if include_sele_token and _SELECTED_SELE_TOKEN_RE.search(parts):
            return True
        if (include_select_token or include_sele_token) \
                and _SELECTED_SELECT_TOKEN_RE.search(parts) \
                and not _SELECT_WIDGET_CLASS_RE.search(parts):
            semantic = token.split('__', 1)[0]
            semantic_parts = [
                p for p in re.split(r'[-_\s]+', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', semantic).lower()) if p
            ]
            if semantic_parts and semantic_parts[-1] == 'select':
                return True
    return False


def _is_element_visible(driver, elem) -> bool:
    """跨 Python WebElement 与浏览器布局判断元素是否可见，避免直接调 JS 专属 getClientRects。"""
    try:
        if not elem.is_displayed():
            return False
    except Exception:
        return False
    if driver is None:
        return True
    try:
        has_box = driver.execute_script(
            "const el = arguments[0];"
            "if (!el || !el.getClientRects) return true;"
            "if (!el.getClientRects().length) return false;"
            "const r = el.getBoundingClientRect();"
            "return (r.width > 0 || r.height > 0);",
            elem,
        )
        return True if has_box is None else bool(has_box)
    except Exception:
        return True


VOCAB_READ_ALOUD_SELECTOR = '.vocabulary-wrapper'

VOCAB_CARD_JS = r"""
return (function (root) {
  const scope = root || document;
  const wrapper = (scope.matches && scope.matches('.vocabulary-wrapper'))
      ? scope
      : (scope.querySelector('.vocabulary-wrapper') ||
         document.querySelector('.vocabulary-wrapper'));
  if (!wrapper) { return {}; }
  const slide = wrapper.querySelector('.swiper-slide-active') ||
                wrapper.querySelector('.swiper-vocabulary-slide');
  if (!slide) { return {}; }
  const txt = function (sel) {
    const n = slide.querySelector(sel);
    return n ? (n.innerText || n.textContent || '').trim() : '';
  };
  const audioNode = slide.querySelector('.soundWrap .question-audio audio, .soundWrap audio');
  const raw = audioNode
      ? (audioNode.getAttribute('src') || audioNode.getAttribute('title') || '')
      : '';
  let duration = 0;
  const dm = raw.match(/duration=([0-9.]+)/);
  if (dm) { duration = parseFloat(dm[1]); }
  let name = '';
  const nm = raw.match(/name=([^&]*)/);
  if (nm) { try { name = decodeURIComponent(nm[1]); } catch (e) { name = nm[1]; } }
  let index = 0, total = 0;
  const spans = wrapper.querySelectorAll('.progressBar .ratio span');
  if (spans.length >= 2) {
    index = parseInt((spans[0].innerText || spans[0].textContent || '').trim(), 10) || 0;
    total = parseInt((spans[1].innerText || spans[1].textContent || '')
        .replace(/[^0-9]/g, ''), 10) || 0;
  }
  const button = slide.querySelector('.ucomp-recorder .button-record, .button-record');
  const recordings = Array.from(slide.querySelectorAll('.practice-recorder audio'))
      .map(a => a.getAttribute('src') || '').filter(Boolean);
  return {
    word: txt('.vocWord .component-htmlview'),
    definition: txt('.explanations'),
    audio: raw,
    duration: duration,
    name: name,
    index: index,
    total: total,
    slideCount: wrapper.querySelectorAll('.swiper-slide:not(.swiper-slide-duplicate)').length,
    hasButton: !!button,
    recording: !!(button && button.querySelector('svg rect[fill="currentColor"]')),
    recordings: recordings
  };
})(arguments[0]);
"""

VOCAB_NEXT_JS = r"""
return (function (root, reset) {
  const scope = root || document;
  const wrapper = (scope.matches && scope.matches('.vocabulary-wrapper'))
      ? scope
      : (scope.querySelector('.vocabulary-wrapper') ||
         document.querySelector('.vocabulary-wrapper'));
  if (!wrapper) { return ''; }
  const sw = wrapper.querySelector('.swiper-container') ||
             wrapper.querySelector('[class*="swiper-container"]');
  const move = function (inst) {
    const method = reset ? 'slideTo' : 'slideNext';
    if (!inst || typeof inst[method] !== 'function') { return false; }
    if (reset) { inst.slideTo(0, 0); } else { inst.slideNext(0); }
    return true;
  };
  if (sw && move(sw.swiper)) {
    return 'swiper';
  }
  const btn = !reset && wrapper.querySelector(
      '.swiper-button-next, .action.next, [class*="vocNext"], [class*="next-btn"], [class*="nextBtn"]');
  if (btn) { btn.click(); return 'button'; }
  for (const key of ['vocSwiper', 'swiper', 'mySwiper']) {
    const inst = window[key];
    if (move(inst)) {
      return 'window.' + key;
    }
  }
  return '';
})(arguments[0], arguments[1]);
"""

RECORD_BUTTON_SELECTOR = '.record-icon.button-record'

RECORD_BUTTON_FALLBACKS = (
    '.button-record',
    '.oral-record-btn',
    '.record-btn',
    '.record-button',
    '[class*="record"][class*="btn"]',
)


def record_button_selectors() -> Tuple[str, ...]:
    return (RECORD_BUTTON_SELECTOR,) + RECORD_BUTTON_FALLBACKS


SKIP_ASR_TITLE_KEYWORDS = ('skill', '技能')

ANSWER_WIDGET_SELECTORS = (
    '.question-common-abs-choice',
    '.option-wrapper .option',
    '.option-wrap',
    '.banked-options',
    '.fe-scoop',
    '.question-common-abs-scoop',
    '.comp-abs-input input',
    '.question-inputbox',
    '.question-common-abs-reply',
    '.question-common-abs-textmatch .input-wrapper',
    '.record-icon.button-record',
    '.button-record',
    '.blank-item',
    '[class*="cloze"]',
    '[class*="fill-blank"]',
    'input[type="text"]',
    'input[type="radio"]',
    'input[type="checkbox"]',
    'textarea',
    'select',
    '[contenteditable="true"]',
)


def find_record_buttons(driver, scope=None) -> List[Any]:
    root = driver if scope is None else scope
    for selector in record_button_selectors():
        try:
            buttons = root.find_elements(By.CSS_SELECTOR, selector)
        except Exception:
            continue
        if not isinstance(buttons, (list, tuple)):
            continue
        usable = []
        for button in buttons:
            try:
                if not button.is_displayed():
                    continue
                size = button.size or {}
                if (size.get('width') or 0) > 180 or (size.get('height') or 0) > 180:
                    continue
            except Exception:
                continue
            usable.append(button)
        if usable:
            return usable
    return []


VOCAB_PAIRS_JS = r"""
return (function () {
  const out = [];
  const seen = new Set();
  const CJK = /[\u4e00-\u9fa5]/;
  const push = function (en, zh) {
    en = (en || '').replace(/\s+/g, ' ').trim().replace(/^[\s"'“”]+|[\s"'“”]+$/g, '');
    zh = (zh || '').replace(/\s+/g, ' ').trim();
    if (!en || !zh) { return; }
    if (!/[A-Za-z]{2}/.test(en) || CJK.test(en)) { return; }
    if (!CJK.test(zh)) { return; }
    if (en.length > 80 || zh.length > 40) { return; }
    const key = en.toLowerCase() + '|' + zh;
    if (seen.has(key)) { return; }
    seen.add(key);
    out.push({ en: en, zh: zh });
  };
  const decodeName = function (raw) {
    const match = raw.match(/name=([^&]*)/);
    if (!match) { return ''; }
    try { return decodeURIComponent(match[1]); } catch (e) { return match[1]; }
  };
  const rowText = function (row) {
    const lines = (row.innerText || '').split('\n').map(function (s) { return s.trim(); })
      .filter(function (s) { return s.length > 0; });
    let en = '', zh = '';
    for (const line of lines) {
      if (!zh && CJK.test(line)) { zh = line; continue; }
      if (!en && /[A-Za-z]{2}/.test(line) && !CJK.test(line) && line.length <= 80) { en = line; }
    }
    return { en: en, zh: zh };
  };
  const wrapRows = Array.from(document.querySelectorAll('.record-button-wrap'));
  for (const wrap of wrapRows) {
    const row = wrap.closest('.oral-study-sentence') || wrap.closest('.record-button-group') ||
      wrap.parentElement;
    if (!row) { continue; }
    const text = rowText(row);
    const audio = wrap.querySelector('audio');
    const fromAudio = audio ? decodeName(audio.getAttribute('src') || '') : '';
    push(fromAudio || text.en, text.zh);
  }

  const listRows = Array.from(document.querySelectorAll(
    '.vocabulary-list li, .word-list li, .vocab-list li, .vocabulary-item, .word-item'));
  for (const row of listRows) {
    const text = rowText(row);
    push(text.en, text.zh);
  }
  return out;
})();
"""


RECORD_MIC_JS = r"""
const done = arguments[arguments.length - 1];
const b64 = arguments[0] || '';
const pad = (typeof arguments[1] === 'number') ? arguments[1] : 0.8;
const maxDur = (typeof arguments[2] === 'number') ? arguments[2] : 0;
(async () => {
  const api = window.__ucRec;
  if (!api) { done({ ok: false, err: 'bootstrap missing' }); return; }
  api.pad = pad;
  api.maxDur = maxDur;
  if (!b64) { done({ ok: true, dur: api.dur, srcDur: api.srcDur, pad: pad, reused: true }); return; }
  const ctx = api.ctxOf();
  const raw = atob(b64);
  const u8 = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) u8[i] = raw.charCodeAt(i);
  const buf = await ctx.decodeAudioData(u8.buffer);
  api.buf = buf;
  api.srcDur = buf.duration;
  const usable = maxDur > 0 ? Math.min(buf.duration, maxDur) : buf.duration;
  api.dur = usable + pad;
  done({ ok: true, dur: api.dur, srcDur: api.srcDur, sr: buf.sampleRate, pad: pad, maxDur: maxDur });
})().catch((e) => done({ ok: false, err: String(e) }));
"""

RECORD_ITEMS_JS = r"""
const root = arguments[0] || document;
const tidy = function (value) {
  let text = (value || '');
  for (const mark of ['(w)', '(W)', '(s)', '(S)']) {
    text = text.split(mark).join(' ');
  }
  return text.split(' ').filter(function (part) { return part.length > 0; })
    .join(' ').trim();
};
const oneLine = function (value) {
  const parts = (value || '').split(String.fromCharCode(10));
  const out = [];
  for (const part of parts) {
    const clean = tidy(part);
    if (clean) { out.push(clean); }
  }
  return out.join(' ');
};
const audioOf = function (scope) {
  if (!scope) { return null; }
  let nodes = [];
  try { nodes = Array.from(scope.querySelectorAll('audio')); } catch (e) { nodes = []; }
  const usable = nodes.filter(function (audio) {
    if (audio.closest('.audio-replay')) { return false; }
    const src = audio.getAttribute('src') || audio.getAttribute('data-src') ||
      audio.getAttribute('title') || '';
    return src.indexOf('http') === 0 || src.indexOf('data:') === 0;
  });
  const origin = usable.find(function (audio) {
    return !!audio.closest('.question-audio');
  });
  return origin || usable[0] || null;
};
return Array.from(arguments[1]).map(function (button) {
  const wrap = button.closest('.record-button-wrap');
  const paragraph = button.closest('.oral-paragraph-container');
  const group = button.closest('.record-button-group');


  const oralBox = button.closest('.oral-personal-state-wrapper');
  const row = button.closest('.oral-study-sentence') || paragraph || root;
  let audio = null;
  for (const scope of [paragraph, group, row]) {
    audio = audioOf(scope);
    if (audio) { break; }
  }
  if (!audio) { audio = audioOf(wrap); }
  const song = (group && group.querySelector('.question-audio.audio-origin')) ||
    (row && row.querySelector('.question-audio.audio-origin'));
  const raw = audio
    ? (audio.getAttribute('src') || audio.getAttribute('data-src') ||
       audio.getAttribute('title') || '')
    : (song ? (song.getAttribute('title') || '') : '');
  let passage = null;
  for (const scope of [paragraph, row]) {
    if (!scope) { continue; }
    passage = scope.querySelector('.sentence-html-container') ||
      scope.querySelector('.oral-personal-state-sentence-container');
    if (passage) { break; }
  }
  const text = passage ? oneLine(passage.innerText || passage.textContent || '') : '';

  const promptBox = oralBox ? oralBox.querySelector('.oral-personal-state-oral-container') : null;
  const promptText = promptBox
    ? oneLine(promptBox.innerText || promptBox.textContent || '') : '';
  let lines = [];
  if (row) {
    lines = (row.innerText || '').split(String.fromCharCode(10))
      .map(function (part) { return tidy(part); })

      .filter(function (part) {
        return part.length > 0 && !/^\d{1,2}:\d{2}$/.test(part) &&
          part.indexOf('点击按钮') === -1 && part.indexOf('结束录音') === -1;
      });
  }
  const rows = Array.from(document.querySelectorAll('.oral-study-sentence'));
  return {
    raw: raw,
    name: text || promptText || (lines.length ? lines[0] : ''),
    text: text,

    prompt: promptText,
    lines: lines.slice(0, 4),
    src: song ? (song.getAttribute('title') || '') : '',
    rowIndex: rows.indexOf(row)
  };
});
"""

RECORD_ROW_STATE_JS = r"""
return (function (root, idx, selectors) {
  const blank = { text: '', score: null, stop: false, wave: '', recorded: false,
                  htmlLen: 0, blob: 0, uploaded: 0 };
  if (!root) { return blank; }
  const sel = (selectors && selectors.length) ? selectors.join(',') : '.record-icon.button-record';
  let rows;
  try {
    rows = (root.matches && root.matches('.oral-study-sentence'))
      ? [root]
      : Array.from(root.querySelectorAll('.oral-study-sentence'));
  } catch (e) { rows = []; }
  if (!rows.length) {
    try {
      rows = (root.matches && root.matches('.question-common-abs-reply > .item'))
        ? [root]
        : Array.from(root.querySelectorAll('.question-video-dub-pc .question-common-abs-reply > .item'));
    } catch (e) { rows = []; }
  }
  if (!rows.length) {
    try { rows = Array.from(root.querySelectorAll('.record-button-group')); } catch (e) { rows = []; }
  }
  if (!rows.length) { rows = [root]; }
  const row = rows[idx] || rows[0];
  if (!row) { return blank; }



  let scope = row;
  const outer = row.closest('.oral-paragraph-container, .p-oral-personal-state');
  if (outer && !row.querySelector('.score_layout') &&
      outer.querySelectorAll(sel).length === 1) {
    scope = outer;
  }
  const node = row.querySelector('.score_layout') ||
    (row.matches && row.matches('.item') ? row.querySelector('.score') : null) ||
    scope.querySelector('.score_layout');
  const text = node ? ((node.innerText || node.textContent || '').trim()) : '';
  const match = text.match(/(\d{1,3})/);
  const icon = row.querySelector(sel);

  const stop = !!(icon && icon.querySelector('svg rect[fill="currentColor"]'));
  const waveNode = scope.querySelector('.audio-control-box.audio-control-wave');


  const audios = Array.from(scope.querySelectorAll('audio')).filter(function (a) {
    if (a.closest('.paragraphPlayerContainer')) { return false; }
    if (a.closest('.record-button-wrap') && !a.closest('.audio-replay')) { return false; }
    return ((a.getAttribute('src') || '').length > 0);
  });
  const blob = audios.filter(function (a) {
    const src = a.getAttribute('src') || '';
    return src.indexOf('blob:') === 0 || src.indexOf('data:') === 0;
  }).length;
  const uploaded = audios.length - blob;
  return {
    text: text,
    score: match ? parseInt(match[1], 10) : null,
    stop: stop,
    wave: waveNode ? waveNode.className : '',
    recorded: (blob + uploaded) > 0,
    htmlLen: (scope.innerHTML || '').length,
    blob: blob,
    uploaded: uploaded
  };
})(arguments[0], arguments[1], arguments[2]);
"""
ORAL_ALOUD_STATE_JS = r"""
const score = document.querySelector('.score_layout');
const btn = document.querySelector('.p-oral-aloud-button');
const timer = document.querySelector('.count-down-time');
const text = score ? (score.innerText || '').replace(/[^0-9.]/g, '') : '';
return {
    score: text,
    btn: btn ? (btn.innerText || '').replace(/\s+/g, ' ').trim() : '',
    timer: timer ? (timer.innerText || '').trim() : '',
    recording: !!document.querySelector('[class*="record-sentence-container"]'),
    done: !!document.querySelector('.p-oral-aloud [class*="luyin"], .p-oral-aloud [class*="huifang"]')
};
"""


RECORD_STATE_JS = r"""
return (function () {

  const rows = Array.from(document.querySelectorAll('.oral-study-sentence, .record-button-group'));
  const pick = (row) => {
    const score = row.querySelector('.score_layout');
    const wave = row.querySelector('.audio-control-box.audio-control-wave');
    return {
      score: score ? (score.innerText || score.textContent || '').trim() : '',
      wave: wave ? (wave.className || '') : '',
      text: (row.innerText || '').trim().slice(0, 80).replace(/\s+/g, ' '),
    };
  };
  return {
    rows: rows.map(pick),
    buttons: document.querySelectorAll('.record-icon.button-record').length,
    calls: (window.__ucRec && window.__ucRec.calls) || 0,
  };
})();
"""


PAGE_SCORE_JS = r"""
    const clean = t => (t || '').replace(/\s+/g, ' ').trim();
    const visible = e => {
        if (!e || !e.getClientRects().length) return false;
        const view = (e.ownerDocument && e.ownerDocument.defaultView) || window;
        const style = view.getComputedStyle ? view.getComputedStyle(e) : null;
        return !style || (style.visibility !== 'hidden' && style.visibility !== 'collapse');
    };
    // 目录、顶栏、面包屑里会出现其他任务的分数，一律不读
    const ignoreSel = 'nav, header, script, style, [class*="slider-menu"], [class*="pc-menu"], '
                    + '[class*="break-crumb"], [class*="breadcrumb"], [class*="pc-header"]';
    const boxSel = '[class*="course-page-tip"], [class*="score"], [class*="grade"], [class*="result"], '
                 + 'footer, [class*="footer"], [class*="bottom"]';
    const collectText = root => {
        const texts = [];
        const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            const parent = node.parentElement;
            if (!parent || !visible(parent) || parent.closest(ignoreSel)) continue;
            const t = (node.nodeValue || '').trim();
            if (t) texts.push(t);
        }
        return clean(texts.join(' '));
    };
    const validScore = raw => {
        const v = parseFloat(raw);
        return Number.isFinite(v) && v >= 0 && v <= 100 ? v : null;
    };
    // 带标签的分数：数字后接「分」时排除「分钟 / 部分 / 分类…」，不接「分」时排除题数、次数、字数等
    const CN_LABEL = /(?:最终得分|本次得分|历史最高分|当前最高分|最高得分|最高分|当前得分|上次得分|首次得分|最新得分|我的得分|系统评分|AI\s*评分|智能评分|得分|成绩|分数|评分|已得)(?:\s*[（(][^）)]{0,12}[）)])?\s*(?:[:：]|为|是)?\s*(\d{1,3}(?:\.\d+)?)(?:\s*(?:[/／]\s*100(?:\.0+)?)?\s*分(?![钟类析别布享组段步点项支散配辨解量数之号隔区级层成以制])|(?![\d.]|\s*(?:分钟|小时|秒|题|道|次|个|字|词|页|年|月|日|%|％)))/g;
    const EN_BOX = /(?<![A-Za-z])(?:(?:final|best|highest|current|my|total)\s+)?(?:score|grade)\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)(?:\s*[/／]\s*100(?:\.0+)?)?(?![\d.]|\s*(?:mins?|minutes?|words?|questions?|items?|%))/gi;
    // 正文里的英文要求带冒号或 /100，避免把文章里的 a score of 10 当分数
    const EN_BODY = /(?<![A-Za-z])(?:(?:final|best|highest|current|my)\s+)?(?:score|grade)\s*(?:[:：]\s*(\d{1,3}(?:\.\d+)?)|(\d{1,3}(?:\.\d+)?)\s*[/／]\s*100(?:\.0+)?)(?![\d.])/gi;
    // X/100 只取分子
    const FRACTION = /(?<![\d./／])(\d{1,3}(?:\.\d+)?)\s*[/／]\s*100(?:\.0+)?(?:\s*分)?(?![\d.])/g;
    const TOTAL = /(?<!满)总分\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)(?![\d.]|\s*[/／])/g;
    // 孤立的「X 分」：前面紧挨分母斜杠或「满分 / 每题 / 共…」说明文字的不算
    const LOOSE = /(?<![\d./／]\s*)(\d{1,3}(?:\.\d+)?)\s*分(?![钟类析别布享组段步点项支散配辨解量数之号隔区级层成以制])/g;
    const ruleNear = (text, m) => /(?:满分|总分|共|每题|每空|小题|单题|及格|低于|高于|不少于|超过|达到|至少|最多)\s*$/
        .test(text.slice(Math.max(0, m.index - 6), m.index));
    const firstScore = (text, re, skip) => {
        for (const m of text.matchAll(re)) {
            if (skip && skip(text, m)) continue;
            const v = validScore(m[1] !== undefined ? m[1] : m[2]);
            if (v !== null) return v;
        }
        return null;
    };
    const extract = doc => {
        if (!doc || !doc.body) return null;
        // 第 1 层：成绩提示区、底栏等高置信度容器（过大的容器不算提示区）
        const boxes = [...doc.querySelectorAll(boxSel)]
            .filter(el => (el.textContent || '').length <= 600 && visible(el) && !el.closest(ignoreSel))
            .slice(0, 80).map(collectText).filter(Boolean);
        for (const re of [CN_LABEL, EN_BOX, FRACTION]) {
            for (const text of boxes) {
                const v = firstScore(text, re);
                if (v !== null) return v;
            }
        }
        for (const text of boxes) {
            const v = firstScore(text, LOOSE, ruleNear);
            if (v !== null) return v;
        }
        // 第 2 层：全页可见正文
        const body = collectText(doc.body);
        for (const [re, skip] of [[CN_LABEL], [EN_BODY], [TOTAL], [LOOSE, ruleNear]]) {
            const v = firstScore(body, re, skip);
            if (v !== null) return v;
        }
        // 第 3 层：口语题 .score_layout
        const scores = [];
        for (const el of doc.querySelectorAll('.score_layout')) {
            if (!visible(el)) continue;
            const hit = clean(el.innerText).match(/(\d{1,3}(?:\.\d+)?)/);
            if (hit) scores.push(parseFloat(hit[1]));
        }
        if (!scores.length) return null;
        if (scores.length === 1) return scores[0];
        return Math.round(scores.reduce((a, b) => a + b, 0) / scores.length * 10) / 10;
    };
    // 第 4 层：顶层没有时再看可见的同源 iframe（最多两层）
    const scan = (doc, depth) => {
        const hit = extract(doc);
        if (hit !== null || depth >= 2 || !doc) return hit;
        for (const frame of doc.querySelectorAll('iframe')) {
            if (!visible(frame)) continue;
            try {
                const v = scan(frame.contentDocument, depth + 1);
                if (v !== null) return v;
            } catch (_) {}
        }
        return null;
    };
    return scan(document, 0);
"""


PAGE_SCORE_DIAGNOSE_JS = r"""
    const clean = t => (t || '').replace(/\s+/g, ' ').trim();
    const short = (t, n) => { t = clean(t); return t.length > n ? t.slice(0, n) + '…' : t; };
    const visible = e => {
        if (!e || !e.getClientRects().length) return false;
        const style = window.getComputedStyle ? window.getComputedStyle(e) : null;
        return !style || (style.visibility !== 'hidden' && style.visibility !== 'collapse');
    };
    const ignoreSel = 'nav, header, script, style, [class*="slider-menu"], [class*="pc-menu"], '
                    + '[class*="break-crumb"], [class*="breadcrumb"], [class*="pc-header"]';
    const tagOf = el => {
        const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).slice(0, 2).join('.') : '';
        return el.tagName.toLowerCase() + (cls ? '.' + cls : '');
    };
    const hint = /\d|得分|最高|成绩|分数|评分|作答详情|score|grade|分/i;
    const tips = [];
    for (const el of document.querySelectorAll('[class*="course-page-tip"], [class*="score"], [class*="grade"], '
                                               + '[class*="result"], footer, [class*="footer"]')) {
        if (tips.length >= 6) break;
        if (!visible(el)) continue;
        const t = short(el.innerText || el.textContent, 80);
        if (t) tips.push(tagOf(el) + (el.closest(ignoreSel) ? '[忽略区]' : '') + ':"' + t + '"');
    }
    // 左下角短文本：故意不排除 ignoreSel，只标注 ignored，方便判断分数是不是挂在目录/顶栏里
    const W = window.innerWidth || 1, H = window.innerHeight || 1;
    const seen = new Set();
    const candidates = [];
    for (const el of document.body ? document.body.querySelectorAll('*') : []) {
        if (candidates.length >= 40) break;
        if (/^(script|style|noscript|svg|path|iframe)$/i.test(el.tagName)) continue;
        const own = [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.nodeValue).join(' ');
        if (!clean(own)) continue;
        const text = clean(el.innerText || el.textContent);
        if (!text || text.length > 80 || !hint.test(text) || seen.has(text)) continue;
        const rect = el.getBoundingClientRect();
        if (!(rect.width > 0 && rect.height > 0 && rect.left < W * 0.55 && rect.bottom > H * 0.55)) continue;
        if (!visible(el)) continue;
        seen.add(text);
        candidates.push({tag: tagOf(el), ignored: !!el.closest(ignoreSel), inView: rect.top < H,
                         x: Math.round(rect.left / W * 100), y: Math.round(rect.bottom / H * 100), text: text});
    }
    candidates.sort((a, b) => Number(b.inView) - Number(a.inView));
    const bottomLeft = candidates.slice(0, 10);
    const frames = [...document.querySelectorAll('iframe')];
    let readableIframes = 0;
    const iframeScoreSnippets = [];
    for (const frame of frames) {
        try {
            const doc = frame.contentDocument;
            if (!doc || !doc.body) continue;
            readableIframes += 1;
            const text = clean(doc.body.innerText || doc.body.textContent);
            const re = /[^。；;]{0,30}(?:得分|最高分|成绩|分数|评分|score|grade|\d+\s*分|\d+\s*[/／]\s*100)[^。；;]{0,30}/gi;
            for (const m of text.matchAll(re)) {
                if (iframeScoreSnippets.length >= 3) break;
                iframeScoreSnippets.push(short(m[0], 80));
            }
        } catch (_) {}
    }
    const texts = [];
    if (document.body) {
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            const parent = node.parentElement;
            if (!parent || !visible(parent) || parent.closest(ignoreSel)) continue;
            const t = (node.nodeValue || '').trim();
            if (t) texts.push(t);
        }
    }
    const body = clean(texts.join(' '));
    return {
        url: location.href,
        readyState: document.readyState || '',
        spinning: [...document.querySelectorAll('.ant-spin-spinning, [aria-busy="true"]')].some(visible),
        iframes: frames.length,
        readableIframes: readableIframes,
        iframeScoreSnippets: iframeScoreSnippets,
        tips: tips,
        bottomLeft: bottomLeft,
        bodyTail: body.slice(-140),
    };
"""
