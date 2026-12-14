# 2026-12-14 `parser_strategies.py` 按题型拆成包（整理方案 01 的 4.4）

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `7f0d7b3`
- **工作区状态**：
  - 代码提交：`b882abf`；
  - 本记录和文档随下一个提交；
  - 都推送到 fork。
- **记录人**：Claude

## 1. 背景与问题

方案见 [../plans/2026-12-14_cleanup-01_giant-functions.md](../plans/2026-12-14_cleanup-01_giant-functions.md) 的 4.4，执行时的偏差记在它的第 9 节。

`unipus_helper/parser_strategies.py` 有 2055 行，里面是 23 个各自独立的 `*Strategy` 类。方案里把它排在优先级最低：按类名其实就能找到代码，这次拆分只是让「某个题型的解析」对应到一个更小的文件。

这次只做结构调整，不改行为。

## 2. 设计决策

- **模块改成同名包 `unipus_helper/parser_strategies/`**：
  - `__init__.py` 重新导出全部 23 个类，并写了 `__all__`；
  - `question_parser.py`、`solver/media.py`、`UnipusAI_Helper.py`、`tests/test_writing_requirements.py` 的导入一行没改；
  - 解析的优先顺序仍由 `QuestionParser.strategies` 决定，和类放在哪个文件无关。
- **按题型分 6 个子模块**：`choice`、`fill`、`record`、`text`、`matching`、`content`。
  - 方案里列的是 5 个，多出来的 `content` 放讨论区、自评、音视频、单词卡、自查清单。这些不是常规作答题型，放进哪个题型都不合适。
- **子模块之间的依赖只有一个方向**：`fill` 和 `text` 依赖 `matching`，因为 `FillInStrategy` 和 `GenericReplyStrategy` 借用了 `MatchingStrategy` 的静态辅助方法。
  - 原代码里 `MatchingStrategy` 有一处反过来调用 `GenericReplyStrategy._hint_before(inp)`。
  - 那个方法只有一行 `return MatchingStrategy._hint_before(inp)`，所以这处调用改成直接调 `MatchingStrategy._hint_before(inp)`，结果完全一样，也就不会循环导入。
  - 这是整个拆分里唯一的代码改动。
- **子模块之间直接导入兄弟模块**，不从包根导入：包根导入时，包可能才初始化一半。护栏测试会检查这一点。
- **测试不用改 patch 目标**：测试里没有 patch 打在 `parser_strategies` 的模块全局名上，已 grep 确认。

## 3. 改动清单与核心符号

| 文件 | 类 | 行数 |
| --- | --- | ---: |
| `parser_strategies/__init__.py` | 重新导出 23 个类与 `__all__` | 36 |
| `parser_strategies/choice.py` | `SortingStrategy`、`VocabularyTestStrategy`、`StandardChoiceStrategy` | 210 |
| `parser_strategies/fill.py` | `BankedClozeStrategy`、`ListeningFillInStrategy`、`FillInStrategy`、`DropdownSelectStrategy` | 477 |
| `parser_strategies/record.py` | `RolePlayStrategy`、`VocabularyReadAloudStrategy`、`OralAloudStrategy`、`RecordStrategy`、`VideoDubStrategy` | 292 |
| `parser_strategies/text.py` | `MyVoiceTextStrategy`、`TextInputStrategy`、`GenericReplyStrategy` | 485 |
| `parser_strategies/matching.py` | `ParagraphMatchingStrategy`、`MatchingStrategy` | 416 |
| `parser_strategies/content.py` | `DiscussionBoardStrategy`、`SelfCheckStrategy`、`AudioStrategy`、`VideoStrategy`、`VocabularyFlashcardStrategy`、`ChecklistStrategy` | 238 |

- 删除 `unipus_helper/parser_strategies.py`。
- 新增 `tests/test_parser_strategies_package.py`（2 项护栏），以下任一情况都会失败：
  - 子模块里的类没有从包根导出；
  - 类没有列进 `__all__`；
  - 子模块之间重名；
  - 子模块从包根导入。
- 文档：
  - `docs/CODEBASE_GUIDE.md`：模块表，新增「解析策略分布」及规则，测试分布；
  - 方案 01 第 9 节；
  - 本记录，以及 README 的快照、索引和「先看哪个文件」。

## 4. 验证与测试结果

- **全量单测**（设置 `UNIPUS_TEST_CHROMEDRIVER`）：673 项通过，比基线 671 项多出 2 项护栏测试。
- **逐类比对**（脚本比对拆分前的 `parser_strategies.py` 与新包）：23 个类一个不少、一个不多，除 `MatchingStrategy` 那一行外源码逐字一致。
- **导入检查**：
  - `QuestionParser(None).strategies` 仍是 23 个，分别来自 6 个子模块；
  - `UnipusAI_Helper.GenericReplyStrategy is parser_strategies.text.GenericReplyStrategy` 为真。
- **故意改坏护栏**：
  - 从 `__all__` 去掉 `ChecklistStrategy`：护栏测试失败；
  - 把 `fill.py` 改成从包根导入 `MatchingStrategy`：直接触发包初始化到一半时的导入错误，测试失败。
- **重打 exe**：结果见第 6 节。
- **未运行**：真实账号实测。解析覆盖所有题型，建议和 4.3 一起实测：
  - 选择或填空任务；
  - 含录音题的任务；
  - 写作题；
  - 匹配或下拉任务（如果手头有）。

  看日志里识别出的题型和题数是否和以前一致。

## 5. 后续注意事项与待办

- **改某个题型的解析**：先看 `CODEBASE_GUIDE` 的「解析策略分布」，打开对应的子模块。
  - 改 `MatchingStrategy` 的静态辅助方法（`_hint_before`、`_statement_for`、`_sort_inputs`、`_container_segments` 等）时，要连带检查 `FillInStrategy` 和 `GenericReplyStrategy`。
- **新增策略类**：
  - 放进所属题型的子模块；
  - 在 `__init__.py` 里导出，并加进 `__all__`；
  - 按优先顺序加到 `QuestionParser.strategies`。
- **整理方案 01 的 4.1、4.3、4.4 都已完成**。4.2 其他长函数仍不排期：要改哪个，就先单独提交拆小它。

## 6. 重打 exe

- **打包前**：确认 `UnipusAI-Helper-Redo-FastStartup.exe` 没在运行，备份 dist 的 `logs/` 与 `config.json` 到 `logs/dist-backup/FastStartup-logs-20261214-parser/`。
- **打包**：`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 退出码 0，「EXE 自检通过：Torch 2.15.0+cpu，Whisper 20250625」。日志在 `logs/build-20261214-parser.log`。
- **打包内容**：`build/UnipusAI-Helper/PYZ-00.toc` 里有 `unipus_helper.parser_strategies` 包本身和 6 个子模块。
- **打包后**：`config.json` 与备份完全一致，`logs/` 已恢复。
- **自检**：`--smoke-test` 退出码 0，stderr 为空。
- **说明**：自检不会真正解析题目，各题型的识别要靠真实账号实测确认。
