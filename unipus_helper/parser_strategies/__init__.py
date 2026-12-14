"""一般播放器各题型的解析策略（*Strategy）。

拆分第 2 步从 UnipusAI_Helper.py 搬出成 parser_strategies.py；整理方案 01 的 4.4 按题型拆成本包的子模块：
- choice：排序、词汇测试、单选/多选/听力选择/视频选择；
- fill：选词填空、听力填空、填空、下拉选择填空；
- record：角色扮演、词汇跟读、朗读、录音、配音；
- text：My voice、文本输入（简答、翻译、写作）、通用回复（写作题字数提示在这里）；
- matching：段落匹配、匹配，MatchingStrategy 的静态辅助方法也被填空和通用回复借用；
- content：讨论区、自评、音频、视频、单词卡、自查清单。
这里重新导出全部策略类，原来的 from unipus_helper.parser_strategies import XxxStrategy 不变。
子模块之间互相引用时直接导入兄弟模块，不要从本包根导入（会在包初始化一半时取名字）。
"""
from unipus_helper.parser_strategies.choice import (
    SortingStrategy, VocabularyTestStrategy, StandardChoiceStrategy,
)
from unipus_helper.parser_strategies.fill import (
    BankedClozeStrategy, ListeningFillInStrategy, FillInStrategy, DropdownSelectStrategy,
)
from unipus_helper.parser_strategies.record import (
    RolePlayStrategy, VocabularyReadAloudStrategy, OralAloudStrategy, RecordStrategy, VideoDubStrategy,
)
from unipus_helper.parser_strategies.text import MyVoiceTextStrategy, TextInputStrategy, GenericReplyStrategy
from unipus_helper.parser_strategies.matching import ParagraphMatchingStrategy, MatchingStrategy
from unipus_helper.parser_strategies.content import (
    DiscussionBoardStrategy, SelfCheckStrategy, AudioStrategy, VideoStrategy, VocabularyFlashcardStrategy,
    ChecklistStrategy,
)

__all__ = [
    'RolePlayStrategy', 'DiscussionBoardStrategy', 'SelfCheckStrategy', 'SortingStrategy',
    'VocabularyTestStrategy', 'BankedClozeStrategy', 'StandardChoiceStrategy', 'MyVoiceTextStrategy',
    'VocabularyReadAloudStrategy', 'OralAloudStrategy', 'RecordStrategy', 'VideoDubStrategy',
    'TextInputStrategy', 'ListeningFillInStrategy', 'FillInStrategy', 'AudioStrategy', 'VideoStrategy',
    'VocabularyFlashcardStrategy', 'DropdownSelectStrategy', 'ParagraphMatchingStrategy', 'MatchingStrategy',
    'ChecklistStrategy', 'GenericReplyStrategy',
]
