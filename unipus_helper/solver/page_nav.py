"""AISolver 的 PageNavMixin：solve_current_page、下一题按钮、内容哈希、一二级 Tab、确认弹窗、本页是否需要作答。

2026-12-15 整理方案 05 第 4 项从 page_flow.py 原样搬来（方法体不变）。
"""
import hashlib
import time
from typing import List, Optional, Dict, Any

from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.web_helper import Selectors, WebDriverHelper
from unipus_helper.page_scripts import ANSWER_WIDGET_SELECTORS


# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


def _visible_direction_now(driver, selectors: List[str]):
    """按选择器优先级立即取第一个可见的说明节点，取不到返回 None，不等待。

    不用 WebDriverHelper.safe_find_element：它对每个选择器各等 5 秒，纯讲解 / 范文页（Learning、
    Sample）没有说明节点时三个选择器依次超时，白等 15 秒。生成内容标识时页面早已打开并解析过，
    说明节点只是去重键里的附加区分项（键里还有任务名和序号），没必要等它渲染。
    """
    elements = WebDriverHelper.safe_find_elements(driver, selectors)
    return elements[0] if elements else None


class PageNavMixin:
    def solve_current_page(self, chapter_name: str = "unknown") -> bool:
        print("\n" + "=" * 60)
        print(" 开始处理当前停留的页面")
        print("=" * 60)

        self._publish_processed_groups = set()
        self._inline_learning_tried = False
        self._reading_ctx_tried = False
        self._pending_reading_context = None

        if AISolver._is_currently_on_sso(self):
            if not self._recover_sso_login():
                print("\n" + "=" * 60)
                print(" 登录状态已失效且未完成重新登录，当前页面未处理完成")
                print("=" * 60)
                return False
            if self.stop_requested.wait(2.0):
                return False

        quick_tab_name = f"quick_current_page_{int(time.time())}"
        self.ai_client.force_reset(f"{chapter_name}_{quick_tab_name}")

        state_key = self._generate_content_hash()

        if not state_key or state_key == "empty":
            state_key = f"{chapter_name}_{int(time.time())}"

        print(f"    内容标识: {state_key[:50]}...")

        if state_key in self.processed_hashes:
            print(f"   【继续】该页面的哈希已被记录，正在执行作答...")

        self.processed_hashes.add(state_key)

        try:
            page_text = (self.driver.find_element(By.TAG_NAME, 'body').text or "").lower()
        except Exception:
            page_text = ""
        if 'collocation' in page_text or 'from the texts' in page_text:
            self._pending_reading_context = {'mode': 'current_page'}

        success = self._process_current_tab_content(
            chapter_name,
            quick_tab_name,
            0,
            0
        )

        print(f"\n{'=' * 60}")
        print(" 当前页面处理已停止" if self._should_stop() else
              (" 当前页面处理完毕" if success else " 当前页面未处理完成"))
        print(f"{'=' * 60}")
        return success

    def _find_next_question_button(self) -> Optional[Any]:
        selectors = [
            '.next-question-btn:not(.disabled)',
            '.btn-next:not([disabled])',
            'button.next:not(.disabled)',
            '.pagination-next:not(.disabled)',
            '.question-next:not(.disabled)',
            '.action.next:not(.disabled)',
            '.submit-bar-pc--btn-next:not(.disabled)',
        '.next-btn:not(.disabled)',
            '[class*="next"]:not(.disabled)',
            '.question-common-course-page a.btn',
            '.question-common-course-page .btn',
            'a.btn',
            'a[class*="btn"]',
        ]

        for selector in selectors:
            try:
                btns = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for btn in btns:
                    if btn.is_displayed() and btn.is_enabled():
                        text = btn.text.lower()
                        aria_label = (btn.get_attribute('aria-label') or '').lower()
                        if any(k in text or k in aria_label for k in ['下一题', 'next', '下一页', 'next question']):
                            return btn
            except Exception as e:
                error_msg = str(e)
                print(f"操作失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                continue

        try:
            all_btns = self.driver.find_elements(By.CSS_SELECTOR, 'button, a')
            for btn in all_btns:
                if not btn.is_displayed():
                    continue
                text = btn.text.lower()
                if any(k in text for k in ['下一题', 'next question', '下一页', 'next']):
                    if 'submit' not in text and '提交' not in text:
                        return btn
        except:
            pass

        return None

    def _generate_content_hash_from_direction(self) -> str:
        if self._is_publish_page():
            return hashlib.md5(self._publish_current_url().encode()).hexdigest()[:16]
        try:
            direction_elem = _visible_direction_now(
                self.driver,
                ['.abs-direction', '.layout-direction-container', '.direction-container']
            )
            if direction_elem:
                text = direction_elem.text.strip()
                if text:
                    return hashlib.md5(text.encode()).hexdigest()[:16]
        except:
            pass
        return "empty"

    def _generate_content_hash(self) -> str:
        if self._is_publish_page():
            return hashlib.md5(self._publish_current_url().encode()).hexdigest()[:16]
        try:
            direction_elem = _visible_direction_now(
                self.driver,
                ['.abs-direction', '.layout-direction-container', '.discussion-title']
            )
            if direction_elem:
                text = direction_elem.text.strip()
                if text:
                    return hashlib.md5(text.encode()).hexdigest()[:16]

            questions, _ = self.parser.parse_all()
            if questions:
                content = "|".join([f"{q.number}:{q.text[:30]}" for q in questions[:3]])
                return hashlib.md5(content.encode()).hexdigest()[:16]

            body = self.driver.find_element(By.TAG_NAME, 'body').text[:300]
            return hashlib.md5(body.encode()).hexdigest()[:16]

        except Exception as e:
            error_msg = str(e)
            print(f"    生成哈希失败:{error_msg[:50]} ")
            logger.error(f"详细错误: {error_msg}", exc_info=True)
            return "empty"

    def _get_level1_tabs(self) -> List[Dict]:
        tabs = []
        elements = WebDriverHelper.safe_find_elements(self.driver, Selectors.LEVEL1_TABS)
        seen = set()
        for elem in elements:
            try:
                title = elem.get_attribute('title') or elem.text.strip().split('\n')[0]
                if title and title not in seen and len(title) < 50:
                    seen.add(title)
                    tabs.append({
                        'element': elem,
                        'title': title,
                        'is_active': 'activity' in (elem.get_attribute('class') or '').lower()
                    })
            except:
                continue
        return tabs

    def _get_level2_tabs(self) -> List[Dict]:
        tabs = []
        container = WebDriverHelper.safe_find_element(
            self.driver,
            ['.pc-header-tasks-container', '.pc-header-tasks-layout']
        )
        if not container:
            return tabs
        elements = WebDriverHelper.safe_find_elements(
            self.driver,
            Selectors.LEVEL2_TABS,
            parent=container
        )
        seen = set()
        for elem in elements:
            try:
                title = elem.text.strip().split('\n')[0]
                if title and title not in seen and len(title) < 50:
                    seen.add(title)
                    tabs.append({
                        'element': elem,
                        'title': title,
                        'is_active': 'activity' in (elem.get_attribute('class') or '').lower()
                    })
            except:
                continue
        return tabs

    def _handle_confirm_dialog(self):
        self._last_dialog_kind = None
        self._last_dialog_text = ''
        if self._should_stop():
            return False
        try:
            res = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const styleVisible = el => {
                    if (!el) return false;
                    const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    return !style || (style.display !== 'none' && style.visibility !== 'hidden'
                        && style.opacity !== '0');
                };
                // 正在播放退场动画的弹窗（浏览器最小化时动画走不完，会一直留在页面上）视为已关闭。
                const LEAVING = /(^|\\s)[\\w-]*(?:zoom|fade|move-up|slide-up)-leave(?:-start|-active)?(\\s|$)/;
                const leaving = el => {
                    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
                        const c = typeof n.className === 'string' ? n.className : (n.getAttribute('class') || '');
                        if (LEAVING.test(c)) return true;
                        if (n.classList && n.classList.contains('ant-modal-wrap')) break;
                    }
                    return false;
                };
                const wrapOf = el => typeof el.closest === 'function' ? el.closest('.ant-modal-wrap') : null;
                const vis = el => {
                    if (!el || leaving(el)) return false;
                    const wrap = wrapOf(el);
                    if (wrap && (!styleVisible(wrap) || leaving(wrap))) return false;
                    if (el.getClientRects && el.getClientRects().length) return styleVisible(el);
                    return !!(wrap && styleVisible(el));
                };
                const containers = [...document.querySelectorAll(
                    '[role="dialog"], .ant-modal, .ant-modal-confirm, [class*="modal"], [class*="dialog"]'
                )].filter(el => vis(el) && !el.classList.contains('ant-modal-mask'));
                if (!containers.length) return null;

                // 同一个「确定提交吗？」按钮 3 秒内不再连点：弹窗只是关得慢时，连点会重复发提交请求。
                const COOLDOWN_MS = 3000;
                const now = Date.now();
                for (let i = containers.length - 1; i >= 0; i--) {
                    const modal = containers[i];
                    const modalText = clean(modal.innerText);
                    if (!modalText) continue;

                    const isValidationError = /还有.*没有作答|请完成后提交|请先作答|字数不足|不能少于|请先上传/.test(modalText);
                    const isInfoOverlay = /本单元学习时间|学习截止时间已过|是否必修/.test(modalText) ||
                        !!modal.querySelector('.system-info-cloud-ok-button');
                    // 成功提示按整个弹窗的文字判断（内层页脚只有「我知道了」，单看它认不出来）。
                    const root = modal.closest('.ant-modal, [role="dialog"]') || modal;
                    const rootText = clean(root.innerText);
                    const isSuccess = !isValidationError && !/确定提交吗|取消|取 消/.test(rootText) &&
                        (/(?<!未)(?:提交成功|保存成功|已提交)/.test(rootText) || /^成功$/.test(rootText));

                    const btns = [...modal.querySelectorAll('button, a.btn, .btn, a')].filter(vis);
                    let target = null;
                    if (isSuccess) {
                        const okBtns = [...root.querySelectorAll('button, a.btn, .btn')].filter(vis);
                        target = okBtns.find(b => /我知道了|确定|确认|ok/i.test(clean(b.innerText))) || okBtns[0];
                        if (target) target.click();
                        return {kind: 'success_dialog', text: rootText.slice(0, 120)};
                    }
                    if (isValidationError || isInfoOverlay) {
                        target = btns.find(b => b.classList && b.classList.contains('system-info-cloud-ok-button')) ||
                            btns.find(b => /我知道了|确定|确认|ok/i.test(clean(b.innerText))) ||
                            btns[0];
                        if (target) {
                            target.click();
                            return {
                                kind: isValidationError ? 'validation_error' : 'info_overlay',
                                text: modalText.slice(0, 120)
                            };
                        }
                    } else {
                        for (const b of btns) {
                            const txt = clean(b.innerText).replace(/\\s+/g, '');
                            if (!txt || /取消|cancel|关闭|close|返回/i.test(txt)) continue;
                            if (/确认提交|确认|确定|提交|我知道了|继续|ok|submit/i.test(txt)) {
                                target = b;
                                break;
                            }
                        }
                        if (target) {
                            const clickedAt = Number(target.__unipusConfirmClickedAt || 0);
                            if (clickedAt && now - clickedAt < COOLDOWN_MS) {
                                return {kind: 'confirm_pending', text: modalText.slice(0, 120)};
                            }
                            target.__unipusConfirmClickedAt = now;
                            target.click();
                            return {kind: 'confirm', text: modalText.slice(0, 120)};
                        }
                    }
                }
                return null;
            """)
            if isinstance(res, dict) and res.get('kind'):
                self._last_dialog_kind = res['kind']
                self._last_dialog_text = res.get('text', '')
                # 冷却中的确认弹窗这次没有点击，不必等它关闭，交给调用方继续检查提交是否已完成。
                if res['kind'] != 'confirm_pending' and self.stop_requested.wait(1):
                    return False
                return True
        except Exception:
            pass
        return False

    def _page_needs_answer(self) -> bool:
        driver = getattr(self, 'driver', None)
        if driver is None:
            return True
        for selector in ANSWER_WIDGET_SELECTORS:
            try:
                elements = driver.find_elements(By.CSS_SELECTOR, selector)
            except Exception:
                continue
            if not isinstance(elements, (list, tuple)):
                continue
            for element in elements:
                try:
                    if element.is_displayed():
                        return True
                except Exception:
                    continue
        return False
