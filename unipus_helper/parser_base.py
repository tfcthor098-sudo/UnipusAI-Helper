"""一般播放器题目解析策略的抽象基类。

拆分第 2 步从 UnipusAI_Helper.py 原样搬入；单独成模块，避免 question_parser 与 parser_strategies 循环导入。
"""
import re
from abc import ABC, abstractmethod
from typing import Optional

from selenium.webdriver.common.by import By

from unipus_helper.question_models import Question


# 多题组页面（「我的作业」整卷）里每个 .question-abs-question 是一个独立大题块，各有自己的指示和材料。
# 只有 Basic 题型带 .question-basic，选词填空（.question-abs-material-banked-cloze）等题型没有；
# 旧夹具/旧页面可能只写 .question-basic，一并兼容。取最外层，和 QuestionParser._outermost 一致。
_BLOCK_CLASS_TEST = ('contains(concat(" ", normalize-space(@class), " "), " question-abs-question ") '
                     'or contains(concat(" ", normalize-space(@class), " "), " question-basic ")')
QUESTION_BLOCK_XPATH = f'ancestor-or-self::div[{_BLOCK_CLASS_TEST}][last()]'
# 页面上的顶层大题块（不被另一个大题块包含），用来判断是不是多题组页面。
TOP_QUESTION_BLOCKS_XPATH = f'//div[{_BLOCK_CLASS_TEST}][not(ancestor::div[{_BLOCK_CLASS_TEST}])]'


def question_block_scope(driver, container):
    """多题组页面里返回 container 所在的大题块，供策略只在本块内读指示、找音频；单块页面返回 None，沿用整页查找。"""
    try:
        block = container.find_element(By.XPATH, QUESTION_BLOCK_XPATH)
    except Exception:
        return None
    try:
        blocks = driver.find_elements(By.XPATH, TOP_QUESTION_BLOCKS_XPATH)
    except Exception:
        return None
    if not isinstance(blocks, (list, tuple)) or len(blocks) < 2:
        return None
    return block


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
