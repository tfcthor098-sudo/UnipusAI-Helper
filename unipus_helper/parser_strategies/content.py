"""一般播放器解析策略：非常规作答内容：讨论区、自评、音频、视频、单词卡、自查清单。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
from typing import Optional

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question, QuestionType
from unipus_helper.parser_base import QuestionParserStrategy
from unipus_helper.page_scripts import find_record_buttons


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
