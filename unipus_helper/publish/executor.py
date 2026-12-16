"""新版课程（ucontent / iPublish）答题执行器 PublishAnswerExecutor（继承 AnswerExecutor）。

拆分第 3 步（3B）从 UnipusAI_Helper.py 原样搬入。
"""
import re
import threading
import time
import base64
from typing import List, Optional, Dict, Any, Tuple

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper import app_runtime, window_guard
from unipus_helper.true_false import normalize_true_false as _normalize_tf_answer
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.web_helper import WebDriverHelper, raise_if_unrecoverable
from unipus_helper.page_scripts import RECORD_MIC_JS, _is_selected_css_classes
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.publish.frame import (
    PublishPlayer, PublishFrameContext, _get_publish_iframe_depth, _set_publish_iframe_depth,
)

# 下面的方法会调用 AISolver._is_fatal_driver_error / _is_window_closed_error。AISolver 所在的
# unipus_helper.solver 会 import 本模块，这里不能反过来在顶层 import 它（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class PublishAnswerExecutor(AnswerExecutor):

    RULE_POPUP_TEXTS = ('我知道了', '知道了', '确定')
    last_rejection = ''
    # 单元测试里由 PublishQuizMixin 设置：返回答题卡「已答」题数（读不到为 None），作为单选是否真正记上的权威信号
    choice_progress_reader = None

    def __init__(self, driver, tts=None, stop_requested=None, config=None):
        super().__init__(driver, tts=tts, stop_requested=stop_requested, config=config)

    def _fill_single_choice(self, q: Question, answer: str) -> bool:
        if q.options and q.element.find_elements(By.CSS_SELECTOR, '[data-ipublish-question-type="evaluation"]'):
            letters = self._parse_choice_letters(answer, [opt.letter for opt in q.options])
            if len(letters) != 1:
                return False
            index = next(i for i, opt in enumerate(q.options) if opt.letter == letters[0])
            selected = [opt.element.get_attribute('aria-checked') == 'true' for opt in q.options]
            if selected[index] and (index == len(selected) - 1 or not selected[index + 1]):
                return True
            if not WebDriverHelper.safe_click(self.driver, q.options[index].element):
                return False
            selected = [opt.element.get_attribute('aria-checked') == 'true' for opt in q.options]
            return selected[index] and (index == len(selected) - 1 or not selected[index + 1])
        opt = self._pick_single_choice_option(q, answer)
        return opt is not None and self._click_publish_choice_option(opt)

    # 只读：选项字母节点及所在选项行的选中相关状态（aria / radio / 样式类）。
    PUBLISH_CHOICE_STATE_JS = r"""
        const el = arguments[0];
        if (!el || !el.isConnected) return {connected: false};
        const row = el.closest('[class*="strongListView"], [role="radio"], label') || el;
        const radio = row.querySelector('input[type="radio"], input[type="checkbox"]');
        const cls = n => (n && typeof n.className === 'string') ? n.className : '';
        const aria = row.getAttribute('aria-checked') || el.getAttribute('aria-checked') ||
            (row.querySelector('[aria-checked="true"]') ? 'true' : '');
        return {connected: true, aria, checked: !!(radio && radio.checked), hasRadio: !!radio,
                optClass: cls(el), rowClass: row === el ? '' : cls(row)};
    """

    def _publish_choice_state(self, element) -> Optional[Dict[str, Any]]:
        state = self.driver.execute_script(self.PUBLISH_CHOICE_STATE_JS, element)
        if not isinstance(state, dict) or state.get('connected') is None:
            return None
        if state.get('connected') is False:
            raise StaleElementReferenceException('选项节点已脱离页面（页面重新渲染）')
        return state

    @staticmethod
    def _publish_choice_selected(state: Dict[str, Any], before: Optional[Dict[str, Any]] = None) -> bool:
        if state.get('aria') == 'true' or state.get('checked') is True:
            return True
        classes = f"{state.get('optClass') or ''} {state.get('rowClass') or ''}"
        if _is_selected_css_classes(classes, include_sele_token=True, include_select_token=True):
            return True
        if before is None:
            return False
        # 选中样式名未知时的兜底：点击后选项或选项行多出了新的样式类（悬停/焦点类不算）
        old = set(f"{before.get('optClass') or ''} {before.get('rowClass') or ''}".split())
        return any(not re.search(r'hover|focus', token, re.I) for token in set(classes.split()) - old)

    def _click_publish_element(self, element) -> None:
        try:
            element.click()
        except StaleElementReferenceException:
            raise
        except Exception as exc:
            raise_if_unrecoverable(exc)
            self.driver.execute_script('arguments[0].click();', element)

    def _mouse_click_publish_choice(self, element, row) -> None:
        with window_guard.allow_interaction(self.driver):
            try:
                ActionChains(self.driver).move_to_element(element).pause(0.1).click().perform()
            except StaleElementReferenceException:
                raise
            except Exception as exc:
                raise_if_unrecoverable(exc)
            for target in (element, row):
                if target is not None:
                    self._js_mouse_click(target)

    def _click_publish_choice_option(self, opt) -> bool:
        """点新版单选题的选项并确认选中：字母 → 整行 → 模拟鼠标逐级兜底，仍未选中就输出现场并返回 False。

        12-16 实测单元测试 21 道单选点击「成功」却一道没选上，答题卡只算到 5/26，白跑完全部题目才发现。"""
        element = opt.element
        self.driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});", element)
        before = self._publish_choice_state(element)
        if before is None:  # 读不到状态（脚本无结果）时沿用原来的点击，不做校验
            return WebDriverHelper.safe_click(self.driver, element)
        if self._publish_choice_selected(before):
            return True
        # 12-16 晚复测：选中样式判定仍说「已选」，答题卡却一题没记。测验里改以答题卡已答数上涨为准
        read_progress = self.choice_progress_reader
        progress = read_progress() if callable(read_progress) else None
        row = self.driver.execute_script(
            "const row = arguments[0].closest('[class*=\"strongListView\"], [role=\"radio\"], label');"
            "return row && row !== arguments[0] ? row : null;", element)
        steps = ((lambda: self._click_publish_element(element), 0.15),
                 (lambda: row is not None and self._click_publish_element(row), 0.15),
                 (lambda: self._mouse_click_publish_choice(element, row), 0.25))
        state = before
        for click, pause in steps:
            click()
            if self.stop_requested.wait(pause):
                return False
            state = self._publish_choice_state(element) or {}
            if progress is not None:
                if self._choice_progress_rose(read_progress, progress):
                    return True
            elif not state or self._publish_choice_selected(state, before):
                return True
        detail = (f"optClass={str(state.get('optClass') or '')[:80]} rowClass={str(state.get('rowClass') or '')[:80]} "
                  f"aria={state.get('aria') or '无'} hasRadio={state.get('hasRadio')}"
                  + (f" 答题卡已答={read_progress()}（点击前 {progress}）" if progress is not None else ''))
        print(f"\t选项 {opt.letter} 点击后未确认选中: {detail}")
        app_runtime.logger.warning("新版单选题选项 %s 点击后未确认选中：%s", opt.letter, detail)
        return False

    def _choice_progress_rose(self, read_progress, before: int, timeout: float = 1.5) -> bool:
        """答题卡已答数在 timeout 内超过 before 返回 True（平台更新答题卡有延迟，轮询等待）。"""
        deadline = time.monotonic() + timeout
        while True:
            now = read_progress()
            if isinstance(now, int) and now > before:
                return True
            if time.monotonic() >= deadline or self.stop_requested.wait(0.2):
                return False

    def play_material(self, media, timeout: float = 20.0) -> bool:
        try:
            start = self.driver.execute_script("""
                const media = arguments[0];
                media.currentTime = 0;
                const start = media.currentTime || 0;
                media.muted = true;
                const playing = media.play();
                if (playing && playing.catch) playing.catch(() => {});
                return start;
            """, media)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not self.stop_requested.is_set():
                state = self.driver.execute_script("""
                    const media = arguments[0];
                    return {time: media.currentTime || 0, ended: media.ended,
                            error: !!media.error};
                """, media) or {}
                elapsed = float(state.get('time') or 0) - float(start or 0)
                if elapsed >= 3 or (state.get('ended') and elapsed > 0):
                    return True
                if state.get('error') or self.stop_requested.wait(0.25):
                    break
        except Exception as exc:
            print(f"    材料播放失败: {str(exc)[:80]}")
        finally:
            try:
                self.driver.execute_script('arguments[0].pause();', media)
            except Exception:
                pass
        return False

    def _answer_record(self, q: Question, answer: str = "") -> bool:
        item = q.record_items[0]
        url = (item.get('url') or '').strip()
        if url and item.get('sample') and not self.play_material(item['sample']):
            print("\t样音播放失败")
            return False
        if url:
            data = self._download_record_audio(url)
        else:
            text = (item.get('text') or '').strip() or answer or self._record_reading_text(q)
            data = self._speech_audio(text, 0)
        if not data or self.stop_requested.is_set():
            return False
        started = False
        try:
            prep = self.driver.execute_script(r"""
                const boxes = arguments[0].querySelectorAll('[class*="i-record-count-down_title-wrapper"]');
                for (const box of boxes) {
                    const text = (box.innerText || '').replace(/\s/g, '');
                    const match = text.match(/准备时长(\d{2}):(\d{2})/);
                    if (match) return Number(match[1]) * 60 + Number(match[2]);
                }
                return 3;
            """, q.element)
            prep = max(0.0, min(float(prep), 30.0))
            state = self.driver.execute_async_script(
                RECORD_MIC_JS, base64.b64encode(data).decode(),
                prep + self.RECORD_LEAD_PAD, self.RECORD_MAX_SECONDS)
            if not state or not state.get('ok') or not state.get('dur'):
                print("\t录音注入初始化失败")
                return False
            before = self._publish_record_state(q)
            if not self._click_publish_record(q):
                return False
            started = True
            deadline = time.monotonic() + prep + 15
            while time.monotonic() < deadline and not self.stop_requested.is_set():
                current = self._publish_record_state(q)
                if current.get('calls', 0) > before.get('calls', 0):
                    break
                if self.stop_requested.wait(0.25):
                    break
            else:
                current = {}
            if not current or current.get('calls', 0) <= before.get('calls', 0):
                print("\t录音器未启动，停止本题")
                return False
            if self.stop_requested.wait(float(state['dur']) + 1.0):
                return False
            if not self._click_publish_record(q):
                return False
            started = False
            deadline = time.monotonic() + max(30.0, min(120.0, float(state['dur'])))
            previous = set(before.get('uploaded') or [])
            while time.monotonic() < deadline and not self.stop_requested.is_set():
                current = self._publish_record_state(q)
                if set(current.get('uploaded') or []) - previous:
                    print("\t录音已上传")
                    return True
                if self.stop_requested.wait(0.5):
                    break
            print("\t未能确认录音上传完成，不提交")
        except Exception as exc:
            print(f"\t录音失败: {str(exc)[:80]}")
        finally:
            if started:
                try:
                    self._click_publish_record(q)
                except Exception:
                    pass
        return False

    def _click_publish_record(self, q: Question) -> bool:
        buttons = q.element.find_elements(
            By.CSS_SELECTOR,
            '[class*="i-record_record-wave-wrapper"], [class*="result_re-record-wrapper"], '
            '[class*="i-oral-reply_oral-base-re-record-wrapper"]')
        return bool(buttons and WebDriverHelper.safe_click(self.driver, buttons[0]))

    def _publish_record_state(self, q: Question) -> Dict[str, Any]:
        return self.driver.execute_script("""
            const root = arguments[0];
            return {
                calls: (window.__ucRec && window.__ucRec.calls) || 0,
                uploaded: Array.from(root.querySelectorAll('audio[src]'))
                    .filter(audio => !audio.closest('[class*="answer_sample-audio-wrapper"], ' +
                        '[class*="sample-audio"], [class*="q-oral-vocabulary-content_media"], ' +
                        '[data-lexical-node-type="insert-audio"]'))
                    .map(audio => audio.getAttribute('src') || '')
                    .filter(src => /^https?:/i.test(src))
            };
        """, q.element) or {}

    def publish_record_uploaded(self, q: Question) -> bool:
        return bool(self._publish_record_state(q).get('uploaded'))

    def reveal_group(self, group, stop_requested: Optional[threading.Event] = None) -> bool:
        try:
            contents = self.driver.execute_script("""
                const contents = [];
                for (let el = arguments[0].parentElement; el; el = el.parentElement) {
                    if (el.matches('[data-lexical-node-type="collapsible-content"]'))
                        contents.unshift(el);
                }
                return contents;
            """, group) or []
            for content in contents:
                if stop_requested is not None and stop_requested.is_set():
                    return False
                head = self.driver.execute_script("""
                    const content = arguments[0];
                    const style = getComputedStyle(content);
                    if (!content.hasAttribute('hidden') && style.display !== 'none' &&
                        style.contentVisibility !== 'hidden') return null;
                    return Array.from(content.parentElement.children).find(el =>
                        el.matches('[data-lexical-node-type="collapsible-head"], summary')) || null;
                """, content)
                if head is None:
                    continue
                if not WebDriverHelper.safe_click(self.driver, head):
                    return False
                WebDriverWait(self.driver, 2).until(lambda driver: driver.execute_script("""
                    const el = arguments[0], s = getComputedStyle(el);
                    return !el.hasAttribute('hidden') && s.display !== 'none' &&
                        s.contentVisibility !== 'hidden';
                """, content))
            return True
        except Exception:
            return False

    def execute(self, question: Question, answer: str) -> bool:
        if question.q_type == QuestionType.TRUE_FALSE:
            return self._fill_true_false(question, answer)
        if question.q_type == QuestionType.DROPDOWN_SELECT:
            return self._fill_publish_dropdown(question, answer)
        if question.q_type == QuestionType.LINK_MATCH:
            return self._fill_link_match(question, answer)
        return super().execute(question, answer)

    def _fill_sorting(self, q: Question, answer: str) -> bool:
        selector = '[data-optionid][data-index]'
        if not q.element.find_elements(By.CSS_SELECTOR, selector):
            return super()._fill_sorting(q, answer)
        order = self._parse_sorting_order(answer, [option.letter for option in q.options])
        if not order:
            return False
        ids = {option.letter: option.element.get_attribute('data-optionid') for option in q.options}
        expected = [ids[letter] for letter in order]
        for target, option_id in enumerate(expected):
            if self.stop_requested.is_set():
                return False
            rows = q.element.find_elements(By.CSS_SELECTOR, selector)
            current = [row.get_attribute('data-optionid') for row in rows]
            if current == expected:
                return True
            if option_id not in current:
                return False
            position = current.index(option_id)
            if position == target:
                continue
            row = rows[position]
            self.driver.execute_script('arguments[0].scrollIntoView({block: "center"});', q.element)
            self.driver.execute_async_script("""
                const row = arguments[0], target = arguments[1], done = arguments[2];
                const handle = row.querySelector('[class*="q-drag_dragBox"]');
                if (!handle) { done(false); return; }
                const a = handle.getBoundingClientRect(), b = target.getBoundingClientRect();
                const x = a.left + a.width / 2, y = a.top + a.height / 2;
                const end = b.top + b.height / 2;
                const fire = (node, type, yy, buttons = 1) => node.dispatchEvent(
                    new MouseEvent(type, {view: window, bubbles: true, cancelable: true,
                        clientX: x, clientY: yy, button: 0, buttons}));
                fire(handle, 'mousedown', y);
                setTimeout(() => {
                    fire(document, 'mousemove', y - 12);
                    setTimeout(() => {
                        fire(document, 'mousemove', end);
                        setTimeout(() => {
                            fire(document, 'mouseup', end, 0);
                            done(true);
                        }, 250);
                    }, 150);
                }, 150);
            """, row, rows[target])
            self.stop_requested.wait(0.2)
        return [row.get_attribute('data-optionid') for row in
                q.element.find_elements(By.CSS_SELECTOR, selector)] == expected

    def _fill_fill_in(self, q: Question, answer: str) -> bool:
        if q.blank_count and q.blank_count != len(q.inputs):
            print("\t空位与输入框数量不一致，不填写该题")
            return False
        return self._fill_required_inputs(q.inputs, self._parse_banked_answer(answer, len(q.inputs)))

    def _fill_text(self, q: Question, answer: str) -> bool:
        if len(q.inputs) <= 1:
            return super()._fill_text(q, answer)
        return self._fill_required_inputs(q.inputs, self._parse_banked_answer(answer, len(q.inputs)))

    LINK_STUB_JS = """
    if (!window.__unipusLinkStub) {
      window.__unipusLinkStub = true;
      const noop = function () { return false; };
      ['setPointerCapture', 'releasePointerCapture'].forEach((name) => {
        try { Element.prototype[name] = noop; } catch (e) {}
      });
      try { Element.prototype.hasPointerCapture = function () { return true; }; } catch (e) {}
    }
    return true;
    """

    LINK_ONCE_JS = """
    const group = arguments[0];
    const sourceId = arguments[1];
    const targetId = arguments[2];
    const steps = 12;
    const nodeOf = (id) => group.querySelector('.react-flow__node[data-id="' + id + '"]');
    const sourceNode = nodeOf(sourceId);
    const targetNode = nodeOf(targetId);
    if (!sourceNode || !targetNode) return 'no-node';
    const sourceHandle = sourceNode.querySelector('.react-flow__handle');
    const targetHandle = targetNode.querySelector('.react-flow__handle');
    if (!sourceHandle || !targetHandle) return 'no-handle';
    const centerOf = (el) => {
      const box = el.getBoundingClientRect();
      return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    };
    const from = centerOf(sourceHandle);
    const to = centerOf(targetHandle);
    const fire = (el, type, point, buttons) => {
      el.dispatchEvent(new MouseEvent(type, {
        bubbles: true, cancelable: true, composed: true,
        clientX: point.x, clientY: point.y,
        button: 0, buttons: buttons, view: window,
      }));
    };
    fire(sourceHandle, 'mousedown', from, 1);
    for (let step = 1; step <= steps; step++) {
      fire(sourceHandle, 'mousemove', {
        x: from.x + (to.x - from.x) * step / steps,
        y: from.y + (to.y - from.y) * step / steps,
      }, 1);
    }
    fire(targetHandle, 'mousemove', to, 1);
    fire(targetHandle, 'mouseup', to, 0);
    return 'ok';
    """

    LINK_EDGES_JS = "return arguments[0].querySelectorAll('.react-flow__edge').length;"

    def _link_stub(self) -> None:
        try:
            self.driver.execute_script(self.LINK_STUB_JS)
        except Exception:
            pass

    def _link_edge_count(self, group) -> int:
        try:
            return int(self.driver.execute_script(self.LINK_EDGES_JS, group) or 0)
        except Exception:
            return 0

    @staticmethod
    def _parse_link_answer(answer: str, prompt_count: int,
                           option_count: int) -> List[Tuple[int, str]]:
        pairs: List[Tuple[int, str]] = []
        seen = set()
        for number, letter in re.findall(r'(\d+)\s*[.\-:：)）]?\s*([A-Za-z])', answer or ''):
            index = int(number) - 1
            position = ord(letter.upper()) - 65
            if not (0 <= index < prompt_count and 0 <= position < option_count):
                continue
            if index in seen:
                continue
            seen.add(index)
            pairs.append((index, letter.upper()))
        return pairs

    def _fill_link_match(self, q: Question, answer: str) -> bool:
        group = q.group or q.element
        prompts = [item for item in q.link_items if item.get('side') == 'right']
        options = [item for item in q.link_items if item.get('side') == 'left']
        if not prompts or not options:
            print("\t连线匹配：画布节点不完整，跳过")
            return False
        letter_to_item = {chr(65 + index): item for index, item in enumerate(options)}
        pairs = self._parse_link_answer(answer, len(prompts), len(options))
        if not pairs:
            print("\t连线匹配：未能从回答里解析出配对，跳过")
            return False
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", group)
        except Exception:
            pass
        self._link_stub()
        before = self._link_edge_count(group)
        linked = 0
        for index, letter in pairs:
            source = prompts[index]
            target = letter_to_item.get(letter)
            if not target:
                continue
            try:
                result = self.driver.execute_script(
                    self.LINK_ONCE_JS, group, source.get('id'), target.get('id'))
            except Exception as exc:
                print(f"\t连线匹配：{index + 1}→{letter} 异常 {type(exc).__name__}")
                continue
            time.sleep(0.35)
            now = self._link_edge_count(group)
            if result == 'ok' and now > before:
                linked += 1
                before = now
            else:
                print(f"\t连线匹配：{index + 1}→{letter} 未生成连线（{result}）")
        after = self._link_edge_count(group)
        print(f"\t连线匹配：连上 {linked} 组，画布共 {after} 条连线（提示 {len(prompts)} 条）")
        return after >= len(prompts)

    def _fill_required_inputs(self, inputs: List[Any], answers: List[str]) -> bool:
        self._verified_input_count = 0
        if not inputs or len(answers) != len(inputs) or not all(answers):
            print("\t答案不完整，不填写该题")
            return False
        for index, (inp, answer) in enumerate(zip(inputs, answers), 1):
            print(f"\t空{index}: {answer[:80]}")
            if not self._fill_text_input_verified(inp, answer):
                print(f"\t空{index}: 写入后校验失败")
                return False
            self._verified_input_count = index
        return True

    def _fill_text_input_verified(self, inp, ans: str) -> bool:
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});", inp)
            time.sleep(0.2)
        except Exception as exc:
            if AISolver._is_fatal_driver_error(exc) or AISolver._is_window_closed_error(exc):
                raise

        for _ in range(2):
            if self.stop_requested.is_set():
                return False
            if self._type_by_keyboard(inp, ans):
                return True
        return False

    def _type_by_keyboard(self, inp, ans: str) -> bool:
        try:
            self.driver.execute_script("arguments[0].focus();", inp)
            time.sleep(0.2)
            inp.send_keys(Keys.CONTROL, 'a')
            inp.send_keys(Keys.DELETE)
            current = inp.get_attribute('value') or ''
            for _ in range(len(current)):
                inp.send_keys(Keys.BACKSPACE)
            if self.typing_interval > 0:
                for character in ans:
                    if self.stop_requested.is_set():
                        return False
                    inp.send_keys(character)
                    if self.stop_requested.wait(self.typing_interval):
                        return False
            else:
                inp.send_keys(ans)
            inp.send_keys(Keys.TAB)
            time.sleep(0.2)
            if self._input_value_matches(inp, ans, raise_on_read_error=True):
                return True
            print("\t输入框回读值与预期不一致")
            return False
        except Exception as exc:
            if AISolver._is_fatal_driver_error(exc) or AISolver._is_window_closed_error(exc):
                raise
            print(f"\t输入框操作失败（{type(exc).__name__}）")
            return False

    @staticmethod
    def normalize_true_false(answer: str) -> str:
        return _normalize_tf_answer(answer)

    def _fill_true_false(self, question: Question, answer: str) -> bool:
        letter = self.normalize_true_false(answer)
        if not letter:
            print(f"\t判断题答案无法识别: {str(answer)[:40]!r}")
            return False
        for option in question.options:
            if option.letter.upper() == letter:
                print(f"\t选择 {option.letter}（{option.text}）")
                return WebDriverHelper.safe_click(self.driver, option.element)
        return False

    def _fill_publish_dropdown(self, question: Question, answer: str) -> bool:
        blanks = self._dropdown_blanks(question)
        if not blanks:
            return self._fill_fill_in(question, answer)
        answers = self._parse_banked_answer(answer, len(blanks))
        if len(answers) != len(blanks) or not all(answers):
            print("\t下拉填空答案不完整，不填写该题")
            return False
        filled = 0
        for blank, value in zip(blanks, answers):
            if value and self._select_dropdown_value(blank, value):
                filled += 1
        if filled < len(blanks):
            print(f"\t下拉填空仅选中 {filled}/{len(blanks)} 个")
            return False
        return True

    def _dropdown_blanks(self, question: Question) -> List[Any]:
        try:
            return question.element.find_elements(
                By.CSS_SELECTOR, 'span[data-dig-empty-id]')
        except Exception:
            return []

    def _select_dropdown_value(self, blank, value: str) -> bool:
        trigger = self._dropdown_trigger(blank)
        if trigger is not None:
            if self._select_trigger_option(trigger, value):
                return True

        optional_inputs = []
        try:
            elements = blank.find_elements(By.CSS_SELECTOR, 'input, textarea, select')
        except Exception:
            elements = []
        for element in elements:
            try:
                tag = (element.tag_name or '').lower()
                readonly = (element.get_attribute('readonly') or '').strip().lower()
                disabled = (element.get_attribute('disabled') or '').strip().lower()
            except Exception:
                continue
            if tag == 'select':
                if self._select_native_option(element, value):
                    return True
                continue
            if readonly in ('true', 'readonly') or disabled == 'true':
                continue
            optional_inputs.append(element)

        for element in optional_inputs:
            if self._fill_text_input_verified(element, value):
                return True

        if not WebDriverHelper.safe_click(self.driver, trigger or blank):
            return False
        time.sleep(0.6)
        if self._click_dropdown_option(value):
            return True
        for element in optional_inputs:
            if self._fill_text_input_verified(element, value):
                return True
        try:
            ActionChains(self.driver).send_keys('\ue00c').perform()
        except Exception:
            pass
        return False

    @staticmethod
    def _dropdown_trigger(blank):
        selectors = (
            '[class*="selectTrigger"]',
            '[class*="digEmptySelectView"]',
            '[role="combobox"]',
            '[class*="select"]',
        )
        for css in selectors:
            try:
                candidates = blank.find_elements(By.CSS_SELECTOR, css)
            except Exception:
                continue
            for element in candidates:
                try:
                    if element.is_displayed():
                        return element
                except Exception:
                    continue
        return None

    DROPDOWN_POPUP_CSS = ('[class*="digEmptySelectView_dropdownContent"], '
                          '[class*="digEmptySelectView_dropdown"]')

    def _visible_dropdown_popup(self):
        try:
            candidates = self.driver.find_elements(By.CSS_SELECTOR,
                                                   self.DROPDOWN_POPUP_CSS)
        except Exception:
            return None
        for element in candidates:
            try:
                rect = element.rect
                if element.is_displayed() and rect.get('height', 0) > 10:
                    return element
            except Exception:
                continue
        return None

    def _nearest_dropdown_trigger(self, popup):
        try:
            popup_rect = popup.rect
            triggers = self.driver.find_elements(
                By.CSS_SELECTOR, '[class*="selectTrigger"], [role="combobox"]')
        except Exception:
            return None
        best = None
        best_distance = None
        for trigger in triggers:
            try:
                if not trigger.is_displayed():
                    continue
                rect = trigger.rect
                distance = (abs(rect['x'] - popup_rect['x'])
                            + abs(rect['y'] - popup_rect['y']))
            except Exception:
                continue
            if best_distance is None or distance < best_distance:
                best, best_distance = trigger, distance
        return best

    def _wait_dropdown_popup(self, timeout: float = 1.6):
        deadline = time.time() + timeout
        while time.time() < deadline:
            popup = self._visible_dropdown_popup()
            if popup is not None:
                return popup
            time.sleep(0.12)
        return None

    def _dropdown_chevron(self, trigger):
        try:
            return trigger.find_element(By.CSS_SELECTOR,
                                        '[class*="close-icon"], [class*="icon"]')
        except Exception:
            return None

    def _js_mouse_click(self, element) -> None:
        self.driver.execute_script("""
        const el = arguments[0];
        ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(function (type) {
            el.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true, view: window}));
        });
        """, element)

    def _close_visible_dropdowns(self, max_rounds: int = 4) -> None:
        for round_index in range(max_rounds):
            popup = self._visible_dropdown_popup()
            if popup is None:
                return
            trigger = self._nearest_dropdown_trigger(popup)
            if trigger is None:
                return
            if app_runtime.DEBUG_MODE:
                try:
                    text = PublishPlayer.button_text(trigger)
                except Exception:
                    text = ''
                print(f" [dd] 关闭弹层 第{round_index + 1}轮: trigger={text!r} "
                      f"h={popup.rect.get('height')}")
            try:
                ActionChains(self.driver).move_to_element(trigger).pause(0.15).click().perform()
            except Exception:
                WebDriverHelper.safe_click(self.driver, trigger)
            time.sleep(0.55)
            if self._visible_dropdown_popup() is None:
                return
            try:
                self._js_mouse_click(trigger)
            except Exception:
                return
            time.sleep(0.55)

    def _open_dropdown(self, trigger) -> bool:
        self._close_visible_dropdowns()
        chevron = self._dropdown_chevron(trigger)
        targets = [trigger]
        if chevron is not None:
            targets.append(chevron)
        for target in targets:
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                    target)
                time.sleep(0.2)
            except Exception:
                pass
            strategies = (
                ('actionchains', lambda t=target: ActionChains(self.driver)
                    .move_to_element(t).pause(0.2).click().perform()),
                ('native', lambda t=target: t.click()),
                ('js-events', lambda t=target: self._js_mouse_click(t)),
            )
            for name, action in strategies:
                try:
                    action()
                except Exception as exc:
                    if app_runtime.DEBUG_MODE:
                        print(f" [dd] {name} 点击失败: {str(exc).splitlines()[0][:60]}")
                    continue
                if self._wait_dropdown_popup(1.3) is not None:
                    if app_runtime.DEBUG_MODE:
                        print(f" [dd] 弹层已打开（{name}）")
                    return True
        if app_runtime.DEBUG_MODE:
            print(" [dd] 所有打开方式都没能打开弹层")
        return False

    _DROPDOWN_PLACEHOLDER_CHROME = frozenset({
        '请选择', '请选择...', '请选择…', '请作答', '点击选择',
        'please select', 'please choose', 'select one', 'choose one',
        'select an option', 'choose an option', 'click to select',
        '...', '…', '-', '--',
    })

    def _dropdown_options_from_popup(self) -> List[str]:
        popup = self._visible_dropdown_popup()
        if popup is None:
            return []
        options = []
        try:
            items = popup.find_elements(By.CSS_SELECTOR, '[class*="optionItem"]')
        except Exception:
            items = []
        for item in items:
            try:
                if not item.is_displayed():
                    continue
                text = re.sub(r'\s+', ' ', item.text or '').strip()
            except Exception:
                continue
            if (text and 0 < len(text) <= 160
                    and text.lower() not in self._DROPDOWN_PLACEHOLDER_CHROME
                    and text not in options):
                options.append(text)
        return options

    def collect_dropdown_options(self, blank) -> List[str]:
        trigger = self._dropdown_trigger(blank)
        if trigger is None:
            if app_runtime.DEBUG_MODE:
                print(" [dd] 没找到下拉触发器")
            return []
        popup = self._visible_dropdown_popup()
        if popup is None:
            if not self._open_dropdown(trigger):
                return []
            popup = self._visible_dropdown_popup()
        options = self._dropdown_options_from_popup() if popup is not None else []
        if app_runtime.DEBUG_MODE:
            print(f" [dd] 候选数量: {len(options)}")
        self._close_visible_dropdowns()
        return options[:20]

    def _select_trigger_option(self, trigger, value: str) -> bool:
        target = re.sub(r'\s+', '', value or '').lower()
        if not target:
            return False
        try:
            current = re.sub(r'\s+', '', PublishPlayer.button_text(trigger)).lower()
        except Exception:
            current = ''
        if current == target:
            return True

        if not self._open_dropdown(trigger):
            return False
        popup = self._visible_dropdown_popup()
        if popup is None:
            return False
        items = []
        try:
            items = popup.find_elements(By.CSS_SELECTOR, '[class*="optionItem"]')
        except Exception:
            items = []

        match = None
        for item in items:
            try:
                if not item.is_displayed():
                    continue
                text = re.sub(r'\s+', '', PublishPlayer.button_text(item)).lower()
            except Exception:
                continue
            if not text:
                continue
            if text == target:
                match = item
                break
        chosen = match
        if chosen is None:
            self._close_visible_dropdowns()
            return False

        clicked = False
        try:
            ActionChains(self.driver).move_to_element(chosen).pause(0.15).click().perform()
            clicked = True
        except Exception:
            clicked = WebDriverHelper.safe_click(self.driver, chosen)
        time.sleep(0.5)
        try:
            updated = re.sub(r'\s+', '', PublishPlayer.button_text(trigger)).lower()
        except Exception:
            updated = ''
        if not clicked or updated != target:
            try:
                self._js_mouse_click(chosen)
                clicked = True
            except Exception:
                pass
            time.sleep(0.5)
            try:
                updated = re.sub(r'\s+', '', PublishPlayer.button_text(trigger)).lower()
            except Exception:
                updated = ''
        self._close_visible_dropdowns()
        if not clicked:
            return False
        return updated == target

    @staticmethod
    def _select_native_option(select, value: str) -> bool:
        target = re.sub(r'\s+', '', value or '').lower()
        if not target:
            return False
        try:
            options = select.find_elements(By.TAG_NAME, 'option')
        except Exception:
            return False
        for option in options:
            text = re.sub(r'\s+', '', PublishPlayer.button_text(option)).lower()
            if not text:
                continue
            if text == target:
                try:
                    option.click()
                    return True
                except Exception:
                    continue
        return False

    def _click_dropdown_option(self, value: str) -> bool:
        target = re.sub(r'\s+', '', (value or '')).lower()
        if not target:
            return False
        selectors = (
            '[role="option"]',
            '.ant-select-item-option',
            '[class*="option"]',
            '[class*="OptionItem"]',
            'li',
        )
        for css in selectors:
            try:
                candidates = self.driver.find_elements(By.CSS_SELECTOR, css)
            except Exception:
                continue
            for element in candidates[:300]:
                try:
                    if not element.is_displayed():
                        continue
                    text = re.sub(r'\s+', '', PublishPlayer.button_text(element)).lower()
                except Exception:
                    continue
                if text == target:
                    if WebDriverHelper.safe_click(self.driver, element):
                        return True
        return False

    def find_submit_button(self, group):
        if group is None:
            return None
        try:
            buttons = group.find_elements(By.CSS_SELECTOR, PublishPlayer.SUBMIT_CSS)
        except Exception:
            return None
        for button in buttons:
            try:
                if button.is_displayed():
                    return button
            except Exception:
                continue
        return None

    @staticmethod
    def button_is_submitted(button) -> bool:
        return PublishPlayer.button_is_submitted(button)

    REJECTION_HINTS = ('正确率未达到', '正确率不足', '正确率未达', '未达到60%', '未达到 60%')

    def rejection_message(self) -> str:
        script = """
        const hints = arguments[0];
        const out = [];
        for (const el of document.querySelectorAll('body *')) {
            if (el.children.length > 2) continue;
            const t = (el.innerText || '').trim();
            if (!t || t.length > 120) continue;
            if (!hints.some(h => t.indexOf(h) >= 0)) continue;
            const r = el.getBoundingClientRect();
            if (!r.width || !r.height) continue;
            out.push(t.replace(/\\s+/g, ' ').slice(0, 120));
            if (out.length >= 2) break;
        }
        return out;
        """
        messages = []
        try:
            messages = self.driver.execute_script(script, list(self.REJECTION_HINTS)) or []
        except Exception:
            messages = []
        if not messages:
            in_content = False
            prev_depth = _get_publish_iframe_depth(self.driver)
            try:
                in_content = self.driver.execute_script('return window !== window.top;') is True
                PublishPlayer.reset(self.driver)
                messages = self.driver.execute_script(script, list(self.REJECTION_HINTS)) or []
            except Exception:
                messages = []
            finally:
                if in_content and PublishFrameContext(self.driver).enter() and prev_depth > 1:
                    _set_publish_iframe_depth(self.driver, prev_depth)
        return ' | '.join(messages)

    def submit(self, group=None, timeout: float = 20.0, resolver=None) -> bool:
        self.last_rejection = ''
        if group is None:
            return False
        button = self.find_submit_button(group)
        if button is None:
            print("\t未找到该题目组的提交按钮")
            return False
        if self.button_is_submitted(button):
            return True
        print("\t点击「提交」...")
        if not WebDriverHelper.safe_click(self.driver, button):
            print("\t点击提交按钮失败")
            return False
        return self.wait_graded(group, timeout, resolver)

    def wait_graded(self, group, timeout: float = 20.0, resolver=None) -> bool:
        deadline = time.time() + timeout
        current = group
        while time.time() < deadline:
            if resolver is not None:
                try:
                    PublishFrameContext(self.driver).enter()
                    fresh = resolver()
                    if fresh is not None:
                        current = fresh
                except Exception:
                    pass
            try:
                button = self.find_submit_button(current)
                if button is not None and self.button_is_submitted(button):
                    return True
                if current.find_elements(By.CSS_SELECTOR, '[class*="answerPreview"]'):
                    return True
            except StaleElementReferenceException:
                current = group
            except Exception:
                pass
            rejection = self.rejection_message()
            if rejection:
                self.last_rejection = rejection
                print(f"\t平台拒绝提交：{rejection}")
                return False
            time.sleep(0.5)
        print("\t提交后未检测到已批改状态，请人工确认")
        return False

    def dismiss_rules_popup(self, max_candidates: int = 400) -> bool:
        PublishPlayer.reset(self.driver)
        script = r"""
        const labels = arguments[0], limit = arguments[1];
        const visible = el => {
            const rect = el.getBoundingClientRect(), style = getComputedStyle(el);
            return rect.width > 0 && rect.height > 0 &&
                style.display !== 'none' && style.visibility !== 'hidden';
        };
        const textOf = el => (el.innerText || '').replace(/\s+/g, '');
        const selectors = ['.ipublish-modal', '[role="dialog"]', '[class*="modal"], [class*="dialog"]'];
        for (const selector of selectors) {
            for (const modal of [...document.querySelectorAll(selector)].slice(0, limit)) {
                if (!visible(modal) || !textOf(modal).includes('单元学习规则')) continue;
                if (arguments[2]) return true;
                for (const css of ['button, [role="button"], [class*="btn"]', 'a, span, div']) {
                    const buttons = [...modal.querySelectorAll(css)].slice(0, limit);
                    for (const button of buttons) {
                        if (visible(button) && !button.disabled && labels.includes(textOf(button))) {
                            return button;
                        }
                    }
                }
            }
        }
        return arguments[2] ? false : null;
        """
        try:
            button = self.driver.execute_script(script, list(self.RULE_POPUP_TEXTS),
                                                max_candidates, False)
            if button is None:
                return False
        except Exception:
            return False
        try:
            ActionChains(self.driver).move_to_element(button).click().perform()
        except Exception:
            if not WebDriverHelper.safe_click(self.driver, button):
                return False
        try:
            WebDriverWait(self.driver, 2, poll_frequency=0.1).until(
                lambda driver: not driver.execute_script(
                    script, list(self.RULE_POPUP_TEXTS), max_candidates, True))
        except Exception:
            return False
        print("    已关闭「本单元学习规则」弹窗")
        return True
