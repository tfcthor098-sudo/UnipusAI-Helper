import re


_INVISIBLE_OR_CTRL_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+"
)


def normalize_true_false(answer: str) -> str:
    raw = _INVISIBLE_OR_CTRL_RE.sub("", str(answer or "")).strip()
    if not raw:
        return ""
    labeled_matches = list(re.finditer(r"(?:^|\n)\s*(?:答案|Answer)\s*[：:]\s*(.+)", raw, re.I))
    if labeled_matches:
        raw = labeled_matches[-1].group(1).strip()
    stripped = re.sub(r"^(?:[\(\（]\s*\d+\s*[\)\）]|\d+\s*[.、:：)）\]])\s*", "", raw).strip()
    compact = re.sub(r"\s+", "", stripped)
    upper = stripped.upper()

    # 优先处理开头明确给出的判断结论（如 "True (not false)"、"正确（非错误）"），避免被后续解释括号里的否定词干扰
    leading_en = re.match(r"^(TRUE|FALSE|T|F)(?=$|[\s,.;:：，。、!！)）\]（(—\-])", upper)
    if leading_en:
        return "T" if leading_en.group(1) in ("TRUE", "T") else "F"
    if (
        re.match(r"^(?:不|非|并非|未|没|没有|不是)\s*(?:完全)?\s*(?:正确|对|是|真)", compact)
        or re.match(r"^(?:错误|错|否|×|不对|假)(?=$|[，。、；：,.;:!?！？)）\]（(—\-])", compact)
    ):
        return "F"
    if re.match(r"^(?:正确|对|是|√|真)(?=$|[，。、；：,.;:!?！？)）\]（(—\-])", compact):
        return "T"

    # 整句回答先判断否定形式，避免「不正确」「NOT TRUE」被正向关键词误判为 T
    if (
        re.search(r"(?:不|非|并非|未|没|没有|不是)\s*(?:完全)?\s*(?:正确|对|是|真)", compact)
        or "错误" in compact
        or compact.rstrip("。.") in ("错", "否", "×", "不对", "假", "不是")
        or re.search(
            r"\b(?:NOT\s*[-_]?\s*(?:TRUE|T)|ISN['’]?T\s+TRUE|UNTRUE|INCORRECT|FALSE)\b",
            upper,
        )
    ):
        return "F"
    if "正确" in compact or compact.rstrip("。.") in ("对", "是", "√", "真"):
        return "T"

    text = re.sub(r"^[\d\s.、):：\]]+", "", upper)
    match = re.search(r"(?<![A-Z])(TRUE|FALSE|T|F)(?![A-Z])", text)
    if not match:
        return ""
    return "T" if match.group(1) in ("TRUE", "T") else "F"
