"""一般播放器解析策略：匹配类：段落匹配、匹配；MatchingStrategy 的静态辅助方法也被填空和通用回复借用。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
import re
from typing import Any, Dict, List, Optional, Tuple

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Option, Question, QuestionType
from unipus_helper.parser_base import QuestionParserStrategy, question_block_scope
from unipus_helper.text_rules import looks_like_given_prefix


class ParagraphMatchingStrategy(QuestionParserStrategy):

    REPLY_SELECTOR = '.question-common-abs-textmatch .input-wrapper'
    INPUT_SELECTOR = REPLY_SELECTOR + ' input.textbox'

    def can_parse(self, container, driver) -> bool:
        return len(container.find_elements(
            By.CSS_SELECTOR, self.INPUT_SELECTOR)) >= 2

    @staticmethod
    def _paragraph_material(driver, container) -> Dict:
        try:
            raw = driver.execute_script("""
                var root = arguments[0];
                var scope = root.querySelector('.layout-material-container') || root;
                var out = [], letters = [];
                var ol = scope.querySelector('ol');
                var lis = ol ? [].filter.call(ol.children, function (n) {
                    return n.tagName === 'LI';
                }) : [];
                if (lis.length) {
                    var title = scope.querySelector('.component-htmlview > p');
                    if (title) out.push((title.innerText || title.textContent || '').trim());
                    for (var i = 0; i < lis.length; i++) {
                        var L = String.fromCharCode(65 + i);
                        letters.push(L);
                        out.push(L + '. ' + (lis[i].innerText || lis[i].textContent || '').trim());
                    }
                } else {
                    // 段落用多个 <p> 排版（没有 <ol>）时保留全文；段首自带 [A] / A) / A. 时按它取字母。
                    var full = (scope.innerText || scope.textContent || '').trim();
                    if (full) out.push(full);
                    var found = [];
                    [].forEach.call(scope.querySelectorAll('p'), function (p) {
                        var m = /^\\s*[\\[(（]?([A-Z])[\\])）.．、]\\s*\\S/.exec(p.innerText || p.textContent || '');
                        if (m) found.push(m[1]);
                    });
                    var sequential = found.length >= 3 && found.every(function (c, i) {
                        return c === String.fromCharCode(65 + i);
                    });
                    if (sequential) letters = found;
                }
                return {text: out.join('\\n'), letters: letters};
            """, container)
            if not isinstance(raw, dict):
                return {'text': '', 'letters': []}
            text = re.sub(r'\n{3,}', '\n\n', raw.get('text') or '').strip()
            return {'text': text, 'letters': raw.get('letters') or []}
        except Exception:
            return {'text': '', 'letters': []}

    @staticmethod
    def _statements(driver, container) -> List[str]:
        try:
            raw = driver.execute_script("""
                var root = arguments[0];
                return [].map.call(
                    root.querySelectorAll('.question-common-abs-textmatch .input-wrapper'),
                    function (w) {
                        var p = w.querySelector('.component-htmlview');
                        return p ? (p.innerText || p.textContent || '').trim() : '';
                    });
            """, container) or []
        except Exception:
            return []
        return [re.sub(r'\s+', ' ', str(s)).strip() for s in raw]

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        inputs = container.find_elements(By.CSS_SELECTOR, self.INPUT_SELECTOR)
        statements = self._statements(driver, container)
        if len(statements) < len(inputs):
            statements += [''] * (len(inputs) - len(statements))
        material = self._paragraph_material(driver, container)
        text = material.get('text') or ''
        if directions:
            text = '【题目要求】' + directions + '\n' + text
        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.PARAGRAPH_MATCH,
            element=container,
            inputs=inputs,
            banked_options=material.get('letters') or [],
            banked_blanks=[{'index': i, 'statement': s}
                           for i, s in enumerate(statements[:len(inputs)])],
            directions=directions,
        )


class MatchingStrategy(QuestionParserStrategy):

    MATCH_DIRECTION = re.compile(
        r'match\s+the\s+(?:people|persons?|speakers?|statements?|answers?)'
        r'|fill(?:ing)?\s+(?:in\s+)?the\s+blanks?\s+with\s+(?:the\s+)?(?:letters?\s+)?'
        r'(?:[A-Z]\s*[-–—~]\s*[A-Z])'
        r'|choose\s+the\s+correct\s+letter',
        re.I)

    @classmethod
    def is_matching_direction(cls, directions: str) -> bool:
        return bool(cls.MATCH_DIRECTION.search(directions or ""))

    @staticmethod
    def _page_direction(driver) -> str:
        for selector in (
                '.layout-direction-container .component-htmlview',
                '.layout-direction-container',
                '.abs-direction .content',
                '.abs-direction'):
            try:
                text = driver.find_element(By.CSS_SELECTOR, selector).text.strip()
                if text:
                    return text
            except Exception:
                continue
        return ""

    def can_parse(self, container, driver) -> bool:
        blanks = container.find_elements(By.CSS_SELECTOR, '.fe-scoop input')
        if len(blanks) < 2:
            return False
        # 多题组页面只读本大题块的指示，不跨块串用整页第一个指示。
        return self.is_matching_direction(self._page_direction(question_block_scope(driver, container) or driver))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        inputs = container.find_elements(By.CSS_SELECTOR, '.fe-scoop input')
        inputs = self._sort_inputs(inputs)

        segments = self._container_segments(driver, container)
        numbered = []
        for item in segments:
            text = re.sub(r'\s+', ' ', (item.get('text') or '')).strip()
            if re.match(r'^\d{1,2}\s*[.、)]', text):
                numbered.append(self._clean_statement(text))

        statements = []
        for index, inp in enumerate(inputs):
            hint = MatchingStrategy._hint_before(inp)
            if len(numbered) == len(inputs):
                statement = numbered[index]
            else:
                raw = self._text_before_blank(driver, container, inp, segments)
                statement = self._clean_statement(re.sub(r'\s+', ' ', raw))
            if not statement:
                statement = self._clean_statement(re.sub(r'\s+', ' ', self._statement_for(inp)))
            statements.append({
                'index': index,
                'statement': statement,
                'hint': hint,
                'input': inp,
            })

        letters = self._option_letters(container)
        if not letters:
            letters = [chr(65 + i) for i in range(min(8, max(2, len(inputs))))]

        text_lines = ["【匹配题】把陈述与人物字母对应起来，每个空只填一个字母。"]
        if directions:
            text_lines.append(f"题目要求：{directions}")
        text_lines.append(f"可选字母：{' / '.join(letters)}")
        text_lines.append("陈述：")
        for item in statements:
            text_lines.append(f"  {item['index'] + 1}. {item['statement']}")

        return Question(
            number=question_number,
            text="\n".join(text_lines),
            q_type=QuestionType.MATCHING,
            element=container,
            inputs=inputs,
            banked_blanks=statements,
            banked_options=letters,
            options=[Option(letter=letter, text="", element=None) for letter in letters],
            directions=directions,
        )

    @staticmethod
    def _clean_statement(segment: str) -> str:
        text = (segment or "").strip()
        if not text:
            return ""
        text = re.sub(r'^(?:[A-H]\s*){2,}', '', text).strip()
        parts = re.split(r'(?=(?<!\d)\d{1,2}\s*[.、)]\s)', text)
        parts = [p.strip() for p in parts if p.strip()]
        if parts:
            text = parts[-1]
        return text[-200:]

    @staticmethod
    def _sort_inputs(inputs: List[Any]) -> List[Any]:
        def key(inp):
            try:
                scoop = inp.find_element(By.XPATH, './ancestor::span[contains(@class, "fe-scoop")][1]')
                return int(scoop.get_attribute('data-scoop-index') or 0)
            except Exception:
                return 0

        ordered = list(inputs)
        try:
            ordered.sort(key=key)
        except Exception:
            pass
        return ordered

    @staticmethod
    def _statement_for(inp) -> str:
        for xpath in ('./ancestor::td[1]', './ancestor::p[1]', './ancestor::li[1]', './ancestor::div[1]'):
            try:
                node = inp.find_element(By.XPATH, xpath)
                text = MatchingStrategy._node_text_without_input(node)
                if text:
                    return text
            except Exception:
                continue
        return ""

    @staticmethod
    def _blank_context(inp, cache: Dict[int, List[str]] = None) -> Tuple[str, str]:
        data = MatchingStrategy._leading_text(inp)
        text = (data.get('leading') or '').strip()
        hint = (data.get('hint') or '').strip()
        if cache is not None and 'segments' in cache and 'position' in cache:
            segments = cache['segments']
            position = cache['position']
            if 0 <= position < len(segments):
                segment = segments[position].strip()
                if len(segment) > len(text):
                    text = segment
        if not text:
            text = MatchingStrategy._statement_for(inp)
        return text[-300:] if len(text) > 300 else text, hint

    @staticmethod
    def _container_segments(driver, container) -> List[str]:
        try:
            return driver.execute_script("""
                const root = arguments[0];
                const out = [];
                let buf = '';
                const walk = (n) => {
                  for (const child of n.childNodes) {
                    if (child.nodeType === 3) { buf += child.textContent; continue; }
                    if (child.nodeType !== 1) continue;
                    if (child.tagName === 'INPUT') { continue; }
                    if (child.classList && child.classList.contains('fe-scoop')) {
                      const idx = child.getAttribute('data-scoop-index');
                      out.push({text: buf, idx: idx === null ? null : Number(idx)});
                      buf = '';
                      continue;
                    }
                    walk(child);
                  }
                };
                walk(root);
                out.push({text: buf, idx: null});
                return out;
            """, container) or []
        except Exception:
            return []

    @staticmethod
    def _text_before_blank(driver, container, inp, segments=None) -> str:
        segments = segments if segments is not None else MatchingStrategy._container_segments(driver, container)
        if not segments or not isinstance(segments[0], dict):
            return ""
        try:
            scoop = inp.find_element(By.XPATH, './ancestor::span[contains(@class, "fe-scoop")][1]')
            index = int(scoop.get_attribute('data-scoop-index') or 0)
        except Exception:
            return ""
        for item in segments:
            if item.get('idx') == index:
                return (item.get('text') or '').strip()
        return ""

    @staticmethod
    def _scoop_positions(driver, container) -> List[int]:
        try:
            return driver.execute_script("""
                const root = arguments[0];
                const scoops = [...root.querySelectorAll('.fe-scoop')];
                const result = [];
                for (const scoop of scoops) {
                  const input = scoop.querySelector('input');
                  if (input) result.push(Number(scoop.getAttribute('data-scoop-index') || result.length));
                }
                return result;
            """, container) or []
        except Exception:
            return []

    @staticmethod
    def _leading_text(inp) -> Dict[str, str]:
        try:
            return inp.parent.execute_script("""
                const input = arguments[0];
                const scoop = input.closest('.fe-scoop');
                if (!scoop) return {leading: '', hint: ''};
                let node = scoop.previousSibling, out = '';
                for (let guard = 0; guard < 12 && node; guard++) {
                  if (node.nodeType === 1 && node.querySelector && node.querySelector('.fe-scoop')) break;
                  out = (node.textContent || '') + out;
                  if (node.nodeType === 1 && /^(P|DIV|TD|LI|TR|TABLE|SECTION)$/.test(node.tagName)) break;
                  node = node.previousSibling;
                }
                const rawTail = out;
                out = out.replace(/\\s+/g, ' ').trim();


                let hint = '';
                const m = rawTail.match(/([A-Za-z]{1,4})$/);
                if (m && !/\\s$/.test(rawTail)) {
                  hint = m[1];
                  out = out.slice(0, out.length - hint.length).trim();
                }

                let next = scoop.nextSibling, after = '';
                for (let guard = 0; guard < 8 && next; guard++) {
                  if (next.nodeType === 1 && next.querySelector && next.querySelector('.fe-scoop')) break;
                  after += (next.textContent || '');
                  if (next.nodeType === 1 && /^(P|DIV|TD|LI|TR|TABLE|SECTION)$/.test(next.tagName)) break;
                  next = next.nextSibling;
                }
                after = after.replace(/\\s+/g, ' ').trim();
                return {leading: out, hint: hint, trailing: after.slice(0, 90)};
            """, inp) or {}
        except Exception:
            return {}

    @staticmethod
    def _hint_before(inp) -> str:
        try:
            hint = (MatchingStrategy._leading_text(inp).get('hint') or '').strip()
        except Exception:
            return ""
        return hint if looks_like_given_prefix(hint) else ""

    @staticmethod
    def _segments(node) -> List[str]:
        try:
            return node.parent.execute_script("""
                const node = arguments[0];
                const out = [];
                let buf = '';
                const walk = (n) => {
                  for (const child of n.childNodes) {
                    if (child.nodeType === 3) { buf += child.textContent; continue; }
                    if (child.nodeType !== 1) continue;
                    if (child.classList && child.classList.contains('fe-scoop')) {
                      out.push(buf); buf = ''; continue;
                    }
                    if (child.tagName === 'INPUT') { out.push(buf); buf = ''; continue; }
                    walk(child);
                  }
                };
                walk(node);
                out.push(buf);
                return out.map(s => (s || '').replace(/\\s+/g, ' ').trim());
            """, node) or []
        except Exception:
            return []

    @staticmethod
    def _input_index_in(node, target) -> int:
        try:
            return node.parent.execute_script("""
                const node = arguments[0], target = arguments[1];
                const inputs = [...node.querySelectorAll('input')];
                return inputs.indexOf(target);
            """, node, target)
        except Exception:
            return -1

    @staticmethod
    def _node_text_without_input(node) -> str:
        try:
            text = node.parent.execute_script("""
                const node = arguments[0];
                const clone = node.cloneNode(true);
                for (const el of clone.querySelectorAll('input, .fe-scoop')) { el.remove(); }

                return (clone.textContent || '').replace(/\\s+/g, ' ').trim();
            """, node)
        except Exception:
            text = ''
        if not text:
            try:
                text = re.sub(r'\s+', ' ', (node.text or '')).strip()
            except Exception:
                text = ''
        return text

    @staticmethod
    def _option_letters(container) -> List[str]:
        letters = []
        try:
            cells = container.find_elements(By.CSS_SELECTOR, 'td, .caption')
        except Exception:
            cells = []
        for cell in cells:
            try:
                text = (cell.text or '').strip()
            except Exception:
                continue
            if re.fullmatch(r'[A-H]', text) and text not in letters:
                letters.append(text)
        if letters:
            return sorted(letters)
        try:
            body = (container.text or '')
        except Exception:
            body = ''
        found = re.findall(r'\b([A-H])\b', body)
        unique = sorted(set(found))
        return unique if len(unique) >= 2 else []
