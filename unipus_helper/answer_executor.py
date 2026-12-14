"""传统课程（一般播放器）答题执行器 AnswerExecutor，以及整段写入标记 mark_whole_text_answer。

拆分第 3 步（3A）从 UnipusAI_Helper.py 原样搬入；类未拆分，以免改变方法解析顺序。
"""
import os
import re
import tempfile
import threading
import time
import base64
import urllib.request
from typing import List, Optional, Dict, Any, Tuple

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import (
    CJK_CHAR_PATTERN, is_expression_bank_question, trim_partial_translation_answer, _is_redo_label,
)
from unipus_helper import window_guard
from unipus_helper.page_scripts import (
    CLOZE_DROPDOWN_PLACEHOLDER, DROPDOWN_POLL_SECONDS, DROPDOWN_DIAGNOSE_JS, _find_visible_dropdown_menus,
    _dismiss_open_dropdowns, _open_dropdown_for_trigger, _normalize_option_text, _visible_dropdown_options,
    _dropdown_option_label, _resolve_dropdown_trigger, VOCAB_CARD_JS, VOCAB_NEXT_JS, record_button_selectors,
    find_record_buttons, RECORD_MIC_JS, RECORD_ROW_STATE_JS, ORAL_ALOUD_STATE_JS,
)
from unipus_helper.web_helper import Selectors, WebDriverHelper, raise_if_unrecoverable
from unipus_helper.tts import TTSEngine
from unipus_helper.writing_rules import strip_markdown


def mark_whole_text_answer(questions: List[Question]) -> bool:
    """全页只有一道单输入框写作/简答题时，标记整段回答直接写入，不按题号切分。

    同一页有多道题时（AI 回答里会有 1. 2. 分别对应各题），必须保持按题号拆分。
    """
    single = (len(questions) == 1
              and questions[0].q_type in (QuestionType.TEXT, QuestionType.MY_VOICE_TEXT)
              and len(questions[0].inputs) == 1)
    for question in questions:
        question.whole_text_answer = single
    return single


class AnswerExecutor:

    ANSWER_LABEL_PATTERN = r'(?:My voice文字作答|写作题|简答题|选词/选择填空|填空题|答案|选词填空|翻译|Answer)'
    # 题号后的分隔符：点号后不能紧跟数字（排除 3.5），冒号后不能紧跟数字（排除 10:00、2:1）；
    # 「1.3.14」这种题号直接接小数的写法仍按题号处理。
    NUMBER_SEPARATOR_PATTERN = r'(?:\.(?!\d)|\.(?=\d+\.\d)|[、\)\]]|[:：](?!\d))'
    # 带「空 / Blank」前缀的题号语义明确，冒号后可直接跟数字答案（空1：3.14）。
    LABELED_NUMBER_SEPARATOR_PATTERN = r'(?:\.(?!\d)|\.(?=\d+\.\d)|[、\)\]:：])'
    # 纯数字题号限 1~3 位且前后不连数字，四位年份（in 2026.）不会被当成题号。
    NUMBER_PREFIX_PATTERN = (r'空\s*\d{1,3}(?!\d)\s*' + LABELED_NUMBER_SEPARATOR_PATTERN
                             + r'|(?<!\d)\d{1,3}(?!\d)\s*' + NUMBER_SEPARATOR_PATTERN
                             + r'|Blank\s*\d{1,3}(?!\d)\s*' + LABELED_NUMBER_SEPARATOR_PATTERN)

    def __init__(self, driver, tts: Optional["TTSEngine"] = None, stop_requested=None,
                 config=None):
        self.driver = driver
        self.tts = tts
        self.stop_requested = stop_requested if stop_requested is not None else threading.Event()
        # 最近一次 execute 是否属于「答案已有，但写进输入框后回读不一致」；上层据此不再重新请求 AI。
        self.last_text_write_failed = False
        # 最近一次 execute 是否属于「下拉菜单打不开」（AI 答案没问题，是页面交互失败）；上层据此不再重新请求 AI。
        self.last_dropdown_open_failed = False
        self.apply_config(config)

    def apply_config(self, config) -> None:
        """设置配置并按学习节奏重算逐字输入间隔；保存配置后热更新也走这里。"""
        self.config = config
        self.typing_interval = 0.0
        if getattr(config, 'study_pacing_enabled', False):
            from unipus_helper.study_pacing import typing_interval_seconds
            self.typing_interval = typing_interval_seconds(
                getattr(config, 'typing_speed_cpm', 180))

    def execute(self, question: Question, answer: str) -> bool:
        executors = {
            QuestionType.SINGLE_CHOICE: self._fill_single_choice,
            QuestionType.LISTENING_CHOICE: self._fill_single_choice,
            QuestionType.VIDEO_CHOICE: self._fill_single_choice,
            QuestionType.VOCABULARY_TEST: self._fill_single_choice,
            QuestionType.MULTIPLE_CHOICE: self._fill_multiple_choice,
            QuestionType.SORTING: self._fill_sorting,
            QuestionType.BANKED_CLOZE: self._fill_banked_cloze,
            QuestionType.DROPDOWN_SELECT: self._fill_dropdown_select,
            QuestionType.FILL_IN: self._fill_fill_in,
            QuestionType.TEXT: self._fill_text,
            QuestionType.MY_VOICE_TEXT: self._fill_text,
            QuestionType.LISTENING_FILL_IN: self._fill_listening_fill_in,
            QuestionType.MATCHING: self._fill_matching,
            QuestionType.PARAGRAPH_MATCH: self._fill_paragraph_match,
            QuestionType.RECORD: self._answer_record,
            QuestionType.ORAL_ALOUD: self._answer_oral_aloud,
        }

        executor = executors.get(question.q_type, self._fill_unknown)
        self.last_text_write_failed = False
        self.last_dropdown_open_failed = False
        return executor(question, answer)

    def _fill_single_choice(self, q: Question, answer: str) -> bool:
        valid_letters = [opt.letter or chr(65 + idx) for idx, opt in enumerate(q.options)]
        letters = self._parse_choice_letters(answer, valid_letters)
        if not letters:
            letters = self._letters_from_option_text(answer, q)
            if letters:
                print(f"\t答案不是字母，已按选项原文反查: {letters}")
        if len(letters) != 1:
            print(f"\t单选题需要一个有效选项，收到: {answer}")
            return False
        answer_letter = letters[0]

        print(f"\t寻找选项: {answer_letter}")
        print(f"\t可用选项: {[opt.letter for opt in q.options]}")

        for opt in q.options:
            if opt.letter.upper() == answer_letter.upper():
                print(f"\t点击选项 {opt.letter}: {opt.text[:30]}...")
                return WebDriverHelper.safe_click(self.driver, opt.element)

        try:
            idx = ord(answer_letter.upper()) - ord('A')
            if 0 <= idx < len(q.options):
                opt = q.options[idx]
                print(f"\t通过索引匹配选项 {opt.letter}: {opt.text[:30]}...")
                return WebDriverHelper.safe_click(self.driver, opt.element)
        except:
            pass

        return False

    def _fill_multiple_choice(self, q: Question, answer: str) -> bool:
        letters = self._parse_choice_letters(answer, [opt.letter for opt in q.options])
        if not letters:
            letters = self._letters_from_option_text(answer, q)
            if letters:
                print(f"\t答案不是字母，已按选项原文反查: {letters}")
        if not letters:
            print(f"\t多选题答案没有有效的选项组合: {answer}")
            return False
        for opt in q.options:
            should_select = opt.letter.upper() in letters
            if opt.is_selected != should_select:
                if not WebDriverHelper.safe_click(self.driver, opt.element):
                    return False
                opt.is_selected = should_select
        return True

    def _fill_sorting(self, q: Question, answer: str) -> bool:
        order = self._parse_sorting_order(answer, [opt.letter for opt in q.options])
        if not order:
            return False

        print(f"\t排序答案: {' '.join(order)}")
        if self._apply_sorting_by_react(q, order):
            return True

        if self._apply_sorting_by_drag(q, order):
            return True

        if self._apply_sorting_by_js(q, order):
            return True

        return False

    def _parse_sorting_order(self, answer: str, valid_letters: List[str]) -> List[str]:
        valid = [letter.upper() for letter in valid_letters if letter]
        valid_set = set(valid)
        if not valid:
            return []

        single_answer = re.fullmatch(r'\s*\d+\s*[.、:：)\]]\s*([A-Z][A-Z\s,，、;；>→-]*)\s*', answer.upper())
        if single_answer:
            answer = single_answer.group(1)
        numbered = re.findall(r'\d+\s*[.、)\]]\s*([A-Z])\b', answer.upper())
        candidates = numbered if numbered else re.findall(r'\b([A-Z])\b', answer.upper())

        if len(candidates) < len(valid):
            compact = re.findall(r'[A-Z]+', answer.upper())
            for chunk in compact:
                letters = [ch for ch in chunk if ch in valid_set]
                if len(letters) >= len(valid):
                    candidates = letters
                    break

        order = []
        for letter in candidates:
            letter = letter.upper()
            if letter in valid_set and letter not in order:
                order.append(letter)

        return order if len(order) == len(valid) else []

    def _get_sorting_items(self, q: Question) -> List[Dict[str, Any]]:
        items = []
        elems = q.element.find_elements(By.CSS_SELECTOR, '.sequence-reply-view-item-text')
        for elem in elems:
            text = elem.text.strip()
            letter = ""
            try:
                spans = elem.find_elements(By.TAG_NAME, 'span')
                if spans:
                    letter = spans[0].text.strip().replace('.', '').replace(')', '').upper()
            except:
                pass
            if not letter:
                match = re.match(r'^([A-Z])[\s.、)]*', text)
                if match:
                    letter = match.group(1).upper()
            if letter:
                items.append({'letter': letter, 'element': elem})
        return items

    def _current_sorting_order(self, q: Question) -> List[str]:
        return [item['letter'] for item in self._get_sorting_items(q)]

    def _apply_sorting_by_react(self, q: Question, order: List[str]) -> bool:
        js = """
        const root = arguments[0];
        const order = arguments[1];
        const wrapper = root.matches('.sortable-list-wrapper, .sequence-view')
            ? root
            : root.querySelector('.sortable-list-wrapper') || root.querySelector('.sequence-view');
        if (!wrapper) return false;
        const fiberKey = Object.keys(wrapper).find(k => k.startsWith('__reactFiber$'));
        if (!fiberKey) return false;

        let fiber = wrapper[fiberKey];
        let sortable = null;
        let component = null;
        for (let depth = 0; depth < 12 && fiber; depth++, fiber = fiber.return) {
            const props = fiber.memoizedProps;
            const state = fiber.memoizedState;
            if (!sortable && props && typeof props.onSortEnd === 'function') sortable = fiber;
            if (!component && state && Array.isArray(state.options)) component = fiber;
            if (sortable && component) break;
        }
        if (!sortable || !component) return false;

        const currentOptions = () => (
            (component.stateNode && component.stateNode.state && component.stateNode.state.options)
            || component.memoizedState.options
            || []
        );
        let options = currentOptions();
        if (!order.every(letter => options.some(opt => opt.value === letter))) return false;

        for (let i = 0; i < order.length; i++) {
            options = currentOptions();
            const from = options.findIndex(opt => opt.value === order[i]);
            if (from >= 0 && from !== i) sortable.memoizedProps.onSortEnd({oldIndex: from, newIndex: i});
        }
        return true;
        """
        try:
            if not self.driver.execute_script(js, q.element, order):
                return False
            time.sleep(0.4)
            return self._current_sorting_order(q) == order
        except Exception as e:
            print(f"\tReact 排序失败: {str(e)[:60]}")
            return False

    def _apply_sorting_by_drag(self, q: Question, order: List[str]) -> bool:
        try:
            for target_index, target_letter in enumerate(order):
                items = self._get_sorting_items(q)
                current_order = [item['letter'] for item in items]
                if current_order == order:
                    return True
                if target_index >= len(items) or current_order[target_index] == target_letter:
                    continue

                source = next((item['element'] for item in items if item['letter'] == target_letter), None)
                target = items[target_index]['element']
                if not source or not target:
                    return False

                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", source)
                time.sleep(0.2)
                ActionChains(self.driver).click_and_hold(source).pause(0.2).move_to_element(target).pause(0.2).release().perform()
                time.sleep(0.5)

            return self._current_sorting_order(q) == order
        except Exception as e:
            print(f"\t拖拽排序失败: {str(e)[:60]}")
            return False

    def _apply_sorting_by_js(self, q: Question, order: List[str]) -> bool:
        js = """
        const root = arguments[0];
        const order = arguments[1];
        const wrapper = root.querySelector('.sortable-list-wrapper') || root.querySelector('.sequence-view');
        if (!wrapper) return false;

        const children = Array.from(wrapper.children);
        const pairs = [];
        for (let i = 0; i < children.length; i++) {
            const node = children[i];
            if (!node.classList.contains('sequence-reply-view-item-text')) continue;
            const letterText = (node.querySelector('span')?.textContent || node.textContent || '').trim();
            const letter = (letterText.match(/[A-Z]/) || [''])[0];
            const numberNode = i > 0 && children[i - 1].classList.contains('sortable-list-question-no')
                ? children[i - 1]
                : null;
            if (letter) pairs.push({ letter, numberNode, itemNode: node });
        }

        const byLetter = new Map(pairs.map(pair => [pair.letter, pair]));
        if (!order.every(letter => byLetter.has(letter))) return false;

        order.forEach((letter, index) => {
            const pair = byLetter.get(letter);
            if (pair.numberNode) {
                const strong = pair.numberNode.querySelector('strong');
                if (strong) strong.textContent = String(index + 1);
                wrapper.appendChild(pair.numberNode);
            }
            wrapper.appendChild(pair.itemNode);
        });

        ['input', 'change', 'mouseup', 'drop', 'dragend', 'sortupdate'].forEach(type => {
            wrapper.dispatchEvent(new Event(type, { bubbles: true }));
        });

        const reactKey = Object.keys(wrapper).find(key => key.startsWith('__reactProps$'));
        if (reactKey) {
            const props = wrapper[reactKey];
            if (props && typeof props.onChange === 'function') props.onChange(order);
            if (props && typeof props.onSortEnd === 'function') props.onSortEnd({ oldIndex: 0, newIndex: 0 });
        }

        return Array.from(wrapper.querySelectorAll('.sequence-reply-view-item-text'))
            .map(node => ((node.querySelector('span')?.textContent || node.textContent || '').match(/[A-Z]/) || [''])[0])
            .join('') === order.join('');
        """
        try:
            result = self.driver.execute_script(js, q.element, order)
            time.sleep(0.5)
            return bool(result) and self._current_sorting_order(q) == order
        except Exception as e:
            print(f"\tJS排序失败: {str(e)[:60]}")
            return False

    def _fill_banked_cloze(self, q: Question, answer: str) -> bool:
        words = self._parse_banked_answer(answer, len(q.banked_blanks))
        is_phrase_mode = q.is_phrase_mode

        print(f"\t解析答案: {words}")
        print(f"\t填空数量: {len(q.banked_blanks)}")
        print(f"\t模式: {'短语' if is_phrase_mode else '单词'}")

        success_count = 0

        for i, (blank, word) in enumerate(zip(q.banked_blanks, words)):
            if blank['input'] and word:
                try:
                    clean_word = word.strip()
                    clean_word = self._strip_given_prefix(blank.get('hint', ''), clean_word)
                    if not getattr(self, '_exact_official_mode', False):
                        matched = self._match_to_option(
                            clean_word, q.banked_options, is_phrase_mode,
                            allow_rewrite=not is_expression_bank_question(q))
                        if matched:
                            clean_word = matched
                            print(f"        匹配到选项: {clean_word}")

                    self.driver.execute_script(
                        "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                        blank['input']
                    )
                    time.sleep(0.05)

                    if not self._fill_text_input_verified(blank['input'], clean_word):
                        print(f"        空{i + 1}: 写入后校验失败，跳过该空")
                        continue

                    print(f"        空{i + 1}: {clean_word}")
                    success_count += 1

                except Exception as e:
                    raise_if_unrecoverable(e)
                    error_msg = str(e)
                    print(f"      填空 {i + 1} 失败:{error_msg[:50]} ")
                    logger.error(f"详细错误: {error_msg}", exc_info=True)

        return bool(q.banked_blanks) and success_count == len(q.banked_blanks)

    def _match_to_option(self, answer: str, options: List[str], is_phrase_mode: bool,
                         allow_rewrite: bool = True) -> Optional[str]:
        if not answer or not options:
            return None

        answer_lower = answer.lower().strip()
        if not answer_lower:
            return None
        valid_options = [opt for opt in options if isinstance(opt, str) and opt.strip()]
        if not valid_options:
            return None

        for opt in valid_options:
            if opt.lower().strip() == answer_lower:
                return answer if not allow_rewrite else opt

        if is_phrase_mode:
            for opt in valid_options:
                opt_lower = opt.lower().strip()
                if '...' in opt_lower or '…' in opt_lower or '_' in opt_lower:
                    parts = [p.strip() for p in re.split(r'\.\.\.|…|_', opt_lower) if p.strip()]
                    for part in parts:
                        if len(part) >= 2 and (answer_lower.startswith(part[:3]) or part.startswith(answer_lower[:3])):
                            return answer
                    continue

                if answer_lower in opt_lower and len(answer_lower) >= 4:
                    if not allow_rewrite:
                        continue
                    return opt
                if opt_lower and opt_lower in answer_lower:
                    return answer
        else:
            for opt in valid_options:
                opt_lower = opt.lower().strip()
                if len(opt_lower) < 2:
                    continue
                if answer_lower.startswith(opt_lower[:3]):
                    if (answer_lower == opt_lower + 's' or
                            answer_lower == opt_lower + 'es' or
                            answer_lower == opt_lower + 'd' or
                            answer_lower == opt_lower + 'ed' or
                            answer_lower == opt_lower + 'ing' or
                            answer_lower == opt_lower[:-1] + 'ies' or
                            answer_lower == opt_lower[:-1] + 'ied' or
                            answer_lower == opt_lower[:-1] + 'ing' or
                            answer_lower == opt_lower + opt_lower[-1] + 'ed' or
                            answer_lower == opt_lower + opt_lower[-1] + 'ing'):
                        return answer

                if len(answer_lower) >= 2 and opt_lower.startswith(answer_lower[:3]):
                    if (opt_lower == answer_lower + 's' or
                            opt_lower == answer_lower + 'es' or
                            opt_lower == answer_lower + 'd' or
                            opt_lower == answer_lower + 'ed' or
                            opt_lower == answer_lower + 'ing'):
                        return opt

        return None

    def _fill_fill_in(self, q: Question, answer: str) -> bool:
        answers = self._parse_banked_answer(answer, len(q.inputs))
        print(f"\t解析答案: {answers}")
        print(f"\t输入框数量: {len(q.inputs)}")

        success_count = 0
        for i, inp in enumerate(q.inputs):
            ans = answers[i] if i < len(answers) else ""
            if ans:
                hint = ""
                if i < len(q.banked_blanks):
                    hint = q.banked_blanks[i].get('hint') or ''
                stripped = self._strip_given_prefix(hint, ans)
                if stripped != ans:
                    print(f"\t空{i + 1}: 去掉已给出的「{hint}」-> {stripped}")
                    ans = stripped
                print(f"\t空{i + 1}: {ans}")
                if self._fill_text_input_verified(inp, ans):
                    success_count += 1
                else:
                    print(f"\t空{i + 1}: 写入后校验失败")
            else:
                print(f"\t空{i + 1}: (空)")

        if q.inputs and success_count < len(q.inputs):
            print(f"\t只填写 {success_count}/{len(q.inputs)} 个空，不提交")
        return bool(q.inputs) and success_count == len(q.inputs)

    @staticmethod
    def _strip_given_prefix(hint: str, answer: str) -> str:
        text = (answer or "").strip()
        prefix = (hint or "").strip()
        if not text or not prefix:
            return text
        if len(text) > len(prefix) and text[:len(prefix)].lower() == prefix.lower():
            return text[len(prefix):].lstrip()
        return text

    @classmethod
    def _extract_answer_by_number(cls, answer: str, question_number: int) -> str:
        # 不再先把句中数字统一换行：只认「行首题号」或「同行内的下一题号 / 题型标签+题号」
        # 作为本题结尾，正文里的 10:00、No. 88、in 2026.、2:1、3.5 都不会截断答案。
        answer = (answer or '').strip()
        label = rf'(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)'
        number_prefix = cls._number_prefix_pattern(question_number)
        next_number = cls._number_prefix_pattern(question_number + 1)
        inline_next = (
            rf'|\s*(?<![$\w]){label}?{next_number}'
            if cls._allows_inline_next_number(answer, question_number) else ''
        )
        boundary = (
            rf'(?=\n[ \t]*{label}?(?:{cls.NUMBER_PREFIX_PATTERN})'
            rf'{inline_next}'
            rf'|\s*(?<![$\w]){label}(?:{cls.NUMBER_PREFIX_PATTERN})'
            rf'|\s*$)'
        )
        for start in (rf'(?:^|(?<=\n))[ \t]*{label}?{number_prefix}',
                      rf'(?<![$\w]){label}?{number_prefix}'):
            match = re.search(rf'{start}\s*(.+?){boundary}', answer, re.DOTALL | re.I)
            if match:
                return cls._clean_extracted_answer(match.group(1))

        lines = [l.strip() for l in answer.split('\n') if l.strip()]
        for line in lines:
            clean = re.sub(
                rf'^(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{cls.NUMBER_PREFIX_PATTERN})\s*',
                '',
                line,
                flags=re.I
            ).strip()
            if clean and not re.match(r'^\d', clean):
                if re.match(rf'^(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?{number_prefix}', line, re.I):
                    return cls._clean_extracted_answer(clean)

        return ""

    @classmethod
    def _allows_inline_next_number(cls, answer: str, question_number: int) -> bool:
        """同一行里出现的「下一题题号」能否当作本题结尾。

        AI 分行作答时，真正的下一题会另起一行；此时正文里同一行的 chapter 2. 之类不算题号。
        只有回答挤在一行（如 1. alpha 2. beta），或下一题题号不在行首、但后面还有
        更大的行首题号（如 1. A 2. B\\n3. C）时，才按同行题号切分。
        """
        label = rf'(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?'
        line_numbers = set()
        for match in re.finditer(rf'\n[ \t]*{label}(?:{cls.NUMBER_PREFIX_PATTERN})', answer or '', re.I):
            digits = re.search(r'\d+', match.group(0))
            if digits:
                line_numbers.add(int(digits.group(0)))
        if not line_numbers:
            return True
        following = question_number + 1
        return following not in line_numbers and following < max(line_numbers)

    @classmethod
    def _normalize_answer_labels(cls, answer: str) -> str:
        return re.sub(
            rf'(?<!^)(?<![$\w])\s+((?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{cls.NUMBER_PREFIX_PATTERN}))',
            r'\n\1',
            answer.strip(),
            flags=re.I
        )

    @classmethod
    def _clean_extracted_answer(cls, answer: str) -> str:
        if not answer:
            return ""
        answer = re.sub(rf'^{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*', '', answer.strip(), flags=re.I)
        answer = re.sub(rf'^(?:{cls.NUMBER_PREFIX_PATTERN})\s*', '', answer.strip(), flags=re.I)
        answer = re.sub(rf'\s*{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*$', '', answer.strip(), flags=re.I)
        return answer.strip()

    @classmethod
    def _number_prefix_pattern(cls, number: int) -> str:
        sep, labeled = cls.NUMBER_SEPARATOR_PATTERN, cls.LABELED_NUMBER_SEPARATOR_PATTERN
        return (rf'(?:空\s*{number}(?!\d)\s*{labeled}|(?<!\d){number}(?!\d)\s*{sep}'
                rf'|Blank\s*{number}(?!\d)\s*{labeled})')

    RECORD_LEAD_PAD = 0.8
    RECORD_RETRY_PAD = 1.3
    RECORD_MIN_SCORE = 60
    RECORD_MAX_SECONDS = 105.0
    RECORD_AUDIO_CACHE: Dict[str, bytes] = {}

    def _answer_record(self, q: Question, answer: str = "") -> bool:
        items = list(q.record_items or [])
        if not items:
            print("\t没有找到录音条目")
            return False
        if items[0].get('role_play'):
            return self._answer_role_play(q)
        if items[0].get('vocab'):
            return self._answer_vocabulary_read_aloud(q)

        self._dismiss_record_popup()
        probe = self.driver.execute_async_script(RECORD_MIC_JS, "", self.RECORD_LEAD_PAD, 0)
        if not probe or not probe.get("ok"):
            print(f"\t录音注入初始化失败: {probe}")
            return False

        texts = self._record_speech_texts(q, answer)
        if not any((item.get('url') or '').strip() for item in items):
            print("\t录音题没有原声，用 TTS 朗读页面原文")

        for idx in range(len(items)):
            try:
                self._record_one_item(q, idx, texts)
            except Exception as exc:
                print(f"\t第 {idx + 1} 条录音失败: {str(exc)[:80]}")
                logger.error("录音题执行失败", exc_info=True)

        missing = [i for i in range(len(items)) if not self._row_done(q, i)]
        if missing:
            print(f"\t有 {len(missing)} 条没有录制结果，补录: {[i + 1 for i in missing]}")
            for idx in missing:
                try:
                    self._record_one_item(q, idx, texts)
                except Exception:
                    logger.error("录音题补录失败", exc_info=True)

        done = sum(1 for i in range(len(items)) if self._row_done(q, i))
        print(f"\t录音题完成 {done}/{len(items)} 条")
        return done == len(items)

    ORAL_ALOUD_COUNTDOWN = 130
    ORAL_ALOUD_TIMEOUT = 420

    def _answer_oral_aloud(self, q: Question, answer: str = "") -> bool:
        if self.stop_requested.is_set():
            return False
        item = (q.record_items or [{}])[0]
        text = (item.get('text') or '').strip() or self._record_reading_text(q)
        if not text:
            print("\t朗读题没有读到原文，跳过")
            return False
        if not self._tts().enabled:
            print("\t朗读题需要 TTS，TTS 已关闭，跳过")
            return False
        state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
        if (state.get('score') or '').strip():
            print(f"\t朗读题已有得分 {state.get('score')}，跳过")
            return True
        data = self._speech_audio(text, self.RECORD_MAX_SECONDS)
        if not data:
            return False
        payload = base64.b64encode(data).decode('ascii')
        probe = self.driver.execute_async_script(
            RECORD_MIC_JS, payload, self.RECORD_LEAD_PAD, self.RECORD_MAX_SECONDS)
        if not probe or not probe.get('ok'):
            print(f"\t朗读音频注入失败: {probe}")
            return False
        self._oral_stop_after = float(probe.get('dur') or 0) + 1.0
        print("\t朗读题：开始强制流程（约 4 分钟）")
        if not self._oral_aloud_start(q):
            return False
        score = self._wait_oral_aloud(q)
        if score is None:
            print("\t朗读题等待超时，没有拿到分数")
            return False
        print(f"\t朗读题得分 {score}")
        return True

    def _oral_aloud_start(self, q: Question) -> bool:
        state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
        label = (state.get('btn') or '').strip()
        if state.get('recording') or (label and label != 'start'):
            return True
        try:
            button = q.element.find_element(By.CSS_SELECTOR, '.p-oral-aloud-button .button-start')
        except Exception:
            try:
                button = self.driver.find_element(
                    By.CSS_SELECTOR, '.p-oral-aloud-button .button-start')
            except Exception:
                print("\t找不到朗读题的 start 按钮")
                return False
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'})", button)
            time.sleep(0.3)
            button.click()
        except Exception as exc:
            print(f"\t点击 start 失败: {str(exc)[:60]}")
            return False
        return True

    def _wait_oral_aloud(self, q: Question) -> Optional[float]:
        start = time.time()
        active_start = None
        stopped = False
        while time.time() - start < self.ORAL_ALOUD_TIMEOUT:
            if self.stop_requested.is_set():
                return None
            try:
                state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
            except Exception:
                state = {}
            raw = (state.get('score') or '').strip()
            if raw:
                try:
                    return float(raw)
                except ValueError:
                    return 0.0
            label = (state.get('timer') or state.get('btn') or '').strip()
            match = re.search(r'(\d{1,2}):(\d{2})', label)
            active = bool(match and (int(match.group(1)) > 0 or int(match.group(2)) > 0))
            if active:
                if active_start is None:
                    active_start = time.time()
                stop_after = getattr(self, '_oral_stop_after', 0.0)
                if not stopped and stop_after and time.time() - active_start >= stop_after:
                    stopped = True
                    try:
                        btn = q.element.find_element(By.CSS_SELECTOR, '.record-icon.button-record')
                        self.driver.execute_script('arguments[0].click()', btn)
                        print("\t朗读录音结束，点击停止")
                    except Exception:
                        try:
                            btn = self.driver.find_element(By.CSS_SELECTOR, '.record-icon.button-record')
                            self.driver.execute_script('arguments[0].click()', btn)
                            print("\t朗读录音结束，点击停止")
                        except Exception:
                            pass
            time.sleep(2)
        return None

    def _answer_vocabulary_read_aloud(self, q: Question) -> bool:
        if self.stop_requested.is_set():
            return False
        first = (q.record_items or [{}])[0]
        total = int(first.get('vocab_total') or 0) or 0
        if total <= 0:
            print("\t未读到词汇卡片总数，停止以免遗漏卡片")
            return False
        print(f"\t词汇跟读：共 {total} 张卡片，使用页面原声逐张跟读（不调用 AI）")

        self._dismiss_record_popup()
        probe = self.driver.execute_async_script(
            RECORD_MIC_JS, "", self.RECORD_LEAD_PAD, 0)
        if not probe or not probe.get("ok"):
            print(f"\t录音注入初始化失败: {probe}")
            return False

        try:
            current = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            if int(current.get('index') or 0) != 1:
                if not self.driver.execute_script(VOCAB_NEXT_JS, q.element, True):
                    print("\t无法返回第一张词汇卡片，停止")
                    return False
        except Exception:
            return False

        done = 0
        for index in range(1, total + 1):
            info = self._wait_vocab_card(q, index)
            if not info:
                print(f"\t第 {index} 张卡片尚未就绪，停止")
                break
            word = (info.get('word') or '').strip()
            ok = self._record_vocab_card(q, info)
            if not ok and not self.stop_requested.is_set():
                print(f"\t词汇跟读 [{index}/{total}] {word} 首次失败，重试一次...")
                if not self.stop_requested.wait(0.5):
                    retry_info = self._wait_vocab_card(q, index)
                    if retry_info and retry_info.get('recording'):
                        retry_info = self._stop_vocab_recording_if_active(q, retry_info)
                        if retry_info:
                            retry_info = self._wait_vocab_card(q, index)
                    if retry_info and not retry_info.get('recording'):
                        ok = self._record_vocab_card(q, retry_info)
                        info = retry_info
            print(f"\t词汇跟读 [{index}/{total}] {word} -> {'OK' if ok else '失败'}")
            if not ok or self.stop_requested.is_set():
                break
            done += 1
            if index == total:
                if int(info.get('slideCount') or 0) > total:
                    try:
                        self.driver.execute_script(VOCAB_NEXT_JS, q.element)
                        self.stop_requested.wait(1.5)
                    except Exception:
                        pass
                break

            try:
                moved = self.driver.execute_script(VOCAB_NEXT_JS, q.element)
            except Exception:
                moved = ''
            if not moved:
                print("\t找不到下一张卡片的切换方式，停止")
                break

        print(f"\t词汇跟读完成 {done}/{total} 张")
        return done == total and not self.stop_requested.is_set()

    def _stop_vocab_recording_if_active(self, q: Question, info: Optional[Dict] = None) -> Optional[Dict]:
        current = info
        if current is None:
            try:
                current = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            except Exception:
                return None
        if not current.get('recording'):
            return current
        buttons = self._vocab_record_buttons(q)
        if buttons:
            WebDriverHelper.safe_click(self.driver, buttons[0])
        for _ in range(12):
            if self.stop_requested.wait(0.25):
                return None
            try:
                latest = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            except Exception:
                return None
            if latest and not latest.get('recording'):
                return latest
        return current

    def _wait_vocab_card(self, q: Question, index: int) -> Optional[Dict]:
        for _ in range(24):
            if self.stop_requested.is_set():
                return None
            try:
                info = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
                if (int(info.get('index') or 0) == index
                        and (info.get('word') or '').strip() and info.get('hasButton')
                        and self._vocab_record_buttons(q)):
                    return info
            except Exception:
                pass
            if self.stop_requested.wait(0.25):
                return None
        return None

    def _vocab_record_buttons(self, q: Question) -> List[Any]:
        try:
            slide = q.element.find_element(By.CSS_SELECTOR, '.swiper-slide-active')
            return find_record_buttons(self.driver, slide)
        except Exception:
            return []

    def _wait_vocab_upload(self, q: Question, baseline: Dict,
                           timeout: float = 30.0) -> bool:
        previous = set(baseline.get('recordings') or [])
        for _ in range(max(1, int(timeout * 4))):
            if self.stop_requested.is_set():
                return False
            try:
                info = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
                if info and (info.get('index') != baseline.get('index')
                             or info.get('word') != baseline.get('word')):
                    return False
                uploaded = any(src.startswith(('http://', 'https://')) and src not in previous
                               for src in info.get('recordings') or [])
                if uploaded and not info.get('recording'):
                    return True
            except Exception:
                pass
            if self.stop_requested.wait(0.25):
                return False
        return False

    def _record_vocab_card(self, q: Question, info: Dict) -> bool:
        if self.stop_requested.is_set():
            return False
        word = (info.get('word') or '').strip()
        raw = info.get('audio') or ''
        url = raw.split('#')[0].strip()
        duration = float(info.get('duration') or 0) or 1.2
        data = (self._download_record_audio(url) if url
                else self._speech_audio(word, 0))
        if not data:
            print(f"\t{word}: {'原声下载失败' if url else 'TTS 生成失败'}")
            return False

        payload = base64.b64encode(data).decode()
        state = self.driver.execute_async_script(
            RECORD_MIC_JS, payload, self.RECORD_LEAD_PAD, 0)
        if not state or not state.get('ok'):
            print(f"\t{word}: 音频注入失败 {state}")
            return False
        clip = float(state.get('dur') or 0) or (duration + self.RECORD_LEAD_PAD)

        try:
            baseline = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
        except Exception:
            return False
        if baseline.get('index') != info.get('index') or baseline.get('word') != word:
            return False
        buttons = self._vocab_record_buttons(q)
        if not buttons:
            print(f"\t{word}: 没找到录音按钮")
            return False
        button = buttons[0]
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", button)
        except Exception:
            pass
        if self.stop_requested.wait(0.2):
            return False
        if not WebDriverHelper.safe_click(self.driver, button):
            print(f"\t{word}: 点击录音失败")
            return False
        interrupted = self.stop_requested.wait(clip + 0.8)
        buttons = self._vocab_record_buttons(q)
        if not buttons or not WebDriverHelper.safe_click(self.driver, buttons[0]):
            print(f"\t{word}: 点击停止失败")
            return False
        if interrupted or self.stop_requested.is_set():
            return False
        if not self._wait_vocab_upload(q, baseline):
            print(f"\t{word}: 未确认本次录音上传完成")
            return False
        return True

    def _record_row(self, item: Dict):
        row_index = (item or {}).get('row_index')
        if not isinstance(row_index, int) or row_index < 0:
            return None
        try:
            rows = self.driver.find_elements(By.CSS_SELECTOR, '.oral-study-sentence')
            if not rows:
                rows = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    '.question-video-dub-pc .question-common-abs-reply > .item')
        except Exception:
            return None
        if row_index >= len(rows):
            return None
        return rows[row_index]

    def _record_button(self, q: Question, idx: int = 0):
        items = q.record_items or []
        buttons = find_record_buttons(self.driver, q.element)
        if len(buttons) == len(items) and idx < len(buttons):
            return buttons[idx]
        row = self._record_row(items[idx] if idx < len(items) else {})
        if row is not None:
            row_buttons = find_record_buttons(self.driver, row)
            if row_buttons:
                return row_buttons[0]
        return buttons[idx] if idx < len(buttons) else None

    def _row_state(self, q: Question, idx: int) -> Optional[dict]:
        try:
            return self.driver.execute_script(
                RECORD_ROW_STATE_JS, q.element, idx, list(record_button_selectors()))
        except Exception:
            items = q.record_items or []
            row = self._record_row(items[idx]) if idx < len(items) else None
            if row is None:
                return None
            try:
                return self.driver.execute_script(
                    RECORD_ROW_STATE_JS, row, 0, list(record_button_selectors()))
            except Exception:
                return None

    @staticmethod
    def _row_recorded(state: dict, baseline: Optional[dict] = None) -> bool:
        if not state:
            return False
        if state.get('score') is not None:
            return True
        if state.get('recorded'):
            return True
        if baseline:
            return (state.get('blob') or 0) > (baseline.get('blob') or 0) or \
                   (state.get('uploaded') or 0) > (baseline.get('uploaded') or 0)
        return False

    def _row_done(self, q: Question, idx: int) -> bool:
        return self._row_recorded(self._row_state(q, idx) or {})

    def _record_reading_text(self, q: Question) -> str:
        parts = [(item.get('text') or '').strip() for item in (q.record_items or [])]
        joined = ' '.join(part for part in parts if part).strip()
        if joined:
            return joined[:600]
        lines = [(line or '').strip() for line in (q.text or '').splitlines()]
        english = [line for line in lines
                   if re.search(r'[A-Za-z]{3}', line)
                   and not CJK_CHAR_PATTERN.search(line)]
        return ' '.join(english)[:600]

    def _record_speech_texts(self, q: Question, answer: str) -> List[str]:
        count = len(q.record_items or [])
        if count <= 0:
            return []
        text = (answer or '').strip() or self._record_reading_text(q)
        texts = self._split_speech(text, count) if text and count > 1 else [text] * count
        return [(item.get('text') or '').strip() or texts[idx]
                for idx, item in enumerate(q.record_items)]

    @staticmethod
    def _split_speech(text: str, count: int) -> List[str]:
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', text or '') if s.strip()]
        if len(sentences) <= 1:
            return [text] + [''] * (count - 1)
        size = max(1, -(-len(sentences) // count))
        chunks = [' '.join(sentences[i:i + size]) for i in range(0, len(sentences), size)]
        chunks = [chunk for chunk in chunks if chunk]
        while len(chunks) < count:
            chunks.append('')
        return chunks[:count]

    def _tts(self) -> TTSEngine:
        if getattr(self, 'tts', None) is None:
            self.tts = TTSEngine()
        return self.tts

    def _speech_audio(self, text: str, idx: int) -> Optional[bytes]:
        text = (text or '').strip()
        if not text:
            print(f"\t第 {idx + 1} 条: 没有可朗读的稿件")
            return None
        engine = self._tts()
        fmt, data = engine.synthesize(text, self.RECORD_MAX_SECONDS)
        if not data:
            print(f"\t第 {idx + 1} 条: TTS 合成失败（{engine.last_error or '未知原因'}）")
            return None
        print(f"\t第 {idx + 1} 条: TTS 生成 {fmt} 音频 {len(data)} 字节")
        return data

    def _record_one_item(self, q: Question, idx: int, texts: Optional[List[str]] = None) -> bool:
        items = q.record_items or []
        if idx >= len(items):
            return False
        item = items[idx]
        url = (item.get('url') or '').strip()
        max_dur = 0.0
        if url:
            data = self._download_record_audio(url)
            if not data:
                print(f"\t第 {idx + 1} 条: 参考音频下载失败")
                return False
        else:
            text = texts[idx] if texts and idx < len(texts) else ''
            data = self._speech_audio(text, idx)
            if not data:
                return False
            max_dur = self.RECORD_MAX_SECONDS

        payload = base64.b64encode(data).decode()
        baseline = self._row_state(q, idx) or {}
        last_state = None
        pads = (self.RECORD_LEAD_PAD, self.RECORD_RETRY_PAD) if url else (self.RECORD_LEAD_PAD,)
        for pad in pads:
            state = self.driver.execute_async_script(RECORD_MIC_JS, payload, pad, max_dur)
            if not state or not state.get("ok"):
                print(f"\t第 {idx + 1} 条: 音频注入失败 {state}")
                return False
            clip = float(state.get("dur") or 0) or (float(item.get('duration') or 0) + pad)

            button = self._record_button(q, idx)
            if button is None:
                print(f"\t第 {idx + 1} 条: 录音按钮已消失")
                return False
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", button)
            time.sleep(0.3)
            if not WebDriverHelper.safe_click(self.driver, button):
                print(f"\t第 {idx + 1} 条: 点击录音失败")
                return False
            time.sleep(clip + 1.0)
            stop_button = self._record_button(q, idx)
            if stop_button is None or not WebDriverHelper.safe_click(
                    self.driver, stop_button):
                print(f"\t第 {idx + 1} 条: 点击停止失败")

            timeout = max(30.0, min(120.0, clip * 1.2))
            last_state = self._wait_record_finish(q, idx, timeout=timeout, baseline=baseline)
            score = (last_state or {}).get('score')
            if score is None:
                if last_state and self._row_recorded(last_state, baseline):
                    print(f"\t第 {idx + 1} 条: 已录制（{clip:.1f}s，未返回分数）")
                    return True
                print(f"\t第 {idx + 1} 条: 未拿到录制结果（可能录音未被识别）")
            else:
                print(f"\t第 {idx + 1} 条: 得分 {score}")
                if int(score) >= self.RECORD_MIN_SCORE:
                    return True
            time.sleep(0.6)
            if last_state is None:
                break
        return bool(last_state) and self._row_recorded(last_state, baseline)

    def _wait_record_score(self, q: Question, idx: int, timeout: float = 20.0) -> Optional[int]:
        state = self._wait_record_finish(q, idx, timeout=timeout)
        return state.get('score') if state else None

    def _wait_record_finish(self, q: Question, idx: int, timeout: float = 25.0,
                            baseline: Optional[dict] = None) -> Optional[dict]:
        deadline = time.time() + timeout
        extra_stops = 0
        while time.time() < deadline:
            state = self._row_state(q, idx)
            if state and (state.get('score') is not None
                          or self._row_recorded(state, baseline)):
                return state
            if state and state.get('stop') and extra_stops < 2:
                extra_stops += 1
                try:
                    button = self._record_button(q, idx)
                    if button is not None:
                        WebDriverHelper.safe_click(self.driver, button)
                        print(f"\t第 {idx + 1} 条: 检测到仍在录音，补一次停止点击")
                except Exception:
                    pass
                time.sleep(1.5)
                continue
            time.sleep(0.5)
        return None

    def _answer_role_play(self, q: Question) -> bool:
        self._dismiss_record_popup()
        roles = [e for e in q.element.find_elements(By.CSS_SELECTOR, '.role-list label.label')
                 if e.is_displayed()]
        if roles and not WebDriverHelper.safe_click(self.driver, roles[0]):
            return False
        try:
            WebDriverWait(self.driver, 10).until(
                lambda d: any(e.is_displayed() for e in q.element.find_elements(
                    By.CSS_SELECTOR, '.role-reply .record-seat')))
            info = self.driver.execute_script("""
                const row = arguments[0].querySelector('.role-reply .list-item-review');
                if (!row) return null;
                let fiber = row[Object.keys(row).find(k => k.startsWith('__reactFiber'))];
                while (fiber && !(fiber.memoizedProps || {}).question) fiber = fiber.return;
                const question = fiber && fiber.memoizedProps.question;
                const selected = arguments[0].querySelector('.role-reply .score:not(.hide)');
                const role = selected && selected.closest('.list-item-review').querySelector('.role');
                if (!question || !role) return null;
                const children = question.children || [];
                return {lines: children.filter(x => x.role && x.role.name === role.textContent.trim())
                    .map(x => ({url: (x.contents || []).find(c => c.type === 1 && c.path)?.path || ''})),
                    seconds: children.reduce((s, x) => s + ((x.config || {}).recordTime || 0) / 1000, 0)};
            """, q.element)
            if not info or not info.get('lines'):
                print('\t无法读取角色台词')
                return False
            clips = []
            for line in info['lines']:
                data = self._download_record_audio((line.get('url') or '').split('#')[0])
                if not data:
                    print('\t角色台词缺少参考音频')
                    return False
                clips.append(base64.b64encode(data).decode())
            prepared = self.driver.execute_async_script("""
                const done = arguments[arguments.length - 1], api = window.__ucRec;
                if (!api) { done(false); return; }
                (async () => {
                    const queue = [];
                    for (const b64 of arguments[0]) {
                        const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                        queue.push(await api.ctxOf().decodeAudioData(bytes.buffer));
                    }
                    api.rolePlayStream = api.stream;
                    api.rolePlayQueue = queue;
                    api.stream = function () {
                        api.buf = api.rolePlayQueue.shift() || null;
                        return api.rolePlayStream();
                    };
                    done(true);
                })().catch(() => done(false));
            """, clips)
            if not prepared:
                print('\t角色台词音频初始化失败')
                return False
            started = False
            try:
                seat = q.element.find_element(By.CSS_SELECTOR, '.role-reply .record-seat')
                if not WebDriverHelper.safe_click(self.driver, seat):
                    return False
                started = True
                deadline = time.time() + max(90, min(600, info.get('seconds', 0) * 2 + 60))
                while time.time() < deadline and not self.stop_requested.is_set():
                    state = self.driver.execute_script("""
                        const root = arguments[0], api = window.__ucRec;
                        const rows = [...root.querySelectorAll('.role-play-quiz .list-item-review')];
                        const scores = [...root.querySelectorAll('.role-play-quiz .score:not(.hide)')];
                        const audio = root.querySelector('.role-reply audio');
                        return {left: api.rolePlayQueue.length,
                            scores: scores.map(x => x.textContent.trim()),
                            finished: rows.length && rows[rows.length - 1].classList.contains('active') &&
                                (!audio || audio.paused || audio.ended)};
                    """, q.element)
                    if (state['left'] == 0 and len(state['scores']) == len(clips)
                            and all(state['scores']) and state['finished']):
                        print(f"\t角色扮演录音完成，得分: {', '.join(state['scores'])}")
                        started = False
                        return True
                    self.stop_requested.wait(0.5)
                print('\t角色扮演录音未完成')
                return False
            finally:
                if started:
                    buttons = q.element.find_elements(By.CSS_SELECTOR, '.role-reply .pre-page-btn')
                    if buttons:
                        WebDriverHelper.safe_click(self.driver, buttons[0])
                self.driver.execute_script("""
                    const api = window.__ucRec;
                    if (api && api.rolePlayStream) {
                        api.stream = api.rolePlayStream;
                        delete api.rolePlayStream;
                        delete api.rolePlayQueue;
                        api.buf = null;
                    }
                """)
        except Exception as exc:
            print(f'\t角色扮演处理失败: {str(exc)[:100]}')
            return False

    def _download_record_audio(self, url: str) -> Optional[bytes]:
        if not url:
            return None
        cached = self.RECORD_AUDIO_CACHE.get(url)
        if cached:
            return cached
        try:
            request = urllib.request.Request(url, headers={
                'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                               'AppleWebKit/537.36 (KHTML, like Gecko) '
                               'Chrome/120.0 Safari/537.36'),
                'Referer': 'https://ucontent.unipus.cn/',
            })
            with urllib.request.urlopen(request, timeout=20) as response:
                data = response.read()
            if data:
                if len(self.RECORD_AUDIO_CACHE) >= 64:
                    self.RECORD_AUDIO_CACHE.clear()
                self.RECORD_AUDIO_CACHE[url] = data
                return data
        except Exception as exc:
            print(f"\t参考音频下载失败: {str(exc)[:80]}")
        return None

    def _dismiss_record_popup(self):
        try:
            self.driver.execute_script(r"""
                const vis = el => {
                    if (!el || !el.getClientRects || !el.getClientRects().length) return false;
                    const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    return !st || (st.display !== 'none' && st.visibility !== 'hidden');
                };
                const blocked = /退出|登出|注销|重新登录|登录已|登录失效|登录过期|其他地方|其他设备|异地|提交|交卷|重置|删除|离开|取消作答/;
                const selectors = ['.system-info-cloud-ok-button',
                                   '.know-box .iKnow',
                                   '.ant-modal-close',
                                   '.ant-modal-confirm-btns .ant-btn-primary'];
                for (const sel of selectors) {
                    const btn = document.querySelector(sel);
                    if (!vis(btn)) continue;
                    if (sel === '.ant-modal-confirm-btns .ant-btn-primary') {
                        const modal = btn.closest('.ant-modal-confirm, .ant-modal-content, .ant-modal');
                        const text = ((modal && modal.innerText) || '').replace(/\s+/g, '');
                        if (blocked.test(text)) continue;
                    }
                    btn.click();
                }
            """)
            time.sleep(0.4)
        except Exception:
            pass

    def _fill_text(self, q: Question, answer: str) -> bool:
        if not q.inputs:
            return False

        expected_count = len(q.inputs)

        if expected_count == 1 and getattr(q, 'whole_text_answer', False):
            # 全页单题写作/简答：作文里自带的 1. 2. 分点也属于正文，不能当成题号截断。
            ans = self._clean_direct_text_answer(answer)
        elif expected_count == 1:
            ans = self._extract_answer_by_number(answer, q.number)
            if not ans and q.q_type == QuestionType.TEXT:
                direct = self._clean_direct_text_answer(answer)
                if len(direct) > len(ans):
                    ans = direct
            if not ans:
                answers = self._parse_banked_answer(answer, expected_count)
                ans = answers[0] if answers else ""
            self._warn_if_text_answer_truncated(q, answer, ans)
        else:
            answers = self._parse_banked_answer(answer, expected_count)
            success_count = 0
            for idx, (inp, ans) in enumerate(zip(q.inputs, answers), 1):
                if not ans:
                    print(f"\t题{idx}: (空)")
                    continue

                ans = strip_markdown(ans)
                print(f"\t题{idx}: {ans[:60]}...")
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                    inp
                )
                time.sleep(0.05)
                if self._fill_text_input_verified(inp, ans):
                    success_count += 1
                else:
                    print(f"\t题{idx}: 写入后校验失败")

            return len(answers) == expected_count and success_count == expected_count

        if ans:
            # 模型常把标题写成 **Notice**、# Title，原样提交会带着星号/井号；字数统计行也去掉。
            ans = strip_markdown(ans)
        if ans and q.q_type == QuestionType.MY_VOICE_TEXT:
            ans = self._limit_text_answer(ans, 500)
        if ans and q.q_type == QuestionType.TEXT and not getattr(self, '_exact_official_mode', False):
            trimmed = trim_partial_translation_answer(q.text, ans)
            if trimmed != ans:
                print(f"\t题{q.number}: 补全句子翻译只提交横线部分，已去掉题干原有英文")
                ans = trimmed

        print(f"\t题{q.number}（{len(ans)}字）: {ans[:60]}..." if ans else f"\t题{q.number}: (空)")

        if ans:
            inp = q.inputs[0]
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                inp
            )
            time.sleep(0.05)
            if not self._fill_text_input_verified(inp, ans):
                self.last_text_write_failed = True
                return False
            if q.q_type == QuestionType.MY_VOICE_TEXT:
                if not self._upload_my_voice_answer_file(q, ans):
                    return False
            return True

        return False

    def _fill_text_input_verified(self, inp, ans: str) -> bool:
        if self.typing_interval > 0:
            typed = WebDriverHelper.simulate_typing(
                self.driver, inp, ans, char_interval=self.typing_interval,
                stop_requested=self.stop_requested)
            if not typed:
                return False
        else:
            WebDriverHelper.simulate_typing(self.driver, inp, ans)
        time.sleep(0.15)
        if self._input_value_matches(inp, ans):
            return True

        if self.typing_interval > 0:
            # 逐字输入已经按学习节奏花完了时间；回读不一致时先留下诊断，再走下面的兜底同步完整答案，
            # 不能直接判失败——否则只会让上层重新请求 AI、再逐字打一遍，结果照旧。
            stop = getattr(self, 'stop_requested', None)
            if stop is not None and stop.is_set():
                return False
            print(f"\t逐字输入后回读不一致: {self._describe_text_mismatch(inp, ans)}")

        if len(ans) > WebDriverHelper.LONG_TEXT_JS_THRESHOLD:
            try:
                WebDriverHelper.ensure_focused(self.driver, inp, retries=2)
                WebDriverHelper.clear_input_verified(self.driver, inp)
                inp.send_keys(ans)
                self.driver.execute_script("""
                    arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
                    arguments[0].dispatchEvent(new Event('change', {bubbles: true}));
                    arguments[0].dispatchEvent(new Event('blur', {bubbles: true}));
                """, inp)
                time.sleep(0.2)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)
            print("\t长文本输入未匹配，重试 JS 同步值")
            try:
                WebDriverHelper.set_value_via_js(self.driver, inp, ans, dispatch_blur=True)
                time.sleep(0.25)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)
        else:
            print("\t输入框为受控组件，使用 JS 同步值")
            try:
                WebDriverHelper.set_value_via_js(self.driver, inp, ans, dispatch_blur=True)
                time.sleep(0.25)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)

        print(f"\t文本写入校验失败: {self._describe_text_mismatch(inp, ans)}")
        return False

    def _describe_text_mismatch(self, inp, ans: str) -> str:
        """回读输入框，说明它和期望答案哪里不一样，便于从日志判断是截断、被改写还是没写进去。"""
        try:
            current = (inp.get_attribute('value') or '').replace('\r\n', '\n')
        except Exception as exc:
            raise_if_unrecoverable(exc)
            current = ''
        try:
            maxlength = inp.get_attribute('maxlength')
        except Exception as exc:
            raise_if_unrecoverable(exc)
            maxlength = None
        focused = WebDriverHelper._is_element_focused(self.driver, inp)
        expected = (ans or '').replace('\r\n', '\n')
        summary = (f"当前长度={len(current)}, 期望长度={len(expected)}, "
                   f"maxlength={maxlength or '无'}, 已聚焦={focused}")
        return f"{summary}; {self._text_difference(current.strip(), expected.strip())}"

    @staticmethod
    def _text_difference(current: str, expected: str, context: int = 20) -> str:
        if current == expected:
            return "内容一致"
        if not current:
            return "输入框为空"
        if re.sub(r'\s+', ' ', current) == re.sub(r'\s+', ' ', expected):
            return "只有空格/换行不同（页面改写了空白）"
        if expected.startswith(current):
            return f"页面只保留了前 {len(current)} 字（疑似被截断）"
        index = next((i for i, (a, b) in enumerate(zip(current, expected)) if a != b),
                     min(len(current), len(expected)))
        start = max(0, index - context)
        return (f"第 {index + 1} 字起不同: 页面{current[start:index + context]!r} "
                f"/ 答案{expected[start:index + context]!r}")

    @staticmethod
    def _input_value_matches(inp, ans: str, *, raise_on_read_error: bool = False) -> bool:
        try:
            current = (inp.get_attribute('value') or '').replace('\r\n', '\n')
            expected = (ans or '').replace('\r\n', '\n')
            return current.strip() == expected.strip()
        except Exception as exc:
            if raise_on_read_error:
                raise
            raise_if_unrecoverable(exc)
            return False

    def _upload_my_voice_answer_file(self, q: Question, answer: str) -> bool:
        try:
            if self._my_voice_has_uploaded_file(q):
                print("\tMy voice 已存在上传文件，跳过自动上传")
                return True

            file_input = q.element.find_element(By.CSS_SELECTOR, '.question-multi-file-upload input[type="file"]')
            file_path = self._create_my_voice_pdf(answer)
            self.driver.execute_script("""
                arguments[0].style.display = 'block';
                arguments[0].style.visibility = 'visible';
                arguments[0].style.opacity = 1;
                arguments[0].style.width = '1px';
                arguments[0].style.height = '1px';
            """, file_input)
            file_input.send_keys(file_path)
            print(f"\tMy voice 已上传附件: {os.path.basename(file_path)}")
            return self._wait_my_voice_upload_ready(q)
        except Exception as e:
            print(f"\tMy voice 附件上传失败: {str(e)[:80]}")
            return False

    def _my_voice_has_uploaded_file(self, q: Question) -> bool:
        try:
            media_list = q.element.find_element(By.CSS_SELECTOR, '.question-multi-file-upload .media-list')
            return bool(media_list.find_elements(By.XPATH, './*')) or bool(media_list.text.strip())
        except:
            return False

    def _my_voice_upload_status(self, q: Question) -> Dict[str, Any]:
        try:
            res = self.driver.execute_script("""
                const container = arguments[0];
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const vis = el => !!el && !!el.getClientRects().length;
                const root = (container && container.querySelector('.question-multi-file-upload')) || container;
                const mediaList = root && root.querySelector('.media-list');
                const items = mediaList ? [...mediaList.children].filter(el => vis(el) || clean(el.innerText)) : [];
                const mediaText = clean(mediaList && mediaList.innerText);
                const hasItem = items.length > 0 || !!mediaText;
                const doneItems = mediaList ? mediaList.querySelectorAll('.media-status-done').length : 0;
                const uploadingEls = mediaList ? [...mediaList.querySelectorAll(
                    '.media-status-uploading, .ant-progress, .ant-spin-spinning, [class*="progress"]'
                )].filter(vis) : [];
                const uploading = uploadingEls.length > 0 || (
                    doneItems === 0 && /上传中|uploading|\\b\\d{1,3}%/i.test(mediaText)
                );
                const toasts = [...document.querySelectorAll('.ant-message-notice')].filter(vis).map(el => clean(el.innerText)).join(' ');
                const modals = [...document.querySelectorAll('[role="dialog"], .ant-modal')].filter(vis).map(el => clean(el.innerText)).join(' ');
                const feedback = (toasts + ' ' + modals).trim();
                return {
                    has_item: hasItem,
                    uploading: uploading,
                    toast_success: /上传成功/.test(toasts) || (doneItems > 0 && !uploading),
                    toast_fail: /上传失败/.test(feedback),
                    fallback: false
                };
            """, q.element)
            if isinstance(res, dict):
                return res
        except Exception:
            pass
        return {
            'has_item': self._my_voice_has_uploaded_file(q),
            'uploading': False,
            'toast_success': False,
            'toast_fail': False,
            'fallback': True,
        }

    def _wait_my_voice_upload_ready(self, q: Question, timeout: int = 20) -> bool:
        start = time.monotonic()
        ready_since = None
        last_status: Dict[str, Any] = {}
        while time.monotonic() - start < timeout:
            status = self._my_voice_upload_status(q)
            last_status = status
            if status.get('toast_fail'):
                print("\tMy voice 附件上传失败")
                return False
            if status.get('has_item') and not status.get('uploading'):
                if status.get('toast_success') or status.get('fallback'):
                    time.sleep(0.4)
                    return True
                now = time.monotonic()
                if ready_since is None:
                    ready_since = now
                elif now - ready_since >= 1.5:
                    return True
            else:
                ready_since = None
            time.sleep(0.4)
        print(f"\tMy voice 附件上传超时（{timeout}s，has_item={last_status.get('has_item')}，"
              f"uploading={last_status.get('uploading')}），停止提交以避免漏传")
        return False

    def _create_my_voice_pdf(self, answer: str) -> str:
        filename = f"unipus_my_voice_{int(time.time())}.pdf"
        path = os.path.join(tempfile.gettempdir(), filename)
        lines = self._wrap_pdf_text(answer, 82)[:24]
        if not lines:
            lines = ["My voice answer"]

        text_ops = ["BT", "/F1 12 Tf", "72 760 Td", "16 TL"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            text_ops.append(f"({escaped}) Tj")
            text_ops.append("T*")
        text_ops.append("ET")
        stream = "\n".join(text_ops).encode("latin-1", errors="replace")

        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
        ]

        content = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for idx, obj in enumerate(objects, 1):
            offsets.append(len(content))
            content.extend(f"{idx} 0 obj\n".encode("ascii"))
            content.extend(obj)
            content.extend(b"\nendobj\n")

        xref_offset = len(content)
        content.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        content.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            content.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        content.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
        )

        with open(path, "wb") as f:
            f.write(content)
        return path

    @staticmethod
    def _wrap_pdf_text(text: str, width: int) -> List[str]:
        words = re.sub(r'\s+', ' ', text).strip().split(' ')
        lines = []
        current = ""
        for word in words:
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= width:
                current += " " + word
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    @classmethod
    def _warn_if_text_answer_truncated(cls, q: Question, answer: str, ans: str) -> bool:
        """单题回答被按题号提取后明显变短时提醒一行，便于第一时间发现误截断。

        回答里出现了其他行首题号（多题共用同一份回答）时属于正常拆分，不提醒。
        """
        if not ans or q.q_type not in (QuestionType.TEXT, QuestionType.MY_VOICE_TEXT):
            return False
        label = rf'(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?'
        numbers = {int(n) for n in re.findall(
            rf'(?:^|\n)[ \t]*{label}(?:空\s*|Blank\s*)?(\d{{1,3}})(?!\d)\s*{cls.NUMBER_SEPARATOR_PATTERN}',
            answer or '', re.I)}
        if numbers - {q.number}:
            return False
        original_len = len(cls._clean_direct_text_answer(answer))
        if original_len > 80 and len(ans) < original_len * 0.6:
            print(f"\t题{q.number}: 提醒：提取后只剩 {len(ans)} 字，明显短于 AI 原始回答 "
                  f"{original_len} 字，请确认答案是否被截断")
            return True
        return False

    @staticmethod
    def _clean_direct_text_answer(answer: str) -> str:
        """去掉开头的「简答题: 1.」「My voice文字作答：\\n1、」等前缀，正文原样保留。

        前缀里的题号同样要求点号/冒号后不紧跟数字，开头就是 10:00、3.5 的答案不会被误删。
        """
        answer = re.sub(rf'^{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*', '',
                        (answer or '').strip(), flags=re.I)
        answer = re.sub(rf'^\d{{1,3}}(?!\d)\s*{AnswerExecutor.NUMBER_SEPARATOR_PATTERN}\s*', '',
                        answer).strip()
        return answer

    @staticmethod
    def _limit_text_answer(answer: str, max_chars: int) -> str:
        answer = re.sub(r'\s+', ' ', answer).strip()
        if len(answer) <= max_chars:
            return answer

        clipped = answer[:max_chars].rstrip()
        sentence_end = max(clipped.rfind('.'), clipped.rfind('!'), clipped.rfind('?'))
        if sentence_end >= max_chars * 0.6:
            return clipped[:sentence_end + 1]
        return clipped

    def _fill_matching(self, q: Question, answer: str) -> bool:
        total = len(q.inputs) or len(q.banked_blanks)
        letters_pool = [opt.letter.upper() for opt in q.options] or list("ABCDEF")
        letters = self._parse_matching_letters(answer, total, letters_pool)
        if not letters:
            print(f"\t匹配题没有解析出字母: {answer[:80]}")
            return False

        print(f"\t匹配答案: {letters}")
        success = 0
        for idx, inp in enumerate(q.inputs):
            letter = letters[idx] if idx < len(letters) else ""
            if not letter:
                continue
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", inp)
                time.sleep(0.1)
            except Exception:
                pass
            if self._fill_text_input_verified(inp, letter):
                success += 1
            else:
                print(f"\t空{idx + 1}: 写入 {letter} 失败")
        return success == total or (success > 0 and success == len(q.inputs))

    def _fill_paragraph_match(self, q: Question, answer: str) -> bool:
        total = len(q.inputs) or len(q.banked_blanks)
        pool = [str(x).upper() for x in (q.banked_options or [])] or list("ABCDEFGHIJKLMNO")
        letters = self._parse_paragraph_letters(answer, total, pool)
        if not any(letters):
            print(f"\t段落匹配没有解析出字母: {answer[:80]}")
            return False
        print(f"\t段落匹配答案: {letters}")
        success = 0
        for idx, inp in enumerate(q.inputs):
            letter = letters[idx] if idx < len(letters) else ""
            if not letter:
                continue
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center'});", inp)
                time.sleep(0.1)
            except Exception:
                pass
            if self._fill_text_input_verified(inp, letter):
                success += 1
            else:
                print(f"\t空{idx + 1}: 写入 {letter} 失败")
        return success == total

    @staticmethod
    def _parse_paragraph_letters(answer: str, total: int, pool: List[str]) -> List[str]:
        text = (answer or "").upper()
        valid = set(pool)
        found = {}
        for num, letter in re.findall(
                r'(?:^|[\s,;，；])(\d{1,2})\s*[.、:：)）=\-]?\s*([A-Z])(?![A-Z])', text):
            idx = int(num) - 1
            if 0 <= idx < total and letter in valid:
                found.setdefault(idx, letter)
        if found:
            return [found.get(i, "") for i in range(total)]
        seq = [c for c in re.findall(r'(?<![A-Z])([A-Z])(?![A-Z])', text)
               if c in valid]
        return (seq + [""] * total)[:total]

    @staticmethod
    def _parse_matching_letters(answer: str, total: int, pool: List[str]) -> List[str]:
        raw = str(answer or "")
        valid = {str(ch).upper() for ch in pool if str(ch).strip()} if pool else set("ABCDEFGH")

        numbered = {}
        # 要求编号后带显式分隔符且仅匹配单字母选项，兼容 "1. A：说明"、"1.A、2.B"，同时避免误抓英文正文冠词 "a"
        for match in re.finditer(
            r'(?:^|[\s,;，；、])(\d{1,2})\s*[.、:：)）=\-]\s*([A-Za-z])(?=$|[\s,.;:：，；、)）\]\n（(])',
            raw,
        ):
            idx = int(match.group(1)) - 1
            letter = match.group(2)
            up = letter.upper()
            if 0 <= idx < total and up in valid:
                # 排除紧跟英文正文词的小写冠词（如 "1. a big house"），但保留纯字母答案 "1. a"
                tail = raw[match.end():match.end() + 24]
                if letter == 'a' and re.match(r'[ \t]+[a-z]{2,}', tail):
                    continue
                numbered.setdefault(idx, up)
        if numbered:
            return [numbered.get(i, "") for i in range(total)]

        # 无编号兜底：先剥离 "Answer:" / "答案：" 前缀，兼容紧凑字母序列（如 "ABCD"）与分隔字母行，忽略英文正文行
        seq = []
        for line in raw.splitlines():
            cleaned = re.sub(
                r'^(?:答案|参考答案|Answer|Answers|Result)\s*[：:]\s*',
                '',
                line.strip(),
                flags=re.I,
            ).strip()
            if not cleaned:
                continue
            if re.fullmatch(r'[A-Z]{2,}', cleaned) and all(ch in valid for ch in cleaned):
                seq.extend(cleaned)
                continue
            if re.fullmatch(r'[a-z]{2,}', cleaned) and len(cleaned) == total \
                    and all(ch.upper() in valid for ch in cleaned):
                seq.extend(cleaned.upper())
                continue
            if re.search(r'[A-Za-z]{2,}', cleaned):
                continue
            for ch in re.findall(r'(?<![A-Za-z])([A-Za-z])(?![A-Za-z])', cleaned):
                up = ch.upper()
                if up in valid:
                    seq.append(up)
        if len(seq) >= total:
            seq = seq[:total]
        return seq or []

    def _fill_unknown(self, q: Question, answer: str) -> bool:
        return False

    @staticmethod
    def _button_text(element) -> str:
        text = element.text or element.get_attribute('aria-label') or ''
        return re.sub(r'\s+', '', text).lower()

    @classmethod
    def _is_navigation_button(cls, element) -> bool:
        text = cls._button_text(element)
        return any(k in text for k in ['上一题', '下一题', '上一页', '下一页', 'prev', 'previous', 'next', 'nextquestion'])

    @classmethod
    def _is_submit_button(cls, element) -> bool:
        text = cls._button_text(element)
        if cls._is_navigation_button(element):
            return False
        if _is_redo_label(element.text or element.get_attribute('aria-label') or element.get_attribute('value') or ''):
            return False
        if any(k in text for k in ['已提交', '已完成', '提交成功', '保存成功', 'submitted']):
            return False
        if any(k in text for k in ['提交', '确认提交', '完成', 'submit', 'done', 'finish']):
            return True
        tag_name = (element.tag_name or '').lower()
        element_type = (element.get_attribute('type') or '').lower()
        return tag_name == 'button' and element_type == 'submit'

    def submit(self) -> bool:
        priority_selectors = [
            '.submit-bar-pc--btn-1_Xvo',
            'button[type="submit"]',
            'button.submit-btn',
            '.question-common-course-page a.btn',
            '.question-common-course-page .btn',
            'a.btn',
        ]
        for selector in priority_selectors:
            try:
                btns = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for btn in btns:
                    if btn.is_displayed() and btn.is_enabled() and self._is_submit_button(btn):
                        return WebDriverHelper.safe_click(self.driver, btn)
            except:
                continue

        for selector in Selectors.SUBMIT_BUTTON:
            try:
                btns = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for btn in btns:
                    if btn.is_displayed() and btn.is_enabled() and self._is_submit_button(btn):
                        return WebDriverHelper.safe_click(self.driver, btn)
            except:
                continue

        try:
            fallback = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, '');
                const cands = [...document.querySelectorAll('button, a, div, span')];
                for (const el of cands) {
                  if (!el.getClientRects().length) continue;
                  const text = clean(el.innerText);
                  if (text !== '提交' && text !== '交卷' && text !== '确认提交') continue;
                  if (el.querySelector('button, a, div')) continue;
                  return el;
                }
                return null;
            """)
            if fallback is not None:
                print("\t通过文本兜底点击提交按钮")
                return WebDriverHelper.safe_click(self.driver, fallback)
        except Exception:
            pass

        return False

    @classmethod
    def _parse_choice_letters(cls, answer: str, valid_letters: List[str]) -> List[str]:
        answer = re.sub(r'^\s*(?:单选题|多选题)\s*[：:]\s*', '', answer)
        answer = cls._clean_extracted_answer(answer).rstrip('.。').upper()
        if not re.fullmatch(r'[A-Z][A-Z\s,，、/;&+]*', answer):
            return []
        letters = list(dict.fromkeys(re.findall(r'[A-Z]', answer)))
        valid = {letter.upper() for letter in valid_letters}
        return letters if set(letters) <= valid else []

    @staticmethod
    def _letters_from_option_text(answer: str, question: Question) -> List[str]:
        text = (answer or '').strip()
        if not text:
            return []
        lowered = text.lower()
        hits = []
        for opt in question.options:
            body = (opt.text or '').strip().lower()
            if len(body) < 6:
                continue
            body = re.sub(r'\s+', ' ', body)
            if body and body[:40] in re.sub(r'\s+', ' ', lowered):
                hits.append(opt.letter.upper())
        return list(dict.fromkeys(hits))

    @staticmethod
    def _split_numbered_answers(answer: str, expected_count: int) -> List[str]:
        text = re.sub(
            rf'^{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*', '', answer.strip(), flags=re.I
        )
        # 纯数字题号的冒号后不能紧跟数字（10:00 不是第 10 空）；「空1：3.14」这类带前缀的不受限。
        token_re = re.compile(
            r'(?<![\d.])(?:(?:空|Blank)\s*(\d{1,2})\s*' + AnswerExecutor.LABELED_NUMBER_SEPARATOR_PATTERN
            + r'|(\d{1,2})\s*' + AnswerExecutor.NUMBER_SEPARATOR_PATTERN + r')', re.I
        )
        tokens = [(int(m.group(1) or m.group(2)), m.start(), m.end()) for m in token_re.finditer(text)]
        if not tokens:
            return []

        chosen = {}
        cursor = 0
        for number in range(1, expected_count + 1):
            candidates = [t for t in tokens if t[0] == number and t[1] >= cursor]
            if not candidates:
                return []
            chosen[number] = candidates[0]
            cursor = candidates[0][2]

        result = []
        for number in range(1, expected_count + 1):
            start = chosen[number][2]
            end = chosen[number + 1][1] if number < expected_count else len(text)
            value = re.sub(r'[\s,，;；]+$', '', text[start:end].strip())
            if not value:
                return []
            result.append(value)
        return result

    @staticmethod
    def _parse_banked_answer(answer: str, expected_count: int) -> List[str]:
        result = [''] * expected_count
        answer = AnswerExecutor._normalize_answer_labels(answer)
        answer = re.sub(rf'^{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*', '', answer.strip(), flags=re.I)
        numbered = AnswerExecutor._split_numbered_answers(answer, expected_count)
        if numbered:
            return numbered
        print(f"    [调试] 清理后答案前200字: {answer[:200]}...")

        matched_any = False
        label_prefix = rf'(?:{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?'
        next_prefix = rf'(?<![$\w])(?:{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{AnswerExecutor.NUMBER_PREFIX_PATTERN})'

        for i in range(1, expected_count + 1):
            number_prefix = AnswerExecutor._number_prefix_pattern(i)
            pattern = rf'{label_prefix}{number_prefix}\s*(.*?)(?=\s*{next_prefix}\s*|$)'
            match = re.search(pattern, answer, re.DOTALL)

            if match:
                clean_ans = AnswerExecutor._clean_extracted_answer(match.group(1)).replace('\n', ' ')
                result[i - 1] = clean_ans
                matched_any = True
                print(f"    [调试] 成功提取空 {i}: '{clean_ans}'")
            else:
                print(f"    [调试] 题号 {i} 匹配失败或为空")

        if matched_any:
            return result

        print(f"    [调试] 题号匹配完全失效，启动降级切分模式")
        lines = [line.strip() for line in answer.split('\n') if line.strip()]
        content_lines = []

        for line in lines:
            clean = re.sub(
                rf'^(?:{AnswerExecutor.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{AnswerExecutor.NUMBER_PREFIX_PATTERN})\s*',
                '',
                line,
                flags=re.I
            ).strip()
            if clean and not re.match(r'^\d+$', clean):
                content_lines.append(AnswerExecutor._clean_extracted_answer(clean))

        for i, content in enumerate(content_lines[:expected_count]):
            result[i] = content

        return result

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
        return AnswerExecutor._dropdown_display_state(select_wrapper)[1]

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

    def _fill_listening_fill_in(self, q: Question, answer: str) -> bool:
        answers = self._parse_banked_answer(answer, len(q.inputs))
        if not q.inputs or len(q.banked_blanks) != len(q.inputs) or len(answers) != len(q.inputs):
            return False

        print(f"\t解析答案: {answers}")
        print(f"\t输入框数量: {len(q.inputs)}")

        success_count = 0
        for i, (blank_info, ans) in enumerate(zip(q.banked_blanks, answers)):
            if ans and blank_info['input']:
                original_ans = ans
                if getattr(self, '_exact_official_mode', False):
                    ans = re.sub(r'\s+', ' ', ans).strip()
                    hint = blank_info.get('hint') or ''
                    if hint:
                        ans = self._strip_given_prefix(hint, ans)
                else:
                    ans = self._normalize_listening_blank_answer(blank_info, ans)
                if ans != original_ans:
                    print(f"\t空{i + 1}: {original_ans} -> {ans}")
                else:
                    print(f"\t空{i + 1}: {ans}")
                if self._fill_text_input_verified(blank_info['input'], ans):
                    success_count += 1
                else:
                    print(f"\t空{i + 1}: 写入后校验失败")

        return success_count == len(q.inputs)

    def _normalize_listening_blank_answer(self, blank_info: Dict[str, Any], answer: str) -> str:
        ans = self._clean_extracted_answer(answer)
        ans = re.sub(r'\s+', ' ', ans).strip()
        left = (blank_info.get('left_context') or '').lower()
        right = (blank_info.get('right_context') or '').lower()

        if re.search(r"\b(to|for|at|in|on)\s*$", left):
            prep = re.search(r"\b(to|for|at|in|on)\s*$", left).group(1)
            ans = re.sub(rf"^{prep}\s+", "", ans, flags=re.I).strip()

        if right.startswith("at ") or right.startswith("at the "):
            ans = re.sub(r"\s+at\s+.+$", "", ans, flags=re.I).strip()
        if right.startswith("in ") or right.startswith("in the "):
            ans = re.sub(r"\s+in\s+.+$", "", ans, flags=re.I).strip()

        if len(ans.split()) > 8:
            for connector in [' at ', ' in ', ' to ', ' and ']:
                if connector in ans.lower():
                    ans = re.split(connector, ans, flags=re.I)[0].strip()
                    break

        if self._listening_left_expects_ing(left):
            ans = self._to_present_participle_phrase(ans)

        return ans

    @staticmethod
    def _listening_left_expects_ing(left_context: str) -> bool:
        left = left_context.strip().lower()
        return bool(re.search(r"\b(?:i'm|we're|you're|they're|he's|she's|is|are|am)\s*$", left))

    @staticmethod
    def _to_present_participle_phrase(answer: str) -> str:
        replacements = {
            'go': 'going',
            'have': 'having',
            'get': 'getting',
            'meet': 'meeting',
            'visit': 'visiting',
            'watch': 'watching',
            'see': 'seeing',
            'start': 'starting',
        }
        match = re.match(r"^([A-Za-z]+)\b(.*)$", answer.strip())
        if not match:
            return answer

        verb = match.group(1)
        rest = match.group(2)
        lower = verb.lower()
        if lower.endswith('ing'):
            return answer
        if lower in replacements:
            replacement = replacements[lower]
            if verb[:1].isupper():
                replacement = replacement[:1].upper() + replacement[1:]
            return replacement + rest
        return answer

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
