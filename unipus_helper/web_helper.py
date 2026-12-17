"""页面元素选择器（Selectors）与通用 WebDriver 操作（WebDriverHelper）。"""
import contextlib
import random
import time
from typing import Any, List, Optional

from selenium.common.exceptions import (
    InvalidSessionIdException, NoSuchElementException, NoSuchWindowException,
    StaleElementReferenceException, TimeoutException,
)
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.app_runtime import logger

_FATAL_DRIVER_TOKENS = (
    'invalid session id', 'disconnected', 'not connected to devtools', 'chrome not reachable',
    'unable to connect', 'connection refused', 'session deleted',
    'no such window', 'target window already closed', 'web view not found',
)


def is_driver_timeout_error(exc: BaseException) -> bool:
    """浏览器命令超时：chromedriver 卡住（ReadTimeoutError）或渲染进程无响应。"""
    msg = str(exc).lower()
    if isinstance(exc, TimeoutException):
        return 'receiving message from renderer' in msg or 'script timeout' in msg
    return type(exc).__name__ in ('ReadTimeoutError', 'TimeoutError') or 'read timed out' in msg


def is_fatal_driver_error(exc: BaseException) -> bool:
    """浏览器会话或窗口已不可用，继续发命令没有意义。"""
    if isinstance(exc, (InvalidSessionIdException, NoSuchWindowException,
                        ConnectionRefusedError, ConnectionResetError)):
        return True
    msg = str(exc).lower()
    return any(token in msg for token in _FATAL_DRIVER_TOKENS)


def is_driver_unrecoverable_error(exc: BaseException) -> bool:
    """超时或断连：这类异常不能吞掉重试，要立刻上抛给任务流程熔断。"""
    return is_driver_timeout_error(exc) or is_fatal_driver_error(exc)


def raise_if_unrecoverable(exc: BaseException) -> None:
    if is_driver_unrecoverable_error(exc):
        raise exc


@contextlib.contextmanager
def command_timeout(driver, seconds):
    """临时收紧 chromedriver HTTP 读超时；拿不到数值型超时（如单测里的 mock driver）时不改。"""
    config = getattr(getattr(driver, 'command_executor', None), '_client_config', None)
    original = getattr(config, 'timeout', None)
    if isinstance(original, bool) or not isinstance(original, (int, float)) or original <= seconds:
        yield
        return
    config.timeout = seconds
    try:
        yield
    finally:
        config.timeout = original


def pause_popup_watcher(driver):
    """截图等关键 CDP 操作期间暂停弹窗监控，避免后台线程并发访问同一个 driver；没有监控时什么都不做。"""
    watcher = getattr(driver, '_unipus_popup_watcher', None)
    if getattr(watcher, 'IS_UNIPUS_POPUP_WATCHER', False) is True:
        return watcher.paused()
    return contextlib.nullcontext()


class Selectors:
    CHOICE_OPTIONS = [
        '.option.isNotReview',
        'div.option',
        '.MultipleChoice--checkbox-item-34A_-',
        'ul[class*="single-choice"] li label',
        '.option-wrap',
    ]
    OPTION_CAPTION = ['.caption', 'span[class*="index"]', '.MultipleChoice--checkbox-opt-2F4xY']
    OPTION_CONTENT = ['.component-htmlview.content', 'div.html-view[class*="content"]', '.html-view', '.content', 'p']
    QUESTION_TITLE = [
        '.ques-title',
        '.component-htmlview.ques-title',
        '.question-inputbox-header',
        '.component-htmlview',
        '.title',
        'p',
        '.question-stem',
    ]
    SUBMIT_BUTTON = [
        'button[type="submit"]',
        'button[class*="submit"]',
        'button[class*="confirm"]',
        '.submit-bar-pc--btn-1_Xvo',
        '.btns-submit button.submit-btn',
        'button.submit-btn',
        '.btn',
    ]
    LEVEL1_TABS = [
        '.pc-header-tabs-container .pc-tab-row > .tab',
        '.pc-header-tabs-container .ant-col.tab',
        '.pc-tab-row > [class*="pc-header-tab"]',
    ]
    LEVEL2_TABS = [
        '.pc-header-tasks-row > .pc-task',
        ':scope > div > div > .pc-header-tasks-row > .pc-task',
    ]


class WebDriverHelper:

    @staticmethod
    def safe_find_element(driver, selectors: List[str], parent=None) -> Optional[Any]:
        search_context = parent if parent else driver
        wait = WebDriverWait(search_context, 5)
        for selector in selectors:
            try:
                element = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
                if element.is_displayed():
                    return element
            except (TimeoutException, NoSuchElementException):
                continue
        return None

    @staticmethod
    def safe_find_elements(driver, selectors: List[str], parent=None) -> List[Any]:
        search_context = parent if parent else driver
        for selector in selectors:
            try:
                elements = [
                    e for e in search_context.find_elements(By.CSS_SELECTOR, selector)
                    if e.is_displayed()
                ]
                if elements:
                    return elements
            except Exception as e:
                error_msg = str(e)
                print(f"操作失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                continue
        return []

    LONG_TEXT_JS_THRESHOLD = 120

    @staticmethod
    def human_like_delay(base_delay: float = 0.1) -> None:
        delay = base_delay * (0.8 + random.random() * 0.4)
        time.sleep(delay)

    @staticmethod
    def _scroll_into_view_instant(driver, element) -> None:
        try:
            driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                element,
            )
        except Exception as exc:
            raise_if_unrecoverable(exc)

    @staticmethod
    def _is_element_focused(driver, element) -> bool:
        try:
            return bool(driver.execute_script("return document.activeElement === arguments[0];", element))
        except Exception as exc:
            raise_if_unrecoverable(exc)
            return False

    @staticmethod
    def ensure_focused(driver, element, retries: int = 3) -> bool:
        for _ in range(max(1, retries)):
            WebDriverHelper._scroll_into_view_instant(driver, element)
            time.sleep(0.05)
            if WebDriverHelper._is_element_focused(driver, element):
                return True
            try:
                element.click()
            except Exception as exc:
                raise_if_unrecoverable(exc)
                try:
                    ActionChains(driver).move_to_element(element).click().perform()
                except Exception as action_exc:
                    raise_if_unrecoverable(action_exc)
            if WebDriverHelper._is_element_focused(driver, element):
                return True
            try:
                driver.execute_script(
                    "try { arguments[0].focus({preventScroll: true}); } "
                    "catch (e) { arguments[0].focus(); }",
                    element,
                )
            except Exception as exc:
                raise_if_unrecoverable(exc)
            if WebDriverHelper._is_element_focused(driver, element):
                return True
            time.sleep(0.1)
        return WebDriverHelper._is_element_focused(driver, element)

    @staticmethod
    def set_value_via_js(driver, element, value: str, dispatch_blur: bool = True) -> None:
        driver.execute_script("""
            const el = arguments[0];
            const value = arguments[1];
            const dispatchBlur = Boolean(arguments[2]);
            try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
            const prev = el.value;
            const proto = el.tagName === 'TEXTAREA'
                ? HTMLTextAreaElement.prototype
                : (el.tagName === 'INPUT' ? HTMLInputElement.prototype : Object.getPrototypeOf(el));
            const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
            if (desc && desc.set) { desc.set.call(el, value); } else { el.value = value; }
            const tracker = el._valueTracker;
            if (tracker) {
                tracker.setValue(prev === value ? (value ? '' : ' ') : prev);
            }
            try {
                el.dispatchEvent(new InputEvent('input', {
                    bubbles: true, cancelable: true,
                    inputType: value ? 'insertText' : 'deleteContentBackward',
                    data: value || null
                }));
            } catch (e) {
                el.dispatchEvent(new Event('input', { bubbles: true, cancelable: true }));
            }
            el.dispatchEvent(new Event('change', { bubbles: true }));
            if (dispatchBlur) {
                el.dispatchEvent(new Event('blur', { bubbles: true }));
            }
        """, element, value, dispatch_blur)

    @staticmethod
    def clear_input_verified(driver, element) -> bool:
        try:
            element.clear()
        except Exception as exc:
            raise_if_unrecoverable(exc)
        try:
            current = element.get_attribute('value') or ''
        except Exception as exc:
            raise_if_unrecoverable(exc)
            current = ''
        if current:
            try:
                element.send_keys(Keys.CONTROL, 'a')
                element.send_keys(Keys.BACKSPACE)
                current = element.get_attribute('value') or ''
            except Exception as exc:
                raise_if_unrecoverable(exc)
        if current:
            try:
                WebDriverHelper.set_value_via_js(driver, element, '', dispatch_blur=False)
                current = element.get_attribute('value') or ''
            except Exception as exc:
                raise_if_unrecoverable(exc)
        return not current

    @staticmethod
    def simulate_typing(driver, element, text: str, *, char_interval: float = 0.0,
                        stop_requested=None) -> bool:
        WebDriverHelper.ensure_focused(driver, element)
        WebDriverHelper.human_like_delay(0.1)
        WebDriverHelper.clear_input_verified(driver, element)
        if not WebDriverHelper._is_element_focused(driver, element):
            WebDriverHelper.ensure_focused(driver, element, retries=2)
        WebDriverHelper.human_like_delay(0.1)
        if char_interval <= 0 and len(text) > WebDriverHelper.LONG_TEXT_JS_THRESHOLD:
            WebDriverHelper.set_value_via_js(driver, element, text, dispatch_blur=True)
            WebDriverHelper.human_like_delay(0.1)
            return True
        for index, char in enumerate(text):
            if stop_requested is not None and stop_requested.is_set():
                return False
            element.send_keys(char)
            if char_interval > 0:
                if stop_requested is not None:
                    if stop_requested.wait(char_interval):
                        return False
                else:
                    time.sleep(char_interval)
            else:
                time.sleep(random.uniform(0.01, 0.05))
        driver.execute_script("""
            arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
            arguments[0].dispatchEvent(new Event('change', {bubbles: true}));
            arguments[0].dispatchEvent(new Event('blur', {bubbles: true}));
        """, element)
        WebDriverHelper.human_like_delay(0.1)
        return True

    @staticmethod
    def safe_click(driver, element, retries: int = 3) -> bool:
        for i in range(retries):
            try:
                driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', behavior: 'smooth'});",
                    element
                )
                time.sleep(0.3)

                try:
                    element.click()
                except Exception as click_exc:
                    raise_if_unrecoverable(click_exc)
                    driver.execute_script("arguments[0].click();", element)
                return True

            except StaleElementReferenceException:
                if i < retries - 1:
                    time.sleep(1)
                    continue
            except Exception as e:
                raise_if_unrecoverable(e)
                if i < retries - 1:
                    time.sleep(0.5)
                    continue
                error_msg = str(e)
                print(f"操作失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
        return False
