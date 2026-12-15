"""新版课程（ucontent / iPublish）播放器 iframe 定位与上下文：PublishPlayer、iframe 嵌套深度状态、PublishFrameContext、PublishTaskScope。

拆分第 3 步（3B）从 UnipusAI_Helper.py 原样搬入。iframe 深度状态（_PUBLISH_IFRAME_DEPTHS 等）只在本模块里保存，
其他模块一律通过 _get_publish_iframe_depth / _set_publish_iframe_depth 读写，保证整个程序只有一份。
"""
import re
import time
import weakref
from dataclasses import dataclass
from typing import List, Dict, Any

from selenium.webdriver.common.by import By

from unipus_helper.text_rules import _COMPACT_REDO_LABELS, _is_redo_label

# 下面的方法会调用 AISolver._is_fatal_driver_error / _is_window_closed_error。AISolver 所在的
# unipus_helper.solver 会 import 本模块，这里不能反过来在顶层 import 它（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class PublishPlayer:

    FRAME_CSS = (
        'iframe#ipublish-pc-book-easy-iframe',
        'iframe[id*="ipublish"][id*="iframe"]',
        'iframe[src*="ipub.unipus.cn"]',
    )
    SHELL_HOST_HINT = 'ucontent.unipus.cn'
    SHELL_PATH_HINT = 'publishpc_default'

    GROUP_CSS = '[data-ipublish-question-group-type]'
    QUESTION_CSS = '[data-question-id]'
    SUBMIT_CSS = '[data-ipublish-event-type="question-submit"]'

    SUBMITTED_KEYWORDS = ('重新作答', '已提交', '查看答案', '已批改')

    @staticmethod
    def reset(driver) -> None:
        _set_publish_iframe_depth(driver, 0)
        try:
            driver.switch_to.default_content()
        except Exception:
            pass

    @classmethod
    def find_frame(cls, driver):
        cls.reset(driver)
        for css in cls.FRAME_CSS:
            try:
                frames = driver.find_elements(By.CSS_SELECTOR, css)
            except Exception:
                continue
            if frames:
                return frames[0]
        return None

    @classmethod
    def has_content_frame(cls, driver) -> bool:
        return cls.find_frame(driver) is not None

    @classmethod
    def is_publish_page(cls, driver) -> bool:
        try:
            url = driver.current_url or ''
        except Exception:
            url = ''
        if cls.SHELL_HOST_HINT in url and cls.SHELL_PATH_HINT in url:
            return True

        frame = cls.find_frame(driver)
        if frame is None:
            return False
        try:
            driver.switch_to.frame(frame)
            try:
                return bool(driver.find_elements(By.CSS_SELECTOR, cls.GROUP_CSS)
                            or driver.find_elements(By.CSS_SELECTOR, cls.SUBMIT_CSS))
            finally:
                cls.reset(driver)
        except Exception:
            cls.reset(driver)
            return False

    @staticmethod
    def button_text(element) -> str:
        text = ''
        try:
            text = element.text or ''
        except Exception:
            text = ''
        if not text:
            try:
                text = element.get_attribute('innerText') or ''
            except Exception:
                text = ''
        if not text:
            try:
                text = element.get_attribute('textContent') or ''
            except Exception:
                text = ''
        if not text:
            try:
                text = element.get_attribute('aria-label') or element.get_attribute('value') or ''
            except Exception:
                text = ''
        return re.sub(r'\s+', '', text)

    @classmethod
    def button_is_submitted(cls, button) -> bool:
        text = cls.button_text(button)
        return (_is_redo_label(text) or text.casefold() in _COMPACT_REDO_LABELS
                or any(keyword in text for keyword in cls.SUBMITTED_KEYWORDS))


_PUBLISH_IFRAME_DEPTHS: "weakref.WeakKeyDictionary[Any, int]" = weakref.WeakKeyDictionary()
_PUBLISH_IFRAME_DEPTH_FALLBACK: Dict[int, int] = {}


def _get_publish_iframe_depth(driver: Any) -> int:
    if driver is None:
        return 0
    try:
        return int(_PUBLISH_IFRAME_DEPTHS.get(driver, 0))
    except TypeError:
        return int(_PUBLISH_IFRAME_DEPTH_FALLBACK.get(id(driver), 0))


def _set_publish_iframe_depth(driver: Any, value: int) -> None:
    if driver is None:
        return
    depth = max(0, int(value))
    try:
        if depth == 0:
            _PUBLISH_IFRAME_DEPTHS.pop(driver, None)
        else:
            _PUBLISH_IFRAME_DEPTHS[driver] = depth
    except TypeError:
        if depth == 0:
            _PUBLISH_IFRAME_DEPTH_FALLBACK.pop(id(driver), None)
        else:
            _PUBLISH_IFRAME_DEPTH_FALLBACK[id(driver)] = depth


class PublishFrameContext:
    """新版播放器 iframe 上下文（按 driver 隔离嵌套深度，避免内层退出把外层切回顶层文档）。"""

    def __init__(self, driver):
        self.driver = driver
        self.entered = False
        self._nested = False

    @staticmethod
    def _currently_in_iframe(driver) -> bool:
        if driver is None:
            return False
        try:
            return driver.execute_script("return window !== window.top;") is True
        except Exception:
            return False

    def __enter__(self):
        depth = _get_publish_iframe_depth(self.driver)
        if depth > 0 and self._currently_in_iframe(self.driver):
            _set_publish_iframe_depth(self.driver, depth + 1)
            self._nested = True
            self.entered = True
            return self
        _set_publish_iframe_depth(self.driver, 0)
        self.entered = self.enter()
        return self

    def __exit__(self, exc_type, exc, traceback):
        depth = _get_publish_iframe_depth(self.driver)
        if self._nested:
            _set_publish_iframe_depth(self.driver, max(0, depth - 1))
            return False
        if exc is not None and AISolver._is_fatal_driver_error(exc) and not AISolver._is_window_closed_error(exc):
            _set_publish_iframe_depth(self.driver, 0)
            return False
        if self.entered:
            new_depth = max(0, depth - 1)
            _set_publish_iframe_depth(self.driver, new_depth)
            if new_depth == 0:
                PublishPlayer.reset(self.driver)
        elif depth == 0:
            PublishPlayer.reset(self.driver)
        return False

    def enter(self) -> bool:
        if self._currently_in_iframe(self.driver):
            self.entered = True
            _set_publish_iframe_depth(self.driver, max(1, _get_publish_iframe_depth(self.driver)))
            return True
        for _ in range(3):
            frame = PublishPlayer.find_frame(self.driver)
            if frame is None:
                return False
            try:
                self.driver.switch_to.frame(frame)
                self.entered = True
                _set_publish_iframe_depth(self.driver, max(1, _get_publish_iframe_depth(self.driver)))
                return True
            except Exception:
                time.sleep(0.5)
        return False


@dataclass(frozen=True)
class PublishTaskScope:

    document_url: str
    start_anchor: str = ''
    end_anchor: str = ''
    title: str = ''
    block_only: bool = False

    @classmethod
    def capture_visible(cls, driver):
        state = driver.execute_script("""
            const selector = '[data-lexical-node-type="question-block"]';
            const blocks = [...document.querySelectorAll(selector + ', [data-ipublish-question-group-type]')]
                .filter(el => el.matches(selector) || !el.closest(selector));
            const candidates = blocks.map(el => {
                const r = el.getBoundingClientRect();
                let top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom);
                let left = Math.max(0, r.left), right = Math.min(innerWidth, r.right);
                for (let p = el.parentElement; p; p = p.parentElement) {
                    const style = getComputedStyle(p), box = p.getBoundingClientRect();
                    if (/auto|scroll|hidden|clip/.test(style.overflowY)) {
                        top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom);
                    }
                    if (/auto|scroll|hidden|clip/.test(style.overflowX)) {
                        left = Math.max(left, box.left); right = Math.min(right, box.right);
                    }
                }
                const anchor = el.dataset.lexicalNodeAnchor || el.id;
                const visible = el.getClientRects().length && right > left && bottom > top;
                return {el, anchor, height: visible ? bottom - top : 0};
            }).filter(item => item.anchor && item.height > 0)
              .sort((a, b) => b.height - a.height);
            if (!candidates.length) return {error: '当前视口没有题目，请先滚动到需要处理的题块'};
            const {el, anchor} = candidates[0];
            const root = el.closest('.editor-content') || document.body;
            const headings = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6')].filter(head =>
                !head.closest('[data-ipublish-question-group-type]') &&
                (head.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
            const heading = headings[headings.length - 1];
            return {document_url: location.href.split('#')[0], start_anchor: anchor,
                    title: heading ? (heading.innerText || heading.textContent || '').trim() : '当前题块',
                    block_only: true};
        """)
        if not state or state.get('error'):
            raise ValueError((state or {}).get('error', '无法定位当前可见题块'))
        return cls(**state)

    @classmethod
    def capture(cls, driver, anchor: str = ''):
        state = driver.execute_script("""
            const anchor = arguments[0] || decodeURIComponent(location.hash.slice(1));
            const url = location.href.split('#')[0];
            const find = id => document.getElementById(id) ||
                [...document.querySelectorAll('[data-lexical-node-anchor]')]
                    .find(el => el.dataset.lexicalNodeAnchor === id);
            if (!anchor) {
                if (document.querySelector('[data-lexical-node-type="heading"], [data-marker-id*="#"]'))
                    return {error: '没有当前任务锚点'};
                return {document_url: url};
            }
            const start = find(anchor);
            if (!start) return {error: '找不到当前任务正文锚点: ' + anchor};
            const title = (start.innerText || start.textContent || '').trim();
            if (!/^H[1-6]$/.test(start.tagName)) {
                if (start.matches('[data-lexical-node-type="question-block"], ' +
                                  '[data-ipublish-question-group-type]'))
                    return {document_url: url, start_anchor: anchor, title, block_only: true};
                return {error: '当前任务锚点不是可识别的章节标题或题块'};
            }
            const root = start.closest('.editor-content') || document.body;
            const rank = Number(start.tagName.slice(1));
            const end = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6')].find(el =>
                !el.closest('[data-ipublish-question-group-type]') &&
                Number(el.tagName.slice(1)) <= rank &&
                (start.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
            const endAnchor = end && (end.dataset.lexicalNodeAnchor || end.id);
            if (end && !endAnchor) return {error: '下一任务标题缺少定位锚点'};
            return {document_url: url, start_anchor: anchor, end_anchor: endAnchor || '', title};
        """, anchor)
        if not state or state.get('error'):
            raise ValueError((state or {}).get('error', '无法读取当前任务范围'))
        return cls(**state)

    DIAG_TOP_JS = r"""
        const brief = src => { try { const u = new URL(src, location.href);
            return u.host + u.pathname.replace(/^(.{0,60}).*$/, '$1') + (u.hash ? '#' + u.hash.slice(1, 20) : ''); }
            catch (e) { return String(src || '').slice(0, 60); } };
        const frames = [...document.querySelectorAll('iframe')].map(f => {
            const r = f.getBoundingClientRect();
            return (f.id || '-') + '@' + brief(f.getAttribute('src') || '') + ' ' + Math.round(r.width) + 'x' + Math.round(r.height);
        });
        const modal = [...document.querySelectorAll('[role="dialog"], [class*="modal"], [class*="dialog"]')]
            .some(el => el.getBoundingClientRect().width > 0 && (el.innerText || '').includes('单元学习规则'));
        return {ready: document.readyState, frames, modal};
    """

    DIAG_FRAME_JS = r"""
        const [anchor, title] = arguments;
        const norm = text => (text || '').replace(/\s+/g, ' ').trim().toLowerCase();
        const heads = [...document.querySelectorAll('h1,h2,h3,h4,h5,h6')]
            .filter(el => !el.closest('[data-ipublish-question-group-type]'));
        const same = heads.filter(el => norm(el.innerText || el.textContent) === norm(title));
        return {path: location.pathname.slice(-40), ready: document.readyState,
                anchors: document.querySelectorAll('[data-lexical-node-anchor]').length,
                heads: heads.length, groups: document.querySelectorAll('[data-ipublish-question-group-type]').length,
                byId: !!(anchor && document.getElementById(anchor)),
                titleHits: same.map(el => el.tagName + ':' + (el.dataset.lexicalNodeAnchor || el.id || '-')).slice(0, 4),
                firstHeads: heads.slice(0, 6).map(el => norm(el.innerText || el.textContent).slice(0, 24))};
    """

    @classmethod
    def diagnose(cls, driver, task_name: str = '') -> str:
        """范围确认失败时的一行现场诊断：顶层 iframe 列表、学习规则弹窗、iframe 内章节路径与锚点/标题命中情况（只读）。"""
        from urllib.parse import unquote, urlsplit
        parts = []
        try:
            PublishPlayer.reset(driver)
            top = driver.execute_script(cls.DIAG_TOP_JS) or {}
            parts.append(f"top={top.get('ready')} modal={int(bool(top.get('modal')))} "
                         f"iframes={len(top.get('frames') or [])}[{'; '.join(top.get('frames') or [])}]")
            frame = PublishPlayer.find_frame(driver)
            if frame is None:
                return ' '.join(parts + ['frame=none'])
            src = frame.get_attribute('src') or ''
            anchor = unquote(urlsplit(src).fragment)
            driver.switch_to.frame(frame)
            try:
                inner = driver.execute_script(cls.DIAG_FRAME_JS, anchor, task_name) or {}
            finally:
                PublishPlayer.reset(driver)
            src_path = urlsplit(src).path[-40:]
            parts.append(f"frame={inner.get('ready')} samePath={int(src_path == inner.get('path'))} "
                         f"anchor={anchor[:20] or '-'} byId={int(bool(inner.get('byId')))} "
                         f"lexAnchors={inner.get('anchors')} heads={inner.get('heads')} groups={inner.get('groups')} "
                         f"titleHits={inner.get('titleHits')} firstHeads={inner.get('firstHeads')}")
        except Exception as exc:
            parts.append(f"diag_error={type(exc).__name__}: {str(exc)[:80]}")
            PublishPlayer.reset(driver)
        return ' '.join(parts)

    def select(self, driver, groups: List[Dict]) -> List[Dict]:
        result = driver.execute_script("""
            const [url, startId, endId, blockOnly, groups] = arguments;
            const find = id => document.getElementById(id) ||
                [...document.querySelectorAll('[data-lexical-node-anchor]')]
                    .find(el => el.dataset.lexicalNodeAnchor === id);
            if (location.href.split('#')[0] !== url) return null;
            const start = startId ? find(startId) : null, end = endId ? find(endId) : null;
            if ((startId && !start) || (endId && !end)) return null;
            if (end && !(start.compareDocumentPosition(end) & Node.DOCUMENT_POSITION_FOLLOWING))
                return null;
            return groups.map(group => {
                if (!group.isConnected) return false;
                if (!start) return true;
                if (blockOnly) return start === group || start.contains(group);
                return (start === group || start.contains(group) ||
                    !!(start.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING)) &&
                    (!end || !!(group.compareDocumentPosition(end) & Node.DOCUMENT_POSITION_FOLLOWING));
            });
        """, self.document_url, self.start_anchor, self.end_anchor, self.block_only,
             [state['element'] for state in groups])
        if result is None:
            raise ValueError('当前任务文档或边界已变化，停止作答以免越界')
        return [state for state, included in zip(groups, result) if included]
