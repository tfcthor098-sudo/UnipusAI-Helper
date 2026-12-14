"""传统课程（一般播放器）答题执行器 AnswerExecutor，以及整段写入标记 mark_whole_text_answer。

拆分第 3 步（3A）从 UnipusAI_Helper.py 原样搬入；类未拆分，以免改变方法解析顺序。
"""
import re
import threading
import time
from typing import List, Optional, Dict, Any

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import is_expression_bank_question, _is_redo_label
from unipus_helper.web_helper import Selectors, WebDriverHelper, raise_if_unrecoverable
from unipus_helper.executor.record import RecordMixin
from unipus_helper.executor.dropdown import DropdownMixin
from unipus_helper.executor.text import TextMixin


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


class AnswerExecutor(RecordMixin, DropdownMixin, TextMixin):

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
