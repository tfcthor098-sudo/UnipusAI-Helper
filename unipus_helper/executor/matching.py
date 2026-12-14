"""AnswerExecutor 的 MatchingMixin（整理方案 01 的 4.3 从 unipus_helper/answer_executor.py 原样搬来）：匹配题与段落匹配：解析字母答案并逐项选择。

方法仍挂在 AnswerExecutor 上，self.xxx 互相调用不变；对外仍从 unipus_helper.answer_executor 导入 AnswerExecutor。
测试要替换本模块用到的全局名（如 ActionChains、WebDriverWait），patch 要打在本模块上。
"""
import re
import time
from typing import List

from unipus_helper.question_models import Question


class MatchingMixin:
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
