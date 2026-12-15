# 2026-12-15 「我的作业」多题组漏识别 1~10 题选词填空（`AbsMaterialBankedCloze`）

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `4c9be47`
- **工作区状态**：代码已提交 `2e79433`；Gemini 的写作题提示词改动仍未提交，没有混进本次提交
- **记录人**：Claude
- **方案**：[../plans/2026-12-15_homework-banked-cloze-block-fix.md](../plans/2026-12-15_homework-banked-cloze-block-fix.md)（用户提供，未提交）

## 1. 背景与问题

`[作业 1/1] 阅读5-Book 1`（30 题：1~10 选词填空、11~20 段落匹配、21~25 / 26~30 仔细阅读）运行日志只发现 3 个大题块（`11~20题`、`21~25题`、`26~30题`），`1~10题` 从没进入 `parse_block()`，也没触发「大题块诊断」或 `incomplete` 拦截；题卡 1~10 全部空白。

## 2. 根因与设计决策

- **P0**：平台所有题型组件外层都有 `.question-abs-question`，只有 Basic 题型带 `.question-basic`。选词填空外层是 `.question-abs-material-banked-cloze question-abs-question`。`QuestionParser.QUESTION_BLOCK_SELECTOR` 只认 `.question-basic`，后 3 块已满足「≥2 块」就直接返回，第 1 块被整块漏掉；整页守卫 `_flag_uncovered_blocks` 用的也是同一份块列表，所以也没报警。`parser_base.question_block_scope` / `QUESTION_BLOCK_XPATH` 和 `block_label` 停止条件同源。
- **P1（放开块识别后接着暴露）**：
  - `BankedClozeStrategy.parse` 调 `_page_material` 没传 `inputs`，【全文】里空位被删掉、没有【空N】，且词库 `.option` 与 `.option-placeholder` 各拼一遍（`abandoning abandoning process process …`）。
  - 每空 `context` 只替换了 `<input>`，`.fe-scoop` 里隐藏的、从 0 起编的 `<span class="question-number">0.</span>` 被读进上下文，容易让 AI 题号错一位。
  - 10 空走 `_answer_chunked_fill` 分两批：`_build_banked_cloze` 第 2 批打印「空1、空2」，和「本批第 9-10 空」冲突；作业页没有指示（`directions` 为空）时第 2 批不知道第 1 批用过哪些词；写入前没有像 `_fill_banked_cloze` 那样规范成词库原词。
  - `VocabularyTestStrategy.can_parse` 对可见的词库 `div.option` 逐个 `safe_find_element` 等 caption：实测 15 个选项卡 10 分钟。真实页面 `div.option` 是 `opacity:0` 才侥幸躲过。
- **取舍**：
  - 块选择器改成 `.question-wrap .question-abs-question`，保留 `.question-wrap > .question-basic` 兜底；嵌套由已有的 `_outermost` 去掉。
  - `question_block_scope` 的 XPath 取**最外层**块（`[last()]`），和 `find_question_blocks` 的 `_outermost` 保持一致；判断「是否多题组」改用 `TOP_QUESTION_BLOCKS_XPATH`（不被另一个块包含的块），避免一个块里嵌套的 `.question-abs-question` 把单块页面误判成多块。
  - `_containers_banked_cloze` 保留原来的 `find_elements('.option-wrapper .option')` 调用，再用 `or` 补 `.option-placeholder`，不破坏 `test_find_containers_steps` 的 `FakeEl` 精确键；步骤顺序与打印文字未动。
  - 每空上下文：本空写 `____`，同段其他空写 `【空N】`（全局编号），整个 `.fe-scoop` 一起替换，并删掉残留 `.question-number`。

## 3. 改动清单与核心符号

- `unipus_helper/question_parser.py`：`QUESTION_BLOCK_SELECTOR` 认 `.question-abs-question`；`block_label` 停止条件加 `.question-abs-question`；`_containers_banked_cloze` 的选项检查补 `.option-wrapper .option-placeholder`。
- `unipus_helper/parser_base.py`：`_BLOCK_CLASS_TEST`、`QUESTION_BLOCK_XPATH`（最外层）、新增 `TOP_QUESTION_BLOCKS_XPATH`；`question_block_scope` 用它计数。
- `unipus_helper/parser_strategies/choice.py`：`VocabularyTestStrategy.can_parse` 开头对含 `.option-wrapper, .banked-options, .fe-scoop` 的容器直接返回 `False`。
- `unipus_helper/parser_strategies/fill.py`：`BankedClozeStrategy._BLANK_CONTEXT_JS`、`WORD_BANK_SELECTORS`；`parse` 给 `_page_material` 传 `inputs` 与 `exclude_selectors`；`FillInStrategy._page_material` 新增可选参数 `exclude_selectors=()`（默认不影响原调用方）。
- `unipus_helper/prompt_builder.py`：`_build_banked_cloze` 空号用 `blank['index'] + 1`；全文截断放宽到 2600 字。只改这两处，Gemini 的写作提示词改动原样保留。
- `unipus_helper/solver/reading_context.py`：`_answer_chunked_fill` 对有词库的 `BANKED_CLOZE` 总是把前面批次的【已用答案】告诉后续批次，写入前用 `executor._match_to_option` 规范成词库原词（`_exact_official_mode` 时不改）；顶层导入 `is_expression_bank_question`。
- `tests/test_multiblock_homework.py`：`READING_PAGE` 第 1 块换成真实 `AbsMaterialBankedCloze` DOM（`material_banked_cloze_html` + `MOUNT_SCOOPS_JS` 用 DOM API 模拟 React Portal 挂载，因为 `<div>` 写进 `<p>` 的 HTML 会被解析器提前闭合）；新增 `BankedClozeChunkTests`（3 项离线）和 4 项无头 Chrome 用例：全文与每空上下文、可见词库 < 2 秒、非 Basic 题型都能识别成块且 `question_block_scope` 返回本块、单个非 Basic 块页面不拆分。
- `docs/CODEBASE_GUIDE.md`：多题组页面说明改成认 `.question-abs-question`，补选词填空 DOM 要点；「常见坑」里的词汇题等待说明更新。

## 4. 验证与测试结果

- `tests/test_multiblock_homework.py`（含无头 Chrome，`UNIPUS_TEST_CHROMEDRIVER=…\158.0.8127.107\chromedriver.exe`）：29 项通过；`tests/test_find_containers_steps.py` 10 项通过。
- 反证（临时改回旧逻辑，跑完已恢复）：
  1. 块选择器改回 `.question-basic.question-abs-question`：5 项失败（含新增的全文/上下文用例和原 4 块用例）。
  2. 选词填空全文与上下文改回旧逻辑：全文/上下文用例失败（输出就是 `abandoningabandoning…`、没有【空1】）。
  3. `question_block_scope` 计数改回只认 `.question-basic`：非 Basic 题型用例失败（第一次反证没失败，因为 `READING_PAGE` 里另有 3 个 Basic 块，补了只有 1 个 Basic 块的断言后才有效）。
  4. 去掉 `VocabularyTestStrategy` 守卫：可见词库用例跑过 90 秒被强制终止（卡住）。
- 全量单测（含无头 Chrome）：766 项通过；把暂存区导出到临时目录（不含 Gemini 的写作改动）单独跑：763 项通过。
- **未运行**：真实账号实测。观察点：日志出现 `解析第 1/4 大题（1~10题）` → `使用策略: BankedClozeStrategy` → `找到 10 个填空位置`，`检测到多题组页面（共 4 个大题块…）`，最后题卡 1~30 全部已作答。

## 5. 后续注意事项与待办

- 块识别现在会把任何 `.question-wrap` 下的 `.question-abs-question` 当大题块；如果某种课程页在 `.question-wrap` 里放了两个以上可见、互不嵌套的题型组件（以前只有一个 `.question-basic`），现在会走多题组流程。真实账号跑课程页时留意日志里有没有意外的「检测到多题组页面」。
- 其他十余种非 Basic 题型（`question-sequence`、`question-abs-role-play` 等）现在能被识别成块，但能不能解析出题目取决于各自策略；解析不出时会按原逻辑置 `incomplete` 并停下，不会静默漏题。
- 方案「旁证」里 `FillInStrategy.parse` 找不存在的 `QUESTION_TITLE` 花 15 秒的问题本次没动。
