"""AnswerExecutor 的 DropdownMixin（整理方案 01 的 4.3 从 unipus_helper/answer_executor.py 原样搬来）：下拉选择填空：打开菜单、按答案挑选项、等待显示、整题回读校验、JS 兜底与失败诊断。

方法仍挂在 AnswerExecutor 上，self.xxx 互相调用不变；对外仍从 unipus_helper.answer_executor 导入 AnswerExecutor。
测试要替换本模块用到的全局名（如 ActionChains、WebDriverWait），patch 要打在本模块上。
"""
import re
import time
from typing import List, Dict, Any, Tuple

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import Question
from unipus_helper import window_guard
from unipus_helper.page_scripts import (
    CLOZE_DROPDOWN_PLACEHOLDER, DROPDOWN_POLL_SECONDS, DROPDOWN_DIAGNOSE_JS, _find_visible_dropdown_menus,
    _dismiss_open_dropdowns, _open_dropdown_for_trigger, _normalize_option_text, _visible_dropdown_options,
    _dropdown_option_label, _resolve_dropdown_trigger,
)


class DropdownMixin:
    @staticmethod
    def _resolve_dropdown_choice(ans: str, blank: Dict[str, Any]) -> Tuple[str, int]:
        """把字母型答案映射为下拉选项文本与序号；非字母答案原样返回。

        官方答案接口对下拉题返回的是选项字母（A/B/C），而下拉菜单里展示的是
        选项文本（如 /s/、/z/、/ɪz/），需要按选项顺序换算。
        """
        text = (ans or '').strip()
        options = [str(opt).strip() for opt in (blank.get('options') or [])
                   if str(opt).strip()]
        for index, opt in enumerate(options):
            if opt == text:
                return opt, index
        letter = ''
        body = ''
        if re.fullmatch(r'[A-Za-z]', text):
            letter = text.upper()
        else:
            match = re.match(r'^([A-Za-z])\s*[.、:：)）]\s*(.+)$', text)
            if match:
                letter = match.group(1).upper()
                body = match.group(2).strip()
        if body:
            for index, opt in enumerate(options):
                if opt.casefold() == body.casefold():
                    return opt, index
        if letter:
            index = ord(letter) - ord('A')
            if 0 <= index < len(options):
                return options[index], index
            return (body, index) if body else ('', index)
        return text, -1

    DROPDOWN_BLANK_ATTEMPTS = 3
    DROPDOWN_VERIFY_SECONDS = 1.2

    def _open_dropdown_menu(self, select_wrapper, trigger):
        """打开当前空自己的下拉菜单；无可见菜单时返回 None（不会返回隐藏残留节点）。"""
        return _open_dropdown_for_trigger(self.driver, trigger, scroll_target=select_wrapper)

    @staticmethod
    def _dropdown_display_state(select_wrapper) -> Tuple[bool, str]:
        """(是否读得到展示节点, 当前显示文本)。读不到节点（如 MagicMock）时第一项为 False。"""
        try:
            elems = select_wrapper.find_elements(
                By.CSS_SELECTOR, '.user-answer-text, .ant-select-selection-item')
        except Exception:
            return False, ''
        if not isinstance(elems, list) or not elems:
            return False, ''
        for elem in elems:
            try:
                text = elem.text
            except Exception:
                continue
            if isinstance(text, str) and text.strip():
                return True, re.sub(r'\s+', ' ', text).strip()
        return True, ''

    @staticmethod
    def _dropdown_display_text(select_wrapper) -> str:
        return DropdownMixin._dropdown_display_state(select_wrapper)[1]

    @staticmethod
    def _pick_dropdown_option(options, target_text: str, option_index: int):
        """按「精确 → 去字母序号精确 → 包含 → 序号」在当前菜单的可见选项里匹配。"""
        labelled = [(opt, _dropdown_option_label(opt)) for opt in options]
        target = _normalize_option_text(target_text)
        strip_letter = lambda text: re.sub(r'^[a-z]\s*[.、:：)）]\s*', '', text)
        if target:
            for matcher in (
                    lambda cand: cand == target,
                    lambda cand: strip_letter(cand) == strip_letter(target),
                    lambda cand: target in cand):
                for opt, label in labelled:
                    if label and matcher(_normalize_option_text(label)):
                        return opt, label
        if 0 <= option_index < len(labelled):
            return labelled[option_index]
        return None, ''

    def _click_dropdown_option(self, option) -> bool:
        try:
            self.driver.execute_script("arguments[0].scrollIntoView({block: 'nearest'});", option)
        except Exception:
            pass
        for click in (lambda: option.click(),
                      lambda: ActionChains(self.driver).move_to_element(option).click().perform(),
                      lambda: self.driver.execute_script("arguments[0].click();", option)):
            try:
                click()
                return True
            except Exception:
                continue
        return False

    def _wait_dropdown_display(self, select_wrapper, verify_text: str, timeout: float) -> Tuple[bool, str]:
        target = _normalize_option_text(verify_text)
        deadline = time.monotonic() + timeout
        displayed = ''
        while True:
            displayed = self._dropdown_display_text(select_wrapper)
            norm = _normalize_option_text(displayed)
            if target and norm and norm != CLOZE_DROPDOWN_PLACEHOLDER and target in norm:
                return True, displayed
            if time.monotonic() >= deadline:
                return False, displayed
            time.sleep(DROPDOWN_POLL_SECONDS)

    def _select_dropdown_blank_once(self, select_wrapper, trigger, target_text: str,
                                    option_index: int) -> Dict[str, Any]:
        """单次尝试：打开本空菜单 → 只在该菜单里找选项 → 点击 → 轮询确认显示文本。"""
        result = {'status': 'menu_missing', 'displayed': '', 'menu': None, 'options': []}
        menu = self._open_dropdown_menu(select_wrapper, trigger)
        if menu is None:
            result['detectable'] = _find_visible_dropdown_menus(self.driver) is not None
            return result
        result['menu'] = menu
        options = _visible_dropdown_options(menu, self.driver)
        result['options'] = options
        option, label = self._pick_dropdown_option(options, target_text, option_index)
        if option is None or not self._click_dropdown_option(option):
            result['status'] = 'option_missing'
            return result
        print(f"         点击选项: {label[:20]}")
        verify_text = target_text or label
        result['verify_text'] = verify_text
        ok, displayed = self._wait_dropdown_display(
            select_wrapper, verify_text, self.DROPDOWN_VERIFY_SECONDS)
        if not ok:
            menus = _find_visible_dropdown_menus(self.driver) or []
            if menu in menus:
                # 点击后菜单没关、仍显示「点击选择」：在同一菜单里再补一次 JS 点击。
                try:
                    self.driver.execute_script("arguments[0].click();", option)
                except Exception:
                    pass
                ok, displayed = self._wait_dropdown_display(select_wrapper, verify_text, 0.6)
        result['displayed'] = displayed
        result['status'] = 'selected' if ok else 'not_reflected'
        return result

    def _log_dropdown_failure(self, select_wrapper, last: Dict[str, Any], trigger=None) -> None:
        menus = _find_visible_dropdown_menus(self.driver)
        labels = []
        for option in (last.get('options') or [])[:10]:
            label = _dropdown_option_label(option)
            if label:
                labels.append(label[:40])
        print(f"         诊断: 可见菜单 {len(menus) if menus is not None else '未知'} 个；"
              f"本空菜单选项 {labels or '无'}；"
              f"当前显示 '{self._dropdown_display_text(select_wrapper)[:40]}'")
        try:
            snapshot = self.driver.execute_script(
                DROPDOWN_DIAGNOSE_JS, select_wrapper,
                trigger if trigger is not None else select_wrapper)
        except Exception:
            snapshot = None
        if isinstance(snapshot, str) and snapshot:
            print(f"         诊断 DOM: {snapshot[:400]}")

    def _verify_dropdown_blanks(self, checks: List[Tuple[int, Any, str]]) -> bool:
        """整题最终回读：每空此刻都要真的显示目标选项，否则拒绝提交。

        读不到展示节点（MagicMock、页面结构不同）时不拦截，逐空校验已经确认过。
        """
        for index, wrapper, verify_text in checks:
            readable, displayed = self._dropdown_display_state(wrapper)
            if not readable:
                continue
            shown = _normalize_option_text(displayed)
            target = _normalize_option_text(verify_text)
            if (not shown or shown == CLOZE_DROPDOWN_PLACEHOLDER
                    or (target and target not in shown)):
                print(f"      空{index + 1} 最终回读校验失败，当前显示 '{displayed[:30]}'，拒绝提交")
                return False
        return True

    def _fill_dropdown_select(self, q: Question, answer: str) -> bool:
        self.last_dropdown_open_failed = False
        answers = self._parse_banked_answer(answer, len(q.banked_blanks))
        if (not q.banked_blanks or len(answers) != len(q.banked_blanks)
                or not all(answer.strip() for answer in answers)):
            return False
        print(f"      解析答案: {answers}")
        print(f"      填空数量: {len(q.banked_blanks)}")
        # 浏览器最小化时原生点击极慢、菜单进场动画停在首帧；作答期间静默还原窗口
        # （全透明、鼠标穿透、置底、不抢焦点），结束后再最小化回去。窗口没最小化时什么都不做。
        with window_guard.allow_interaction(self.driver):
            return self._fill_dropdown_blanks(q, answers)

    def _fill_dropdown_blanks(self, q: Question, answers: List[str]) -> bool:
        success_count = 0
        open_failed = False
        checks: List[Tuple[int, Any, str]] = []

        for i, (blank, ans) in enumerate(zip(q.banked_blanks, answers)):
            if not ans:
                continue

            try:
                expected, option_index = self._resolve_dropdown_choice(ans, blank)
                if expected and expected != ans:
                    print(f"      空{i + 1}: '{ans}' -> 选项 '{expected}'")
                else:
                    print(f"      空{i + 1}: '{ans}'")
                select_wrapper = blank['element']
                target_text = expected or (ans if option_index < 0 else "")
                trigger = _resolve_dropdown_trigger(select_wrapper)

                selected = False
                last: Dict[str, Any] = {}
                menu_missing = 0
                for attempt in range(self.DROPDOWN_BLANK_ATTEMPTS):
                    if attempt:
                        print(f"         第 {attempt + 1} 次尝试本空")
                    last = self._select_dropdown_blank_once(
                        select_wrapper, trigger, target_text, option_index)
                    status = last['status']
                    if status == 'selected':
                        print(f"         验证成功，显示文本: {last['displayed'][:20]}")
                        selected = True
                        break
                    if status == 'menu_missing':
                        print("         下拉菜单未出现")
                        menu_missing += 1
                        # 无法检测菜单，或连续两次都打不开：不再空耗时间，直接走兜底。
                        if not last.get('detectable', True) or menu_missing >= 2:
                            break
                    elif status == 'option_missing':
                        print(f"         未找到选项 '{ans}'")
                    else:
                        print(f"         点击后未生效，显示文本: {last['displayed'][:20]}")
                    _dismiss_open_dropdowns(self.driver)

                if not selected:
                    if last.get('detectable', True):
                        self._log_dropdown_failure(select_wrapper, last, trigger)
                    if last.get('status') == 'not_reflected':
                        print(f"         视觉反馈异常，文本: {last['displayed'][:20]}")
                    display_value = target_text
                    if display_value:
                        print("         尝试备选方案")
                        selected = self._force_select_by_js(select_wrapper, display_value)
                    if not selected and last.get('status') == 'menu_missing':
                        open_failed = True

                if selected:
                    success_count += 1
                    checks.append((i, select_wrapper, last.get('verify_text') or target_text))

            except Exception as e:
                print(f"        处理空{i + 1}失败: {str(e)[:50]}")
                logger.error(f"详细错误: {str(e)}", exc_info=True)
            finally:
                try:
                    _dismiss_open_dropdowns(self.driver)
                except Exception:
                    pass

        if success_count != len(q.banked_blanks):
            if open_failed:
                self.last_dropdown_open_failed = True
                print("      下拉菜单打不开，本题未选上，不会提交")
            return False
        return self._verify_dropdown_blanks(checks)

    def _force_select_by_js(self, select_wrapper, value: str) -> bool:
        """兜底：沿 React Fiber 找到 onChange 直接调用；只有 React 自己把显示文本更新成目标选项才算选上。

        绝不手工改写 .user-answer-text 或选中样式：那样回读必然「成功」，页面实际却没选上，
        提交后整题 0 分（2026-12-14 Skill sharpening 下拉题事故）。
        """
        try:
            js = """
            var wrapper = arguments[0];
            var value = arguments[1];

            var trigger = wrapper.querySelector('.ant-dropdown-trigger, .ant-select-selector, [role="combobox"]') || wrapper;
            if (!trigger) return false;
            // 不再向触发器派发鼠标事件：那样会把本空（或上一空）的下拉菜单重新点开，串到下一空。
            ['input', 'change'].forEach(function(eventType) {
                trigger.dispatchEvent(new Event(eventType, { bubbles: true, cancelable: true }));
            });

            // 不碰显示文本和选中样式：是否真的选上，只看 React 有没有自己重新渲染。
            var reactKey = Object.keys(trigger).find(k => k.startsWith('__react'));
            if (reactKey) {
                var fiber = trigger[reactKey];
                while (fiber) {
                    if (fiber.memoizedProps && fiber.memoizedProps.onChange) {
                        fiber.memoizedProps.onChange(value);
                        return 'react_onChange_triggered';
                    }
                    fiber = fiber.return || fiber._debugOwner;
                }
            }
            return false;
            """

            result = self.driver.execute_script(js, select_wrapper, value)
            print(f"        JS强制设置结果: {result}")
            if result != 'react_onChange_triggered':
                return False

            time.sleep(0.3)
            text_elem = select_wrapper.find_element(By.CSS_SELECTOR, '.user-answer-text')
            raw = text_elem.text if isinstance(text_elem.text, str) else ''
            shown = _normalize_option_text(raw)
            target = _normalize_option_text(value)
            if shown and shown != CLOZE_DROPDOWN_PLACEHOLDER and target and target in shown:
                return True
            print(f"        JS兜底后页面仍显示 '{raw.strip()[:20]}'，未真正选上")
            return False

        except Exception as e:
            print(f"        JS强制设置失败: {str(e)[:50]}")
            return False
