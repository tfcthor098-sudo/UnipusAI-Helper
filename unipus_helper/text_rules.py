"""题目文本规则：中文提示、表达库题、半句翻译、重做按钮文字等纯文本判断。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
import re
from typing import Dict, List, Optional

from unipus_helper.question_models import Question


CJK_HINT_PATTERN = re.compile(r'[（(]\s*([\u4e00-\u9fa5][^（）()]{0,40}?)\s*[）)]')
CJK_CHAR_PATTERN = re.compile(r'[\u4e00-\u9fa5]')

EXPRESSION_BANK_PATTERN = re.compile(
    r'expressions?\s+given\s+below|fill\s+in\s+the\s+blanks\s+with\s+the\s+expressions',
    re.I,
)
EXPRESSION_FORM_PATTERN = re.compile(r'change\s+the\s+form', re.I)
EXPRESSION_ONCE_PATTERN = re.compile(r'each\s+expression|expressions?\s+can\s+be\s+used', re.I)

EXPRESSION_BANK_HINTS = [
    "【短语变形填空】请输出按句子语法变形后的完整表达，不要照抄词库原形。",
    "1. 不规则动词整体变化：dig up→dug up、take up→took up、come to the rescue→came to the rescue。",
    "2. 空格若缺助动词或 be 动词，要一并写进空里：will get away from、are equipped with（be 随主语变位）。",
    "3. take ... for granted 的 ... 要换成句子需要的宾语；put one's feet up 的 one's 要按主语换成 their / his / her。",
    "4. 词库里每个表达恰好用一次：不要重复、不要漏用；先通读全部句子做全局分配，再逐空给答案。",
    "5. 每个空可以包含多个单词，答案里不要带括号注释、词形解释或其它说明。",
    "6. 只有空位在句首时首字母才大写：At the heart of / Early on / In the course of；句中一律保持小写：distinguish / come up with / wrestled with / rather than / refrain from。平台大小写也计分。",
]


def is_expression_bank_question(q: "Question") -> bool:
    text = f"{getattr(q, 'directions', '') or ''}\n{getattr(q, 'text', '') or ''}"
    if EXPRESSION_BANK_PATTERN.search(text):
        return True
    return bool(EXPRESSION_FORM_PATTERN.search(text)
                and EXPRESSION_ONCE_PATTERN.search(text))


PREFIX_STOPWORDS = {
    'a', 'an', 'the', 'and', 'or', 'of', 'to', 'in', 'on', 'at', 'for', 'with', 'by',
    'as', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'that', 'this', 'these',
    'those', 'it', 'its', 'their', 'his', 'her', 'our', 'your', 'my', 'from', 'into',
    'about', 'than', 'then', 'so', 'but', 'if', 'when', 'while', 'can', 'will',
    'would', 'should', 'could', 'may', 'might', 'must', 'have', 'has', 'had', 'do',
    'does', 'did', 'not', 'no', 'more', 'most', 'very', 'also', 'such', 'which',
    'who', 'whom', 'whose', 'there', 'here', 'we', 'you', 'they', 'he', 'she', 'i',
    'per', 'all', 'any', 'some', 'each', 'every', 'both', 'other', 'same', 'own',
}


def looks_like_given_prefix(hint: str) -> bool:
    text = (hint or '').strip()
    if not text or len(text) > 5:
        return False
    if text.lower() in PREFIX_STOPWORDS:
        return False
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z'\-]*", text))


def extract_cjk_hints(text: str) -> List[str]:
    return [hint.strip() for hint in CJK_HINT_PATTERN.findall(text or '') if hint.strip()]


def blank_cjk_hints(q: "Question") -> List[str]:
    inputs = getattr(q, 'inputs', None) or []
    count = len(inputs)
    if count <= 0:
        return []

    aligned = []
    for blank in (getattr(q, 'banked_blanks', None) or [])[:count]:
        around = f"{blank.get('right_context') or ''} {blank.get('context') or ''}"
        found = extract_cjk_hints(around)
        aligned.append(found[0] if found else '')
    if len(aligned) == count and all(aligned):
        return aligned

    hints = extract_cjk_hints(getattr(q, 'text', '') or '')
    return hints if len(hints) == count else []


# 「补全句子翻译」：英文句子里有横线，横线后括注中文，只需提交横线处的英文。
# 例：1. ________ (政府正在探索······的可行性) implementing new policies to ...
PARTIAL_TRANSLATION_BLANK_PATTERN = re.compile(
    r'(?:_{3,}|＿{2,})\s*(?:[（(]\s*([^（）()\n]*[一-龥][^（）()\n]*?)\s*[）)])?'
)
PARTIAL_TRANSLATION_DIRECTION_PATTERN = re.compile(
    r'complet\w*\s+(?:the\s+)?(?:following\s+)?sentences?\b[^\n]{0,80}?translat', re.I
)
_PARTIAL_WORD_PATTERN = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)*")
_SENTENCE_END_CHARS = '.!?;:。！？；：'


def partial_translation_blanks(text: str) -> List[Dict[str, str]]:
    """识别英文句中「横线 + 中文括注」的补全翻译空，返回每个空的左右英文上下文和中文提示。"""
    text = text or ''
    matches = list(PARTIAL_TRANSLATION_BLANK_PATTERN.finditer(text))
    if not matches or not any(match.group(1) for match in matches):
        return []
    blanks = []
    for index, match in enumerate(matches):
        left_start = matches[index - 1].end() if index else 0
        right_end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        left = text[left_start:match.start()]
        right = text[match.end():right_end]
        left = left[left.rfind('\n') + 1:]
        newline = right.find('\n')
        if newline >= 0:
            right = right[:newline]
        if index == 0:
            left = re.sub(r'^\s*\d{1,2}\s*[.、)）]\s*', '', left)
        blanks.append({
            'left': left.strip(),
            'right': right.strip(),
            'hint': (match.group(1) or '').strip(),
        })
    context = ' '.join(f"{blank['left']} {blank['right']}" for blank in blanks)
    if len(_PARTIAL_WORD_PATTERN.findall(context)) < 2:
        return []
    return blanks


def _find_word_sequence(words: List[str], needle: List[str], start: int = 0) -> Optional[int]:
    width = len(needle)
    if not width:
        return None
    for pos in range(start, len(words) - width + 1):
        if words[pos:pos + width] == needle:
            return pos
    return None


def trim_partial_translation_answer(text: str, answer: str) -> str:
    """模型若把整句都写出来，按题干已给出的英文去掉前后文，只保留横线处的内容。"""
    blanks = partial_translation_blanks(text)
    if len(blanks) != 1 or not (answer or '').strip():
        return answer
    spec = blanks[0]
    value = CJK_HINT_PATTERN.sub(' ', answer).strip().strip('"“”\'‘’')
    value = re.sub(r'\s+', ' ', value).strip()
    value = re.sub(r'^\d{1,2}\s*[.、)）]\s*', '', value)
    spans = list(_PARTIAL_WORD_PATTERN.finditer(value))
    if not spans:
        return answer

    def norm(word: str) -> str:
        return word.lower().replace('’', "'")

    words = [norm(span.group()) for span in spans]
    left_words = [norm(word) for word in _PARTIAL_WORD_PATTERN.findall(spec['left'])]
    right_words = [norm(word) for word in _PARTIAL_WORD_PATTERN.findall(spec['right'])]

    start_idx = 0
    if left_words:
        width = min(len(left_words), 4)
        tail = left_words[-width:]
        pos = _find_word_sequence(words, tail)
        if pos is not None and pos + width < len(words) and (
                width >= 3 or (pos == 0 and width == len(left_words))):
            start_idx = pos + width

    end_idx = len(words)
    if right_words:
        width = min(len(right_words), 4)
        head = right_words[:width]
        pos = _find_word_sequence(words, head, start_idx + 1)
        if pos is not None and (width >= 3 or (width == len(right_words) and pos + width == len(words))):
            end_idx = pos

    trimmed = value[spans[start_idx].start():spans[end_idx - 1].end()].strip()
    if not trimmed:
        return answer
    left = spec['left']
    if (not left or left[-1] in _SENTENCE_END_CHARS) and trimmed[0].isalpha():
        trimmed = trimmed[0].upper() + trimmed[1:]
    return trimmed


def link_label(text: str, number: bool = True) -> str:
    """去掉连线题提示/选项前的序号（拆分第 2 步从 PublishQuestionParser._link_label 原样提出）。"""
    pattern = r'^\s*\d{1,2}\s*[.、:：)）]\s+' if number else r'^\s*[A-Za-z]\s*[.、:：)）]\s+'
    return re.sub(pattern, '', text or '').strip()


REDO_LABELS = (
    '重做', '重新做题', '重答', '重新作答', '再次作答', '重新答题', '再次答题',
    '重新提交', '再次提交', '重新交卷', '再次交卷', '重新测试', '再次测试',
    '再试一次', 'redo', 'retake', 'retake quiz', 'try again', 'retry',
    'resubmit', 're-submit', 'submit again',
)
_COMPACT_REDO_LABELS = {''.join(label.split()).casefold() for label in REDO_LABELS}
REDO_RESTRICTION_PHRASES = ('任务不支持重做', '不能重做', '不可重做', '无法重做')


def _is_redo_label(text: str) -> bool:
    return ''.join(text.split()).casefold() in _COMPACT_REDO_LABELS


# 填空句首大写：只有确凿是英文句首（前面是行首/编号/句末标点，后面续接一个完整的小写开头句子）才补大写。
# `;` `:` 不算句末；同义词表、释义对、提纲短语、表格格子里的空位一律保持模型原样。
_BLANK_LIST_LABEL = re.compile(r'(?:\d{1,2}[.)、]|[-•*]|[A-Za-z][.)]|\(\s*(?:\d{1,2}|[A-Za-z])\s*\))')
_BLANK_ABBREVIATION = re.compile(
    r'(?:\b(?:e\.g|i\.e|etc|vs|para|fig|no|dr|mr|mrs|ms|prof|st|approx|cf|ca)\.'
    r'|(?:^|[\s.])[A-Za-z]\.)$', re.I)
_BLANK_MARKER = re.compile(r'\(\d{1,2}\)')


def blank_starts_sentence(text: str, marker: str) -> bool:
    text = text or ''
    position = text.find(marker)
    if position < 0:
        return False
    before = text[:position].rsplit('\n', 1)[-1].rsplit('|', 1)[-1].rstrip()
    after = text[position + len(marker):].split('\n', 1)[0].split('|', 1)[0]
    if before and not _BLANK_LIST_LABEL.fullmatch(before):
        if before[-1] not in '.!?' or (before[-1] == '.' and _BLANK_ABBREVIATION.search(before)):
            return False
    after = re.sub(r'\s+', ' ', _BLANK_MARKER.sub(' ', after)).strip()
    return bool(re.match(r"(?:,\s*)?[a-z][a-z'’-]*\b", after)) and bool(re.search(r'[.!?]', after))
