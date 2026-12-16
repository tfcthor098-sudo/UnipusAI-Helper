# 2026-12-16 新版播放器低分/0 分根因修复（5 项）

- 方案：[docs/plans/2026-12-16_04_ipublish-low-score-root-causes-and-fixes.md](../plans/2026-12-16_04_ipublish-low-score-root-causes-and-fixes.md)（Gemini 排查，Claude 实施）
- 基线日志：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-16_20-43-42.log`（程序 3.9.20，轮次 #2 · 20:47）

## 1. 背景与问题

新工科大学英语（course-v3）批量处理后 `Synonyms` 0 分、`Viewing and synthesizing` 0 分、`Language in use` 42 分、`Technical vocabulary` 66.7 分、Unit 3 `Viewing and synthesizing` 20 分。两款模型同卷答案一致、Synonyms 模型输出全对且全小写，可以排除模型能力问题。

## 2. 根因与设计决策

1. **填空首字母误大写**：`_capitalize_sentence_initial_answers` 把 `;` `:` 当句末，`rstrip()` 跨行借上一行句号，`1.` 编号也当句号，Synonyms 8 空全被改成首字母大写（平台大小写计分 → 0 分）。
   - 改为 `text_rules.blank_starts_sentence`：只看空位所在行/表格格子；前文必须是空、列表编号（`1.` `2)` `(a)` `-`）或 `.!?` 结尾且不是缩略语（`e.g.` `para.` `No.` `U.S.` 单字母缩写等）；**后文必须是小写单词（可带前导逗号）开头且同一行后面有 `.!?`**。只补大写，从不改小写。
   - 后文条件是关键：同义词表、释义对、提纲短语、空位独占一行，后面都不构成句子，一律保持模型原样。代价：`(1) China is …` 这类后文大写开头的句首空不补大写（模型一般自己会大写）。
2. **新版提交后读不到分**：批量处理提交后走 `_read_current_attempt_score` → `_read_task_score`（顶层 `PAGE_SCORE_JS`），跨不过 `ipub.unipus.cn` iframe，永远 `None`，低分自动重做从不触发。
   - 新版页且 `_publish_scope` 是 `PublishTaskScope` 时改走 `_wait_publish_attempt_score`：每 0.5 秒调 `_read_publish_scope_score`，最多 `PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS = 12` 秒；`任务范围内没有计分题组 / 没有题目组 / 未能进入任务内容` 视为终态立即返回；驱动不可恢复异常照常上抛。
   - 用 `isinstance(..., PublishTaskScope)` 而不是 `is not None`，测试桩里的 `MagicMock` / `SimpleNamespace` scope 不会误入。
   - `_process_selected_tab` 入口清 `self._publish_scope`，防上一项新版任务的 scope 残留到下一项。
3. **重做扫不到平台「答案」**：`REDO_ENTRY_JS` 正则不含 iPublish 卡片标题「答案」；一个答案块有 7 层类名含 `analysis` 的嵌套节点，第 1 题重复 7 遍撑满 1800 字截断。
   - 新增 iPublish 分支：在每个 scope 里找最外层 `[class*="answersBlockView"]`，按最外层 `[data-question-id]` 归题，取 `answersViewContent / answersView / i-card-block-body` 最外层正文（`innerText || textContent`，折叠态也能读到），多题时拼成 `第N题答案: …`，上限 1800 字。
   - 通用分支与 `_read_answer_analysis` 都先过滤可见、再只留最外层节点；标签正则补 `(?<![一-龥])答案(?=\s*[:：\n])`（必须带冒号/换行边界）。
4. **Whisper 转写听错被严格核验拦截**：`verify_evidence_response` 对本地语音识别文本也要求 quote 逐词出现在原文。
   - `_publish_media_transcript` 记 `_publish_last_transcript_from_asr`，`_publish_fill_source` 汇总成 `_publish_fill_from_asr`，`_publish_prepare_ai_items` 传 `from_asr` 给 `build_evidence_prompt`（加一段「语音识别可能听错，可在 answer 里纠正拼写」）和 `verify_evidence_response`。字幕来源行为完全不变。
   - `from_asr=True` 时严格核验不过再走 `_asr_supported`：quote 在原文里 → answer 要与 quote 某段连续词拼写相近（`SequenceMatcher.ratio ≥ 0.65` 且共享 ≥4 字符连续片段）；quote 不在原文 → answer 必须在 quote 里，且原文中存在含锚点词（quote 里 ≥4 字母的非停用词）的窗口，与 quote 的 ratio ≥ 0.72，**answer 也要能在该窗口里拼写相近地找到**（防止「connected grid」这类同义替换整句蒙混过关）。词数限制等硬护栏不变。
   - 已知边界：拼写相近的不同词（如 transport → transmit）在语音识别模式下可能被放行；Whisper 换 `base.en` 未做（会触发一次模型下载，留给用户决定）。
5. **停止后丢重做标记**：批次结束无差别 `pop("redo_requested")`，停止后仍勾选的低分已完成任务下次被「此前已完成」跳过。改为只清已不在 `self._selected` 里的任务。

## 3. 改动清单与核心符号

- `unipus_helper/text_rules.py`：新增 `blank_starts_sentence`（及 `_BLANK_LIST_LABEL`、`_BLANK_ABBREVIATION`、`_BLANK_MARKER`）。
- `unipus_helper/solver/publish_flow.py`：`_capitalize_sentence_initial_answers` 改用上面的规则；`_publish_media_transcript` / `_publish_fill_source` / `_publish_prepare_ai_items` 透传 `from_asr`。
- `unipus_helper/solver/task_flow.py`：`_read_current_attempt_score` 新版分支、新增 `_wait_publish_attempt_score`、`PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS`、`_PUBLISH_SCORE_FINAL_DETAILS`；`REDO_ENTRY_JS` 加 iPublish 答案卡片与去重；`_read_answer_analysis` 去重；`_process_selected_tab` 入口清 scope。
- `unipus_helper/transcript_fill.py`：`build_evidence_prompt(..., from_asr=False)`、`verify_evidence_response(..., from_asr=False)`、`_asr_answer_in`、`_asr_supported`。
- `unipus_helper/workbench_controller.py`：`_run_operation("run")` 收尾只清已取消勾选任务的 `redo_requested`。
- `tests/test_ipublish_low_score_fixes.py`：新增 18 项（大小写 4、读分 6、语音识别 4、答案卡片无头 Chrome 3、重做标记 1）。

## 4. 验证与测试结果

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_ipublish_low_score_fixes.py"`（设 `UNIPUS_TEST_CHROMEDRIVER`）：18 项通过，3 项无头 Chrome 实际执行。
- 反证：逐个把 `publish_flow.py` / `task_flow.py` / `transcript_fill.py` / `workbench_controller.py` 换回 HEAD 版本，新测试分别出现 14 / 11 / 5 / 1 项失败或错误，恢复后全绿。
- 全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设 `UNIPUS_TEST_CHROMEDRIVER`），904 项全部通过（含无头 Chrome、`test_solver_wiring`、`test_code_size_budget`）。
- 体量：`task_flow.py` 1247/1290、`publish_flow.py` 1377/1476、`workbench_controller.py` 1420/1497，未调预算。
- **未运行**：真实账号联调（需用户在打包版上重跑）。

## 5. 后续注意事项与待办

真机重跑 `Unit 1 · Synonyms`、`Unit 1 / Unit 3 · Viewing and synthesizing`、`Unit 3 · Technical vocabulary`、`Unit 3 · Language in use`，看：

- `Synonyms` 写入日志 `空1: intrigued` 为小写；提交后应出现 `本次得分 N（播放器）`，不再是「本次未刷新成绩，保留已确认的 0 分」。
- 低于阈值时应出现「本次得分 N 偏低，检查平台重做入口」→「已扫描上次作答结果，识别到平台答案，将提供给 AI 参考」。
- `Viewing and synthesizing` 走 Whisper 时不再报「第 N 空引用的内容不在音视频原文中」。
- 如果提交后仍读不到分，`ucampus_*.log` 里会有「新版播放器提交后 12 秒内未读到分数：…」，把这行发回。
