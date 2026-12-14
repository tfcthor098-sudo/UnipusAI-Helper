"""一般播放器解析策略：录音类：角色扮演、词汇跟读、朗读、录音、配音。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
import re
from typing import Dict, List, Optional
from urllib.parse import unquote

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question, QuestionType
from unipus_helper.parser_base import QuestionParserStrategy
from unipus_helper.page_scripts import (
    RECORD_BUTTON_SELECTOR, RECORD_ITEMS_JS, VOCAB_CARD_JS, VOCAB_READ_ALOUD_SELECTOR, find_record_buttons,
)


class RolePlayStrategy(QuestionParserStrategy):
    def can_parse(self, container, driver) -> bool:
        return bool(container.find_elements(By.CSS_SELECTOR, '.role-play-wrapper'))

    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        return Question(number=question_number, text=directions or '角色扮演录音',
                        q_type=QuestionType.RECORD, element=container, directions=directions,
                        record_items=[{'role_play': True, 'text': '角色扮演'}])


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
