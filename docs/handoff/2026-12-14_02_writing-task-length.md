# 2026-12-14 写作题字数不足得低分：按写作题要求字数、写入前扩写、清理 Markdown

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `0ac590b`
- **工作区状态**：代码已提交并推送 `d78faf3`；用户关闭程序后已重打 exe 并通过 `--smoke-test`
- **记录人**：Claude

## 1. 背景与问题

上一轮修好写入兜底后，`Unit 3 / Career skills / Writing task` 能提交了，但得分 46。教师评语主要扣在字数：只写了 77 个单词。提交的正文开头还是 `**Notice of Price Increase**`（Markdown 星号原样提交）。

## 2. 根因与设计决策

**已确认（事实）**

- 写作题由 `GenericReplyStrategy` 解析为 `QuestionType.TEXT`，`PromptBuilder._build_text` 把它标成「【简答题】」，非翻译题还追加「请提供简洁准确的回答」，输出格式只有「简答题: 1.答案内容...」，没有任何长度要求。
- 12-11 与 12-14 的 5 次回答都只有 360~530 字符（约 60~90 词），与「简洁」指令一致。
- 解析只抓 Directions 和材料区文字，输入框占位提示、字数统计/字数要求不会进入提示词。
- `_clean_direct_text_answer` 不去 Markdown，`**` 被原样写入。

**未确认**：题目原文有没有写明字数（日志只记了题干前 50 字）。因此规则同时支持「题目写了就按题目」「没写就按默认 150-200 词」。

**设计决策**

- 新增 `unipus_helper/writing_rules.py` 集中判断：题目写明字数（at least / about / 120-150 / no more than / 不少于 / 左右 / 以内 等）就按题目；否则 Directions 里出现 Write/Draft/Compose + 文体（announcement、letter、email、memo、essay、report、notice……）或「写作/作文」时按写作题默认 150-200 词（带 short/brief 时 80-120 词）。翻译题、总结题、只规定句数的题保持原来的简答处理；翻译/总结只看 Directions 和策略追加的提示，材料里偶尔出现的 translation 不影响。
- 词数统计按空白切分（`9:00`、`a.m.` 各算 1 个），比平台计数略保守，宁可多扩写。
- 字数核对放在写入前：逐字输入一篇要好几分钟，提交后字数不够也无法重做（平台页上没有重做入口）。扩写最多 2 次，`remember=False` 不污染对话历史，取词数最多的一版。
- 只对「全页单题整段写入」（`whole_text_answer`）的写作题做扩写；多题共用一份回答时不动。

## 3. 改动清单与核心符号

- `unipus_helper/writing_rules.py`（新增）：`WritingRequirement`、`extract_word_range`、`writing_requirement`、`question_writing_requirement`、`count_english_words`、`strip_markdown`、`WORD_HINT_PATTERN`、`DEFAULT_WRITING_WORDS`、`DEFAULT_SHORT_WRITING_WORDS`。
- `unipus_helper/parser_strategies.py`：`GenericReplyStrategy.parse` 追加「【输入框提示】」（`_input_hint`：textarea 占位提示 + 题目区域里提到字数的行，已在题干/材料里的不重复，最多 4 条）。
- `unipus_helper/prompt_builder.py`：`_build_text` 识别到写作题时标「【写作题】」并给出字数、要点覆盖、纯文本、不编造人名公司名的要求，不再写「简洁」；`_format_instructions` 新增 `writing_count`，写作题输出「写作题: 1.完整正文…」，简答题仍是「简答题: 1.答案内容...」。
- `unipus_helper/answer_executor.py`：`ANSWER_LABEL_PATTERN` 加「写作题」；`_fill_text` 写入前 `strip_markdown`（单输入框和多输入框两条路径）。
- `unipus_helper/solver/reading_context.py`：新增 `ReadingContextMixin._ensure_writing_length`、`WRITING_EXPAND_ATTEMPTS = 2`。
- `unipus_helper/solver/page_flow.py`：普通题准备答案时，`TEXT` 且 `whole_text_answer` 的题调用 `AISolver._ensure_writing_length(self, q, ans, directions)`（走 `AISolver.xxx` 写法，测试桩里也会执行真实逻辑）。
- `docs/CODEBASE_GUIDE.md`：模块地图登记 `writing_rules.py`，方法分布补 `_ensure_writing_length`。
- `tests/test_writing_requirements.py`（新增 20 项）：字数提取各写法与误判、写作题识别（默认/显式/short/总结/翻译/普通问答/材料含 translation）、词数不高于平台计数、Markdown 清理、提示词（写作题/普通简答/混合页）、输入框提示抓取、写入前去星号、扩写（够数不请求/不足扩写且 `remember=False`/两次仍不足取最长/非写作题不动）、页面流程写入扩写后的答案。

## 4. 验证与测试结果

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_writing_requirements.py"`：20 项通过。
- 全量 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置了 `UNIPUS_TEST_CHROMEDRIVER`）：559 项通过（原 539 + 新增 20）。
- 手动打印了该写作题的实际提示词，确认含「【写作题】」「正文不少于 150 个英文单词」「写作题: 1.完整正文」，不含「简洁」。
- 重打 exe：备份发布目录 `logs\` 与 `config.json` 到 `logs\dist-backup\FastStartup-logs-20261214-writing\`，运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`（构建日志 `logs\build-20261214-writing.log`，脚本内 EXE 自检通过），`config.json` 与备份一致，`logs\` 已恢复；`--smoke-test` 退出码 0、stderr 为空；读 `build\UnipusAI-Helper\PYZ-00.pyz` 确认 `writing_rules`、`prompt_builder`、`reading_context`、`answer_executor` 均为新代码。
- **未运行**：真实账号实测。该写作任务已提交得 46 分且页面没有重做入口，能否再次提交、新分数是否覆盖未知；需要在其他单元的 Writing task 上看日志「写作题字数 N 词」「写作题只有 N 词…请 AI 扩写」与最终得分。
- **后续实测**（2026-12-14，用户反馈）：用整理方案 01 之后重打的 exe（已包含本次修复）跑了一道写作题，得 72 分（本次修复前是 46 分）。没拿到日志，不能确认实际字数，也不确定是不是同一道题重新提交。

## 5. 后续注意事项与待办

- 默认 150-200 词是经验值；若用户看到页面写明了其他字数，题目里的要求会优先生效，也可调整 `DEFAULT_WRITING_WORDS`。
- 这道写作页的输入框不接受逐字按键（上一轮诊断「输入框为空」），节奏模式会先白打几分钟再由 JS 兜底写入；本次未改。
- 新版课程（Publish）的写作题走 `publish/` 下的提示词与答题器，本次未覆盖。
