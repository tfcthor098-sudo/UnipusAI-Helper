"""一般播放器各题型的解析策略（*Strategy）。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import Option, Question, QuestionType
from unipus_helper.web_helper import Selectors, WebDriverHelper, raise_if_unrecoverable
from unipus_helper.parser_base import QuestionParserStrategy
from unipus_helper.text_rules import looks_like_given_prefix
from unipus_helper.writing_rules import WORD_HINT_PATTERN
from unipus_helper.page_scripts import (
    CLOZE_DROPDOWN_PLACEHOLDER, DROPDOWN_TRIGGER_SELECTOR, RECORD_BUTTON_SELECTOR, RECORD_ITEMS_JS,
    VOCAB_CARD_JS, VOCAB_READ_ALOUD_SELECTOR, _dismiss_open_dropdowns, _dropdown_option_label,
    _is_element_visible, _is_selected_css_classes, _open_dropdown_for_trigger, _resolve_dropdown_trigger,
    _visible_dropdown_options, find_dropdown_triggers, find_record_buttons, has_visible_dropdown,
)


class RolePlayStrategy(QuestionParserStrategy):
    def can_parse(self, container, driver) -> bool:
        return bool(container.find_elements(By.CSS_SELECTOR, '.role-play-wrapper'))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(number=question_number, text=directions or '角色扮演录音',
                        q_type=QuestionType.RECORD, element=container, directions=directions,
                        record_items=[{'role_play': True, 'text': '角色扮演'}])


class DiscussionBoardStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        discussion_features = [
            '.discussion-course-page-sdk',
            '.ds-discussion-reply',
            '.discussion-cloud-recordList-title',
        ]

        has_discussion_feature = any(
            container.find_elements(By.CSS_SELECTOR, feature)
            for feature in discussion_features
        )

        if not has_discussion_feature:
            return False

        banked_features = [
            '.question-material-banked-cloze-reply',
            '.banked-options',
            '.fe-scoop[data-scoop-index]',
        ]

        has_banked_feature = any(
            container.find_elements(By.CSS_SELECTOR, feature)
            for feature in banked_features
        )
        if has_banked_feature:
            return False

        return True

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(
            number=question_number,
            text="讨论板页面（无需作答）",
            q_type=QuestionType.DISCUSSION_BOARD,
            element=container
        )


class SelfCheckStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        direction_text = ""
        try:
            direction_elem = driver.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
            direction_text = direction_elem.text.lower()
        except:
            pass

        has_table = bool(container.find_elements(By.CSS_SELECTOR, '.ticket-view table, .ant-table-tbody'))
        has_got_it = 'got it' in container.text.lower()
        has_check_instruction = any(kw in direction_text for kw in (
            'check in the box', "you've learned", 'you have learned', 'self-assessment', 'checklist'))
        return has_table and has_got_it and has_check_instruction

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        rows = []
        for row in container.find_elements(By.CSS_SELECTOR, 'tbody tr.ant-table-row:not(.category-name)'):
            try:
                word_elem = row.find_element(By.CSS_SELECTOR, '.content-text')
                word = word_elem.text.strip()
                got_it_icon = row.find_element(By.CSS_SELECTOR, 'td:nth-child(2) .anticon')
                if word and got_it_icon:
                    rows.append({'word': word, 'element': got_it_icon})
            except:
                continue

        return Question(
            number=question_number,
            text=f"Self-check 词汇勾选（共{len(rows)}项）",
            q_type=QuestionType.SELF_CHECK,
            element=container,
            banked_blanks=rows,
            directions=directions,
        )


class SortingStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        return bool(container.find_elements(By.CSS_SELECTOR, '.sequence-view, .sortable-list-wrapper'))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        option_elements = container.find_elements(By.CSS_SELECTOR, '.sequence-reply-view-item-text')
        options = []

        for idx, elem in enumerate(option_elements):
            full_text = elem.text.strip()
            if not full_text:
                continue

            letter = ""
            text = full_text
            try:
                spans = elem.find_elements(By.TAG_NAME, 'span')
                if spans:
                    letter = spans[0].text.strip().replace('.', '').replace(')', '').upper()
                    if len(spans) > 1:
                        text = spans[1].text.strip()
            except:
                pass

            if not letter:
                match = re.match(r'^([A-Z])[\s.、)]*(.+)$', full_text, re.DOTALL)
                if match:
                    letter = match.group(1).upper()
                    text = match.group(2).strip()
                else:
                    letter = chr(65 + idx)

            options.append(Option(letter=letter, text=text, element=elem))

        if len(options) < 2:
            return None

        question_text = "排序题：请根据材料出现顺序重新排列选项"
        if directions:
            question_text = f"{directions}\n{question_text}"

        return Question(
            number=question_number,
            text=question_text,
            q_type=QuestionType.SORTING,
            element=container,
            options=options,
            directions=directions,
        )


class VocabularyTestStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        if self._is_multiple_choice(container):
            return False
        options = self._extract_options(container, driver)
        if len(options) < 2:
            return False

        title_elem = WebDriverHelper.safe_find_element(driver, Selectors.QUESTION_TITLE, container)
        if not title_elem:
            return False

        text = title_elem.text.strip()
        text = re.sub(r"^\d+[.、)\]]\s*", "", text)

        is_eng_word = bool(re.match(r"^[a-zA-Z\-]+$", text)) and 1 < len(text) <= 20
        has_chinese = bool(re.search(r"[\u4e00-\u9fff]", text))

        option_texts = [opt.text for opt in options]
        has_eng_opts = any(re.search(r"[a-zA-Z]{3,}", t) for t in option_texts)
        has_chi_opts = any(re.search(r"[\u4e00-\u9fff]", t) for t in option_texts)

        return (is_eng_word and has_chi_opts) or (has_chinese and has_eng_opts)

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        title_elem = WebDriverHelper.safe_find_element(driver, Selectors.QUESTION_TITLE, container)
        text = title_elem.text.strip() if title_elem else ""

        options = self._extract_options(container, driver)

        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.VOCABULARY_TEST,
            element=container,
            options=options,
            directions=directions
        )

    def _extract_options(self, container, driver) -> List[Option]:
        options = []
        option_elements = WebDriverHelper.safe_find_elements(driver, Selectors.CHOICE_OPTIONS, container)

        for opt_elem in option_elements:
            letter = ""
            text = ""

            caption_elem = WebDriverHelper.safe_find_element(driver, Selectors.OPTION_CAPTION, opt_elem)
            if caption_elem:
                letter = caption_elem.text.strip().replace('.', '').replace(')', '').replace('、', '')

            content_elem = WebDriverHelper.safe_find_element(driver, Selectors.OPTION_CONTENT, opt_elem)
            if content_elem:
                text = content_elem.text.strip()
            else:
                full_text = opt_elem.text.strip()
                text = re.sub(rf"^{re.escape(letter)}[.)、\s]*", "", full_text)

            is_selected = _is_selected_css_classes(opt_elem.get_attribute('class') or '')

            if letter or text:
                options.append(Option(letter=letter, text=text, element=opt_elem, is_selected=is_selected))

        return options


class BankedClozeStrategy(QuestionParserStrategy):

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

        for i, scoop in enumerate(scoops):
            context = ""
            try:
                context_elem = scoop.find_element(By.XPATH, './ancestor::p')
                context = driver.execute_script("""
                    const p = arguments[0];
                    const clone = p.cloneNode(true);
                    for (const el of clone.querySelectorAll('input, textarea')) {
                        el.replaceWith(document.createTextNode(' ____ '));
                    }
                    return (clone.textContent || '').trim();
                """, context_elem) or ""
                context = re.sub(r'\s+', ' ', context).strip()
            except:
                try:
                    context = scoop.text.strip()
                except:
                    context = ""

            input_box = None
            try:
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

        material = FillInStrategy._page_material(container, limit=6000)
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


class StandardChoiceStrategy(QuestionParserStrategy):
    def _is_listening_choice_page(self, driver, directions: str = "") -> bool:
        direction_text = (directions or "").lower()
        if not direction_text:
            try:
                direction_elem = driver.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
                direction_text = direction_elem.text.lower()
            except:
                direction_text = ""

        has_listening_hint = any(kw in direction_text for kw in ['listen', 'audio', 'hear', 'conversation', 'passage', 'news'])
        has_choice_hint = any(kw in direction_text for kw in ['choose', 'answer', 'best answer'])
        return has_listening_hint and has_choice_hint

    def _is_video_choice_page(self, driver, directions: str = "") -> bool:
        direction_text = (directions or "").lower()
        if not direction_text:
            try:
                direction_elem = driver.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
                direction_text = direction_elem.text.lower()
            except:
                direction_text = ""

        has_video_hint = any(kw in direction_text for kw in ['watch', 'video', 'clip'])
        has_choice_hint = any(kw in direction_text for kw in ['choose', 'answer', 'decide', 'true or false', 'statements'])
        return has_video_hint and has_choice_hint

    def can_parse(self, container, driver) -> bool:
        if container.tag_name == 'div' and 'question-common-abs-choice' in (container.get_attribute('class') or ''):
            options = container.find_elements(By.CSS_SELECTOR, '.option-wrap .option, .option.isNotReview')
        else:
            choices = container.find_elements(By.CSS_SELECTOR, '.question-common-abs-choice')
            if choices:
                if len(choices) > 1:
                    return False
                options = choices[0].find_elements(By.CSS_SELECTOR, '.option-wrap .option, .option.isNotReview')
            else:
                options = container.find_elements(By.CSS_SELECTOR, '.option-wrap .option, .option.isNotReview')

        return len(options) >= 2

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        if 'question-common-abs-choice' in (container.get_attribute('class') or ''):
            choice_container = container
        else:
            choices = container.find_elements(By.CSS_SELECTOR, '.question-common-abs-choice')
            choice_container = choices[0] if choices else container

        try:
            title_elem = choice_container.find_element(By.CSS_SELECTOR, '.ques-title')
        except NoSuchElementException:
            title_elem = WebDriverHelper.safe_find_element(driver, Selectors.QUESTION_TITLE, choice_container)
        text = title_elem.text.strip() if title_elem else ""

        vocab_strategy = VocabularyTestStrategy()
        options = vocab_strategy._extract_options(container, driver)

        is_listening_choice = self._is_listening_choice_page(driver, directions)
        is_video_choice = self._is_video_choice_page(driver, directions)
        is_multi = self._is_multiple_choice(container, directions)
        if is_video_choice and not is_multi:
            q_type = QuestionType.VIDEO_CHOICE
        elif is_listening_choice and not is_multi:
            q_type = QuestionType.LISTENING_CHOICE
        else:
            q_type = QuestionType.MULTIPLE_CHOICE if is_multi else QuestionType.SINGLE_CHOICE

        return Question(
            number=question_number,
            text=text,
            q_type=q_type,
            element=container,
            options=options,
            directions=directions
        )


class MyVoiceTextStrategy(QuestionParserStrategy):

    TEXTAREA_SELECTORS = [
        '.question-multi-file-upload textarea.ant-input',
        '.question-multi-file-upload textarea',
        'textarea[placeholder*="输入文字作答"]',
    ]

    def can_parse(self, container, driver) -> bool:
        textarea = self._find_textarea(container)
        if not textarea:
            return False

        has_upload = bool(container.find_elements(By.CSS_SELECTOR, '.question-multi-file-upload, .unipus-upload'))
        if not has_upload:
            return False

        page_text = self._collect_page_text(container, driver).lower()
        return any(kw in page_text for kw in ['record', 'upload', 'introduction', 'my voice', '输入文字作答'])

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        textarea = self._find_textarea(container)
        if not textarea:
            return None

        material_text = self._extract_material_text(container, driver)
        full_text = ""
        if directions:
            full_text += f"【题目要求】{directions}\n\n"
        if material_text:
            full_text += f"【任务材料】\n{material_text}\n\n"
        full_text += "请根据以上要求，直接写一段可粘贴到输入框的英文介绍，控制在500字符以内。"

        return Question(
            number=question_number,
            text=full_text,
            q_type=QuestionType.MY_VOICE_TEXT,
            element=container,
            inputs=[textarea],
            directions=directions,
        )

    def _find_textarea(self, container):
        for selector in self.TEXTAREA_SELECTORS:
            try:
                for elem in container.find_elements(By.CSS_SELECTOR, selector):
                    if elem.is_displayed():
                        return elem
            except:
                continue
        return None

    def _collect_page_text(self, container, driver) -> str:
        parts = []
        try:
            c_text = (container.text or '').strip()
            if c_text:
                parts.append(c_text)
        except Exception:
            pass
        body_text = ''
        if driver is not None:
            try:
                body_text = (driver.find_element(By.TAG_NAME, 'body').text or '').strip()
            except Exception:
                try:
                    body_text = (driver.execute_script(
                        "return (document.body && document.body.innerText) || '';"
                    ) or '').strip()
                except Exception:
                    body_text = ''
        if body_text and body_text not in parts:
            parts.append(body_text)
        return "\n".join(parts)

    def _extract_material_text(self, container, driver) -> str:
        selectors = [
            '.layout-material-container',
            '.question-common-abs-material',
            '.text-material-wrapper',
        ]
        for selector in selectors:
            try:
                elem = container.find_element(By.CSS_SELECTOR, selector)
                text = elem.text.strip()
                if text:
                    return text
            except:
                continue

        for selector in selectors:
            try:
                elem = driver.find_element(By.CSS_SELECTOR, selector)
                text = elem.text.strip()
                if text:
                    return text
            except:
                continue
        return ""


class VocabularyReadAloudStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        try:
            if container.find_elements(By.CSS_SELECTOR, VOCAB_READ_ALOUD_SELECTOR):
                return True
            return bool(container.find_elements(By.CSS_SELECTOR, '.vocContainer .vocWord'))
        except Exception:
            return False

    def parse(self, container, driver, question_number: int,
              directions: str = "") -> Optional[Question]:
        try:
            info = driver.execute_script(VOCAB_CARD_JS, container) or {}
        except Exception:
            info = {}
        word = (info.get('word') or '').strip()
        raw = info.get('audio') or ''
        url = raw.split('#')[0].strip()
        item = {
            'index': 0,
            'url': url,
            'name': word or (info.get('name') or ''),
            'duration': float(info.get('duration') or 0),
            'text': word,
            'lines': [],
            'element': None,
            'needs_tts': not url,
            'vocab': True,
            'vocab_total': int(info.get('total') or 0),
            'vocab_index': int(info.get('index') or 0),
        }
        text = word or '词汇跟读'
        definition = (info.get('definition') or '').strip()
        if definition:
            text += '\n' + definition[:200]
        if directions:
            text = directions.strip() + '\n' + text
        print(f"    词汇跟读卡片: {word or '(未读到)'} | "
              f"原声 {'有' if url else '无'} | "
              f"进度 {item['vocab_index']}/{item['vocab_total']}")
        return Question(
            number=question_number,
            text=text[:1200],
            q_type=QuestionType.RECORD,
            element=container,
            directions=directions,
            record_items=[item],
        )


class OralAloudStrategy(QuestionParserStrategy):

    CONTAINER_SELECTOR = '.p-oral-aloud'

    def can_parse(self, container, driver) -> bool:
        try:
            return bool(container.find_elements(By.CSS_SELECTOR, '.p-oral-aloud-button'))
        except Exception:
            return False

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        text = ''
        for selector in ('.p-oral-aloud-sentence .component-htmlview',
                         '.p-oral-aloud-content .component-htmlview',
                         '.p-oral-aloud-sentence'):
            try:
                nodes = container.find_elements(By.CSS_SELECTOR, selector)
            except Exception:
                nodes = []
            for node in nodes:
                value = (node.text or '').strip()
                if len(value) > 40:
                    text = re.sub(r'\s+', ' ', value)
                    break
            if text:
                break
        if not text:
            return None
        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.ORAL_ALOUD,
            element=container,
            directions=directions,
            record_items=[{'url': '', 'name': '', 'text': text, 'duration': 0.0}],
        )


class RecordStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        try:
            if container.find_elements(By.CSS_SELECTOR, RECORD_BUTTON_SELECTOR):
                return True
        except Exception:
            pass
        return bool(find_record_buttons(driver, container))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        buttons = find_record_buttons(driver, container)
        if not buttons:
            return None

        try:
            metas = driver.execute_script(
                RECORD_ITEMS_JS, container, buttons) or []
        except Exception:
            metas = []

        items = []
        for idx, button in enumerate(buttons):
            meta = {'index': idx, 'url': '', 'name': '', 'duration': 0.0,
                    'lines': [], 'element': button}
            if idx < len(metas):
                info = metas[idx] or {}
                raw = (info.get('raw') or '') or (info.get('src') or '')
                meta['url'] = raw.split('#')[0].strip()
                match = re.search(r'name=([^&]*)', raw)
                if match:
                    meta['name'] = self._decode_audio_name(match.group(1))
                match = re.search(r'duration=([0-9.]+)', raw)
                if match:
                    meta['duration'] = float(match.group(1))
                lines = [str(line).strip() for line in (info.get('lines') or []) if str(line).strip()]
                meta['lines'] = lines
                meta['text'] = (info.get('text') or '').strip()
                meta['prompt'] = (info.get('prompt') or '').strip()
                try:
                    row_index = int(info.get('rowIndex'))
                except (TypeError, ValueError):
                    row_index = -1
                if row_index >= 0:
                    meta['row_index'] = row_index
                if not meta['name']:
                    meta['name'] = (info.get('name') or '').strip()
            if not meta['name']:
                meta['name'] = (button.get_attribute('title') or '').strip()
            meta['needs_tts'] = not meta['url']
            items.append(meta)

        if not items:
            return None

        text = self._question_text(container, items, directions)

        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.RECORD,
            element=container,
            directions=directions,
            record_items=items,
        )

    @staticmethod
    def _decode_audio_name(raw: str) -> str:
        try:
            return unquote(raw).strip()
        except Exception:
            return (raw or '').strip()

    @staticmethod
    def _question_text(container, items: List[Dict], directions: str) -> str:
        prompt_selectors = ('.oral-personal-state-sentence-container',
                            '.component-htmlview',
                            '.sentence-html-container',
                            '.question-title', '.topic-title',
                            '.layoutBody-title', '.direction-content')

        candidates = []
        scopes = [container]
        for xpath in ("ancestor::div[contains(@class,'oral-personal-state-wrapper')][1]",
                      "ancestor::div[contains(@class,'question-abs-question')][1]"):
            try:
                scopes.append(container.find_element(By.XPATH, xpath))
            except Exception:
                continue

        for scope in scopes:
            for selector in prompt_selectors:
                try:
                    nodes = scope.find_elements(By.CSS_SELECTOR, selector)
                except Exception:
                    continue
                for node in nodes:
                    value = (node.text or '').strip()
                    if value and value not in candidates:
                        candidates.append(value)
            if candidates:
                break

        if not candidates:
            try:
                body_text = (container.text or '').strip()
            except Exception:
                body_text = ''
            if body_text:
                candidates.append(body_text)
        if directions:
            candidates.insert(0, directions.strip())

        joined = "\n".join(c for c in candidates if c)
        if joined:
            return joined[:1200]
        if items and items[0].get('name'):
            return items[0]['name']
        return "录音题（跟读/自由作答）"


class VideoDubStrategy(QuestionParserStrategy):

    CONTAINER_SELECTOR = '.question-video-dub-pc'
    ROW_SELECTOR = '.question-common-abs-reply > .item'

    def can_parse(self, container, driver) -> bool:
        try:
            if not container.find_elements(By.CSS_SELECTOR, self.ROW_SELECTOR):
                return False
            return bool(container.find_elements(
                By.CSS_SELECTOR, '.ucomp-recorder .button-record, .record-button-group'))
        except Exception:
            return False

    def parse(self, container, driver, question_number: int,
              directions: str = "") -> Optional[Question]:
        if not container.find_elements(By.CSS_SELECTOR, self.ROW_SELECTOR):
            try:
                container = container.find_element(By.CSS_SELECTOR, self.CONTAINER_SELECTOR)
            except Exception:
                return None

        rows = container.find_elements(By.CSS_SELECTOR, self.ROW_SELECTOR)
        items = []
        for idx, row in enumerate(rows):
            try:
                text = (row.find_element(
                    By.CSS_SELECTOR, '.component-htmlview').text or '').strip()
            except Exception:
                text = ''
            if not text:
                continue
            items.append({
                'index': idx,
                'text': text,
                'name': text,
                'url': '',
                'duration': 0.0,
                'needs_tts': True,
                'element': row,
                'row_index': idx,
            })
        if not items:
            return None

        title = f"视频配音（共{len(items)}句）"
        text = f"【题目要求】{directions}\\n\\n{title}" if directions else title
        return Question(
            number=question_number,
            text=text,
            q_type=QuestionType.RECORD,
            element=container,
            directions=directions,
            record_items=items,
        )


class TextInputStrategy(QuestionParserStrategy):

    WRITING_KEYWORDS = ['topic', 'topic sentence', 'outline', 'things to do',
                        'concluding sentence', 'more topics']
    READING_MIN_LENGTH = 400

    def can_parse(self, container, driver) -> bool:
        textareas = container.find_elements(By.CSS_SELECTOR,
                                            'textarea.question-textarea-content, textarea.question-inputbox-input, textarea.scoopFill_textarea')
        if not textareas:
            return False

        container_class = container.get_attribute('class') or ''
        is_single_reply = 'question-common-abs-reply' in container_class

        if is_single_reply:
            has_inputbox = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')
            if has_inputbox:
                return True

            has_scoop_container = container.find_elements(By.CSS_SELECTOR, '.question-common-abs-scoop, .fe-scoop')
            if has_scoop_container:
                return True

            return False

        has_material = container.find_elements(By.CSS_SELECTOR, '.layout-material-container')

        if has_material:
            material_text = ""
            try:
                material = container.find_element(By.CSS_SELECTOR, '.layout-material-container')
                material_text = material.text.lower()
            except:
                pass

            if any(kw in material_text for kw in self.WRITING_KEYWORDS):
                has_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')
                if has_scoop:
                    return True

            if any(kw in material_text for kw in ['model', 'example', '示例', '例句']):
                return True

        direction_text = ""
        try:
            direction_elem = driver.find_element(By.CSS_SELECTOR, '.layout-direction-container .component-htmlview')
            direction_text = direction_elem.text.lower()
        except:
            direction_elem = WebDriverHelper.safe_find_element(
                driver, ['.layout-direction-container .content', '.abs-direction .content'], container)
            if direction_elem:
                direction_text = direction_elem.text.lower()

        if direction_text:
            if any(kw in direction_text for kw in ['write', 'essay', 'composition', 'paragraph']):
                has_options = container.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options, .option-wrap')
                has_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')
                if not has_options and has_scoop:
                    return True

            if any(kw in direction_text for kw in ['answer', 'question', 'according to']):
                has_inputbox = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')
                has_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')
                if has_inputbox and not has_scoop:
                    return True

        if len(textareas) >= 2:
            has_inputbox = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')
            has_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')
            if has_inputbox and not has_scoop:
                return True

        if len(textareas) == 1:
            rows_raw = textareas[0].get_attribute('rows')
            try:
                rows_num = int(rows_raw) if rows_raw is not None else 0
            except (TypeError, ValueError):
                rows_num = 0
            is_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')
            if rows_num >= 5 and is_scoop:
                return True

        return False

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        try:
            effective_directions = directions

            if not effective_directions:
                try:
                    direction_elem = driver.find_element(By.CSS_SELECTOR,
                                                         ".layout-direction-container .component-htmlview")
                    effective_directions = direction_elem.text.strip()
                except:
                    pass

            container_class = container.get_attribute('class') or ''
            is_single_reply = 'question-common-abs-reply' in container_class

            has_inputbox = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')
            has_scoop = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .question-common-abs-scoop')

            if is_single_reply:
                if has_inputbox and not has_scoop:
                    is_writing = False
                elif has_scoop and not has_inputbox:
                    is_writing = True
                else:
                    is_writing = self._check_is_writing_by_material(container, driver)
            else:
                is_writing = self._check_is_writing_by_material(container, driver)

            material_text = self._extract_material_text(container, driver)

            items = []

            if is_writing:
                scoop_containers = container.find_elements(By.CSS_SELECTOR, '.fe-scoop')
                for i, scoop in enumerate(scoop_containers, 1):
                    try:
                        number_elem = scoop.find_element(By.CSS_SELECTOR, '.question-number')
                        number = number_elem.text.strip()

                        textarea = scoop.find_element(By.CSS_SELECTOR, 'textarea.question-textarea-content')
                        placeholder = textarea.get_attribute('placeholder') or "写作"

                        items.append({
                            'index': i,
                            'words': f"题{number}: {placeholder}",
                            'input': textarea,
                            'question_text': placeholder
                        })
                    except Exception as e:
                        continue
            else:
                if is_single_reply:
                    input_boxes = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')
                else:
                    input_boxes = container.find_elements(By.CSS_SELECTOR, '.question-inputbox')

                for i, box in enumerate(input_boxes, question_number):
                    try:
                        header = box.find_element(By.CSS_SELECTOR, '.question-inputbox-header')
                        question_text = header.text.strip()
                        question_text = re.sub(rf'^\d+[\s.、)]+', '', question_text)

                        textarea = box.find_element(By.CSS_SELECTOR, 'textarea')

                        items.append({
                            'index': i,
                            'words': question_text,
                            'input': textarea,
                            'question_text': question_text
                        })
                    except Exception as e:
                        continue

            if not items:
                return None

            full_text = ""
            if effective_directions:
                full_text += f"【题目要求】{effective_directions}\n\n"

            if material_text:
                if is_writing:
                    full_text += f"【写作提纲/材料】\n{material_text[:500]}\n\n"
                else:
                    full_text += f"【阅读材料】\n{material_text[:6000]}\n\n"

            full_text += "【问题列表】\n"
            for item in items:
                if is_writing:
                    full_text += f"{item['index']}. {item['words']}\n"
                else:
                    full_text += f"{item['index']}. {item['question_text']}\n"

            if is_single_reply and not is_writing and len(items) == 1:
                item = items[0]
                return Question(
                    number=item['index'],
                    text=full_text,
                    q_type=QuestionType.TEXT,
                    element=container,
                    inputs=[item['input']],
                    banked_blanks=[item],
                    directions=effective_directions,
                )

            return Question(
                number=question_number,
                text=full_text,
                q_type=QuestionType.TEXT,
                element=container,
                inputs=[item['input'] for item in items],
                banked_blanks=items,
                directions=effective_directions,
            )

        except Exception as e:
            error_msg = str(e)
            print(f"      TextInputStrategy解析失败: {error_msg[:100]}")
            logger.error(f"详细错误: {error_msg}", exc_info=True)
            return None

    def _check_is_writing_by_material(self, container=None, driver=None) -> bool:
        material_text = self._extract_material_text(container, driver)
        if material_text:
            material_lower = material_text.lower()
            return any(kw in material_lower for kw in self.WRITING_KEYWORDS)
        return False

    def _extract_material_text(self, container=None, driver=None) -> str:
        material_text = ""
        try:
            if container:
                try:
                    material = container.find_element(By.CSS_SELECTOR, '.layout-material-container')
                    material_text = material.text.strip()
                except:
                    pass
            if not material_text and driver:
                try:
                    material = driver.find_element(By.CSS_SELECTOR, '.layout-material-container')
                    material_text = material.text.strip()
                except:
                    pass
        except:
            pass
        return material_text


class ListeningFillInStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        has_blanks = bool(container.find_elements(By.CSS_SELECTOR, '.fe-scoop input'))
        has_option_pool = bool(container.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options'))
        if not has_blanks or has_option_pool:
            return False

        try:
            direction = driver.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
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
    def _page_material(container, limit: int = 6000, inputs=None) -> str:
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
                for (const el of clone.querySelectorAll('input, textarea, .fe-scoop')) { el.remove(); }
                return (clone.textContent || '').replace(/\\s+/g, ' ').trim();
            """, container, inputs or []) or ""
        except Exception:
            text = ""
        return text[:limit] if len(text) > limit else text


class AudioStrategy(QuestionParserStrategy):

    ANSWER_SELECTOR = ('video, textarea, input:not([type="hidden"]), .fe-scoop, '
                       '.question-common-abs-choice, .option, .option-wrap, '
                       '.ant-radio-wrapper, .ant-checkbox-wrapper, '
                       '.oral-paragraph-container, .oral-study-sentence')

    def can_parse(self, container, driver) -> bool:
        if container.find_elements(By.CSS_SELECTOR, self.ANSWER_SELECTOR):
            return False
        if find_record_buttons(driver, container):
            return False
        return bool(container.find_elements(By.CSS_SELECTOR, 'audio[src]:not([src=""]), audio source[src]'))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(number=question_number, text="音频听读页面",
                        q_type=QuestionType.AUDIO, element=container, directions=directions)

    @classmethod
    def is_audio_only_page(cls, driver) -> bool:
        containers = driver.find_elements(By.CSS_SELECTOR, '.layoutBody-container')
        visible = [node for node in containers if node.is_displayed()]
        if not visible:
            return False
        if driver.find_elements(
                By.CSS_SELECTOR,
                '.sequence-view, .sortable-list-wrapper, .question-common-abs-fill, '
                '.question-common-abs-choice, .question-common-abs-dropdown'):
            return False
        return all(cls().can_parse(node, driver) for node in visible)


class VideoStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        videos = container.find_elements(By.TAG_NAME, 'video')
        if not videos:
            videos = container.find_elements(By.CSS_SELECTOR,
                                             '.video-js, .video-box, .question-video-player, video')

        if not videos:
            return False

        popup_questions = container.find_elements(By.CSS_SELECTOR,
                                                  '.popupBox .question-common-abs-choice, .questionReplyBox .question-common-abs-choice')

        if popup_questions:
            return False

        has_real_questions = (
                container.find_elements(By.CSS_SELECTOR,
                                        '.question-common-abs-choice:not(.popupBox *), '
                                        '.question-inputbox:not(.popupBox *), '
                                        '.option-wrap:not(.popupBox *), '
                                        '.fe-scoop') or
                container.find_elements(By.CSS_SELECTOR,
                                        'input[type="text"]:not(.ant-input)')
        )

        if has_real_questions:
            return False

        return True

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(
            number=question_number,
            text="视频观看页面",
            q_type=QuestionType.VIDEO,
            element=container
        )


class VocabularyFlashcardStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        flashcard_indicators = [
            '.vocContainer',
            '.vocabulary-flashcard',
            '.flashcard-container',
            '.vocActions',
            '.vocabulary-actions'
        ]

        for indicator in flashcard_indicators:
            if container.find_elements(By.CSS_SELECTOR, indicator):
                has_choice = container.find_elements(By.CSS_SELECTOR, '.option-wrap, .question-common-abs-choice')
                if not has_choice:
                    return True

        return False

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(
            number=question_number,
            text="单词闪卡",
            q_type=QuestionType.VOCABULARY_FLASHCARD,
            element=container,
            directions=directions,
        )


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
                var title = scope.querySelector('.component-htmlview > p');
                if (title) out.push((title.innerText || title.textContent || '').trim());
                var ol = scope.querySelector('ol');
                if (ol) {
                    var lis = [].filter.call(ol.children, function (n) {
                        return n.tagName === 'LI';
                    });
                    for (var i = 0; i < lis.length; i++) {
                        var L = String.fromCharCode(65 + i);
                        letters.push(L);
                        out.push(L + '. ' + (lis[i].innerText || lis[i].textContent || '').trim());
                    }
                }
                if (!out.length) out.push((scope.innerText || scope.textContent || '').trim());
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
        return self.is_matching_direction(self._page_direction(driver))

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
            hint = GenericReplyStrategy._hint_before(inp)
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


class ChecklistStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        text = ""
        try:
            text = (container.text or '').lower()
        except Exception:
            return False
        if 'got it' not in text:
            return False
        has_table = bool(container.find_elements(By.CSS_SELECTOR, 'table, .ant-table-tbody'))
        has_icons = bool(container.find_elements(By.CSS_SELECTOR, '.anticon-border, [aria-label="border"]'))
        return has_table and has_icons

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        rows = []
        try:
            for row in container.find_elements(By.CSS_SELECTOR, 'tr.ant-table-row'):
                if 'category-name' in (row.get_attribute('class') or ''):
                    continue
                try:
                    text = row.find_element(By.CSS_SELECTOR, '.content-text').text.strip()
                except Exception:
                    continue
                try:
                    icon = row.find_element(By.CSS_SELECTOR, 'td:nth-child(2) .anticon')
                except Exception:
                    continue
                if text:
                    rows.append({'word': text, 'element': icon})
        except Exception:
            rows = []

        if not rows:
            return None

        return Question(
            number=question_number,
            text=f"自我评估清单（共{len(rows)}项，全部标记 Got it）",
            q_type=QuestionType.SELF_CHECK,
            element=container,
            banked_blanks=rows,
            directions=directions,
        )


class GenericReplyStrategy(QuestionParserStrategy):

    def can_parse(self, container, driver) -> bool:
        return bool(self._textareas(container)) or bool(self._scoop_inputs(container))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        textareas = self._textareas(container)
        if textareas:
            material = self._material_text(container, textareas[0])
            lines = []
            if directions:
                lines.append(f"【题目要求】{directions}")
            if material:
                lines.append(f"【原文/材料】{material}")
            input_hint = self._input_hint(container, textareas[0], "\n".join(lines))
            if input_hint:
                lines.append(f"【输入框提示】{input_hint}")
            if re.search(r'translat|翻译', directions or '', re.I):
                lines.append("请把上面的原文完整翻译成中文，只输出译文。")
            elif re.search(r'summari|总结|概括|main idea|general idea', directions or '', re.I):
                lines.append("请根据视频/音频内容用英文写 3-4 句总结，直接输出正文。")
            question = Question(
                number=question_number,
                text="\n\n".join(lines) or "请完成本页作答",
                q_type=QuestionType.TEXT,
                element=container,
                inputs=textareas,
                directions=directions,
            )
            return question

        inputs = self._scoop_inputs(container)
        if not inputs:
            return None
        blanks = []
        for index, inp in enumerate(inputs):
            blanks.append({
                'index': index,
                'context': MatchingStrategy._statement_for(inp),
                'hint': self._hint_before(inp),
                'input': inp,
            })
        return Question(
            number=question_number,
            text=f"填空题（共{len(inputs)}个空）",
            q_type=QuestionType.FILL_IN,
            element=container,
            inputs=inputs,
            banked_blanks=blanks,
            directions=directions,
        )

    @staticmethod
    def _textareas(container) -> List[Any]:
        found = []
        try:
            for area in container.find_elements(By.CSS_SELECTOR, 'textarea'):
                try:
                    if area.is_displayed():
                        found.append(area)
                except Exception:
                    continue
        except Exception:
            return []
        return found

    @staticmethod
    def _input_hint(container, textarea, known_text: str = "") -> str:
        """输入框占位提示和题目区域里提到字数的行（如 Write at least 150 words、字数要求），补给模型看。

        写作题的字数要求常写在占位提示或输入框下方，不在材料区里；已出现在题干/材料里的行不重复。
        """
        hints: List[str] = []
        try:
            placeholder = (textarea.get_attribute('placeholder') or '').strip()
        except Exception as exc:
            raise_if_unrecoverable(exc)
            placeholder = ''
        if placeholder and placeholder not in known_text:
            hints.append(placeholder[:200])
        try:
            raw = container.text or ''
        except Exception as exc:
            raise_if_unrecoverable(exc)
            raw = ''
        for line in raw.splitlines():
            item = line.strip()
            if (item and WORD_HINT_PATTERN.search(item) and item not in known_text
                    and item[:200] not in hints):
                hints.append(item[:200])
            if len(hints) >= 4:
                break
        return "；".join(hints)

    @staticmethod
    def _scoop_inputs(container) -> List[Any]:
        try:
            return MatchingStrategy._sort_inputs(
                container.find_elements(By.CSS_SELECTOR, '.fe-scoop input'))
        except Exception:
            return []

    @staticmethod
    def _material_text(container, textarea) -> str:
        for selector in ('.question-inputbox-header', '.layout-material-container',
                         '.question-common-abs-material', '.text-material-wrapper'):
            try:
                node = container.find_element(By.CSS_SELECTOR, selector)
                text = (node.text or '').strip()
                if len(text) > 20:
                    return text
            except Exception:
                continue
        try:
            raw = (container.text or '').strip()[:2000]
        except Exception:
            return ""
        noise = ['倍速', 'Words & tips', 'Words &amp; tips', '播放', '暂停']
        lines = []
        for line in raw.splitlines():
            item = line.strip()
            if not item:
                continue
            if re.fullmatch(r'[\d:：/\s]+', item):
                continue
            if any(token in item for token in noise):
                continue
            lines.append(item)
        text = ' '.join(lines).strip()
        return text if len(text) > 20 else ""

    @staticmethod
    def _hint_before(inp) -> str:
        return MatchingStrategy._hint_before(inp)
