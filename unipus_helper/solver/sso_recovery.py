"""AISolver 的 SsoRecoveryMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：SSO 登录页识别与掉线恢复：登录页判断、跳转等待、自动填充、损坏页刷新。"""
import time
from typing import List, Optional
from urllib.parse import urlsplit

from selenium.webdriver.common.by import By

from unipus_helper import sso_scripts
from unipus_helper.app_runtime import logger

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class SsoRecoveryMixin:
    SSO_LOGIN_HOSTS = sso_scripts.SSO_LOGIN_HOSTS
    SSO_RELOGIN_TIMEOUT = 180.0
    SSO_AUTOFILL_RETRY_SECONDS = 8.0
    SSO_PAGE_RELOAD_ATTEMPTS = 3
    SSO_BROKEN_RECHECK_SECONDS = 5.0

    # 两段 SSO 登录页脚本（含说明）已移到 unipus_helper/sso_scripts.py。保留同名类属性：
    # 现有调用和测试按 AISolver._SSO_* 引用，必须是同一个字符串对象。
    _SSO_PAGE_BROKEN_JS = sso_scripts.SSO_PAGE_BROKEN_JS
    _SSO_AUTOFILL_JS = sso_scripts.SSO_AUTOFILL_JS

    @classmethod
    def _is_sso_login_url(cls, url: str) -> bool:
        if not isinstance(url, str) or not url:
            return False
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        path = parts.path or ''
        if host in cls.SSO_LOGIN_HOSTS:
            return path.startswith('/sso/') or path.startswith('/cas/login')
        return False

    @classmethod
    def _is_auth_redirect_url(cls, url: str) -> bool:
        if not isinstance(url, str) or not url:
            return False
        parts = urlsplit(url)
        host = (parts.hostname or '').lower()
        path = parts.path or ''
        return host == 'ucontent.unipus.cn' and path.startswith('/cas-auth/login')

    def _on_sso_login_page(self) -> bool:
        return self._is_sso_login_url(self._publish_current_url())

    def _is_currently_on_sso(self) -> bool:
        try:
            if self._on_sso_login_page() is True:
                return True
        except Exception:
            pass
        try:
            return AISolver._is_sso_login_url(getattr(self.driver, 'current_url', ''))
        except Exception:
            return False

    def _wait_auth_redirect_settle(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while not self._should_stop() and time.monotonic() < deadline:
            try:
                cur = getattr(self.driver, 'current_url', '')
            except Exception:
                return
            if not AISolver._is_auth_redirect_url(cur):
                return
            if self.stop_requested.wait(0.5):
                return

    def _try_confirm_sso_agreement_modal(self) -> None:
        try:
            for btn in self.driver.find_elements(By.CSS_SELECTOR, '.usso-modal-agreement .usso-btn-primary'):
                if btn.is_displayed():
                    btn.click()
                    break
        except Exception:
            pass

    def _recover_sso_login(self, context_label: str = '') -> bool:
        """页面被平台踢回 SSO 登录页时重新登录：先用配置账号自动填写，失败则等待用户在浏览器里手动登录。"""
        label = context_label or '页面'
        print(f"    {label}要求重新登录 U校园（平台登录会话已失效），正在恢复登录…")
        logger.warning("页面跳转到 SSO 登录页 (%s): %s",
                       label, urlsplit(self._publish_current_url()).hostname)
        username = str(getattr(self.config, 'username', '') or '')
        password = str(getattr(self.config, 'password', '') or '')
        autofill = 'no_credentials'
        reloads = [0]
        if username and password:
            autofill = self._run_sso_autofill(username, password, reloads)
            if autofill is None:
                return False
        elif self._on_sso_login_page():
            # 没配置账号也先把没加载完整的登录页刷新好，方便用户手动登录。
            self._reload_broken_sso_page(reloads)
        if autofill == 'submitted':
            print("    已用配置的账号自动提交登录；如出现验证码或协议确认，请在任务栏点开课程浏览器手动完成")
        elif self._on_sso_login_page():
            print("    无法自动登录，请在任务栏点开课程浏览器，手动登录 U校园，登录后会自动继续")
        logger.info("SSO 重新登录自动填写结果: %s", autofill)
        deadline = time.monotonic() + self.SSO_RELOGIN_TIMEOUT
        next_broken_check = time.monotonic() + self.SSO_BROKEN_RECHECK_SECONDS
        while time.monotonic() < deadline:
            if not self._on_sso_login_page():
                current_url = self._publish_current_url()
                if self._is_auth_redirect_url(current_url):
                    if self.stop_requested.wait(0.5):
                        return False
                    continue
                print("    已恢复登录，继续处理当前任务")
                callback = getattr(self, 'on_login_refreshed', None)
                if callable(callback):
                    try:
                        callback()
                    except Exception as exc:
                        logger.debug("保存刷新后的登录会话失败: %s", str(exc)[:120])
                return True
            if username and password and autofill == 'submitted':
                self._try_confirm_sso_agreement_modal()
            if (time.monotonic() >= next_broken_check
                    and reloads[0] < self.SSO_PAGE_RELOAD_ATTEMPTS):
                next_broken_check = time.monotonic() + self.SSO_BROKEN_RECHECK_SECONDS
                # 页面仍是损坏状态说明之前的提交没有生效（脚本没加载），刷新后无论之前结果如何都重新填写。
                if self._reload_broken_sso_page(reloads) and username and password:
                    autofill = self._run_sso_autofill(username, password, reloads)
                    if autofill is None:
                        return False
                    logger.info("SSO 登录页刷新后自动填写结果: %s", autofill)
                    if autofill == 'submitted':
                        print("    登录页刷新后已用配置的账号自动提交登录")
            if self.stop_requested.wait(0.5):
                return False
        print(f"    {int(self.SSO_RELOGIN_TIMEOUT)} 秒内未完成重新登录")
        return False

    def _sso_page_broken(self) -> bool:
        try:
            return self.driver.execute_script(self._SSO_PAGE_BROKEN_JS) is True
        except Exception:
            return False

    def _reload_broken_sso_page(self, reloads: List[int]) -> bool:
        """SSO 登录页资源没加载完整时刷新一次；reloads[0] 记录本次恢复已刷新的次数，达到上限后不再刷新。"""
        if reloads[0] >= self.SSO_PAGE_RELOAD_ATTEMPTS or not self._sso_page_broken():
            return False
        reloads[0] += 1
        print(f"    SSO 登录页没有加载完整（登录框未显示），正在刷新页面重试（第 {reloads[0]} 次）")
        logger.warning("SSO 登录页初始化失败，刷新重试 %s/%s", reloads[0], self.SSO_PAGE_RELOAD_ATTEMPTS)
        try:
            self.driver.refresh()
        except Exception as exc:
            logger.debug("刷新 SSO 登录页异常: %s", str(exc)[:120])
        return True

    def _run_sso_autofill(self, username: str, password: str, reloads: List[int]) -> Optional[str]:
        """在 SSO 页自动填写账号密码并提交；表单没就绪时短暂重试，页面损坏时先刷新。收到停止请求返回 None。"""
        autofill = 'no_form'
        retry_deadline = time.monotonic() + min(self.SSO_AUTOFILL_RETRY_SECONDS, self.SSO_RELOGIN_TIMEOUT)
        while True:
            # 页面脚本没加载时点「登录」不会有任何反应，先刷新再填写。
            if self._reload_broken_sso_page(reloads):
                retry_deadline = time.monotonic() + self.SSO_AUTOFILL_RETRY_SECONDS
                continue
            try:
                autofill = self.driver.execute_script(self._SSO_AUTOFILL_JS, username, password)
            except Exception as exc:
                autofill = f'error:{type(exc).__name__}'
            if autofill == 'submitted':
                self._try_confirm_sso_agreement_modal()
                return autofill
            if autofill not in ('no_form', 'no_button', 'waiting_button'):
                return autofill
            if not self._on_sso_login_page():
                return autofill
            if time.monotonic() >= retry_deadline:
                return autofill
            if self.stop_requested.wait(0.5):
                return None
