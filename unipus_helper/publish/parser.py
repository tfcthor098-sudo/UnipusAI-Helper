"""新版课程（ucontent / iPublish）题目解析器 PublishQuestionParser。

拆分第 3 步（3B）从 UnipusAI_Helper.py 原样搬入。
"""
import re
import time
from typing import List, Optional, Dict, Any

from selenium.webdriver.common.by import By

from unipus_helper.question_models import QuestionType, Option, Question
from unipus_helper.text_rules import link_label
from unipus_helper.page_scripts import _is_selected_css_classes
from unipus_helper.publish.frame import PublishPlayer


class PublishQuestionParser:

    GROUP_KINDS = {
        'single_choice_group': 'choice',
        'multiple_choice_group': 'choice',
        'multi_choice_group': 'choice',
        'evaluation_group': 'choice',
        'true_false_group': 'true_false',
        'fill_blanks_group': 'fill',
        'fill_blanks_choice_group': 'fill',
        'fill_blanks_dropdown_group': 'dropdown',
        'short_answer_group': 'text',
        'translation_group': 'text',
        'writing_group': 'text',
        'multi_media_upload_group': 'upload',
        'ai_oral_practice_group': 'ai_oral',
        'rich_text_read_group': 'skip',
        'discussion_group': 'skip',
        'text_match_group': 'link_match',
        'oral_personal_state_group': 'record',
        'oral_sentence_scoop_group': 'record',
        'vocabulary_group': 'record',
        'sequence_group': 'sorting',
    }

    QUESTION_TYPE_KINDS = {
        'single_choice': 'choice',
        'multiple_choice': 'choice',
        'evaluation': 'choice',
        'true_false': 'true_false',
        'fill_blanks': 'fill',
        'fill_blanks_choice': 'fill',
        'fill_blanks_dropdown': 'dropdown',
        'short_answer': 'text',
        'translation': 'text',
        'writing': 'text',
        'oral_personal_state': 'record',
        'oral_sentence_scoop': 'record',
    }
    CHOICE_HEADER_SKIP = 'strongListView'
    EXPLANATION_PLACEHOLDERS = ('请输入',)
    TITLE_NOISE_WORDS = ('自动判题', 'AI判题', 'AI 判题', '计分', '已提交', '重新作答', '提交')
    TRUE_FALSE_LABELS = {'T': ('T', 'TRUE', '正确'), 'F': ('F', 'FALSE', '错误')}

    def __init__(self, driver):
        self.driver = driver
        self.unsupported: List[str] = []
        self.passages: List[str] = []

    @classmethod
    def classify_group(cls, group_type: str) -> str:
        return cls.GROUP_KINDS.get((group_type or '').strip(), 'unknown')

    def collect_groups(self) -> List[Dict[str, Any]]:
        groups = []
        try:
            elements = self.driver.find_elements(By.CSS_SELECTOR, PublishPlayer.GROUP_CSS)
        except Exception:
            return groups
        for element in elements:
            group_type = (element.get_attribute('data-ipublish-question-group-type') or '').strip()
            if not group_type:
                continue
            try:
                visible = element.is_displayed()
            except Exception:
                visible = False
            groups.append({
                'element': element,
                'type': group_type,
                'kind': self.classify_group(group_type),
                'visible': visible,
            })
        return groups

    def submit_button(self, group):
        try:
            buttons = group.find_elements(By.CSS_SELECTOR, PublishPlayer.SUBMIT_CSS)
        except Exception:
            return None
        for button in buttons:
            try:
                if button.is_displayed():
                    return button
            except Exception:
                continue
        return None

    def group_submitted(self, group) -> bool:
        button = self.submit_button(group)
        return button is not None and PublishPlayer.button_is_submitted(button)

    def group_key(self, group) -> str:
        group_id = group.get_attribute('id') or ''
        group_type = group.get_attribute('data-ipublish-question-group-type') or ''
        question_ids = []
        for node in self._question_nodes(group):
            try:
                question_ids.append(node.get_attribute('data-question-id') or '')
            except Exception:
                continue
        if not group_id and not question_ids:
            return f'{group_type}:{self.element_text(group, 120)}'
        return f'{group_type}:{group_id}:{",".join(question_ids)}'

    @staticmethod
    def clean_text(text: str, limit: Optional[int] = 4000) -> str:
        text = re.sub(r'[ \t]+', ' ', text or '')
        text = re.sub(r'\n{3,}', '\n\n', text)
        return text.strip()[:limit]

    def element_text(self, element, limit: Optional[int] = 4000) -> str:
        text = ''
        try:
            text = element.text or ''
        except Exception:
            text = ''
        if not text.strip():
            try:
                text = self.driver.execute_script(
                    'return arguments[0] && arguments[0].innerText ? arguments[0].innerText : "";',
                    element) or ''
            except Exception:
                text = ''
        return self.clean_text(text, limit)

    def _stem_text(self, node, skip_class: str = '') -> str:
        try:
            contents = node.find_elements(By.CSS_SELECTOR, '.editor-content')
        except Exception:
            contents = []
        parts = []
        for content in contents:
            try:
                if content.find_elements(By.XPATH, 'ancestor::*[contains(@class, "q-answer-and-analysis")]'):
                    continue
            except Exception:
                pass
            if skip_class:
                try:
                    ancestor = content.find_elements(
                        By.XPATH, f'ancestor::*[contains(@class, "{skip_class}")]')
                    if ancestor:
                        continue
                except Exception:
                    pass
            text = self.element_text(content, limit=None)
            if text and text not in parts:
                parts.append(text)
        return self.clean_text('\n\n'.join(parts), limit=None) if parts else self._fallback_text(node)

    def _fallback_text(self, node) -> str:
        return self._dom_text(node, limit=None)

    def _dom_text(self, node, numbered: bool = False, limit: Optional[int] = 4000) -> str:
        script = """
        var node = arguments[0];
        if (!node) { return ""; }
        var clone = node.cloneNode(true);
        if (arguments[1]) {
            clone.querySelectorAll('span[data-dig-empty-id]').forEach((blank, i) => {
                blank.replaceWith(document.createTextNode('(' + (i + 1) + ')'));
            });
        }
        var drop = '[class*="options"], [class*="ListView"], [class*="shortAnswerWrap"], ' +
                   'textarea, input, button, [data-ipublish-event-type], ' +
                   '[class*="answerPreview"], [class*="upload"], [class*="title-content"], ' +
                   '[data-option-value], [class*="answerContent"], audio, video, ' +
                   'script, style, [aria-hidden="true"]';
        clone.querySelectorAll(drop).forEach(function (el) { el.remove(); });
        function text(el) {
            if (el.nodeType === Node.TEXT_NODE) return el.textContent;
            if (el.nodeType !== Node.ELEMENT_NODE) return '';
            if (el.tagName === 'BR') return '\\n';
            const children = Array.from(el.childNodes).map(text).join('');
            if (/^(TD|TH)$/.test(el.tagName)) return children.trim() + '\\t';
            if (/^(P|DIV|H[1-6]|LI|TR|TABLE|UL|OL|BLOCKQUOTE)$/.test(el.tagName))
                return '\\n' + children + '\\n';
            return children;
        }
        return text(clone);
        """
        try:
            text = self.driver.execute_script(script, node, numbered) or ''
        except Exception:
            text = ''
        text = re.sub(r'\t[ \t]*\n', '\n', text).replace('\t', ' | ')
        return self.clean_text(text, limit)

    def group_direction(self, group) -> str:
        text = ''
        try:
            titles = group.find_elements(
                By.CSS_SELECTOR, '[class*="title-content"], [class*="titleContent"]')
        except Exception:
            titles = []
        for title in titles:
            text = self.element_text(title, 300)
            if text:
                break
        for word in self.TITLE_NOISE_WORDS:
            text = text.replace(word, '')
        text = re.sub(r'得分[：:]\s*\d+(?:\.\d+)?\s*分', '', text)
        text = re.sub(r'小题\s*\d+', '', text)
        text = re.sub(r'^\s*\d+\s*分\s*$', '', text)
        title = re.sub(r'\s+', ' ', text).strip()
        try:
            introductions = self.driver.execute_script("""
                const group = arguments[0];
                return Array.from(group.querySelectorAll('.editor-content'))
                    .filter(el => !el.closest('[data-question-id]') &&
                        el.closest('[data-ipublish-question-group-type]') === group)
                    .map(el => el.innerText || '').filter(text => text.trim());
            """, group) or []
        except Exception:
            introductions = []
        preceding = self._preceding_direction(group)
        parts = list(dict.fromkeys([part for part in [preceding, title, *introductions] if part]))
        return self.clean_text('\n'.join(parts), 12000)

    def _preceding_direction(self, group) -> str:
        try:
            blocks = self.driver.execute_script("""
                const block = arguments[0].closest('[data-lexical-node-type="question-block"]');
                const parts = [];
                for (let el = block && block.previousElementSibling; el && parts.length < 12;
                     el = el.previousElementSibling) {
                    const type = el.getAttribute('data-lexical-node-type') || '';
                    if (!/^(base-paragraph|paragraph|highlight-block|table|list)$/.test(type) &&
                        !/^(P|TABLE|UL|OL|BLOCKQUOTE)$/.test(el.tagName)) break;
                    if (el.querySelector('[data-ipublish-question-group-type]')) break;
                    parts.unshift(el);
                }
                return parts;
            """, group) or []
            return '\n\n'.join(filter(None, (self._dom_text(block, limit=12000) for block in blocks)))
        except Exception:
            return ''

    def _question_nodes(self, group) -> List[Any]:
        nodes = []
        try:
            candidates = group.find_elements(By.CSS_SELECTOR, PublishPlayer.QUESTION_CSS)
        except Exception:
            return nodes
        for node in candidates:
            try:
                if node.get_attribute('data-option-value'):
                    continue
                if node.find_elements(
                        By.XPATH, 'ancestor::*[@data-question-id][not(@data-option-value)]'):
                    continue
            except Exception:
                continue
            nodes.append(node)
        return nodes

    @staticmethod
    def _question_type(node) -> str:
        try:
            tagged = node.find_elements(By.CSS_SELECTOR, '[data-ipublish-question-type]')
        except Exception:
            tagged = []
        for element in tagged:
            value = (element.get_attribute('data-ipublish-question-type') or '').strip()
            if value:
                return value
        try:
            return (node.get_attribute('data-ipublish-question-type') or '').strip()
        except Exception:
            return ''

    def parse_group(self, group, group_type: str, start_number: int = 1) -> List[Question]:
        kind = self.classify_group(group_type)
        if kind == 'unknown':
            kind = self._kind_from_questions(group)
        if kind == 'choice':
            return self._parse_choices(group, group_type, start_number)
        if kind == 'true_false':
            return self._parse_true_false(group, start_number)
        if kind == 'fill':
            return self._parse_fill_blanks(group, start_number, dropdown=False)
        if kind == 'dropdown':
            return self._parse_fill_blanks(group, start_number, dropdown=True)
        if kind == 'text':
            return self._parse_text(group, start_number)
        if kind == 'link_match':
            return self._parse_link_match(group, start_number)
        if kind == 'record':
            return self._parse_record(group, start_number, group_type)
        if kind == 'sorting':
            return self._parse_sequence(group, start_number)
        if kind != 'skip':
            self.unsupported.append(group_type)
        return []

    def _kind_from_questions(self, group) -> str:
        for node in self._question_nodes(group):
            kind = self.QUESTION_TYPE_KINDS.get(self._question_type(node))
            if kind:
                return kind
        return 'unknown'

    def collect_passages(self, groups: List[Dict[str, Any]]) -> List[str]:
        passages = []
        for state in groups:
            if state['type'] != 'rich_text_read_group':
                continue
            text = self._dom_text(state['element'], limit=None)
            if len(text) >= 80:
                passages.append(text)
        self.passages = passages
        return passages

    def _parse_choices(self, group, group_type: str, start_number: int) -> List[Question]:
        questions = []
        multiple = 'multiple' in group_type or 'multi_choice' in group_type
        nodes = self._question_nodes(group)
        for node in nodes:
            text = self._stem_text(node, skip_class=self.CHOICE_HEADER_SKIP)
            if not text and len(nodes) == 1:
                text = self.group_direction(group)
            options = self._choice_options(node)
            if not text or not options:
                continue
            questions.append(Question(
                number=start_number + len(questions),
                text=text,
                q_type=QuestionType.MULTIPLE_CHOICE if multiple else QuestionType.SINGLE_CHOICE,
                element=node,
                options=options,
                group=group,
                is_evaluation=(group_type == 'evaluation_group'
                               or self._question_type(node) == 'evaluation'),
            ))
        return questions

    def _parse_record(self, group, start_number: int, group_type: str = '') -> List[Question]:
        questions = []
        nodes = self._question_nodes(group)
        for node in nodes:
            buttons = node.find_elements(
                By.CSS_SELECTOR,
                '[class*="i-record_record-wave-wrapper"], [class*="result_re-record-wrapper"], '
                '[class*="i-oral-reply_oral-base-re-record-wrapper"]')
            text = self._stem_text(node)
            if group_type == 'vocabulary_group':
                words = node.find_elements(By.CSS_SELECTOR, '[class*="q-oral-vocabulary-content_word-text"]')
                text = self.element_text(words[0]) if words else ''
            if not text and len(nodes) == 1:
                text = self.group_direction(group)
            if not buttons or not text:
                continue
            samples = node.find_elements(By.CSS_SELECTOR, '[class*="answer_sample-audio-wrapper"] audio')
            if group_type == 'vocabulary_group':
                samples = node.find_elements(By.CSS_SELECTOR, '[class*="q-oral-vocabulary-content_media"] audio')
            url = samples[0].get_attribute('src') if samples else ''
            questions.append(Question(
                number=start_number + len(questions), text=text,
                q_type=QuestionType.RECORD, element=node, group=group,
                record_items=[{'url': url or '', 'element': buttons[0],
                               'text': '' if group_type in (
                                   'oral_sentence_scoop_group', 'oral_personal_state_group'
                               ) and not url else text,
                               'sample': samples[0] if samples else None,
                               'group_type': group_type}],
            ))
        return questions

    def _parse_sequence(self, group, start_number: int) -> List[Question]:
        questions = []
        for node in self._question_nodes(group):
            rows = node.find_elements(By.CSS_SELECTOR, '[data-optionid][data-index]')
            if not rows:
                continue
            questions.append(Question(number=start_number + len(questions),
                text=self.group_direction(group), q_type=QuestionType.SORTING,
                element=node, group=group, options=[Option(letter=chr(65 + index),
                    text=self._stem_text(row), element=row) for index, row in enumerate(rows)]))
        return questions

    def _choice_options(self, node) -> List[Option]:
        options = []
        if self._question_type(node) == 'evaluation':
            radios = node.find_elements(By.CSS_SELECTOR, '[role="radio"][aria-posinset]')
            labels = node.find_elements(By.CSS_SELECTOR, '[class*="q-rates_title__"]')
            for index, radio in enumerate(radios):
                value = radio.get_attribute('aria-posinset')
                if len(labels) == 2 and index in (0, len(radios) - 1):
                    value += f' ({self.element_text(labels[0 if index == 0 else 1])})'
                options.append(Option(
                    letter=chr(65 + index), text=value, element=radio,
                    is_selected=radio.get_attribute('aria-checked') == 'true',
                ))
            return options
        try:
            rows = node.find_elements(By.CSS_SELECTOR, '[class*="strongListView"]')
        except Exception:
            rows = []
        for row in rows:
            try:
                letter_element = row.find_element(By.CSS_SELECTOR, '[class*="strongItem"]')
            except Exception:
                continue
            letter = self.element_text(letter_element, 8).strip().strip('.、):：')
            option_text = ''
            for content in row.find_elements(By.CSS_SELECTOR, '.editor-content'):
                option_text = self.element_text(content)
                if option_text:
                    break
            if not letter:
                letter = chr(65 + len(options))
            try:
                classes = ((letter_element.get_attribute('class') or '') + ' ' +
                           (row.get_attribute('class') or ''))
            except Exception:
                classes = ''
            options.append(Option(
                letter=letter.upper(),
                text=option_text,
                element=letter_element,
                is_selected=_is_selected_css_classes(classes, include_sele_token=True),
            ))
        return options

    def _parse_true_false(self, group, start_number: int) -> List[Question]:
        questions = []
        for node in self._question_nodes(group):
            text = self._stem_text(node, skip_class='answer_shortAnswerWrap')
            options = self._true_false_options(node)
            if not text or not options:
                continue
            questions.append(Question(
                number=start_number + len(questions),
                text=text,
                q_type=QuestionType.TRUE_FALSE,
                element=node,
                options=options,
                group=group,
            ))
        return questions

    def _true_false_options(self, node) -> List[Option]:
        options = []
        try:
            rows = node.find_elements(By.CSS_SELECTOR, 'div[class*="answer_option"]')
        except Exception:
            rows = []
        for row in rows:
            label = self.element_text(row, 12).strip().upper()
            letter = ''
            for candidate, labels in self.TRUE_FALSE_LABELS.items():
                if label in labels:
                    letter = candidate
                    break
            if not letter:
                continue
            if any(option.letter == letter for option in options):
                continue
            try:
                classes = row.get_attribute('class') or ''
            except Exception:
                classes = ''
            options.append(Option(
                letter=letter,
                text='True' if letter == 'T' else 'False',
                element=row,
                is_selected=_is_selected_css_classes(classes, include_active=True, include_select_token=True),
            ))
        return options

    def _parse_fill_blanks(self, group, start_number: int,
                           dropdown: bool = False) -> List[Question]:
        nodes = self._question_nodes(group) or [group]
        questions = []
        for node in nodes:
            text = self._numbered_stem_text(node) or self._stem_text(node)
            if not text:
                continue
            questions.append(Question(
                number=start_number + len(questions),
                text=text,
                q_type=QuestionType.DROPDOWN_SELECT if dropdown else QuestionType.FILL_IN,
                element=node,
                inputs=self._blank_inputs(node),
                banked_options=self._banked_options(node),
                group=group,
                blank_count=len(node.find_elements(By.CSS_SELECTOR, 'span[data-dig-empty-id]')),
                visual_context=self._question_visual_context(node, group),
            ))
        return questions

    def _question_visual_context(self, node, group):
        try:
            return self.driver.execute_script(
                'return arguments[0] && arguments[0].closest('
                '[data-lexical-node-type="question-block"]) || arguments[1];',
                node, group,
            ) or group
        except Exception:
            return group

    def _numbered_stem_text(self, node) -> str:
        return self._dom_text(node, numbered=True, limit=None)

    LINK_NODE_WAIT_SECONDS = 12.0

    LINK_NODES_JS = """
    const group = arguments[0];
    const nodes = [...group.querySelectorAll('.react-flow__node')];
    return nodes.map((node, index) => {
      const handle = node.querySelector('.react-flow__handle');
      return {
        i: index,
        id: node.getAttribute('data-id') || '',
        side: handle ? (handle.getAttribute('data-handlepos') || '') : '',
        text: (node.innerText || '').replace(/\\s+/g, ' ').trim(),
      };
    });
    """

    def _link_nodes(self, group) -> List[Dict[str, Any]]:
        deadline = time.time() + self.LINK_NODE_WAIT_SECONDS
        nodes: List[Dict[str, Any]] = []
        while True:
            try:
                raw = self.driver.execute_script(self.LINK_NODES_JS, group)
            except Exception:
                raw = None
            nodes = [item for item in (raw or []) if isinstance(item, dict)]
            if nodes and all((item.get('text') or '').strip() for item in nodes):
                return nodes
            if time.time() >= deadline:
                return nodes
            time.sleep(0.8)

    def _parse_link_match(self, group, start_number: int) -> List[Question]:
        nodes = self._link_nodes(group)
        prompts = [item for item in nodes if item.get('side') == 'right']
        options = [item for item in nodes if item.get('side') == 'left']
        if not prompts or not options:
            self.unsupported.append('text_match_group')
            return []
        prompt_lines = [f"{index + 1}. {self._link_label(item.get('text', ''), number=True)}"
                        for index, item in enumerate(prompts)]
        return [Question(
            number=start_number,
            text='\n'.join(prompt_lines),
            q_type=QuestionType.LINK_MATCH,
            element=group,
            options=[Option(letter=chr(65 + index),
                            text=self._link_label(item.get('text', ''), number=False),
                            element=None)
                     for index, item in enumerate(options)],
            group=group,
            directions=self.group_direction(group),
            link_items=nodes,
        )]

    @staticmethod
    def _link_label(text: str, number: bool = True) -> str:
        return link_label(text, number=number)

    def _parse_text(self, group, start_number: int) -> List[Question]:
        questions = []
        for node in self._question_nodes(group):
            text = self._fallback_text(node) or self._stem_text(node)
            areas = self._answer_textareas(node)
            if not text or not areas:
                continue
            questions.append(Question(
                number=start_number + len(questions),
                text=text,
                q_type=QuestionType.TEXT,
                element=node,
                inputs=areas,
                group=group,
            ))
        return questions

    def _blank_inputs(self, node) -> List[Any]:
        inputs = []
        try:
            blanks = node.find_elements(By.CSS_SELECTOR, 'span[data-dig-empty-id]')
        except Exception:
            blanks = []
        for blank in blanks:
            try:
                inputs.extend(blank.find_elements(By.CSS_SELECTOR, 'input'))
            except Exception:
                continue
        if inputs and len(inputs) >= len(blanks):
            return inputs
        try:
            all_inputs = node.find_elements(
                By.CSS_SELECTOR, 'input[class*="answer_answerInput"]')
        except Exception:
            all_inputs = []
        return all_inputs or inputs

    def _banked_options(self, node) -> List[str]:
        options = []
        try:
            chips = node.find_elements(By.CSS_SELECTOR, '[data-option-value]')
        except Exception:
            chips = []
        for chip in chips:
            try:
                value = (chip.get_attribute('data-option-value') or '').strip()
            except Exception:
                value = ''
            if value and value not in options:
                options.append(value)
        return options

    def _answer_textareas(self, node) -> List[Any]:
        try:
            areas = node.find_elements(By.CSS_SELECTOR, 'textarea')
        except Exception:
            return []
        answer_areas = []
        for area in areas:
            try:
                placeholder = (area.get_attribute('placeholder') or '').strip()
            except Exception:
                placeholder = ''
            if placeholder in self.EXPLANATION_PLACEHOLDERS:
                continue
            answer_areas.append(area)
        return answer_areas or areas
