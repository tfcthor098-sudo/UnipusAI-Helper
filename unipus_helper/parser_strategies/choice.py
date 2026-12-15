"""一般播放器解析策略：选择类：排序、词汇测试、单选/多选/听力选择/视频选择。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
import re
from typing import List, Optional

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By

from unipus_helper.question_models import Option, Question, QuestionType
from unipus_helper.web_helper import Selectors, WebDriverHelper
from unipus_helper.parser_base import QuestionParserStrategy, question_block_scope
from unipus_helper.page_scripts import _is_selected_css_classes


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
        # 选词填空/填空容器不是词汇选择题；词库的 div.option 可见时，_extract_options 会逐个等 5 秒找 caption，
        # 15 个选项能卡 10 分钟。
        if container.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options, .fe-scoop'):
            return False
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


class StandardChoiceStrategy(QuestionParserStrategy):
    @staticmethod
    def _direction_text(driver, directions: str = "", container=None) -> str:
        """有传入指示就用它；否则多题组页面只读本大题块的指示，单块页面读整页第一个指示。"""
        direction_text = (directions or "").lower()
        if direction_text:
            return direction_text
        scope = (question_block_scope(driver, container) if container is not None else None) or driver
        try:
            direction_elem = scope.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
            return direction_elem.text.lower()
        except:
            return ""

    def _is_listening_choice_page(self, driver, directions: str = "", container=None) -> bool:
        direction_text = self._direction_text(driver, directions, container)

        has_listening_hint = any(kw in direction_text for kw in ['listen', 'audio', 'hear', 'conversation', 'passage', 'news'])
        has_choice_hint = any(kw in direction_text for kw in ['choose', 'answer', 'best answer'])
        if has_listening_hint and has_choice_hint and re.search(r'\bread', direction_text) \
                and not re.search(r'\b(?:listen|hear|audio)', direction_text):
            # 「Read the passage and choose」只因含 passage 命中听力关键词；本块/本页没有音频时按普通单选处理。
            scope = (question_block_scope(driver, container) if container is not None else None) or driver
            try:
                has_audio = bool(scope.find_elements(By.TAG_NAME, 'audio'))
            except Exception:
                has_audio = True
            if not has_audio:
                return False
        return has_listening_hint and has_choice_hint

    def _is_video_choice_page(self, driver, directions: str = "", container=None) -> bool:
        direction_text = self._direction_text(driver, directions, container)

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

        is_listening_choice = self._is_listening_choice_page(driver, directions, container)
        is_video_choice = self._is_video_choice_page(driver, directions, container)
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
