"""AISolver 的 AnswerApiMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：官方答案接口（客观题真值）：准备、转换、对齐、覆盖判断与报告。"""
import re
from typing import List, Optional, Any, Tuple

from unipus_helper.record_skip import should_skip_record_question
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.publish.frame import PublishPlayer
from unipus_helper.publish.executor import PublishAnswerExecutor


class AnswerApiMixin:
    # ------------------------------------------------------------------ #
    # 官方答案接口（客观题真值）
    # ------------------------------------------------------------------ #
    ANSWER_API_SINGLE_CHOICE_TYPES = frozenset({
        QuestionType.SINGLE_CHOICE, QuestionType.LISTENING_CHOICE,
        QuestionType.VIDEO_CHOICE, QuestionType.VOCABULARY_TEST,
    })
    ANSWER_API_FILL_TYPES = frozenset({
        QuestionType.FILL_IN, QuestionType.BANKED_CLOZE,
        QuestionType.LISTENING_FILL_IN, QuestionType.DROPDOWN_SELECT,
    })
    ANSWER_API_SUPPORTED_TYPES = (ANSWER_API_SINGLE_CHOICE_TYPES
                                  | ANSWER_API_FILL_TYPES
                                  | frozenset({QuestionType.MULTIPLE_CHOICE,
                                               QuestionType.TRUE_FALSE,
                                               QuestionType.SORTING,
                                               QuestionType.LINK_MATCH,
                                               QuestionType.MATCHING,
                                               QuestionType.PARAGRAPH_MATCH,
                                               QuestionType.TEXT}))
    ANSWER_API_ITEM_KINDS = frozenset({'choice', 'true_false', 'fill', 'dropdown',
                                       'sorting', 'link_match', 'text'})

    def _answer_api_provider(self):
        """返回可用的答案接口门面；未启用/未命中/已停用时返回 None。"""
        provider = getattr(self, 'answer_api', None)
        if provider is None:
            return None
        if not getattr(provider, 'enabled', False) or not getattr(provider, 'active', False):
            return None
        if getattr(provider, 'abandoned', False):
            return None
        return provider

    def _answer_api_url_candidates(self) -> List[str]:
        """候选地址：当前窗口 + ipublish 内容 iframe（新版外壳地址常缺 taskId）。"""
        urls: List[str] = []
        try:
            urls.append(self.driver.current_url or '')
        except Exception:
            pass
        if self._is_publish_page():
            try:
                frame = PublishPlayer.find_frame(self.driver)
                if frame is not None:
                    urls.append(frame.get_attribute('src') or '')
            except Exception:
                pass
        return [url for url in urls if url]

    def _answer_api_prepare(self, task_label: str = '') -> bool:
        """按当前播放器地址准备答案；失败只记原因，绝不抛异常打断任务。"""
        provider = getattr(self, 'answer_api', None)
        if provider is None or not getattr(provider, 'enabled', False):
            return False
        stats = getattr(provider, 'stats', None)
        if isinstance(stats, dict):
            stats['used'] = 0
            stats['fallback'] = 0
        try:
            ready = provider.prepare(driver=self.driver,
                                     candidates=self._answer_api_url_candidates())
        except Exception as exc:
            print(f"    官方答案接口准备失败：{str(exc)[:80]}，继续使用 AI")
            return False
        if ready:
            return True
        reason = str(getattr(provider, 'reason', '') or '')
        if task_label and reason and '未能从当前地址解析任务' not in reason:
            print(f"    {task_label}：官方答案接口未命中（{reason}），继续使用 AI")
        return False

    def _answer_api_choice_letter(self, question: Question, value: str) -> str:
        valid = [option.letter.upper() for option in question.options if option.letter]
        if not valid:
            valid = [chr(65 + index) for index in range(len(question.options or []))]
        text = (value or '').strip()
        compact = re.sub(r'^[\d\s.、):：\]]+', '', text).upper()
        if compact and compact in valid:
            return compact
        match = re.search(r'(?<![A-Z])([A-Z])(?![A-Z])', compact)
        if match and match.group(1) in valid:
            return match.group(1)
        for option in question.options:
            if (option.text or '').strip().casefold() == text.casefold():
                return (option.letter or '').upper()
        return ''

    def _answer_api_choice_letters(self, question: Question, values: List[str]) -> List[str]:
        valid = [option.letter.upper() for option in question.options if option.letter]
        if not valid:
            valid = [chr(65 + index) for index in range(len(question.options or []))]
        letters: List[str] = []
        for value in values:
            text = (value or '').strip().upper()
            if text in valid:
                if text not in letters:
                    letters.append(text)
                continue
            for char in re.findall(r'[A-Z]', text):
                if char in valid and char not in letters:
                    letters.append(char)
        return letters if letters and all(letter in valid for letter in letters) else []

    def _answer_api_fill_answer(self, question: Question, values: List[str]) -> str:
        count = question.answer_count or 1
        hints = [str(blank.get('hint') or '') for blank in (question.banked_blanks or [])]
        if count == 1:
            answer = (values[0] if values else '').strip()
            if hints and hints[0]:
                answer = self.executor._strip_given_prefix(hints[0], answer)
            return answer
        if len(values) != count:
            return ''
        parts: List[str] = []
        for index, value in enumerate(values):
            hint = hints[index] if index < len(hints) else ''
            value = self.executor._strip_given_prefix(hint, value) if hint else value
            value = (value or '').strip()
            if not value:
                return ''
            parts.append(f'{index + 1}.{value}')
        return '\n'.join(parts)

    def _answer_api_link_answer(self, values: List[str]) -> str:
        pairs: List[str] = []
        for position, value in enumerate(values, 1):
            match = re.fullmatch(r'\s*\d*\s*[.\-:：)）]?\s*([A-Za-z])\s*', value or '')
            if not match:
                return ''
            pairs.append(f'{position}.{match.group(1).upper()}')
        return ' '.join(pairs)

    def _answer_api_letter_sequence_answer(self, question: Question,
                                           values: List[str]) -> str:
        """人物匹配 / 段落匹配：按空位顺序产出 ``1.A 2.B`` 形式的字母序列。"""
        count = question.answer_count or len(values)
        if not count or len(values) != count:
            return ''
        letters: List[str] = []
        for value in values:
            match = re.fullmatch(r'\s*\d*\s*[.\-:：)）]?\s*([A-Za-z])\s*', value or '')
            if not match:
                return ''
            letters.append(match.group(1).upper())
        if count == 1:
            return letters[0]
        return ' '.join(f'{index}.{letter}' for index, letter in enumerate(letters, 1))

    def _answer_api_question_answer(self, question: Question, values: List[str]) -> str:
        cleaned = [str(value).strip() for value in (values or []) if str(value).strip()]
        if not cleaned:
            return ''
        q_type = question.q_type
        if q_type in self.ANSWER_API_SINGLE_CHOICE_TYPES:
            return self._answer_api_choice_letter(question, cleaned[0])
        if q_type == QuestionType.MULTIPLE_CHOICE:
            return ' '.join(self._answer_api_choice_letters(question, cleaned))
        if q_type == QuestionType.TRUE_FALSE:
            for value in cleaned:
                letter = PublishAnswerExecutor.normalize_true_false(value)
                if letter:
                    return letter
            return ''
        if q_type == QuestionType.SORTING:
            letters = [value.strip().upper() for value in cleaned]
            valid = [option.letter.upper() for option in question.options if option.letter]
            if not valid or len(letters) != len(valid):
                return ''
            if any(letter not in valid for letter in letters):
                return ''
            return ' '.join(letters)
        if q_type == QuestionType.LINK_MATCH:
            return self._answer_api_link_answer(cleaned)
        if q_type in (QuestionType.MATCHING, QuestionType.PARAGRAPH_MATCH):
            return self._answer_api_letter_sequence_answer(question, cleaned)
        if q_type in self.ANSWER_API_FILL_TYPES or q_type == QuestionType.TEXT:
            return self._answer_api_fill_answer(question, cleaned)
        return ''

    @staticmethod
    def _answer_api_question_slots(question: Question) -> int:
        """计算一道 Question 在官方答案接口 children 中对应的子项数。"""
        q_type = question.q_type
        if q_type == QuestionType.SORTING:
            return len(getattr(question, 'options', None) or []) or 1
        if q_type == QuestionType.LINK_MATCH:
            link_items = getattr(question, 'link_items', None) or []
            prompts = [item for item in link_items if isinstance(item, dict) and item.get('side') == 'right']
            if prompts:
                return len(prompts)
        if q_type in (QuestionType.FILL_IN, QuestionType.BANKED_CLOZE,
                      QuestionType.LISTENING_FILL_IN, QuestionType.DROPDOWN_SELECT,
                      QuestionType.MATCHING, QuestionType.PARAGRAPH_MATCH, QuestionType.TEXT):
            count = (getattr(question, 'answer_count', 0)
                     or len(getattr(question, 'inputs', None) or [])
                     or len(getattr(question, 'banked_blanks', None) or []))
            if count > 0:
                return count
        return 1

    def _answer_api_convert(self, questions: List[Question],
                            values: List[List[str]]) -> Optional[List[str]]:
        """把接口答案转成本项目 executor 认识的答案格式；有一题不合法就整组放弃。"""
        if not questions or not values:
            return None
        slot_counts = [self._answer_api_question_slots(q) for q in questions]
        if len(values) != len(questions):
            # 选词填空 / 多空填空 / 排序 / 匹配等题型，页面合并成 1（或少量）道 Question，
            # 而接口按空/子项逐条返回 children；按每题子项数切分并取每空首个可接受答案。
            if sum(slot_counts) == len(values):
                grouped: List[List[str]] = []
                offset = 0
                for slots in slot_counts:
                    chunk = values[offset:offset + slots]
                    offset += slots
                    if any(not item for item in chunk):
                        return None
                    grouped.append([item[0] for item in chunk])
                values = grouped
            else:
                return None
        elif len(questions) == 1 and slot_counts[0] > 1 and len(values[0]) != slot_counts[0]:
            return None
        converted: List[str] = []
        for question, raw in zip(questions, values):
            answer = self._answer_api_question_answer(question, list(raw or []))
            if not answer:
                return None
            converted.append(answer)
        return converted

    def _answer_api_align(self, provider: Any, questions: List[Question],
                          group_index: Optional[int] = None,
                          ) -> Optional[Tuple[int, List[str]]]:
        """在接口大题列表中对齐并转换答案：优先按总空/子项数对齐，再回退按题数对齐。"""
        if provider is None or not questions:
            return None
        q_count = len(questions)
        slot_count = sum(self._answer_api_question_slots(q) for q in questions)
        counts = [slot_count] if slot_count == q_count else [slot_count, q_count]
        seen = set()
        for count in counts:
            if count <= 0 or count in seen:
                continue
            seen.add(count)
            aligned = (provider.answers_for(group_index, count)
                       if group_index is not None
                       else provider.peek_aligned(count))
            if not aligned:
                continue
            index, values = aligned
            converted = self._answer_api_convert(questions, values)
            if converted is not None:
                return index, converted
        return None

    def _answer_api_reset_tab(self) -> None:
        api_provider = getattr(self, 'answer_api', None)
        if api_provider is not None and getattr(api_provider, 'enabled', False):
            api_provider.reset()
        self._answer_api_tab_prepared = False

    def _answer_api_ensure_prepared(self) -> Optional[Any]:
        provider = getattr(self, 'answer_api', None)
        if provider is None or not getattr(provider, 'enabled', False):
            return None
        if not getattr(provider, 'active', False):
            if not getattr(self, '_answer_api_tab_prepared', False):
                self._answer_api_tab_prepared = True
                self._answer_api_prepare('')
        return self._answer_api_provider()

    def _answer_api_covers_current_page(self) -> bool:
        """只读预判当前页客观题是否可直接由官方答案接口覆盖（不推进游标、不放弃）。"""
        provider = getattr(self, 'answer_api', None)
        if provider is None or not getattr(provider, 'enabled', False) \
                or getattr(provider, 'abandoned', False):
            return False
        try:
            questions, _ = self.parser.parse_all()
        except Exception:
            return False
        if not questions or getattr(self.parser, 'incomplete', False):
            return False
        special = {
            QuestionType.VOCABULARY_FLASHCARD,
            QuestionType.VIDEO,
            QuestionType.AUDIO,
            QuestionType.SELF_CHECK,
            QuestionType.DISCUSSION_BOARD,
        }
        normal = [q for q in questions if q.q_type not in special]
        skip_mode = self._skip_record_mode()
        active_records = [
            q for q in normal
            if q.q_type in (QuestionType.RECORD, QuestionType.ORAL_ALOUD)
            and not should_skip_record_question(q, skip_mode)
        ]
        if active_records:
            return False
        normal = [q for q in normal
                  if q.q_type not in (QuestionType.RECORD, QuestionType.ORAL_ALOUD)]
        if not normal:
            return False
        if any(q.q_type not in self.ANSWER_API_SUPPORTED_TYPES for q in normal):
            return False
        provider = self._answer_api_ensure_prepared()
        if provider is None:
            return False
        return self._answer_api_align(provider, normal) is not None

    def _answer_api_page_answers(self, questions: List[Question]) -> Optional[List[str]]:
        """老播放器：按「本页空位/小题数」在接口答案里对齐取用。

        只有本页真的出现题目时才去请求答案（每个任务最多尝试一次），
        避免纯音视频 / 阅读任务白跑一次接口。
        """
        provider = getattr(self, 'answer_api', None)
        if provider is None or not getattr(provider, 'enabled', False) or not questions:
            return None
        provider = self._answer_api_ensure_prepared()
        if provider is None:
            return None
        if any(question.q_type not in self.ANSWER_API_SUPPORTED_TYPES for question in questions):
            provider.abandon('本页含接口未覆盖的题型')
            return None
        matched = self._answer_api_align(provider, questions)
        if matched is None:
            provider.mark_fallback()
            provider.abandon('本页题目无可用官方答案（主观题或结构不匹配）')
            return None
        index, answers = matched
        provider.consume(index)
        return answers

    def _answer_api_publish_answers(self, questions: List[Question],
                                    group_index: Optional[int] = None,
                                    ) -> Optional[List[str]]:
        """新版播放器：优先按题目组序号取答案，序号对不上再按空位/小题数对齐。"""
        provider = self._answer_api_provider()
        if provider is None or not questions:
            return None
        if any(question.q_type not in self.ANSWER_API_SUPPORTED_TYPES for question in questions):
            provider.mark_fallback()
            return None
        matched = self._answer_api_align(provider, questions, group_index=group_index)
        if matched is None:
            provider.mark_fallback()
            return None
        index, answers = matched
        provider.consume(index)
        return answers

    def _answer_api_report(self) -> None:
        provider = getattr(self, 'answer_api', None)
        stats = getattr(provider, 'stats', None)
        if not isinstance(stats, dict):
            return
        used = int(stats.get('used', 0) or 0)
        fallback = int(stats.get('fallback', 0) or 0)
        if used or fallback:
            print(f"    官方答案接口：直接作答 {used} 个大题，回落 AI {fallback} 次")
