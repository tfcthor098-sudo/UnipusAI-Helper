"""一般播放器题目解析策略的抽象基类。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入；单独成模块，避免 question_parser 与 parser_strategies 循环导入。
"""
import re
from abc import ABC, abstractmethod
from typing import Optional

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question


class QuestionParserStrategy(ABC):

    @staticmethod
    def _is_multiple_choice(container, directions: str = "") -> bool:
        class_name = (container.get_attribute('class') or '').lower()
        if 'multiplechoice' in class_name or 'multiple-choice' in class_name:
            return True
        if container.find_elements(By.CSS_SELECTOR,
                                   'input[type="checkbox"], [role="checkbox"], .multipleChoice, '
                                   '[class*="MultipleChoice"], [class*="multiple-choice"]'):
            return True
        instructions = ' '.join([directions, *[e.text for e in container.find_elements(By.CSS_SELECTOR, '.ques-title')]])
        if re.search(
                r'\b(?:choose|select)\s+(?:the\s+)?true\s+statements\b|'
                r'\bwhich\s+statements\s+are\s+true\b',
                instructions, re.IGNORECASE):
            return True
        return bool(re.search(
            r'多选|\b(?:choose|select|check|tick|mark)\s+(?:all|two|three|four|five|six|seven|eight|nine|ten|[2-9]|multiple|more than one)\b',
            instructions, re.IGNORECASE))

    @abstractmethod
    def can_parse(self, container, driver) -> bool:
        pass

    @abstractmethod
    def parse(self, container, driver, question_number: int, directions: str = "") -> Optional[Question]:
        pass
