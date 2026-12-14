"""一般播放器解析策略：文本类：My voice、文本输入（简答、翻译、写作）、通用回复（写作题字数提示在这里）。

整理方案 01 的 4.4 从 unipus_helper/parser_strategies.py 原样搬来；对外仍从 unipus_helper.parser_strategies 导入各 *Strategy。
"""
import re
from typing import Any, List, Optional

from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import Question, QuestionType
from unipus_helper.web_helper import WebDriverHelper, raise_if_unrecoverable
from unipus_helper.parser_base import QuestionParserStrategy
from unipus_helper.writing_rules import WORD_HINT_PATTERN
from unipus_helper.parser_strategies.matching import MatchingStrategy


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
