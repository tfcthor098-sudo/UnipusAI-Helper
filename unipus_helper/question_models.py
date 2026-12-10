"""题目数据模型：题型枚举、选项与题目。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List


class QuestionType(Enum):
    SINGLE_CHOICE = auto()
    MULTIPLE_CHOICE = auto()
    FILL_IN = auto()
    TEXT = auto()
    SORTING = auto()
    VOCABULARY_FLASHCARD = auto()
    BANKED_CLOZE = auto()
    VOCABULARY_TEST = auto()
    VIDEO = auto()
    AUDIO = auto()
    DISCUSSION_BOARD = auto()
    SELF_CHECK = auto()
    MY_VOICE_TEXT = auto()
    DROPDOWN_SELECT = auto()
    LISTENING_FILL_IN = auto()
    LISTENING_CHOICE = auto()
    VIDEO_CHOICE = auto()
    TRUE_FALSE = auto()
    MATCHING = auto()
    RECORD = auto()
    ORAL_ALOUD = auto()
    LINK_MATCH = auto()
    PARAGRAPH_MATCH = auto()


@dataclass
class Option:
    letter: str
    text: str
    element: Any
    is_selected: bool = False


@dataclass
class Question:
    number: int
    text: str
    q_type: QuestionType
    element: Any
    options: List[Option] = field(default_factory=list)
    inputs: List[Any] = field(default_factory=list)
    banked_options: List[str] = field(default_factory=list)
    banked_blanks: List[Dict] = field(default_factory=list)
    directions: str = ""
    group: Any = None
    needs_upload: bool = False
    blank_count: int = 0
    record_items: List[Dict] = field(default_factory=list)
    link_items: List[Dict] = field(default_factory=list)
    is_evaluation: bool = False
    visual_context: Any = None
    # 全页只有这一道单输入框写作/简答题：整段回答直接写入，不按题号切分。
    whole_text_answer: bool = False

    @property
    def answer_count(self) -> int:
        return self.blank_count or len(self.inputs)

    def is_interactive(self) -> bool:
        if self.q_type in [QuestionType.VIDEO, QuestionType.AUDIO,
                           QuestionType.VOCABULARY_FLASHCARD,
                           QuestionType.DISCUSSION_BOARD,
                           QuestionType.RECORD,
                           QuestionType.ORAL_ALOUD,
                           QuestionType.SELF_CHECK]:
            return True
        return bool(self.options or self.inputs or self.banked_blanks)

    @property
    def is_phrase_mode(self) -> bool:
        if not self.banked_options:
            return False
        phrase_count = sum(1 for opt in self.banked_options if ' ' in opt.strip() or len(opt) > 15)
        return phrase_count / len(self.banked_options) > 0.3

    @property
    def needs_speech_script(self) -> bool:
        items = self.record_items or []
        if not items:
            return False
        return any(not (item.get('url') or '').strip()
                   and not (item.get('text') or '').strip() for item in items)

    @property
    def is_self_submitting_record(self) -> bool:
        if self.q_type == QuestionType.ORAL_ALOUD:
            return True
        if self.q_type == QuestionType.RECORD:
            items = self.record_items or []
            return bool(items) and (bool(items[0].get('vocab')) or bool(items[0].get('role_play')))
        return False
