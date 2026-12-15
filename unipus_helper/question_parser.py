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

    def _find_reading_question_containers(self, root=None) -> List[Any]:
        scope = root if root is not None else self.driver
        try:
            direction_text = ""
            try:
                direction_elem = scope.find_element(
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
                body_containers = self._scoped_candidates(root, selector)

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

    def _extract_directions_from_page(self, root=None) -> str:
        # root 不为空时只在该大题块内找指示，绝不回退读整页第一个指示（多题组页面会跨大题串用）。
        scope = root if root is not None else self.driver
        for selector in (".layout-direction-container .component-htmlview",
                         ".abs-direction .content",
                         ".direction-container"):
            try:
                direction_elem = scope.find_element(By.CSS_SELECTOR, selector)
                return direction_elem.text.strip()
            except:
                pass

        return ""

    def _scoped_candidates(self, root, selector: str) -> List[Any]:
        """在 root 内找 selector；root 自身匹配时也算进去（find_elements 只找后代）。root 为空时查整页。"""
        if root is None:
            return self.driver.find_elements(By.CSS_SELECTOR, selector)
        found = []
        try:
            if self.driver.execute_script(
                    "return arguments[0].matches && arguments[0].matches(arguments[1]);", root, selector):
                found.append(root)
        except StaleElementReferenceException:
            raise
        except Exception:
            pass
        found.extend(e for e in root.find_elements(By.CSS_SELECTOR, selector) if e not in found)
        return found

    def parse_all(self) -> Tuple[List[Question], str]:
        try:
            return self._parse_all_once()
        except StaleElementReferenceException:
            print("     页面已更新，重新获取题目")
            return self._parse_all_once()

    def _parse_all_once(self, root=None) -> Tuple[List[Question], str]:
        self.incomplete = False
        self.non_answer_containers = 0
        if root is None and self._is_discussion_board_page():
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

        # 现有单测把 _find_containers 换成无参 lambda，所以整页解析时不传参数。
        containers = self._find_containers() if root is None else self._find_containers(root)
        questions = []
        directions = self._extract_directions_from_page() if root is None \
            else self._extract_directions_from_page(root)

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

        if root is None and not self.incomplete:
            self._flag_uncovered_blocks(questions)
        return questions, directions

    # ---- 多题组页面（「我的作业」/测试整卷：一页平铺多个独立大题块） ----

    # 平台所有题型组件外层都有 .question-abs-question；只有 Basic 题型才带 .question-basic，
    # 选词填空（.question-abs-material-banked-cloze）等其他题型没有，不能只认 .question-basic。
    QUESTION_BLOCK_SELECTOR = ('.question-wrap .question-abs-question, '
                               '.question-wrap > .question-basic')
    NON_CHOICE_WIDGET_SELECTOR = ('.fe-scoop, .question-common-abs-textmatch, .option-wrapper, '
                                  '.comp-abs-input input, textarea')

    # 去掉互相嵌套的元素，只留最外层，保持 DOM 顺序。
    _OUTERMOST_JS = """
        var items = arguments[0] || [];
        return items.filter(function (el) {
            return !items.some(function (other) { return other !== el && other.contains(el); });
        });
    """

    def _outermost(self, elements: List[Any]) -> List[Any]:
        if len(elements) < 2:
            return list(elements)
        try:
            kept = self.driver.execute_script(self._OUTERMOST_JS, list(elements))
        except StaleElementReferenceException:
            raise
        except Exception:
            return list(elements)
        return list(kept) if isinstance(kept, (list, tuple)) else list(elements)

    @staticmethod
    def _visible(elements) -> List[Any]:
        result = []
        for element in elements or []:
            try:
                if element.is_displayed():
                    result.append(element)
            except StaleElementReferenceException:
                raise
            except Exception:
                continue
        return result

    def find_question_blocks(self) -> List[Any]:
        """一页里有 2 个及以上独立大题块时按 DOM 顺序返回它们；单块页面返回 []，走原来的整页解析。"""
        try:
            blocks = self._find_question_blocks()
        except StaleElementReferenceException:
            raise
        except Exception as exc:
            logger.debug(f"查找大题块失败: {exc}")
            return []
        return blocks if isinstance(blocks, list) and len(blocks) >= 2 else []

    def _find_question_blocks(self) -> List[Any]:
        found = self.driver.find_elements(By.CSS_SELECTOR, self.QUESTION_BLOCK_SELECTOR)
        if not isinstance(found, (list, tuple)):
            return []
        blocks = self._outermost(self._visible(found))
        if len(blocks) >= 2:
            return blocks

        # 通用兜底：多个顶层 .layout-container，且有多篇材料或选择题与其他题型混排。
        layouts = self.driver.find_elements(By.CSS_SELECTOR, '.layout-container')
        if not isinstance(layouts, (list, tuple)) or len(layouts) < 2:
            return []
        answer_selector = ', '.join(ANSWER_WIDGET_SELECTORS)
        candidates = []
        for layout in self._outermost(self._visible(layouts)):
            if self._visible(layout.find_elements(By.CSS_SELECTOR, answer_selector)) \
                    or has_visible_dropdown(self.driver, layout):
                candidates.append(layout)
        if len(candidates) < 2:
            return []
        # 录音页要切词汇表、整页重解析，不适合逐块处理，仍走原来的整页路径。
        if find_record_buttons(self.driver):
            return []
        materials = self._visible(self.driver.find_elements(By.CSS_SELECTOR, '.question-common-abs-material'))
        has_choice = bool(self._visible(self.driver.find_elements(By.CSS_SELECTOR, '.question-common-abs-choice')))
        has_other = bool(self._visible(self.driver.find_elements(By.CSS_SELECTOR, self.NON_CHOICE_WIDGET_SELECTOR))) \
            or any(has_visible_dropdown(self.driver, layout) for layout in candidates)
        if len(materials) >= 2 or (has_choice and has_other):
            return candidates
        return []

    @staticmethod
    def block_label(driver, block, index: int) -> str:
        """大题块前面的题号标签（如「1~10.」），取不到时用「第N大题」；只用于日志和进度展示。"""
        try:
            label = driver.execute_script("""
                var node = arguments[0];
                for (var hop = 0; node && hop < 3; hop++) {
                    var prev = node.previousElementSibling;
                    while (prev) {
                        if (String(prev.className || '').indexOf('order-') >= 0) {
                            return (prev.innerText || prev.textContent || '').trim();
                        }
                        if (prev.matches && prev.matches('.question-abs-question, .question-basic, .layout-container')) break;
                        prev = prev.previousElementSibling;
                    }
                    node = node.parentElement;
                    if (node && node.classList && node.classList.contains('question-wrap')) break;
                }
                return '';
            """, block)
        except Exception:
            label = ''
        label = (label or '').strip() if isinstance(label, str) else ''
        label = label.rstrip('.．。').strip()
        return f"{label}题" if label else f"第{index}大题"

    def parse_block(self, block) -> Tuple[List[Question], str]:
        """只在一个大题块内解析题目和指示；有作答控件却没解析出题目时置 incomplete 并打诊断。"""
        try:
            questions, directions = self._parse_all_once(root=block)
        except StaleElementReferenceException:
            print("     页面已更新，重新获取本大题")
            questions, directions = self._parse_all_once(root=block)
        if not questions:
            try:
                has_widgets = self._has_answer_widgets(block) or has_visible_dropdown(self.driver, block)
            except StaleElementReferenceException:
                raise
            except Exception:
                has_widgets = False
            if has_widgets:
                self.incomplete = True
                print(f"     大题块诊断: {self._describe_block(block)}")
        return questions, directions

    def _describe_block(self, block) -> str:
        try:
            cls = (block.get_attribute('class') or '').strip()
        except Exception:
            cls = ''
        hits = []
        for selector in ANSWER_WIDGET_SELECTORS:
            try:
                count = len(self._visible(block.find_elements(By.CSS_SELECTOR, selector)))
            except Exception:
                count = 0
            if count:
                hits.append(f"{selector}×{count}")
        try:
            text = ' '.join((block.text or '').split())[:120]
        except Exception:
            text = ''
        return f"class={cls[:80]} | 控件={', '.join(hits[:8]) or '无'} | 文本={text}"

    _COVERED_JS = """
        var block = arguments[0], els = arguments[1] || [];
        return els.some(function (el) {
            return el && (block === el || block.contains(el) || el.contains(block));
        });
    """

    def _flag_uncovered_blocks(self, questions: List[Question]) -> None:
        """整页解析的守卫：页面上还有带作答控件的大题块，却没有任何已解析题目落在里面，就标记列表不完整。"""
        try:
            blocks = self.find_question_blocks()
            if not blocks:
                return
            elements = [q.element for q in questions if getattr(q, 'element', None) is not None]
            for index, block in enumerate(blocks, 1):
                if not self._has_answer_widgets(block):
                    continue
                if elements and self.driver.execute_script(self._COVERED_JS, block, elements):
                    continue
                self.incomplete = True
                print(f"     第 {index}/{len(blocks)} 个大题块没有被整页解析覆盖: {self._describe_block(block)}")
                return
        except StaleElementReferenceException:
            raise
        except Exception as exc:
            logger.debug(f"检查未覆盖大题块失败: {exc}")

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

    # _find_containers 按顺序逐步找题目容器，第一步找到就返回（顺序就是优先级，前面的步骤会先截走页面）。
    # 每项：(步骤名, 方法名, 找到后打印的说明；None 表示不打印)。方法签名 _containers_xxx(self, root) -> List，
    # 返回空列表表示交给下一步；root 为 None 是整页解析，否则只在这个大题块里找。
    # 新增题型时在表里插一行，并想清楚它必须排在哪一步之前（例如「独立选择题」要求 ≥2 个才返回）。
    CONTAINER_STEPS = (
        ('role_play', '_containers_role_play', None),
        ('vocab_read_aloud', '_containers_vocab_read_aloud', '找到 {n} 个词汇跟读页'),
        ('oral_aloud', '_containers_oral_aloud', '找到 {n} 个段落朗读题'),
        ('video_dub', '_containers_video_dub', '找到 {n} 个视频配音题'),
        ('record', '_containers_record', '找到 {n} 个跟读录音题容器'),
        ('checklist', '_containers_checklist', '找到 {n} 个自评清单容器'),
        ('reading', '_containers_reading', '找到 {n} 道阅读问答题（共享材料）'),
        ('sequence', '_containers_sequence', '找到 {n} 道排序题'),
        ('choice', '_containers_choice', '找到 {n} 道独立选择题'),
        ('banked_cloze', '_containers_banked_cloze', '找到 {n} 个选词填空容器'),
        ('self_check', '_containers_self_check', '找到 {n} 个Self-check词汇勾选容器'),
        ('pure_video', '_containers_pure_video', '找到纯视频容器'),
        ('layout_container', '_containers_layout_container', '找到 {n} 个有效题目容器（layout-container）'),
        ('fallback', '_containers_fallback', '备用方案找到 {n} 个容器'),
        ('reply_fallback', '_containers_reply_fallback', '兜底找到 {n} 个作答容器'),
    )

    def _find_containers(self, root=None) -> List[Any]:
        """按 CONTAINER_STEPS 的顺序找本页（或本大题块）的题目容器；整页时先排除讨论板。"""
        if root is None and self._is_discussion_board_page():
            print("     检测到讨论板页面，跳过")
            return []
        for _name, method, message in self.CONTAINER_STEPS:
            found = getattr(self, method)(root)
            if found:
                if message:
                    print(f"     {message.format(n=len(found))}")
                return found
        return []

    def _containers_role_play(self, root) -> List[Any]:
        return [c for c in self._scoped_candidates(root, '.layoutBody-container')
                if c.is_displayed() and c.find_elements(By.CSS_SELECTOR, '.role-play-wrapper')]

    def _containers_vocab_read_aloud(self, root) -> List[Any]:
        scope = root if root is not None else self.driver
        try:
            vocab_containers = [c for c in scope.find_elements(
                By.CSS_SELECTOR, VOCAB_READ_ALOUD_SELECTOR) if c.is_displayed()]
        except Exception:
            vocab_containers = []
        return vocab_containers

    def _containers_oral_aloud(self, root) -> List[Any]:
        scope = root if root is not None else self.driver
        try:
            aloud_containers = [c for c in scope.find_elements(
                By.CSS_SELECTOR, '.p-oral-aloud') if c.is_displayed()
                and c.find_elements(By.CSS_SELECTOR, '.p-oral-aloud-button')]
        except Exception:
            aloud_containers = []
        return aloud_containers

    def _containers_video_dub(self, root) -> List[Any]:
        scope = root if root is not None else self.driver
        try:
            dub_containers = [c for c in scope.find_elements(
                By.CSS_SELECTOR, '.question-video-dub-pc') if c.is_displayed()]
        except Exception:
            dub_containers = []
        return dub_containers

    def _containers_record(self, root) -> List[Any]:
        return self._find_record_containers() if root is None \
            else self._find_record_containers(root)

    def _containers_checklist(self, root) -> List[Any]:
        checklist_containers = []
        for container in self._scoped_candidates(root, '.layoutBody-container'):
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
        return checklist_containers

    def _containers_reading(self, root) -> List[Any]:
        return self._find_reading_question_containers() if root is None \
            else self._find_reading_question_containers(root)

    def _containers_sequence(self, root) -> List[Any]:
        scope = root if root is not None else self.driver
        sequence_containers = []
        for reply in scope.find_elements(By.CSS_SELECTOR, '.question-common-abs-reply'):
            try:
                if reply.is_displayed() and reply.find_elements(By.CSS_SELECTOR, '.sequence-view, .sortable-list-wrapper'):
                    sequence_containers.append(reply)
            except:
                continue
        return sequence_containers

    def _containers_choice(self, root) -> List[Any]:
        """页面上有 ≥2 道独立选择题时才返回（只有 1 道时交给后面的步骤）。"""
        scope = root if root is not None else self.driver
        choice_containers = scope.find_elements(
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
                return reply_containers
        return []

    def _containers_banked_cloze(self, root) -> List[Any]:
        """整页用 safe_find_elements；按块先 safe_find_elements(parent=root)，找不到再退回 _scoped_candidates。"""
        if root is None:
            banked_containers = WebDriverHelper.safe_find_elements(
                self.driver,
                ['.layoutBody-container.has-material.has-reply']
            )
        else:
            banked_containers = WebDriverHelper.safe_find_elements(
                self.driver, ['.layoutBody-container.has-material.has-reply'], parent=root)
            if not banked_containers:
                banked_containers = [c for c in self._scoped_candidates(
                    root, '.layoutBody-container.has-material.has-reply') if c.is_displayed()]
        valid_banked = []
        for container in banked_containers:
            has_options = (
                container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option')
                or container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option-placeholder')
            )
            has_blanks = container.find_elements(By.CSS_SELECTOR, '.fe-scoop, .comp-abs-input input')
            if has_options and has_blanks:
                valid_banked.append(container)
        return valid_banked

    def _containers_self_check(self, root) -> List[Any]:
        self_check_containers = []
        for container in self._scoped_candidates(root, '.layoutBody-container'):
            try:
                has_table = container.find_elements(By.CSS_SELECTOR, '.ticket-view table, .ant-table-tbody')
                has_got_it = 'got it' in container.text.lower()
                if has_table and has_got_it and container.is_displayed():
                    self_check_containers.append(container)
            except:
                continue
        return self_check_containers

    def _containers_pure_video(self, root) -> List[Any]:
        """只有视频、没有任何题目控件的容器（返回第一个）。"""
        video_containers = WebDriverHelper.safe_find_elements(
            self.driver,
            ['.layoutBody-container:has(video)', '.question-video-point-read', '.video-box'],
            parent=root,
        )
        if video_containers:
            for container in video_containers:
                has_questions = container.find_elements(By.CSS_SELECTOR,
                                                        '.question-common-abs-choice, .question-inputbox, .option, .fe-scoop')
                if not has_questions:
                    return [container]
        return []

    def _containers_layout_container(self, root) -> List[Any]:
        containers = self._scoped_candidates(root, '.layout-container')
        valid_containers = []
        for c in containers:
            try:
                has_content = (
                        c.find_elements(By.CSS_SELECTOR, '.question-inputbox, .option, .fe-scoop, textarea') or
                        c.find_elements(By.CSS_SELECTOR, 'input[type="text"]') or
                        c.find_elements(By.CSS_SELECTOR, '.question-common-abs-textmatch .input-wrapper, '
                                                         '.comp-abs-input input, input.textbox')
                )
                if not has_content:
                    has_content = has_visible_dropdown(self.driver, c)
                if has_content and c.is_displayed():
                    valid_containers.append(c)
            except:
                continue
        return valid_containers

    def _containers_fallback(self, root) -> List[Any]:
        return WebDriverHelper.safe_find_elements(
            self.driver,
            ['.layoutBody-container', '.layout-reply-container', '.reply-wrap'],
            parent=root,
        )

    def _containers_reply_fallback(self, root) -> List[Any]:
        scope = root if root is not None else self.driver
        reply_fallback = []
        for reply in scope.find_elements(By.CSS_SELECTOR, '.question-common-abs-reply'):
            try:
                if not reply.is_displayed():
                    continue
                if reply.find_elements(By.CSS_SELECTOR, 'textarea, .fe-scoop input'):
                    reply_fallback.append(reply)
            except Exception:
                continue
        return reply_fallback

    def _find_record_containers(self, root=None) -> List[Any]:
        buttons = find_record_buttons(self.driver) if root is None else find_record_buttons(self.driver, scope=root)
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
