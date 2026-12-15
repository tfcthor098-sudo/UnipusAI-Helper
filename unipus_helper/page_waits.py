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


# 提交网络钩子的页面脚本（原始字符串：这里写的就是浏览器里执行的 JS，正则不用双写反斜杠）。
# 只监控 /submit 与 /grade/content（iCorrect 智能评测轮询）；同一页面只装一次，再次调用只 reset()。
# 判定顺序：先记下 /submit 的 code:0（不让 icorrectId 抢先 return 吞掉），再按「评测已完成 > 评测中 >
# iCorrect 排队 > 普通提交完成」更新 gradingPending。诊断字段只留路径和短状态字段，不写 query 与响应正文。
_SUBMIT_MONITOR_JS = r"""
    const isTarget = url => /\/(?:submit|grade\/content)(?:[/?#]|$)/i.test(String(url || ''));
    if (!window.__unipusSubmitMonitor) {
        const state = {
            reqCount: 0,
            inFlight: 0,
            gradingPending: false,
            submitSucceeded: false,
            lastError: '',
            submitReq: 0,
            gradeReq: 0,
            gradingCompleted: false,
            lastUrl: '',
            lastStatus: 0,
            lastSnippet: '',
            reset() {
                this.reqCount = 0;
                this.inFlight = 0;
                this.gradingPending = false;
                this.submitSucceeded = false;
                this.lastError = '';
                this.submitReq = 0;
                this.gradeReq = 0;
                this.gradingCompleted = false;
                this.lastUrl = '';
                this.lastStatus = 0;
                this.lastSnippet = '';
            }
        };
        const isSubmitUrl = u => /\/submit(?:[/?#]|$)/i.test(u);
        const isGradeUrl = u => /\/grade\/content(?:[/?#]|$)/i.test(u);
        // query / hash 里可能带 token，只留路径（去掉协议和域名）。
        const pathOf = u => String(u || '').split(/[?#]/)[0]
            .replace(/^[a-z][a-z0-9+.-]*:\/\/[^/]*/i, '').slice(-60);
        // 只摘短状态字段，不回显响应正文（作文内容、评语）。
        const SNIPPET_PATTERNS = [
            ['code', /\\?"code\\?"\s*:\s*\\?"?(-?\w{1,12})/],
            ['GradeStatus', /\\?"GradeStatus\\?"\s*:\s*\\?"?(-?\w{1,12})/],
            ['status', /\\?"status\\?"\s*:\s*\\?"?(-?\w{1,12})/],
            ['msg', /\\?"msg\\?"\s*:\s*\\?"([^"\\]{0,40})/],
            ['message', /\\?"message\\?"\s*:\s*\\?"([^"\\]{0,40})/],
        ];
        const snippetOf = txt => SNIPPET_PATTERNS
            .map(([key, re]) => { const hit = re.exec(txt); return hit ? key + '=' + hit[1] : ''; })
            .filter(Boolean).join(' ').slice(0, 100);
        const countRequest = url => {
            state.reqCount += 1;
            state.inFlight += 1;
            if (isSubmitUrl(url)) state.submitReq += 1;
            if (isGradeUrl(url)) state.gradeReq += 1;
        };
        const inspectResponse = (url, status, bodyText) => {
            const u = String(url || '');
            const txt = String(bodyText || '');
            const path = pathOf(u);
            const isSubmit = isSubmitUrl(u);
            const isGrade = isGradeUrl(u);
            state.lastUrl = path;
            state.lastStatus = Number(status) || 0;
            state.lastSnippet = snippetOf(txt);
            if (status >= 400) {
                state.lastError = 'HTTP ' + status + ' ' + path;
                state.gradingPending = false;
                return;
            }
            const hasGradeDone = /\\?"GradeStatus\\?"\s*:\s*1\b/.test(txt);
            const hasGradeWaiting = /\\?"GradeStatus\\?"\s*:\s*0\b/.test(txt);
            const hasIcorrect = /icorrectId/i.test(txt);
            const hasCode0 = /\\?"code\\?"\s*:\s*0\b/.test(txt);
            const hasCode10 = /\\?"code\\?"\s*:\s*10\b/.test(txt);
            if (isSubmit && hasCode0) state.submitSucceeded = true;
            if (hasGradeDone) {
                state.gradingPending = false;
                state.gradingCompleted = true;
                return;
            }
            if (hasGradeWaiting || (isGrade && hasCode10)) {
                state.gradingPending = true;
                return;
            }
            if (isSubmit && hasIcorrect) {
                state.gradingPending = true;
                return;
            }
            if (isSubmit && hasCode0) {
                state.gradingPending = false;
                return;
            }
            if (isGrade && hasCode0 && !hasIcorrect) {
                state.gradingPending = false;
            }
            // 其余情况（/grade/content 带 icorrectId 却没有 GradeStatus、非 0/10 业务码）保持原状态，
            // 只在 lastSnippet 里留痕，交给超时诊断。
        };
        const xhrText = xhr => {
            try {
                const type = xhr.responseType || '';
                if (type === '' || type === 'text') return xhr.responseText;
                if (type === 'json') return JSON.stringify(xhr.response);
            } catch (_) {}
            return '';
        };
        if (typeof window.fetch === 'function') {
            const origFetch = window.fetch;
            window.fetch = function(...args) {
                const raw = args[0];
                const url = String((raw && raw.url) || raw || '');
                if (!isTarget(url)) return origFetch.apply(this, args);
                countRequest(url);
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
                countRequest(url);
                this.addEventListener('loadend', () => {
                    state.inFlight = Math.max(0, state.inFlight - 1);
                    inspectResponse(url, this.status, xhrText(this));
                });
            }
            return origSend.apply(this, arguments);
        };
        window.__unipusSubmitMonitor = state;
    }
    window.__unipusSubmitMonitor.reset();
"""

# 超时诊断里要找的页面状态词（命中就说明页面已经切到结果页或平台还在评测）。
_SUBMIT_PAGE_STATUS_WORDS = ('作答详情', '继续学习', '评测中', '评分中', '评测失败', '批改中', '提交成功')


def _install_submit_network_hook(driver) -> None:
    if driver is None:
        return
    try:
        driver.execute_script(_SUBMIT_MONITOR_JS)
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
                lastError: String(m.lastError || ''),
                submitReq: Number(m.submitReq || 0),
                gradeReq: Number(m.gradeReq || 0),
                gradingCompleted: !!m.gradingCompleted,
                lastUrl: String(m.lastUrl || ''),
                lastStatus: Number(m.lastStatus || 0),
                lastSnippet: String(m.lastSnippet || '')
            };
        """)
        return res if isinstance(res, dict) else None
    except Exception:
        return None


def _is_network_submit_confirmed(net_state, body_text: str) -> bool:
    """提交（或智能评测）接口已确认完成、没有在途请求，且页面已切到作答结果：只凭接口不算，页面也要变。"""
    if not isinstance(net_state, dict):
        return False
    if net_state.get('inFlight', 0) != 0 or net_state.get('gradingPending'):
        return False
    if not (net_state.get('submitSucceeded') is True or net_state.get('gradingCompleted') is True):
        return False
    return bool(re.search(r'继续学习|作答详情', body_text or ''))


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


def _describe_submit_net_extras(net_state: Dict[str, Any]) -> list:
    """新版钩子才有的字段：/submit 与 /grade/content 各发了几次、最后一次请求的路径/状态码/状态摘要。旧 5 键不输出。"""
    parts = []
    if any(key in net_state for key in ('submitReq', 'gradeReq', 'gradingCompleted')):
        counts = [f"{label}={net_state[key]}" for label, key in (
            ('submit', 'submitReq'), ('grade', 'gradeReq'),
            ('ok', 'submitSucceeded'), ('graded', 'gradingCompleted')) if key in net_state]
        parts.append(', '.join(counts))
    last = ' '.join(str(net_state.get(key) or '').strip() for key in ('lastStatus', 'lastUrl', 'lastSnippet'))
    last = ' '.join(last.split())
    if last:
        parts.append(f"last={last[:160]}")
    return parts


def _describe_submit_timeout_state(driver, net_state: Optional[Dict[str, Any]] = None) -> str:
    parts = []
    if isinstance(net_state, dict):
        parts.append(
            f"xhr(req={net_state.get('reqCount', 0)}, inFlight={net_state.get('inFlight', 0)}, "
            f"grading={net_state.get('gradingPending', False)})"
        )
        parts.extend(_describe_submit_net_extras(net_state))
        if net_state.get('lastError'):
            parts.append(f"err={net_state['lastError']}")
    if driver is None:
        return ' | '.join(parts)
    try:
        dom = driver.execute_script("""
            const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
            const vis = el => !!el && !!el.getClientRects().length;
            const flag = b => {
                const cls = String(b.className || '');
                if (/loading/i.test(cls)) return ':loading';
                if (b.disabled || b.getAttribute('aria-disabled') === 'true' || /disabled/i.test(cls)) {
                    return ':disabled';
                }
                return '';
            };
            const btns = [...document.querySelectorAll('button, a.btn, .btn')].filter(vis).slice(0, 6).map(b =>
                clean(b.innerText).slice(0, 20) + '[' + String(b.className || '').slice(0, 30) + ']' + flag(b)
            );
            const modals = [...document.querySelectorAll('[role="dialog"], .ant-modal, .ant-message-notice')]
                .filter(vis).slice(0, 2).map(m => clean(m.innerText).slice(0, 60));
            const bodyText = (document.body && document.body.innerText) || '';
            const words = arguments[0].filter(w => bodyText.includes(w));
            return {btns, modals, words};
        """, list(_SUBMIT_PAGE_STATUS_WORDS))
        if isinstance(dom, dict):
            btns = dom.get('btns') or []
            modals = dom.get('modals') or []
            words = dom.get('words') or []
            if btns:
                parts.append(f"可见按钮={btns}")
            if modals:
                parts.append(f"可见弹窗={modals}")
            if words:
                parts.append(f"页面状态={words}")
    except Exception:
        pass
    return ' | '.join(parts)
