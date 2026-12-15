# 拆分 UnipusAI_Helper.py（第 2/4 步）：数据模型、页面 JS、题目解析、TTS、提示词与 AI 接口

- **日期**：2026-12-10
- **前置条件**：[第 1 步](2026-12-10_split-01_runtime-and-login.md) 已完成并提交（`app_runtime`、`web_helper`、`page_scripts`、`sso_scripts`、`ucampus_bot` 已存在）
- **系列**：[第 1 步](2026-12-10_split-01_runtime-and-login.md) → 第 2 步（本文）→ [第 3 步](2026-12-10_split-03_answer-executor-and-handlers.md) → [第 4 步](2026-12-10_split-04_aisolver.md)

> **开工前先读第 1 步方案的第 2 节「通用规则」**：搬运方式、禁止子模块 import 主模块、测试 patch 规则、验证与打包流程都在那里，本文不重复。

---

## 1. 本步范围

写方案时这一段在主模块的第 391~5320 行，共约 4900 行。挪完后主模块应只剩第 3 步和第 4 步的内容（答题执行、Publish、内容处理器、`AISolver`）以及入口。

**行号只供参考**，第 1 步做完后行号会整体前移，动手前一律用 `grep -n` 按符号名重新定位。

## 2. 目标模块与搬运清单

本步内容比较多，**建议分两次提交**：2A（模型、文本规则、JS、词汇、AI 接口、TTS）和 2B（解析策略、提示词）。每次都跑完整验证。

### 2A
| 新模块 | 挪入的符号（写方案时的行号） |
| --- | --- |
| `unipus_helper/question_models.py` | `QuestionType`（391）、`Option`（418）、`Question`（426） |
| `unipus_helper/text_rules.py` | `CJK_HINT_PATTERN`、`CJK_CHAR_PATTERN`、`EXPRESSION_BANK_*`、`is_expression_bank_question`（483~510）；`PREFIX_STOPWORDS`、`looks_like_given_prefix`、`extract_cjk_hints`、`blank_cjk_hints`（561~605）；`PARTIAL_TRANSLATION_*`、`_PARTIAL_WORD_PATTERN`、`_SENTENCE_END_CHARS`、`partial_translation_blanks`、`_find_word_sequence`、`trim_partial_translation_answer`（606~700）；`REDO_LABELS`、`_COMPACT_REDO_LABELS`、`REDO_RESTRICTION_PHRASES`、`_is_redo_label`（5321~5334，属于纯文本规则，答题器和 `AISolver` 都会用） |
| `unipus_helper/page_scripts.py`（第 1 步已建，只放了 `BACKGROUND_GUARD_JS`） | `CLOZE_DROPDOWN_PLACEHOLDER`、`DROPDOWN_TRIGGER_SELECTOR`、`DROPDOWN_TRIGGER_JS`、`find_dropdown_triggers`、`has_visible_dropdown`（511~560）；`_SELECTED_*_RE`、`_SELECT_WIDGET_CLASS_RE`、`_is_selected_css_classes`、`_is_element_visible`（1936~2009）；`VOCAB_READ_ALOUD_SELECTOR`、`VOCAB_CARD_JS`、`VOCAB_NEXT_JS`、`RECORD_BUTTON_SELECTOR`、`RECORD_BUTTON_FALLBACKS`、`record_button_selectors`、`SKIP_ASR_TITLE_KEYWORDS`、`ANSWER_WIDGET_SELECTORS`、`find_record_buttons`、`VOCAB_PAIRS_JS`、`RECORD_MIC_BOOTSTRAP_JS`、`RECORD_MIC_JS`、`RECORD_ITEMS_JS`、`RECORD_ROW_STATE_JS`、`ORAL_ALOUD_STATE_JS`、`RECORD_STATE_JS`（2351~3002，`BACKGROUND_GUARD_JS` 已挪走）；`PAGE_SCORE_JS`（10513） |
| `unipus_helper/vocabulary.py` | `_normalize_vocab_key`（701）、`VocabularyStore`（708）、`_similarity`（785） |
| `unipus_helper/ai_client.py` | `OpenAICompatibleClient`（1040，约 248 行） |
| `unipus_helper/tts.py` | `TTSEngine`（3003）、`SAPI_TTS_SCRIPT`（3210） |

### 2B
| 新模块 | 挪入的符号 |
| --- | --- |
| `unipus_helper/question_parser.py` | `QuestionParserStrategy`（1288）、`QuestionParser`（1318，约 477 行） |
| `unipus_helper/parser_strategies.py` | 1795~4754 行之间的全部 `*Strategy` 类：`RolePlayStrategy`、`DiscussionBoardStrategy`、`SelfCheckStrategy`、`SortingStrategy`、`VocabularyTestStrategy`、`BankedClozeStrategy`、`StandardChoiceStrategy`、`MyVoiceTextStrategy`、`VocabularyReadAloudStrategy`、`OralAloudStrategy`、`RecordStrategy`、`VideoDubStrategy`、`TextInputStrategy`、`ListeningFillInStrategy`、`FillInStrategy`、`AudioStrategy`、`VideoStrategy`、`VocabularyFlashcardStrategy`、`DropdownSelectStrategy`、`ParagraphMatchingStrategy`、`MatchingStrategy`、`ChecklistStrategy`、`GenericReplyStrategy`。超过 2000 行时，可以按题型再分成 `parser_strategies_choice.py`、`parser_strategies_speaking.py`、`parser_strategies_fill.py`，以内容内聚为准。 |
| `unipus_helper/prompt_builder.py` | `PromptBuilder`（4755，约 566 行） |

注意：
- `QuestionParser` 会实例化所有策略，策略又继承 `QuestionParserStrategy`。所以导入方向是 `parser_strategies` → `question_parser`（基类），然后 `QuestionParser` 引用策略列表。如果出现循环，把基类单独放进 `parser_base.py`。
- 搬运前用 grep 查清各段依赖了主模块里的哪些名字。例如策略会用到 `WebDriverHelper`、`TTSEngine`、`find_record_buttons`、`ActionChains`、`WebDriverWait`、`Question`/`Option`，这些都要在新模块里显式导入。**不能出现指向主模块的 import**（通用规则 2.3）。
- 2A 挪的都是「被依赖方」，挪完后主模块里剩下的代码通过转发导入继续使用这些名字，行为不变。

## 3. 测试里需要改 target 的 patch（本步重点）

先用下面的命令列出所有候选，再逐条判断被测代码挪到了哪个模块：
```bash
grep -nE "patch\.object\(m, '|patch\.object\(app, '|patch\('UnipusAI_Helper\.[A-Za-z_]+'" tests/*.py
```
写方案时已知和本步有关的有：
- `patch.object(m, 'find_record_buttons')`（2 处）：被测代码如果在 `parser_strategies`（`RecordStrategy` 等）里，target 改成该模块；如果答题器（第 3 步才挪）也调用它，要分清这条测试测的是哪一个。
- `patch.object(m, 'ActionChains')`（2 处）、`patch.object(m, 'WebDriverWait')`（7 处）、`patch('UnipusAI_Helper.WebDriverWait')`（9 处）：替换的是名字。要看每条测试驱动的是策略、答题器还是 `AISolver`，target 改到对应模块。**本步只改测策略的那几条**，测答题器、`AISolver` 的留到第 3、4 步。
- `patch.object(m.AudioStrategy, ...)`（2 处）：改类属性，不受影响。
- `patch.object(m, 'select_course_unit')`（5 处）、`patch.object(app, 'select_course_unit')`：大概率和 `AISolver` 有关（第 4 步），本步不改；先用 grep 确认被测代码在哪里。
- 主要涉及的测试文件：`tests/test_answer_parsing_and_config.py`、`tests/test_pr84_parser_executor_fixes.py`、`tests/test_partial_translation.py`、`tests/test_issue75_fixes.py`、`tests/test_legacy_question_progress.py`（`import UnipusAI_Helper as m` 的那几个）。

## 4. 本步完成标准

- 主模块再减少约 4900 行；所有被挪走的名字仍能通过 `UnipusAI_Helper.X` 访问（转发导入）。
- 第 1 步方案 2.5 节的全部验证通过（测试数不能少于第 1 步交接文档记录的数字）。
- 交接文档列出新模块、改过 target 的 patch 清单，以及**留给第 3、4 步处理的 patch 清单**。
