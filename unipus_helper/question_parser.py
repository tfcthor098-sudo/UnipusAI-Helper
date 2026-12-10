"""一般播放器题目解析入口 QuestionParser（按策略顺序识别题型）。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入。
"""
from typing import Any, List, Optional, Tuple

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import Question, QuestionType
from unipus_helper.web_helper import WebDriverHelper
from unipus_helper.parser_base import QuestionParserStrategy
from unipus_helper.page_scripts import (
    ANSWER_WIDGET_SELECTORS, VOCAB_READ_ALOUD_SELECTOR, find_record_buttons, has_visible_dropdown,
)
from unipus_helper.parser_strategies import (
    AudioStrategy, BankedClozeStrategy, ChecklistStrategy, DiscussionBoardStrategy, DropdownSelectStrategy,
    FillInStrategy, GenericReplyStrategy, ListeningFillInStrategy, MatchingStrategy, MyVoiceTextStrategy,
    OralAloudStrategy, ParagraphMatchingStrategy, RecordStrategy, RolePlayStrategy, SelfCheckStrategy,
    SortingStrategy, StandardChoiceStrategy, TextInputStrategy, VideoDubStrategy, VideoStrategy,
    VocabularyFlashcardStrategy, VocabularyReadAloudStrategy, VocabularyTestStrategy,
)


class QuestionParser:

    def __init__(self, driver):
        self.driver = driver
        self.incomplete = False
        self.non_answer_containers = 0
        self.strategies: List[QuestionParserStrategy] = [
            RolePlayStrategy(),
            ParagraphMatchingStrategy(),
            VocabularyReadAloudStrategy(),
            OralAloudStrategy(),
            VideoDubStrategy(),
            VideoStrategy(),
            AudioStrategy(),
            DiscussionBoardStrategy(),
            RecordStrategy(),
            ChecklistStrategy(),
            SelfCheckStrategy(),
            SortingStrategy(),
            VocabularyFlashcardStrategy(),
            VocabularyTestStrategy(),
            DropdownSelectStrategy(),
            BankedClozeStrategy(),
            MatchingStrategy(),
            ListeningFillInStrategy(),
            StandardChoiceStrategy(),
            MyVoiceTextStrategy(),
            TextInputStrategy(),
            FillInStrategy(),
            GenericReplyStrategy(),
        ]

    def _find_reading_question_containers(self) -> List[Any]:
        try:
            direction_text = ""
            try:
                direction_elem = self.driver.find_element(
                    By.CSS_SELECTOR,
                    ".layout-direction-container .component-htmlview"
                )
                direction_text = direction_elem.text.lower()
            except:
                pass

            is_multi_question_type = any(kw in direction_text for kw in [
                'answer', 'question', 'according to',
                'translate',
            ])

            if not is_multi_question_type:
                return []

            body_selectors = [
                '.layoutBody-container.has-material.has-reply',
                '.layoutBody-container.has-reply',
            ]

            for selector in body_selectors:
                body_containers = self.driver.find_elements(By.CSS_SELECTOR, selector)

                for body in body_containers:
                    has_scoop = body.find_elements(By.CSS_SELECTOR, '.fe-scoop')
                    if has_scoop:
                        continue

                    has_options = body.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options')
                    if has_options:
                        continue

                    reply_containers = body.find_elements(By.CSS_SELECTOR, '.question-common-abs-reply')

                    valid_replies = []
                    for reply in reply_containers:
                        try:
                            if reply.is_displayed() and reply.find_elements(By.CSS_SELECTOR, '.question-inputbox'):
                                valid_replies.append(reply)
                        except:
                            continue

                    if len(valid_replies) >= 2:
                        return valid_replies

            return []

        except Exception as e:
            logger.debug(f"查找问答题失败: {e}")
            return []

    def _extract_directions_from_page(self) -> str:
        try:
            direction_elem = self.driver.find_element(
                By.CSS_SELECTOR,
                ".layout-direction-container .component-htmlview"
            )
            return direction_elem.text.strip()
        except:
            pass

        try:
            direction_elem = self.driver.find_element(
                By.CSS_SELECTOR,
                ".abs-direction .content"
            )
            return direction_elem.text.strip()
        except:
            pass

        try:
            direction_elem = self.driver.find_element(
                By.CSS_SELECTOR,
                ".direction-container"
            )
            return direction_elem.text.strip()
        except:
            pass

        return ""

    def parse_all(self) -> Tuple[List[Question], str]:
        try:
            return self._parse_all_once()
        except StaleElementReferenceException:
            print("     页面已更新，重新获取题目")
            return self._parse_all_once()

    def _parse_all_once(self) -> Tuple[List[Question], str]:
        self.incomplete = False
        self.non_answer_containers = 0
        if self._is_discussion_board_page():
            print("     检测到讨论板页面，交给发帖处理器")
            try:
                element = self.driver.find_element(By.TAG_NAME, 'body')
            except Exception:
                element = None
            topic = ""
            for selector in ('.ds-discussion-title', '.discussion-title'):
                try:
                    topic = (self.driver.find_element(By.CSS_SELECTOR, selector).text or '').strip()
                    if topic:
                        break
                except Exception:
                    continue
            return [Question(number=1, text=topic or "讨论区发帖",
                             q_type=QuestionType.DISCUSSION_BOARD, element=element)], ""

        containers = self._find_containers()
        questions = []
        directions = self._extract_directions_from_page()

        print(f"     找到 {len(containers)} 个题目容器")

        for idx, container in enumerate(containers, 1):
            try:
                if not self._is_really_visible(container):
                    print(f"      容器 {idx} 不可见，跳过")
                    continue

                question = self._parse_single(container, idx, directions)
                if question:
                    if question.is_interactive():
                        questions.append(question)
                        print(f"      题目 {idx}: {question.q_type.name} - {question.text[:50]}...")
                    else:
                        print(f"      题目 {idx} 非交互类型: {question.q_type.name}")
                        if self._has_answer_widgets(container):
                            self.incomplete = True
                        else:
                            self.non_answer_containers += 1
                else:
                    print(f"      容器 {idx} 解析为None")
                    if self._has_answer_widgets(container):
                        self.incomplete = True
                    else:
                        self.non_answer_containers += 1

            except StaleElementReferenceException:
                raise
            except Exception as e:
                error_msg = str(e)
                print(f"       解析容器 {idx} 失败:{error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                if self._has_answer_widgets(container):
                    self.incomplete = True
                continue

        return questions, directions

    @staticmethod
    def _has_answer_widgets(container) -> bool:
        selector = ', '.join(ANSWER_WIDGET_SELECTORS)
        return any(element.is_displayed()
                   for element in container.find_elements(By.CSS_SELECTOR, selector))

    def _is_discussion_board_page(self) -> bool:
        try:
            strong_indicators = [
                '.discussion-course-page-sdk',
                '.discussion-title',
                '.ds-discussion-bottom-textArea-container',
                '.discussion-cloud-recordList'
            ]

            score = 0
            for indicator in strong_indicators:
                if self.driver.find_elements(By.CSS_SELECTOR, indicator):
                    score += 1

            if score >= 2:
                print(f"     讨论板检测得分: {score}/{len(strong_indicators)}")
                return True
            return False
        except Exception as e:
            error_msg = str(e)
            print(f"操作失败: {error_msg[:50]}")
            logger.error(f"详细错误: {error_msg}", exc_info=True)
            return False

    def _find_containers(self) -> List[Any]:
        if self._is_discussion_board_page():
            print("     检测到讨论板页面，跳过")
            return []

        role_play = [c for c in self.driver.find_elements(
            By.CSS_SELECTOR, '.layoutBody-container')
                     if c.is_displayed() and c.find_elements(By.CSS_SELECTOR, '.role-play-wrapper')]
        if role_play:
            return role_play

        try:
            vocab_containers = [c for c in self.driver.find_elements(
                By.CSS_SELECTOR, VOCAB_READ_ALOUD_SELECTOR) if c.is_displayed()]
        except Exception:
            vocab_containers = []
        if vocab_containers:
            print(f"     找到 {len(vocab_containers)} 个词汇跟读页")
            return vocab_containers

        try:
            aloud_containers = [c for c in self.driver.find_elements(
                By.CSS_SELECTOR, '.p-oral-aloud') if c.is_displayed()
                and c.find_elements(By.CSS_SELECTOR, '.p-oral-aloud-button')]
        except Exception:
            aloud_containers = []
        if aloud_containers:
            print(f"     找到 {len(aloud_containers)} 个段落朗读题")
            return aloud_containers

        try:
            dub_containers = [c for c in self.driver.find_elements(
                By.CSS_SELECTOR, '.question-video-dub-pc') if c.is_displayed()]
        except Exception:
            dub_containers = []
        if dub_containers:
            print(f"     找到 {len(dub_containers)} 个视频配音题")
            return dub_containers

        record_containers = self._find_record_containers()
        if record_containers:
            print(f"     找到 {len(record_containers)} 个跟读录音题容器")
            return record_containers

        checklist_containers = []
        for container in self.driver.find_elements(By.CSS_SELECTOR, '.layoutBody-container'):
            try:
                text = (container.text or '').lower()
                if 'got it' not in text:
                    continue
                has_table = container.find_elements(By.CSS_SELECTOR, 'table, .ant-table-tbody')
                has_icon = container.find_elements(By.CSS_SELECTOR, '.anticon-border, [aria-label="border"]')
                if has_table and has_icon and container.is_displayed():
                    checklist_containers.append(container)
            except Exception:
                continue
        if checklist_containers:
            print(f"     找到 {len(checklist_containers)} 个自评清单容器")
            return checklist_containers

        reading_containers = self._find_reading_question_containers()
        if reading_containers:
            print(f"     找到 {len(reading_containers)} 道阅读问答题（共享材料）")
            return reading_containers

        sequence_containers = []
        for reply in self.driver.find_elements(By.CSS_SELECTOR, '.question-common-abs-reply'):
            try:
                if reply.is_displayed() and reply.find_elements(By.CSS_SELECTOR, '.sequence-view, .sortable-list-wrapper'):
                    sequence_containers.append(reply)
            except:
                continue
        if sequence_containers:
            print(f"     找到 {len(sequence_containers)} 道排序题")
            return sequence_containers

        choice_containers = self.driver.find_elements(
            By.CSS_SELECTOR,
            '.question-common-abs-reply > .question-common-abs-choice'
        )

        if len(choice_containers) >= 2:
            reply_containers = []
            for choice in choice_containers:
                try:
                    reply = choice.find_element(By.XPATH,
                                                './parent::div[contains(@class, "question-common-abs-reply")]')
                    if reply not in reply_containers:
                        reply_containers.append(reply)
                except:
                    pass

            if reply_containers:
                print(f"     找到 {len(reply_containers)} 道独立选择题")
                return reply_containers

        banked_containers = WebDriverHelper.safe_find_elements(
            self.driver,
            ['.layoutBody-container.has-material.has-reply']
        )
        valid_banked = []
        for container in banked_containers:
            has_options = container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option')
            has_blanks = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .comp-abs-input input')
            if has_options and has_blanks:
                valid_banked.append(container)

        if valid_banked:
            print(f"     找到 {len(valid_banked)} 个选词填空容器")
            return valid_banked

        self_check_containers = []
        for container in self.driver.find_elements(By.CSS_SELECTOR, '.layoutBody-container'):
            try:
                has_table = container.find_elements(By.CSS_SELECTOR, '.ticket-view table, .ant-table-tbody')
                has_got_it = 'got it' in container.text.lower()
                if has_table and has_got_it and container.is_displayed():
                    self_check_containers.append(container)
            except:
                continue

        if self_check_containers:
            print(f"     找到 {len(self_check_containers)} 个Self-check词汇勾选容器")
            return self_check_containers

        video_containers = WebDriverHelper.safe_find_elements(
            self.driver,
            ['.layoutBody-container:has(video)', '.question-video-point-read', '.video-box']
        )
        if video_containers:
            for container in video_containers:
                has_questions = container.find_elements(By.CSS_SELECTOR,
                                                        '.question-common-abs-choice, .question-inputbox, .option, .fe-scoop')
                if not has_questions:
                    print(f"     找到纯视频容器")
                    return [container]

        containers = self.driver.find_elements(By.CSS_SELECTOR, '.layout-container')
        valid_containers = []
        for c in containers:
            try:
                has_content = (
                        c.find_elements(By.CSS_SELECTOR, '.question-inputbox, .option, .fe-scoop, textarea') or
                        c.find_elements(By.CSS_SELECTOR, 'input[type="text"]')
                )
                if not has_content:
                    has_content = has_visible_dropdown(self.driver, c)
                if has_content and c.is_displayed():
                    valid_containers.append(c)
            except:
                continue

        if valid_containers:
            print(f"     找到 {len(valid_containers)} 个有效题目容器（layout-container）")
            return valid_containers

        fallback = WebDriverHelper.safe_find_elements(
            self.driver,
            ['.layoutBody-container', '.layout-reply-container', '.reply-wrap']
        )
        if fallback:
            print(f"     备用方案找到 {len(fallback)} 个容器")
            return fallback

        reply_fallback = []
        for reply in self.driver.find_elements(By.CSS_SELECTOR, '.question-common-abs-reply'):
            try:
                if not reply.is_displayed():
                    continue
                if reply.find_elements(By.CSS_SELECTOR, 'textarea, .fe-scoop input'):
                    reply_fallback.append(reply)
            except Exception:
                continue
        if reply_fallback:
            print(f"     兜底找到 {len(reply_fallback)} 个作答容器")
            return reply_fallback

        return []

    def _find_record_containers(self) -> List[Any]:
        buttons = find_record_buttons(self.driver)
        if not buttons:
            return []

        rows = []
        for button in buttons:
            row = None
            for xpath in (
                "ancestor::*[contains(@class,'oral-study-sentence')][1]",
                "ancestor::div[contains(@class,'oral-paragraph-container')][1]",
                "ancestor::div[contains(@class,'record-button-group')][1]",
                "ancestor::div[contains(@class,'layoutBody-container')][1]",
            ):
                try:
                    row = button.find_element(By.XPATH, xpath)
                    break
                except Exception:
                    continue
            if row is None:
                try:
                    row = button.find_element(
                        By.XPATH, "ancestor::div[contains(@class,'question-')][1]")
                except Exception:
                    row = None
            if row is None:
                continue
            if row not in rows:
                rows.append(row)
        return rows

    def _is_really_visible(self, element) -> bool:
        try:
            if not element.is_displayed():
                return False

            parent = element
            for _ in range(3):
                try:
                    parent = parent.find_element(By.XPATH, '..')
                    parent_display = self.driver.execute_script(
                        "return window.getComputedStyle(arguments[0]).display",
                        parent
                    )
                    if parent_display == 'none':
                        return False
                except StaleElementReferenceException:
                    raise
                except:
                    break

            return True
        except StaleElementReferenceException:
            raise
        except:
            return False

    def _parse_single(self, container, number: int, directions: str = "") -> Optional[Question]:
        for strategy in self.strategies:
            try:
                if strategy.can_parse(container, self.driver):
                    print(f"      使用策略: {strategy.__class__.__name__}")
                    question = strategy.parse(container, self.driver, number, directions)
                    if question:
                        if question.number is None:
                            question.number = number
                        print(f"      解析成功: {question.q_type.name}")
                        return question
                    else:
                        print(f"      策略返回None")
            except StaleElementReferenceException:
                raise
            except Exception as e:
                error_msg = str(e)
                print(f"      策略 {strategy.__class__.__name__} 失败: {error_msg[:50]} ")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                continue
        print(f"      没有匹配的策略")
        return None
