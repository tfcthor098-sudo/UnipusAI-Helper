"""AISolver 的 PublishQuizMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：新版课程测验（quiz）：下拉占位、已有答案判断、提交与结果确认。"""
import re
import time
from typing import List

from selenium.common.exceptions import (
    JavascriptException, NoSuchElementException, TimeoutException, StaleElementReferenceException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.question_models import QuestionType, Question
from unipus_helper.app_runtime import logger
from unipus_helper.answer_executor import mark_whole_text_answer
from unipus_helper.web_helper import WebDriverHelper
from unipus_helper.publish.frame import PublishPlayer, PublishFrameContext

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class PublishQuizMixin:
    QUIZ_SUPPORTED_KINDS = {
        'choice', 'true_false', 'fill', 'dropdown', 'text', 'sorting', 'link_match'
    }
    QUIZ_DROPDOWN_PLACEHOLDERS = frozenset({
        '请选择', '选择', 'select', 'choose', 'pleaseselect', 'pleasechoose',
        'selectone', 'selectanoption', 'chooseone', 'chooseanoption',
    })

    @classmethod
    def _normalize_dropdown_placeholder(cls, text: str) -> str:
        cleaned = re.sub(r'\s+', '', (text or '').strip().lower())
        return re.sub(r'^[\-—–_•·:：.…▼▾⌄<>]+|[\-—–_•·:：.…▼▾⌄<>]+$', '', cleaned)

    def _publish_quiz_has_existing_answer(self, questions: List[Question]) -> bool:
        for question in questions:
            if any(opt.is_selected for opt in question.options):
                return True
            if question.q_type == QuestionType.LINK_MATCH:
                try:
                    if self.publish_executor._link_edge_count(question.group or question.element) > 0:
                        return True
                except Exception:
                    pass
            for inp in question.inputs:
                try:
                    if (inp.get_attribute('value') or '').strip():
                        return True
                except Exception:
                    continue
            if question.q_type == QuestionType.DROPDOWN_SELECT:
                for blank in self.publish_executor._dropdown_blanks(question):
                    try:
                        for inp in blank.find_elements(By.CSS_SELECTOR, 'input, textarea'):
                            if (inp.get_attribute('value') or '').strip():
                                return True
                        for sel in blank.find_elements(By.CSS_SELECTOR, 'select'):
                            val = self._normalize_dropdown_placeholder(sel.get_attribute('value') or '')
                            if val and val not in self.QUIZ_DROPDOWN_PLACEHOLDERS:
                                return True
                        trigger = self.publish_executor._dropdown_trigger(blank)
                        if trigger is not None:
                            text = self._normalize_dropdown_placeholder(PublishPlayer.button_text(trigger))
                            if text and text not in self.QUIZ_DROPDOWN_PLACEHOLDERS:
                                return True
                    except Exception:
                        continue
        return False

    def _publish_quiz_answered_count(self):
        """答题卡「答题卡共计 N 题 X/N」里的已答数 X；读不到返回 None。"""
        try:
            text = self.driver.execute_script('return document.body ? document.body.innerText : "";') or ''
        except WebDriverException:
            return None
        progress = re.search(r'答题卡共计\s*\d+\s*题\s*(\d+)\s*/\s*\d+', str(text))
        return int(progress.group(1)) if progress else None

    def _publish_wait_quiz_progress(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        last_progress = None
        while not self._should_stop():
            try:
                text = self.driver.find_element(By.TAG_NAME, 'body').text
            except (NoSuchElementException, StaleElementReferenceException):
                text = ''
            progress = re.search(r'答题卡共计\s*(\d+)\s*题\s*(\d+)\s*/\s*(\d+)', text)
            if progress:
                total, answered, progress_total = map(int, progress.groups())
                last_progress = (total, answered, progress_total)
                if 0 < total == answered == progress_total and not self._should_stop():
                    print(f'    答题卡确认已答 {answered}/{progress_total}')
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.stop_requested.wait(min(0.25, remaining)):
                break

        reason = '已停止检查' if self._should_stop() else '等待答题卡更新超时'
        if last_progress is None:
            detail = '未能识别已答题数和总题数'
        else:
            total, answered, progress_total = last_progress
            detail = f'最后识别到已答 {answered}/{progress_total}，答题卡共计 {total} 题'
        print(f'    无法确认测试全部答完，不提交（{reason}；{detail}）')
        if not self._should_stop():
            sheet = self._publish_quiz_answer_sheet_diag()
            if sheet:
                print(f'    答题卡明细：{sheet[:300]}')
                logger.warning('单元测试答题卡未全部答完（%s）：%s', detail, sheet)
        return False

    # 只读：找答题卡区域里纯数字题号的叶子节点，按样式类分组（哪种样式是「已答」由人看诊断判断）。
    _QUIZ_ANSWER_SHEET_JS = r"""
        const nums = [];
        for (const el of document.querySelectorAll('body *')) {
            if (el.childElementCount || !/^\d{1,3}$/.test((el.textContent || '').trim())) continue;
            let node = el, inSheet = false;
            for (let i = 0; node && i < 8; i++, node = node.parentElement) {
                if (/答题卡/.test(node.textContent || '') && (node.textContent || '').length < 3000) { inSheet = true; break; }
            }
            if (!inSheet || !el.getClientRects().length) continue;
            const cls = [el, el.parentElement].map(n => n ? String(n.className || '') : '').join('|')
                .replace(/__[\w-]+/g, '').replace(/\s+/g, ' ').trim();
            nums.push([Number(el.textContent.trim()), cls.slice(0, 80)]);
            if (nums.length >= 300) break;
        }
        return nums;
    """

    def _publish_quiz_answer_sheet_diag(self) -> str:
        try:
            items = self.driver.execute_script(self._QUIZ_ANSWER_SHEET_JS)
        except Exception as exc:
            return f'采集失败 {type(exc).__name__}'
        if not isinstance(items, list):
            return ''
        by_class = {}
        for item in items:
            if isinstance(item, (list, tuple)) and len(item) == 2 and type(item[0]) is int:
                by_class.setdefault(str(item[1]) or '无样式', []).append(item[0])
        parts = []
        for cls, numbers in by_class.items():
            numbers = sorted(set(numbers))
            spans, first = [], numbers[0]
            for a, b in zip(numbers, numbers[1:] + [None]):
                if b != a + 1:
                    spans.append(f'{first}' if first == a else f'{first}-{a}')
                    first = b
            parts.append(f'{len(numbers)} 题 [{",".join(spans)}] 样式 {cls}')
        return '；'.join(parts)

    QUIZ_SUBMIT_XPATH = ("//span[normalize-space(.)='提交' or normalize-space(.)='交卷']"
                         " | //button[normalize-space(.)='提交' or normalize-space(.)='交卷']")
    QUIZ_CONFIRM_TIMEOUT = 15.0
    QUIZ_RESULT_TIMEOUT = 30.0
    QUIZ_RESULT_RE = re.compile(r'最终得分\s*[:：]?\s*\d')
    # 在当前文档中查找可见的弹窗：作答校验提示直接返回，确认弹窗点击确认按钮。
    _QUIZ_CONFIRM_JS = r"""
        const clean = t => (t || '').replace(/\s+/g, ' ').trim();
        const vis = el => {
            if (!el || !el.getClientRects || !el.getClientRects().length) return false;
            const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
            return !style || (style.display !== 'none' && style.visibility !== 'hidden');
        };
        const containers = [...document.querySelectorAll(
            '[role="dialog"], .ant-modal, .ant-modal-confirm, .ant-popover, ' +
            '[class*="modal"], [class*="Modal"], [class*="dialog"], [class*="Dialog"]'
        )].filter(el => vis(el) && !/mask/i.test(String(el.className || '')));
        let seen = '';
        for (let i = containers.length - 1; i >= 0; i--) {
            const modal = containers[i];
            const text = clean(modal.innerText);
            if (!text) continue;
            seen = seen || text.slice(0, 120);
            const realModal = modal.matches('[role="dialog"], .ant-modal, .ant-modal-confirm, .ant-popover');
            if (realModal && /还有.{0,12}(未|没有)作答|请先作答|未答完/.test(text)) {
                return {kind: 'validation', text: text.slice(0, 120)};
            }
            const btns = [...modal.querySelectorAll('button, [role="button"], a')].filter(vis);
            for (const b of btns) {
                const label = clean(b.innerText).replace(/\s+/g, '');
                if (/^(确定|确认|确认提交|确定提交|确认交卷|我知道了|好的|ok)$/i.test(label)) {
                    b.click();
                    return {kind: 'confirm', text: text.slice(0, 120), button: label};
                }
            }
        }
        return seen ? {kind: 'modal', text: seen} : null;
    """

    def _publish_quiz_dialog_step(self):
        try:
            res = self.driver.execute_script(self._QUIZ_CONFIRM_JS)
        except (JavascriptException, StaleElementReferenceException):
            return None
        return res if isinstance(res, dict) and res.get('kind') else None

    def _publish_quiz_body_text(self) -> str:
        try:
            text = self.driver.find_element(By.TAG_NAME, 'body').text
        except (NoSuchElementException, StaleElementReferenceException):
            return ''
        return text if isinstance(text, str) else ''

    def _publish_reenter_quiz_frame(self, frame):
        try:
            self.driver.switch_to.frame(frame)
            return frame
        except (StaleElementReferenceException, NoSuchElementException):
            pass
        frames = self.driver.find_elements(By.CSS_SELECTOR, 'iframe[src*="/learner/testing/"]')
        if not frames:
            raise NoSuchElementException('提交后找不到测试 iframe')
        self.driver.switch_to.frame(frames[0])
        return frames[0]

    def _publish_submit_quiz(self, frame) -> str:
        """在测试 iframe 内点提交，再在测试 iframe 与其父文档中寻找确认弹窗，返回成绩页文本；失败返回空串。"""
        candidates = self.driver.find_elements(By.XPATH, self.QUIZ_SUBMIT_XPATH)
        visible = []
        for element in candidates:
            try:
                if element.is_displayed():
                    visible.append(element)
            except StaleElementReferenceException:
                continue
        submit = (visible or candidates or [None])[-1]
        if submit is None:
            print('    未找到测试提交按钮，不提交')
            return ''
        if not WebDriverHelper.safe_click(self.driver, submit):
            print('    点击测试提交按钮失败')
            return ''

        confirm_timeout = float(getattr(self, 'QUIZ_CONFIRM_TIMEOUT', 15.0))
        result_timeout = float(getattr(self, 'QUIZ_RESULT_TIMEOUT', 30.0))
        start = time.monotonic()
        confirmed_at = None
        last_click = None
        confirm_clicks = 0
        last_modal = ''
        while not self._should_stop():
            text = self._publish_quiz_body_text()
            if self.QUIZ_RESULT_RE.search(text):
                return text
            now = time.monotonic()
            # 两次点击确认之间留出弹窗关闭动画时间，避免对同一个弹窗重复确认。
            if confirm_clicks < 3 and (last_click is None or now - last_click >= 1.5):
                step = self._publish_quiz_dialog_step()
                where = '测试页'
                if step is None or step.get('kind') == 'modal':
                    inner = step
                    self.driver.switch_to.parent_frame()
                    try:
                        step = self._publish_quiz_dialog_step()
                    finally:
                        frame = self._publish_reenter_quiz_frame(frame)
                    where = '外层页面'
                    if step is None or step.get('kind') == 'modal':
                        step = step or inner
                kind = (step or {}).get('kind')
                if kind == 'validation':
                    print(f"    平台提示未答完，不提交: {step.get('text', '')[:60]}")
                    return ''
                if kind == 'confirm':
                    confirm_clicks += 1
                    last_click = now
                    confirmed_at = confirmed_at or now
                    print(f"    已在{where}点击确认「{step.get('button', '')}」: {step.get('text', '')[:40]}")
                elif kind == 'modal':
                    last_modal = step.get('text', '')
            elapsed = now - start
            if confirmed_at is None and elapsed >= confirm_timeout:
                detail = f'，页面弹窗内容: {last_modal[:60]}' if last_modal else ''
                print(f'    点击提交后 {confirm_timeout:.0f}s 内未出现确认弹窗，也未生成成绩{detail}')
                return ''
            if confirmed_at is not None and now - confirmed_at >= result_timeout:
                print(f'    已确认提交，但 {result_timeout:.0f}s 内未看到最终得分')
                return ''
            if self.stop_requested.wait(0.5):
                break
        return ''

    def _publish_quiz_elements_connected(self, group, questions: List[Question]) -> bool:
        """题组和各小题节点仍在当前文档里时返回 True；只有明确失活才返回 False（测试桩返回值一律视为存活）。"""
        elements = [group, *(question.element for question in questions if question.element is not None)]
        try:
            alive = self.driver.execute_script(
                'return Array.from(arguments).every(el => !!el && el.isConnected);', *elements)
        except StaleElementReferenceException:
            return False
        return alive is not False

    def _publish_rebind_quiz_group(self, groups, state, original: List[Question], timeout: float = 4.0):
        """按「同类型题组中的序号」在测试 iframe 内重新定位题组，题目内容与原题组一致才返回 (新 state, questions)。"""
        ordinal = state.get('_ordinal')
        if type(ordinal) is not int:
            same_type = [item for item in groups if item['type'] == state['type']]
            ordinal = next((i for i, item in enumerate(same_type) if item is state), -1)
        expected = [AISolver._publish_question_signature(question) for question in original]
        deadline = time.monotonic() + timeout
        while ordinal >= 0 and not self._should_stop():
            try:
                fresh = [item for item in self.publish_parser.collect_groups() if item['type'] == state['type']]
                if ordinal < len(fresh):
                    group = fresh[ordinal]['element']
                    questions = self.publish_parser.parse_group(group, state['type'], 1)
                    if [AISolver._publish_question_signature(q) for q in questions] == expected:
                        mark_whole_text_answer(questions)
                        print('    测试题目节点已被页面重新渲染，已重新定位本组题目')
                        return {**state, 'element': group, '_ordinal': ordinal}, questions
            except StaleElementReferenceException:
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.stop_requested.wait(min(0.25, remaining)):
                break
        print('    测试题目节点已失效，且未能重新定位到内容一致的题组，保留当前进度')
        return None

    def _publish_quiz_fill_group(self, groups, state, questions: List[Question], prepared_items, progress_keys) -> bool:
        """按 AI 答案逐题填写；填写时节点失活就重绑题组，用同一份答案重试当前题（不重问 AI，最多一次）。"""
        mark_whole_text_answer(questions)  # 单题翻译/简答整段写入，正文里的 (2) 不当题号截断
        rebound = False
        for index, ((_, answer), progress_key) in enumerate(zip(prepared_items, progress_keys)):
            if not answer:
                self._track_question(progress_key, 'pending', '本题没有可填写的答案')
                return False
            while True:
                try:
                    filled = self._execute_publish_question(questions[index], answer, progress_key)
                    break
                except StaleElementReferenceException:
                    fresh = None if rebound else self._publish_rebind_quiz_group(groups, state, questions)
                    if fresh is None:
                        raise
                    rebound = True
                    state, questions = fresh
            if not filled:
                return False
        return True

    def _publish_process_quiz(self):
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return False
            links = self.driver.find_elements(By.CSS_SELECTOR, '[data-lexical-node-type="quiz-paper-link"]')
            scoped = self._publish_scoped_groups([{'element': link} for link in links])
            if not scoped:
                return None
            if len(scoped) != 1:
                print('    当前任务包含多个测试，请手动处理')
                return False
            if not self._ai_available():
                print('    单元测试需要 AI 作答，但未配置 AI 接口，跳过该任务')
                self._last_tab_outcome = 'skipped_no_ai'
                return False
            covers = scoped[0]['element'].find_elements(By.CSS_SELECTOR, '[class*="coverContainer"]')
            if not covers or not WebDriverHelper.safe_click(self.driver, covers[0]):
                print('    无法打开单元测试')
                return False
            try:
                WebDriverWait(self.driver, 15).until(lambda d: d.find_elements(By.CSS_SELECTOR, '[class*="acknowledge_btn__"]') or d.find_elements(By.CSS_SELECTOR, 'iframe[src*="/learner/testing/"]'))
                start = self.driver.find_elements(By.CSS_SELECTOR, '[class*="acknowledge_btn__"]')
                if start and not WebDriverHelper.safe_click(self.driver, start[0]):
                    return False
                frame = WebDriverWait(self.driver, 15).until(EC.presence_of_element_located(
                    (By.CSS_SELECTOR, 'iframe[src*="/learner/testing/"]')))
                self.driver.switch_to.frame(frame)
                def is_quiz_result(text, driver=None):
                    if not re.search(r'最终得分\s*[:：]?\s*\d+(?:\.\d+)?', text):
                        return False
                    if driver is None:
                        return True
                    groups = driver.find_elements(By.CSS_SELECTOR, PublishPlayer.GROUP_CSS)
                    editable_group = False
                    for group in groups:
                        if not group.is_displayed():
                            continue
                        button = self.publish_parser.submit_button(group)
                        if button is not None and button.is_displayed() and button.is_enabled():
                            editable_group = True
                            break
                    return not editable_group

                def quiz_ready(driver):
                    text = driver.find_element(By.TAG_NAME, 'body').text
                    if is_quiz_result(text, driver):
                        return text
                    return bool(driver.find_elements(By.CSS_SELECTOR, PublishPlayer.GROUP_CSS))

                ready = WebDriverWait(self.driver, 20).until(quiz_ready)
                text = ready if isinstance(ready, str) else self.driver.find_element(By.TAG_NAME, 'body').text
                if is_quiz_result(text, self.driver):
                    self._quiz_result_score = self._parse_quiz_result_score(text)
                    if getattr(self, '_redo_current_attempt', False) is not True:
                        print('    单元测试已有成绩，保留现有结果')
                        self._track_question_coverage('平台已有测试成绩，但当前流程未读取历史答卷。')
                        return True
                    redo_ready = self._prepare_completed_task_redo()
                    if redo_ready is not True:
                        self._last_tab_outcome = 'redo_unavailable' if redo_ready is False else 'redo_unconfirmed'
                        return False

                    def editable_quiz(driver):
                        if self._should_stop():
                            return True
                        return not is_quiz_result(driver.find_element(By.TAG_NAME, 'body').text, driver)

                    try:
                        WebDriverWait(self.driver, 20, ignored_exceptions=(StaleElementReferenceException,)).until(
                            editable_quiz)
                    except TimeoutException:
                        self._last_tab_outcome = 'redo_unconfirmed'
                        return False
                    if self._should_stop():
                        return False
                    self._quiz_result_score = None
                groups = self.publish_parser.collect_groups()
                parsed = []
                active_passages: List[str] = []
                seen_question_since_passage = False
                for state in groups:
                    kind = state['kind']
                    if kind == 'unknown':
                        kind = self.publish_parser._kind_from_questions(state['element'])
                    if state['type'] == 'rich_text_read_group':
                        chunk = self.publish_parser.collect_passages([state])
                        if chunk:
                            if seen_question_since_passage:
                                active_passages = []
                                seen_question_since_passage = False
                            active_passages.extend(chunk)
                        continue
                    if kind == 'skip':
                        continue
                    if kind not in self.QUIZ_SUPPORTED_KINDS:
                        print(f"    单元测试暂不支持题型: {state['type']}")
                        self._track_question_coverage('测试中有不支持的题型，未列出全部题目。')
                        return False
                    questions = self.publish_parser.parse_group(state['element'], state['type'], 1)
                    progress_keys = self._track_questions(questions, f'第 {len(parsed) + 1} 组')
                    nodes = self.publish_parser._question_nodes(state['element'])
                    mismatch_fill = any(
                        q.q_type == QuestionType.FILL_IN and q.blank_count and q.blank_count != len(q.inputs)
                        for q in questions
                    )
                    if (not questions
                            or (kind != 'link_match' and nodes and len(questions) != len(nodes))
                            or mismatch_fill
                            or self._publish_quiz_has_existing_answer(questions)):
                        print('    测试已有作答或题目解析失败，保留当前进度')
                        for progress_key in progress_keys:
                            self._track_question(progress_key, 'unknown', '有既有作答或解析不完整，未核对本题')
                        self._track_question_coverage('测试未完成预读，后续题目可能未列出。')
                        return False
                    group_passages = [] if state['type'] == 'translation_group' else list(active_passages)
                    seen_question_since_passage = True
                    self._last_question_types = set(getattr(self, '_last_question_types', None) or ()) | {q.q_type for q in questions}
                    parsed.append((state, kind, questions, group_passages, progress_keys))
                if not parsed:
                    return False
                # 单选点击后以答题卡已答数上涨为准（选中样式类名不可靠），finally 里还原
                self.publish_executor.choice_progress_reader = self._publish_quiz_answered_count
                for state, kind, questions, group_passages, progress_keys in parsed:
                    self.ai_client.force_reset('单元测试题组')
                    for passage in group_passages:
                        self.ai_client.add_passage_if_new(passage)
                    if not self._publish_quiz_elements_connected(state['element'], questions):
                        # 前面题目作答/截图改视口后测试页重新渲染，旧节点截图只剩空白，问 AI 前先重绑
                        rebound = self._publish_rebind_quiz_group(groups, state, questions)
                        if rebound is None:
                            return False
                        state, questions = rebound
                    direction = self.publish_parser.group_direction(state['element'])
                    prepared_items = self._publish_prepare_ai_items(
                        state['element'], questions, direction, progress_keys,
                        group_type=state['type'], kind=kind, use_task_media=False,
                    )
                    if prepared_items is None:
                        return False
                    if not self._publish_quiz_fill_group(groups, state, questions, prepared_items, progress_keys):
                        print('    测试未完整填写，保留当前进度')
                        return False
                if not self._publish_wait_quiz_progress() or self._should_stop():
                    self._track_question_coverage('未确认答题卡全部答完，测试未提交。')
                    return False
                text = self._publish_submit_quiz(frame)
                if not text:
                    self._track_question_coverage('已填写完整，但未确认测试提交成功。')
                    return False
                self._quiz_result_score = self._parse_quiz_result_score(text)
                for _, _, _, _, progress_keys in parsed:
                    for progress_key in progress_keys:
                        self._track_question(progress_key, 'done', '测试提交已确认')
                print('    单元测试已提交并生成成绩')
                return True
            except Exception as exc:
                if AISolver._is_fatal_driver_error(exc) or AISolver._is_window_closed_error(exc):
                    raise
                raw = exc.msg if isinstance(exc, WebDriverException) else str(exc)
                message = (raw or '').strip().split('\n', 1)[0][:100]
                print(f'    单元测试处理失败: {type(exc).__name__}' + (f': {message}' if message else ''))
                return False
            finally:
                self.publish_executor.choice_progress_reader = None
