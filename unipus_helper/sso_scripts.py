"""SSO 登录页相关常量与页面脚本，AISolver 和 UCampusBot 共用。

AISolver 保留同名类属性（_SSO_PAGE_BROKEN_JS 等）指向这里的同一个字符串对象。
"""

SSO_LOGIN_HOSTS = ('sso.unipus.cn', 'uai.unipus.cn')

# 旧版 CAS 登录页的脚本、bootstrap 样式来自 birdflock CDN；加载失败时登录框一直 visibility:hidden、
# 账号表单没有激活，原本隐藏的「二次验证」模板因 .hidden 样式缺失直接露出来（用户名、秘钥为空）。
# 新版登录页（uai.unipus.cn/sso/）同样依赖 birdflock 上的 usso.min.js：脚本没加载时会弹窗并转到旧版页；
# 背景配置异常时外层 .app-body-layout 一直 visibility:hidden（卡在 Loading...），账号框永远点不到。
# 只在文档加载完成后判断，避免把正在加载的页面误判为损坏。
SSO_PAGE_BROKEN_JS = r"""
        if (document.readyState !== 'complete') return false;
        // 登录框是页面脚本在异步回调里才设为可见的：加载完成后留一点宽限，避免把正在初始化的页面误判为损坏。
        const nav = (performance.getEntriesByType && performance.getEntriesByType('navigation')[0]) || null;
        const loadedFor = nav && nav.loadEventEnd ? performance.now() - nav.loadEventEnd : Infinity;
        const graceOver = loadedFor > 4000;
        const box = document.querySelector('.login-box');
        if (box && document.querySelector('#login-mode-web')) {
            const mfa = document.querySelector('#mfa-container');
            const mfaLeaked = !!(mfa && mfa.classList.contains('hidden')
                && getComputedStyle(mfa).display !== 'none');
            const boxHidden = getComputedStyle(box).visibility === 'hidden' && graceOver;
            const noScript = typeof window.jQuery !== 'function';
            return mfaLeaked || boxHidden || noScript;
        }
        const onUai = location.hostname === 'uai.unipus.cn' && location.pathname.startsWith('/sso/');
        const layout = document.querySelector('.app-body-layout');
        if (!onUai && !(document.querySelector('#app-root.app-container') && layout)) return false;
        if (!graceOver) return false;
        const usso = window.usso;
        if (!usso || (typeof usso !== 'object' && typeof usso !== 'function')) return true;
        if (layout && getComputedStyle(layout).visibility === 'hidden') return true;
        const root = document.querySelector('#root');
        if (onUai && root && root.children.length === 0) return true;
        const area = document.querySelector('#login-area');
        if (area) {
            const shown = el => (el.offsetParent !== null || el.getClientRects().length)
                && getComputedStyle(el).visibility !== 'hidden';
            const hasInput = Array.from(area.querySelectorAll('input'))
                .some(el => el.type !== 'hidden' && shown(el));
            const hasQr = Array.from(area.querySelectorAll('canvas, img, [class*="qrcode"], [class*="qr-code"]'))
                .some(shown) || /扫码/.test(area.innerText || '');
            if (!hasInput && !hasQr) return true;
        }
        return false;
    """

SSO_AUTOFILL_JS = r"""
        const username = arguments[0], password = arguments[1];
        const visible = node => node && (node.offsetParent !== null || node.getClientRects().length);
        const setValue = (el, value) => {
            el.focus();
            const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value');
            if (desc && desc.set) desc.set.call(el, value); else el.value = value;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
        };
        const modalAgree = Array.from(document.querySelectorAll('.usso-modal-agreement .usso-btn-primary')).find(visible);
        if (modalAgree) modalAgree.click();

        const passById = document.querySelector('#password');
        const pass = (passById && visible(passById))
            ? passById
            : Array.from(document.querySelectorAll('input[type="password"]')).find(visible);
        if (!pass) return 'no_form';
        const scope = pass.form || document;
        const userById = document.querySelector('#username');
        const user = (userById && visible(userById) && !userById.disabled && !userById.readOnly)
            ? userById
            : Array.from(scope.querySelectorAll(
                'input[type="text"], input[type="tel"], input[type="email"], input:not([type])'))
                .find(el => visible(el) && !el.disabled && !el.readOnly);
        if (!user) return 'no_form';
        if (user.value !== username) setValue(user, username);
        if (pass.value !== password) setValue(pass, password);

        let clickedAgreement = false;
        // 新版 SSO 的 #agreement 本身是复选框；旧版 CAS 登录页（sso.unipus.cn/sso/login）是包着复选框的 div。
        const agreeNode = document.querySelector('#agreement');
        const agreeInput = agreeNode && (agreeNode.matches('input[type="checkbox"]')
            ? agreeNode : agreeNode.querySelector('input[type="checkbox"]'));
        if (agreeInput && !agreeInput.checked) {
            const customBox = document.querySelector('label.usso-agreements-checkbox .usso-checkbox');
            if (customBox && visible(customBox)) {
                customBox.click();
                clickedAgreement = true;
            } else {
                agreeInput.click();
                clickedAgreement = true;
            }
        } else {
            for (const box of document.querySelectorAll('input[type="checkbox"]')) {
                const holder = box.closest('label, div, p, span') || box.parentElement;
                const text = (holder && holder.innerText) || '';
                if (!box.checked && /阅读|同意|协议/.test(text)) {
                    const proxy = holder && holder.querySelector('.usso-checkbox, .ant-checkbox-input');
                    if (proxy && visible(proxy)) proxy.click(); else box.click();
                    clickedAgreement = true;
                }
            }
        }
        const modalAgreeAfter = Array.from(document.querySelectorAll('.usso-modal-agreement .usso-btn-primary')).find(visible);
        if (modalAgreeAfter) {
            modalAgreeAfter.click();
            clickedAgreement = true;
        }

        const compact = el => (el.innerText || el.value || '').replace(/\s+/g, '');
        const isLoginText = el => /^(?:立即|账号|确认)?登录$/.test(compact(el));
        const usable = el => visible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true';
        const preferred = Array.from(document.querySelectorAll(
            '[id^="rc-tabs-"][id$="-panel-1"] form button, #login, .usso-btn-login, button[type="submit"], input[type="submit"]'))
            .filter(el => usable(el) && (scope === document || scope.contains(el)
                || el.matches('[id^="rc-tabs-"][id$="-panel-1"] form button, #login, .usso-btn-login')))
            .filter(el => {
                const txt = compact(el);
                return !txt || isLoginText(el) || (/登录/.test(txt) && !/密码登录|验证码登录|第三方|扫码|注册|忘记/.test(txt));
            });
        const candidates = Array.from(document.querySelectorAll(
            'button, input[type="submit"], input[type="button"], [role="button"], a, div, span'))
            .filter(el => usable(el) && isLoginText(el));
        const button = preferred[0]
            || candidates.find(el => el.matches('button, input, [role="button"], a'))
            || candidates.find(el => !candidates.some(other => other !== el && el.contains(other)));
        if (!button) return clickedAgreement ? 'waiting_button' : 'no_button';
        button.click();
        return 'submitted';
    """
