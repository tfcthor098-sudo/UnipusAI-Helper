"""一般播放器解析策略：填空类：选词填空、听力填空、填空、下拉选择填空。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
import re
from typing import List, Optional, Tuple

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question, QuestionType
from unipus_helper.web_helper import Selectors, WebDriverHelper
from unipus_helper.parser_base import QuestionParserStrategy, question_block_scope
from unipus_helper.page_scripts import (
    CLOZE_DROPDOWN_PLACEHOLDER, DROPDOWN_TRIGGER_SELECTOR, _dismiss_open_dropdowns, _dropdown_option_label,
    _is_element_visible, _open_dropdown_for_trigger, _resolve_dropdown_trigger, _visible_dropdown_options,
    find_dropdown_triggers, has_visible_dropdown,
)
from unipus_helper.parser_strategies.matching import MatchingStrategy


class BankedClozeStrategy(QuestionParserStrategy):

    # 本空所在段落的文字：本空写成 ____，同段其他空写成【空N】（全局编号）。整个 .fe-scoop 一起替换，
    # 选词填空每个空里藏着从 0 起编的 <span class="question-number">0.</span>，留着会让 AI 题号错一位。
    _BLANK_CONTEXT_JS = """
        const p = arguments[0], blanks = arguments[1] || [], current = arguments[2];
        const clone = p.cloneNode(true);
        const all = [...p.querySelectorAll('*')];
        const copies = [...clone.querySelectorAll('*')];
        const marks = [];
        blanks.forEach((el, k) => {
            const copy = copies[all.indexOf(el)];
            if (!copy) return;
            const node = copy.closest('.fe-scoop') || copy.closest('.comp-abs-input') || copy;
            marks.push([node, k === current ? ' ____ ' : ' 【空' + (k + 1) + '】 ']);
        });
        for (const [node, text] of marks) {
            if (clone.contains(node)) node.replaceWith(document.createTextNode(text));
        }
        for (const el of clone.querySelectorAll('.fe-scoop, .comp-abs-input, input, textarea')) {
            el.replaceWith(document.createTextNode(' ____ '));
        }
        for (const el of clone.querySelectorAll('.question-number')) { el.remove(); }
        return (clone.textContent || '').trim();
    """

    # 词库区：拼进【全文】会把每个词重复两遍（.option 和 .option-placeholder 各一份）。
    WORD_BANK_SELECTORS = ('.question-material-banked-cloze-reply', '.option-wrapper', '.banked-options')

    def can_parse(self, container, driver) -> bool:
        has_options = bool(
            container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option, .option-wrapper .option-placeholder') or
            container.find_elements(By.CSS_SELECTOR, '.banked-options .option')
        )
        has_blanks = bool(container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .comp-abs-input input'))
        return has_options and has_blanks

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        banked_options = []

        placeholder_elements = container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option-placeholder')
        for elem in placeholder_elements:
            text = elem.text.strip()
            if text and text not in banked_options:
                banked_options.append(text)

        if not banked_options:
            option_elements = container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option')
            for elem in option_elements:
                text = elem.text.strip()
                if text and text not in banked_options:
                    banked_options.append(text)

        if not banked_options:
            option_elements = container.find_elements(By.CSS_SELECTOR,
                                                      '.banked-options .option, [data-rbd-draggable-id^="options-"]')
            for elem in option_elements:
                text = elem.text.strip()
                if text and text not in banked_options:
                    banked_options.append(text)

        print(f"      选项池（短语）: {banked_options}")

        inputs = []
        banked_blanks = []

        scoops = container.find_elements(By.CSS_SELECTOR, '.fe-scoop')
        if not scoops:
            # can_parse 也认 .comp-abs-input input：没有 .fe-scoop 时直接用这些输入框，否则会解析出 0 个空。
            scoops = container.find_elements(By.CSS_SELECTOR, '.comp-abs-input input')

        for i, scoop in enumerate(scoops):
            context = ""
            try:
                context_elem = scoop.find_element(By.XPATH, './ancestor::p')
                context = driver.execute_script(self._BLANK_CONTEXT_JS, context_elem, scoops, i) or ""
                context = re.sub(r'\s+', ' ', context).strip()
            except:
                try:
                    context = scoop.text.strip()
                except:
                    context = ""

            input_box = None
            try:
                if (scoop.tag_name or '').lower() == 'input':
                    input_box = scoop
                else:
                    input_box = scoop.find_element(By.CSS_SELECTOR, 'input')
                inputs.append(input_box)
            except:
                pass

            banked_blanks.append({
                'index': i,
                'context': context,
                'input': input_box,
                'element': scoop
            })

        print(f"      找到 {len(banked_blanks)} 个填空位置")

        material = FillInStrategy._page_material(
            container, limit=6000, inputs=inputs, exclude_selectors=self.WORD_BANK_SELECTORS)
        question_text = f"选词填空（{len(banked_blanks)}个空）"
        if material:
            question_text += f"\n【全文】{material}"
        if banked_options:
            question_text += f"\n可选选项: {', '.join(banked_options)}"


        return Question(
            number=question_number,
            text=question_text,
            q_type=QuestionType.BANKED_CLOZE,
            element=container,
            inputs=inputs,
            banked_options=banked_options,
            banked_blanks=banked_blanks,
            directions=directions,
        )


class ListeningFillInStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        has_blanks = bool(container.find_elements(By.CSS_SELECTOR, '.fe-scoop input'))
        has_option_pool = bool(container.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options'))
        if not has_blanks or has_option_pool:
            return False

        block = question_block_scope(driver, container)
        if block is not None and not block.find_elements(By.CSS_SELECTOR, 'audio, video'):
            # 多题组页面里本大题块没有音视频，就不是听力/视频填空。
            return False
        try:
            direction = (block or driver).find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
            text = direction.text.lower()
            has_media_hint = any(kw in text for kw in [
                'listen', 'audio', 'hear', 'talk', 'conversation',
                'watch', 'video', 'clip', 'view'
            ])
            has_fill_hint = any(kw in text for kw in [
                'fill in', 'complete', 'blank', 'blanks'
            ])
            return has_media_hint and has_fill_hint
        except:
            return False

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        inputs = container.find_elements(By.CSS_SELECTOR, '.fe-scoop input')
        if not inputs:
            return None

        media_label = "视频填空题" if self._is_video_fill_page(directions) else "听力填空题"
        full_text = f"{media_label}（共{len(inputs)}个空）"
        if directions:
            full_text = f"【题目要求】{directions}\n\n{full_text}"

        blank_contexts = []
        for i, inp in enumerate(inputs):
            scoop = None
            try:
                scoop = inp.find_element(By.XPATH, './ancestor::span[@class="fe-scoop"]')
                sentence = self._extract_blank_sentence(scoop)
            except Exception:
                sentence = ""
            left_context, right_context = self._split_blank_context(sentence, i + 1)
            blank_contexts.append({
                'index': i,
                'sentence': sentence,
                'label': self._extract_row_label(scoop, sentence) if scoop is not None else '',
                'left_context': left_context,
                'right_context': right_context,
                'input': inp
            })

        return Question(
            number=question_number,
            text=full_text,
            q_type=QuestionType.LISTENING_FILL_IN,
            element=container,
            inputs=inputs,
            banked_blanks=blank_contexts,
            directions=directions,
        )

    @staticmethod
    def _is_video_fill_page(directions: str) -> bool:
        direction_text = (directions or "").lower()
        return any(kw in direction_text for kw in ['watch', 'video', 'clip', 'view'])

    def _extract_blank_sentence(self, scoop) -> str:
        for xpath in ['./ancestor::td[1]', './ancestor::p[1]', './ancestor::div[1]']:
            try:
                text = scoop.find_element(By.XPATH, xpath).text.strip()
                if text:
                    return text
            except:
                continue
        return ""

    @staticmethod
    def _extract_row_label(scoop, sentence: str) -> str:
        if scoop is None:
            return ""
        try:
            cells = scoop.find_elements(By.XPATH, './ancestor::tr[1]/*[self::td or self::th]')
        except Exception:
            return ""
        if len(cells) < 2:
            return ""
        try:
            label = (cells[0].text or "").strip()
        except Exception:
            return ""
        return "" if label == sentence else label

    @staticmethod
    def _split_blank_context(sentence: str, blank_number: int) -> Tuple[str, str]:
        if not sentence:
            return "", ""
        patterns = [
            rf'{blank_number}\s*[）).、:：]',
            rf'{blank_number}\s*[_—-]+',
            rf'{blank_number}\s*[）).、:：]?\s*空\s*{blank_number}?\s*[:：]?',
            rf'空\s*{blank_number}\s*[:：]?',
        ]
        for pattern in patterns:
            match = re.search(pattern, sentence)
            if match:
                return sentence[:match.start()].strip(), sentence[match.end():].strip()
        match = re.search(rf'(?<!\d){blank_number}(?!\d)', sentence)
        if match:
            return sentence[:match.start()].strip(), sentence[match.end():].strip()
        return sentence, ""


class FillInStrategy(QuestionParserStrategy):

    FILL_INPUTS = [
        'input.fill-blank--bc-input-DelG1',
        '.fe-scoop input:not([type="hidden"])',
        '.comp-abs-input input',
        '.blankinput',
        'input[type="text"]',
    ]

    def can_parse(self, container, driver) -> bool:
        scoops = container.find_elements(By.CSS_SELECTOR, '.fe-scoop input:not([type="hidden"])')
        has_options = container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option, .banked-options')
        if scoops and not has_options:
            return True

        has_material_container = container.find_elements(
            By.CSS_SELECTOR, '.layout-material-container'
        )
        if has_material_container:
            return False

        has_textarea = container.find_elements(
            By.CSS_SELECTOR, 'textarea.question-textarea-content'
        )
        if has_textarea:
            return False

        inputs = WebDriverHelper.safe_find_elements(driver, self.FILL_INPUTS, container)

        if len(inputs) >= 2:
            return True

        if len(inputs) == 1:
            inp = inputs[0]
            placeholder = inp.get_attribute('placeholder') or ''
            if 'word' in placeholder.lower() or '不少于' in placeholder:
                return False
            return True

        return False

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        title_elem = WebDriverHelper.safe_find_element(driver, Selectors.QUESTION_TITLE, container)
        text = title_elem.text.strip() if title_elem else ""
        text = re.sub(r"^\d+[.、)\]]\s*", "", text)

        scoops = container.find_elements(By.CSS_SELECTOR, '.fe-scoop input:not([type="hidden"])')
        if scoops:
            inputs = MatchingStrategy._sort_inputs(scoops)
        else:
            inputs = WebDriverHelper.safe_find_elements(driver, self.FILL_INPUTS, container)
        visible_inputs = [inp for inp in inputs if _is_element_visible(driver, inp)]
        if not visible_inputs:
            return None
        inputs = visible_inputs

        blanks = []
        segments = MatchingStrategy._container_segments(driver, container)
        given_initials = bool(re.search(r'\b(?:first|initial)\s+letters?\b', directions, re.I))
        for index, inp in enumerate(inputs):
            context = MatchingStrategy._text_before_blank(driver, container, inp, segments)
            context = re.sub(r'\s+', ' ', context).strip()
            if not context:
                context = MatchingStrategy._statement_for(inp)
            context = context[-180:] if len(context) > 180 else context
            hint = MatchingStrategy._hint_before(inp)
            if given_initials:
                prefix = re.search(r'\b([A-Za-z]{1,4})$', context)
                hint = prefix.group(1) if prefix else ''
            blanks.append({
                'index': index,
                'context': context,
                'right_context': (
                    MatchingStrategy._leading_text(inp).get('trailing') or ''
                ).strip(),
                'hint': hint,
                'input': inp,
            })

        header = f"填空题（共{len(inputs)}个空）"
        material = self._page_material(container, inputs=inputs)
        if material:
            header += f"\n【题面/词库】{material}"
        if scoops:
            header += "\n按题面【空N】的编号逐空作答，每个输入框单独给出答案，不要把多个空合并为一个短语答案。"
        if directions:
            header = f"【题目要求】{directions}\n{header}"

        return Question(
            number=question_number,
            text=header,
            q_type=QuestionType.FILL_IN,
            element=container,
            inputs=inputs,
            banked_blanks=blanks,
            directions=directions,
        )

    @staticmethod
    def _page_material(container, limit: int = 6000, inputs=None, exclude_selectors=()) -> str:
        """容器全文，inputs 所在的空按顺序写成【空1】…；exclude_selectors 匹配的节点（如选词填空词库）不计入。"""
        try:
            text = container.parent.execute_script("""
                const root = arguments[0];
                const clone = root.cloneNode(true);
                const originals = [...root.querySelectorAll('input, textarea')];
                const copies = [...clone.querySelectorAll('input, textarea')];
                arguments[1].forEach((input, i) => {
                    const copy = copies[originals.indexOf(input)];
                    if (copy) {
                        const blank = copy.closest('.fe-scoop') || copy;
                        blank.replaceWith(document.createTextNode('【空' + (i + 1) + '】'));
                    }
                });
                const exclude = arguments[2] || '';
                if (exclude) {
                    for (const el of clone.querySelectorAll(exclude)) { el.remove(); }
                }
                for (const el of clone.querySelectorAll('input, textarea, .fe-scoop')) { el.remove(); }
                return (clone.textContent || '').replace(/\\s+/g, ' ').trim();
            """, container, inputs or [], ', '.join(exclude_selectors)) or ""
        except Exception:
            text = ""
        return text[:limit] if len(text) > limit else text


class DropdownSelectStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        selects = container.find_elements(By.CSS_SELECTOR, DROPDOWN_TRIGGER_SELECTOR)
        return bool(selects) or has_visible_dropdown(driver, container)

    @staticmethod
    def _cloze_material(driver, container) -> str:
        try:
            raw = driver.execute_script("""
                const clone = arguments[0].cloneNode(true);
                const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT);
                let n;
                while ((n = walker.nextNode())) {
                    if ((n.textContent || '').trim() === '点击选择') n.textContent = ' ____ ';
                }
                return (clone.textContent || '').trim();
            """, container) or ""
        except Exception:
            return ""
        return re.sub(r'\s+', ' ', raw).strip()

    @staticmethod
    def _peek_dropdown_options(driver, wrapper) -> List[str]:
        options = []
        try:
            menu = _open_dropdown_for_trigger(
                driver, _resolve_dropdown_trigger(wrapper), scroll_target=wrapper)
            if menu is not None:
                for item in _visible_dropdown_options(menu, driver):
                    label = _dropdown_option_label(item)
                    if label and label != CLOZE_DROPDOWN_PLACEHOLDER and label not in options:
                        options.append(label)
        except Exception:
            options = []
        finally:
            # AntD Dropdown 常不响应 ESC；必须确认关闭，否则答题时点第 1 空反而把菜单关掉。
            try:
                _dismiss_open_dropdowns(driver)
            except Exception:
                pass
        return options

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        blanks = []
        select_elements = container.find_elements(By.CSS_SELECTOR, '.scoop-select-wrapper')
        if not select_elements:
            select_elements = find_dropdown_triggers(driver, container)

        for i, elem in enumerate(select_elements):
            context = ""
            try:
                context_elem = elem.find_element(By.XPATH,
                                                 './ancestor::li[1] | ./ancestor::p[1]')
                raw = driver.execute_script("""
                    const box = arguments[0], trigger = arguments[1];
                    const clone = box.cloneNode(true);
                    const label = (trigger.textContent || '').trim();
                    const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT);
                    let n, done = false;
                    while ((n = walker.nextNode())) {
                        if (!done && label && (n.textContent || '').trim() === label) {
                            n.textContent = ' ____ ';
                            done = true;
                        }
                    }
                    return (clone.textContent || '').trim();
                """, context_elem, elem) or ""
                context = re.sub(r'\s+', ' ', raw).strip()
            except Exception:
                try:
                    context = elem.find_element(By.XPATH, './ancestor::p[1]').text.strip()
                except Exception:
                    context = ""

            options = []
            try:
                hidden_div = elem.find_element(By.CSS_SELECTOR, 'div[style*="visibility: hidden"]')
                option_elems = hidden_div.find_elements(By.TAG_NAME, 'i')
                for opt in option_elems:
                    # visibility: hidden 里元素的 .text 恒为空串，要读 textContent，否则还得白点开菜单偷看选项。
                    raw = opt.get_attribute('textContent')
                    if not isinstance(raw, str) or not raw.strip():
                        raw = opt.text
                    text = re.sub(r'\s+', ' ', raw).strip() if isinstance(raw, str) else ''
                    if text and text != CLOZE_DROPDOWN_PLACEHOLDER and text not in options:
                        options.append(text)
            except:
                try:
                    select = elem.find_element(By.TAG_NAME, 'select')
                    option_elems = select.find_elements(By.TAG_NAME, 'option')
                    for opt in option_elems:
                        text = opt.text.strip()
                        if text and text not in ['', CLOZE_DROPDOWN_PLACEHOLDER]:
                            options.append(text)
                except:
                    pass

            blanks.append({
                'index': i,
                'context': context,
                'element': elem,
                'options': options
            })

        # 容器已加载完毕，标题不存在时不再每个选择器空等 5 秒（原先解析阶段耗时约 16 秒）。
        titles = WebDriverHelper.safe_find_elements(driver, Selectors.QUESTION_TITLE, container)
        title_elem = titles[0] if titles else None
        text = title_elem.text.strip() if title_elem else "下拉选择填空"
        if directions:
            text = directions + text
        material = self._cloze_material(driver, container)
        if material:
            text += "\n【全文】" + material[:6000]

        banked_options = list(dict.fromkeys(
            opt for b in blanks for opt in b['options']))
        if not banked_options and blanks:
            banked_options = self._peek_dropdown_options(driver, blanks[0]['element'])
        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.DROPDOWN_SELECT,
            element=container,
            banked_blanks=blanks,
            banked_options=banked_options,
            blank_count=len(blanks)
        )
