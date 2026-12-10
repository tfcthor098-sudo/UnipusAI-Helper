"""页面等待与提交辅助函数：WebDriver 错误格式化、单元容器等待（含 SSO 跳转检测）、信息弹层关闭、提交网络钩子与超时诊断。

拆分第 3 步（3C）从 UnipusAI_Helper.py 原样搬入。
"""
import re
import time
from typing import Optional, Dict, Any

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.course_catalog import describe_directory_page_state

# _wait_for_unit_container 会调用 AISolver._is_sso_login_url。AISolver 所在的 unipus_helper.solver 会 import
# 本模块，这里不能反过来在顶层 import 它（循环导入），由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


def _format_webdriver_error(exc: Exception, driver=None) -> str:
    raw = str(exc or '').split('Stacktrace:')[0].strip()
    lines = []
    for line in raw.splitlines():
        cleaned = re.sub(r'^(?:Message:\s*)+', '', line.strip()).strip()
        if cleaned:
            lines.append(cleaned)
    detail = ' '.join(lines)
    base = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    if driver is None:
        return base
    state = describe_directory_page_state(driver)
    parts = [base]
    body_head = state.get('body_head') if isinstance(state, dict) else ''
    url = state.get('url') if isinstance(state, dict) else ''
    if isinstance(body_head, str) and body_head.strip():
        parts.append(f"页面={body_head.strip()[:50]}")
    if isinstance(url, str) and url.strip():
        parts.append(f"url={url.strip()[:100]}")
    return ' | '.join(parts)


class _SsoRedirectError(Exception):
    """访问课程目录时被平台重定向到 SSO 登录页。"""


def _wait_for_unit_container(driver, course_home_url: str, stop_requested=None,
                             max_attempts: int = 3, per_attempt_timeout: int = 18):
    last_summary = ''
    for attempt in range(1, max_attempts + 1):
        if stop_requested is not None and stop_requested.is_set():
            raise TimeoutException('单元切换已停止')
        if attempt > 1 and course_home_url:
            driver.get(course_home_url)
            if stop_requested is not None and stop_requested.wait(1.0):
                raise TimeoutException('单元切换已停止')
        try:
            current_url = getattr(driver, 'current_url', '')
        except Exception:
            current_url = ''
        if AISolver._is_sso_login_url(current_url):
            raise _SsoRedirectError(current_url)
        try:
            def _locate_or_sso(drv):
                if stop_requested is not None and stop_requested.is_set():
                    raise TimeoutException('单元切换已停止')
                try:
                    cur = getattr(drv, 'current_url', '')
                except Exception:
                    cur = ''
                if AISolver._is_sso_login_url(cur):
                    raise _SsoRedirectError(cur)
                return EC.presence_of_element_located(
                    (By.CSS_SELECTOR, '[class*="unitTabScrollContainer"]'))(drv)

            container = WebDriverWait(driver, per_attempt_timeout).until(_locate_or_sso)
            children = container.find_elements(By.CSS_SELECTOR, ':scope > *')
            if isinstance(children, (list, tuple)) and len(children) == 0:
                for _ in range(10):
                    if stop_requested is not None and stop_requested.is_set():
                        raise TimeoutException('单元切换已停止')
                    if stop_requested is not None:
                        if stop_requested.wait(0.3):
                            raise TimeoutException('单元切换已停止')
                    else:
                        time.sleep(0.3)
                    children = container.find_elements(By.CSS_SELECTOR, ':scope > *')
                    if not isinstance(children, (list, tuple)) or len(children) > 0:
                        break
            if not isinstance(children, (list, tuple)) or len(children) > 0:
                return container
            raise TimeoutException('unitTabScrollContainer 已出现但 Unit 列表为空')
        except TimeoutException:
            if stop_requested is not None and stop_requested.is_set():
                raise
            try:
                cur = getattr(driver, 'current_url', '')
            except Exception:
                cur = ''
            if AISolver._is_sso_login_url(cur):
                raise _SsoRedirectError(cur)
            state = describe_directory_page_state(driver)
            body_head = state.get('body_head') if isinstance(state, dict) else ''
            last_summary = (body_head or state.get('title') or state.get('url') or '未知状态')[:60]
            if attempt < max_attempts:
                print(f"    课程目录未加载完成（第 {attempt}/{max_attempts} 次，页面状态: {last_summary}），"
                      f"重新加载目录页...")
    raise TimeoutException(f"课程目录加载超时（已尝试 {max_attempts} 次，页面状态: {last_summary}）")


def _dismiss_known_info_overlays(driver) -> bool:
    if driver is None:
        return False
    try:
        clicked = driver.execute_script("""
            const vis = el => !!el && !!el.getClientRects().length;
            let hit = false;
            for (const sel of ['.system-info-cloud-ok-button', '.know-box .iKnow']) {
                for (const btn of document.querySelectorAll(sel)) {
                    if (vis(btn)) {
                        btn.click();
                        hit = true;
                    }
                }
            }
            return hit;
        """)
        return clicked is True
    except Exception:
        return False


def _install_submit_network_hook(driver) -> None:
    if driver is None:
        return
    try:
        driver.execute_script("""
            const isTarget = url => /\\/(?:submit|grade\\/content)(?:[/?#]|$)/i.test(String(url || ''));
            if (!window.__unipusSubmitMonitor) {
                const state = {
                    reqCount: 0,
                    inFlight: 0,
                    gradingPending: false,
                    submitSucceeded: false,
                    lastError: '',
                    reset() {
                        this.reqCount = 0;
                        this.inFlight = 0;
                        this.gradingPending = false;
                        this.submitSucceeded = false;
                        this.lastError = '';
                    }
                };
                const inspectResponse = (url, status, bodyText) => {
                    const u = String(url || '');
                    const txt = String(bodyText || '');
                    if (status >= 400) {
                        state.lastError = 'HTTP ' + status + ' ' + u.slice(-60);
                        state.gradingPending = false;
                        return;
                    }
                    if (/icorrectId/i.test(txt) || /\\\\?"GradeStatus\\\\?":\\s*0/.test(txt)) {
                        state.gradingPending = true;
                        return;
                    }
                    if (/\\\\?"GradeStatus\\\\?":\\s*1/.test(txt)) {
                        state.gradingPending = false;
                        return;
                    }
                    if (/\\/submit(?:[/?#]|$)/i.test(u) && /"code"\\s*:\\s*0/.test(txt)) {
                        state.gradingPending = false;
                        state.submitSucceeded = true;
                        return;
                    }
                    if (/\\/grade\\/content/i.test(u) && /"code"\\s*:\\s*10/.test(txt)) {
                        state.gradingPending = true;
                    }
                };
                if (typeof window.fetch === 'function') {
                    const origFetch = window.fetch;
                    window.fetch = function(...args) {
                        const raw = args[0];
                        const url = String((raw && raw.url) || raw || '');
                        if (!isTarget(url)) return origFetch.apply(this, args);
                        state.reqCount += 1;
                        state.inFlight += 1;
                        return origFetch.apply(this, args).then(res => {
                            try {
                                res.clone().text().then(txt => {
                                    inspectResponse(url, res.status, txt);
                                }).catch(() => {});
                            } catch (_) {}
                            state.inFlight = Math.max(0, state.inFlight - 1);
                            return res;
                        }, err => {
                            state.inFlight = Math.max(0, state.inFlight - 1);
                            state.lastError = String((err && err.message) || err || 'fetch error').slice(0, 80);
                            throw err;
                        });
                    };
                }
                const origOpen = XMLHttpRequest.prototype.open;
                const origSend = XMLHttpRequest.prototype.send;
                XMLHttpRequest.prototype.open = function(method, url) {
                    this.__unipusHookUrl = String(url || '');
                    return origOpen.apply(this, arguments);
                };
                XMLHttpRequest.prototype.send = function() {
                    const url = this.__unipusHookUrl || '';
                    if (isTarget(url)) {
                        state.reqCount += 1;
                        state.inFlight += 1;
                        this.addEventListener('loadend', () => {
                            state.inFlight = Math.max(0, state.inFlight - 1);
                            inspectResponse(url, this.status, this.responseText);
                        });
                    }
                    return origSend.apply(this, arguments);
                };
                window.__unipusSubmitMonitor = state;
            }
            window.__unipusSubmitMonitor.reset();
        """)
    except Exception:
        pass


def _read_submit_network_state(driver) -> Optional[Dict[str, Any]]:
    if driver is None:
        return None
    try:
        res = driver.execute_script("""
            const m = window.__unipusSubmitMonitor;
            if (!m) return null;
            return {
                reqCount: Number(m.reqCount || 0),
                inFlight: Number(m.inFlight || 0),
                gradingPending: !!m.gradingPending,
                submitSucceeded: !!m.submitSucceeded,
                lastError: String(m.lastError || '')
            };
        """)
        return res if isinstance(res, dict) else None
    except Exception:
        return None


def _read_submit_progress_toast(driver) -> str:
    if driver is None:
        return ''
    try:
        res = driver.execute_script("""
            const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
            const vis = el => !!el && !!el.getClientRects().length;
            return [...document.querySelectorAll('.ant-message-notice, .ant-spin-text')]
                .filter(vis)
                .map(el => clean(el.innerText))
                .filter(Boolean)
                .join(' | ');
        """)
        return res if isinstance(res, str) else ''
    except Exception:
        return ''


def _describe_submit_timeout_state(driver, net_state: Optional[Dict[str, Any]] = None) -> str:
    parts = []
    if isinstance(net_state, dict):
        parts.append(
            f"xhr(req={net_state.get('reqCount', 0)}, inFlight={net_state.get('inFlight', 0)}, "
            f"grading={net_state.get('gradingPending', False)})"
        )
        if net_state.get('lastError'):
            parts.append(f"err={net_state['lastError']}")
    if driver is None:
        return ' | '.join(parts)
    try:
        dom = driver.execute_script("""
            const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
            const vis = el => !!el && !!el.getClientRects().length;
            const btns = [...document.querySelectorAll('button, a.btn, .btn')].filter(vis).slice(0, 6).map(b =>
                clean(b.innerText).slice(0, 20) + '[' + String(b.className || '').slice(0, 30) + ']'
            );
            const modals = [...document.querySelectorAll('[role="dialog"], .ant-modal, .ant-message-notice')]
                .filter(vis).slice(0, 2).map(m => clean(m.innerText).slice(0, 60));
            return {btns, modals};
        """)
        if isinstance(dom, dict):
            btns = dom.get('btns') or []
            modals = dom.get('modals') or []
            if btns:
                parts.append(f"可见按钮={btns}")
            if modals:
                parts.append(f"可见弹窗={modals}")
    except Exception:
        pass
    return ' | '.join(parts)
