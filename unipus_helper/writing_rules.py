"""写作题识别、字数要求提取、英文词数统计与 Markdown 清理。

写作题（Write a business announcement / letter / essay ...）以前和简答题共用「请提供简洁准确的回答」，
模型只写七八十词，平台按字数扣分。这里集中判断「这是写作题吗、要写多少词」，供提示词、
写入前的字数核对共用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

# 没写明字数的写作题按这个区间要求（兼顾 iCorrect 对有效正文篇幅与内容展开深度的评分要求）；题目带 short / brief 时用短一档。
DEFAULT_WRITING_WORDS = (200, 250)
DEFAULT_SHORT_WRITING_WORDS = (80, 120)

_NUM = r'(\d{2,4})'
_WORDS = r'(?:english\s+)?words?\b'
_CN_WORDS = r'个?(?:英文)?单?词'

_RANGE_PATTERNS = (
    re.compile(rf'{_NUM}\s*(?:-|–|—|~|～|to|至|到)\s*{_NUM}\s*(?:{_WORDS}|{_CN_WORDS})', re.I),
    re.compile(rf'between\s+{_NUM}\s+and\s+{_NUM}\s+{_WORDS}', re.I),
)
_AT_LEAST_PATTERNS = (
    re.compile(rf'(?:at\s+least|no\s+(?:less|fewer)\s+than|not\s+(?:less|fewer)\s+than|'
               rf'a\s+minimum\s+of|minimum\s+of|minimum|(?<!no )(?<!not )more\s+than)\s+{_NUM}\s+{_WORDS}', re.I),
    re.compile(rf'{_NUM}\s+{_WORDS}\s+or\s+(?:more|above)', re.I),
    re.compile(rf'(?:不少于|不低于|至少|最少|多于)\s*{_NUM}\s*{_CN_WORDS}'),
    re.compile(rf'{_NUM}\s*{_CN_WORDS}\s*以上'),
)
_ABOUT_PATTERNS = (
    re.compile(rf'(?:about|around|approximately|roughly|of|in)\s+{_NUM}\s+{_WORDS}', re.I),
    re.compile(rf'{_NUM}-word\b', re.I),
    re.compile(rf'{_NUM}\s*{_CN_WORDS}\s*(?:左右|上下)'),
)
_AT_MOST_PATTERNS = (
    re.compile(rf'(?:no\s+more\s+than|not\s+more\s+than|at\s+most|within|up\s+to|a\s+maximum\s+of|'
               rf'maximum\s+of|maximum|less\s+than|fewer\s+than|under)\s+{_NUM}\s+{_WORDS}', re.I),
    re.compile(rf'(?:不超过|不多于|最多)\s*{_NUM}\s*{_CN_WORDS}'),
    re.compile(rf'{_NUM}\s*{_CN_WORDS}\s*以内'),
)

_PRACTICAL_GENRES = (
    r'announcement|notice|letter|e-?mail|memo(?:randum)?|report|proposal|'
    r'invitation|advertisement|press\s+release|complaint|inquiry|enquiry|message'
)
_ESSAY_GENRES = r'essay|composition|article|speech|paragraph'
_NARRATIVE_GENRES = r'review|blog|introduction|description|story'
_WRITING_GENRES = f'{_PRACTICAL_GENRES}|{_ESSAY_GENRES}|{_NARRATIVE_GENRES}'
_WRITING_TASK_PATTERN = re.compile(
    rf'\b(?:write|draft|compose)\b[^.\n。]{{0,60}}?\b(?P<genre>{_WRITING_GENRES})s?\b|(?P<cn_genre>写作|作文)', re.I)
_PRACTICAL_GENRE_PATTERN = re.compile(rf'\b(?:{_PRACTICAL_GENRES})s?\b', re.I)
_ESSAY_GENRE_PATTERN = re.compile(rf'\b(?:{_ESSAY_GENRES})s?\b|写作|作文', re.I)
_NARRATIVE_GENRE_PATTERN = re.compile(rf'\b(?:{_NARRATIVE_GENRES})s?\b', re.I)
_SHORT_PATTERN = re.compile(r'\b(?:short|brief)\b|简短', re.I)
_SENTENCE_LIMIT_PATTERN = re.compile(
    r'\b(?:in|within|using|write)\s+(?:\d+|one|two|three|four|five)\s*'
    r'(?:(?:-|–|to|~|or)\s*(?:\d+|two|three|four|five|six)\s*)?sentences?\b'
    r'|[用写]\s*\d+\s*(?:(?:-|~|～|到|至)\s*\d+\s*)?个?句', re.I)
_SUMMARY_PATTERN = re.compile(r'summari|总结|概括', re.I)
_TRANSLATION_PATTERN = re.compile(r'translat|翻译|译成|译为|汉译英|英译汉', re.I)
# GenericReplyStrategy 识别到翻译/总结指示时追加在题干里的提示。
_STRATEGY_HINT_PATTERN = re.compile(r'请把上面的原文完整翻译成中文|请根据视频/音频内容用英文写')

# 题目区域里与字数相关的提示行（输入框占位提示、字数统计等），解析时补进题干给模型和规则看。
WORD_HINT_PATTERN = re.compile(r'\d+\s*(?:words?\b|个?(?:英文)?单?词)|word\s*(?:count|limit)|字数', re.I)


@dataclass(frozen=True)
class WritingRequirement:
    min_words: int
    max_words: int
    explicit: bool
    genre: str = "general"


def _classify_genre_token(token: str) -> str:
    if not token:
        return "general"
    if _PRACTICAL_GENRE_PATTERN.search(token):
        return "practical"
    if _ESSAY_GENRE_PATTERN.search(token):
        return "essay"
    if _NARRATIVE_GENRE_PATTERN.search(token):
        return "narrative"
    return "general"


def detect_writing_genre(text: str, instructions: str = "") -> str:
    """判断写作题所属文体类别：practical（应用文）、essay（议论/文章）、narrative（记叙/评论）或 general。

    优先看题目指示和「write/draft/compose ... <文体>」短语，避免把阅读材料正文里偶然出现的 letter/story 当成写作体裁。
    """
    instructions = instructions or ''
    combined = f"{instructions}\n{text or ''}"
    for source in (instructions, combined):
        match = _WRITING_TASK_PATTERN.search(source)
        if match:
            token = match.group('genre') or match.group('cn_genre') or ''
            genre = _classify_genre_token(token)
            if genre != "general":
                return genre
    return _classify_genre_token(instructions)


def _valid(value: int) -> bool:
    return 20 <= value <= 1000


def extract_word_range(text: str) -> Optional[Tuple[int, int]]:
    """从题目文字里找出字数要求，返回 (最少, 目标上限) 词；找不到返回 None。"""
    text = text or ''
    for pattern in _RANGE_PATTERNS:
        for match in pattern.finditer(text):
            low, high = sorted((int(match.group(1)), int(match.group(2))))
            if _valid(low) and _valid(high) and low < high:
                return low, high
    for pattern in _AT_LEAST_PATTERNS:
        for match in pattern.finditer(text):
            value = int(match.group(1))
            if _valid(value):
                return value, value + 50
    for pattern in _ABOUT_PATTERNS:
        for match in pattern.finditer(text):
            value = int(match.group(1))
            if _valid(value):
                return value, round(value * 1.25)
    for pattern in _AT_MOST_PATTERNS:
        for match in pattern.finditer(text):
            value = int(match.group(1))
            if _valid(value):
                return round(value * 0.75), value
    return None


def writing_requirement(text: str, instructions: str = "") -> Optional[WritingRequirement]:
    """题目写明了字数，或是一道写作题（Write a/an ... announcement/letter/...）时返回字数要求。

    ``instructions`` 是题目指示（Directions），``text`` 是题干（可能含材料原文）。
    翻译题、总结题、只规定句数的题仍按原来的短答处理；材料里偶尔出现的 translation/summary 不影响判断。
    """
    text = text or ''
    instructions = instructions or ''
    if _TRANSLATION_PATTERN.search(instructions) or _STRATEGY_HINT_PATTERN.search(text):
        return None
    combined = f"{instructions}\n{text}"
    words = extract_word_range(combined)
    if words:
        return WritingRequirement(words[0], words[1], explicit=True,
                                  genre=detect_writing_genre(text, instructions))
    if _SENTENCE_LIMIT_PATTERN.search(combined) or _SUMMARY_PATTERN.search(instructions):
        return None
    match = _WRITING_TASK_PATTERN.search(combined)
    if not match:
        return None
    low, high = DEFAULT_SHORT_WRITING_WORDS if _SHORT_PATTERN.search(match.group(0)) else DEFAULT_WRITING_WORDS
    return WritingRequirement(low, high, explicit=False,
                              genre=detect_writing_genre(text, instructions))


def question_writing_requirement(question, directions: str = "") -> Optional[WritingRequirement]:
    if getattr(question, 'q_type', None) is not None and getattr(question.q_type, 'name', '') != 'TEXT':
        return None
    instructions = "\n".join(part for part in (directions, getattr(question, 'directions', '')) if part)
    return writing_requirement(getattr(question, 'text', '') or '', instructions)


def count_english_words(text: str) -> int:
    """按空白切分、含字母或数字的片段算一个词；比平台计数略保守（9:00、a.m. 都只算一个）。"""
    return sum(1 for token in (text or '').split() if re.search(r'[A-Za-z0-9]', token))


def strip_markdown(text: str) -> str:
    """去掉模型常带的 Markdown 标记（**粗体**、# 标题、`代码`）和「Word count: 150」这类字数统计行。"""
    if not text:
        return text
    cleaned = re.sub(r'\*\*(.+?)\*\*', r'\1', text, flags=re.S)
    cleaned = re.sub(r'__(.+?)__', r'\1', cleaned, flags=re.S)
    cleaned = cleaned.replace('**', '')
    cleaned = re.sub(r'(?m)^[ \t]{0,3}#{1,6}[ \t]+', '', cleaned)
    cleaned = re.sub(r'`([^`\n]*)`', r'\1', cleaned)
    cleaned = re.sub(r'(?im)^[ \t]*[(（]?(?:word\s*count|字数(?:统计)?)\s*[:：]?\s*\d+.*$', '', cleaned)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned.strip()
