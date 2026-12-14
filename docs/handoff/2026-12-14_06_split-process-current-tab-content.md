# 2026-12-14 拆分 `_process_current_tab_content`（整理方案 01 的 4.1）

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `b005e34`
- **工作区状态**：
  - 代码提交：`9cb1f34`、`ab9ffaf`、`06f5f66`、`08de563`；
  - 本记录和文档随下一个提交；
  - 都推送到 fork。
- **记录人**：Claude

## 1. 背景与问题

方案见 [../plans/2026-12-14_cleanup-01_giant-functions.md](../plans/2026-12-14_cleanup-01_giant-functions.md)，执行时的偏差记在它的第 7 节。

`PageFlowMixin._process_current_tab_content` 原本有 589 行：

- 62 个局部变量；
- 4 个闭包；
- 70 个 `return`、5 个 `continue`、4 个 `break`，全在一个 `while True` 里。

今天的两次修复（写入失败不再重问 AI、写作题扩写）都改在它的「普通题」分支。每次都要先读懂前面约 270 行建立的局部状态，也很难判断新分支会不会漏掉某条提前返回的路径。

这次只做结构调整，不改行为，也不顺手修 bug。

## 2. 设计决策

- **状态对象 `_TabRun`**（`page_flow.py` 模块内的 dataclass）：
  - 任务级计数跨页保留，页面级字段每页重新赋值。
  - 原来的闭包 `note` / `update_submit_state` / `refresh_page_keys` 变成它的方法。
  - `track_blank_progress` 仍是闭包，改为调用 `run.note`。
  - 方案里还设想了单独的 `_PageRun`，这次没有建：页面级字段每页都会重新赋值，分成两个对象反而要多传一个参数。
- **阶段方法的返回值**：
  - `None`：进入下一阶段；
  - `True` / `False`：任务以这个结果结束，直接透传原来的返回值；
  - `_LOOP_CONTINUE` / `_LOOP_BREAK`：对应原来逐页循环这一层的 3 处 `continue` 和 2 处 `break`。
- **调用方式**：
  - 拆出的方法都用 `self.xxx(run)` 调用，并全部登记进 `tests/test_task_safety.py` 的 `REAL_METHODS`（整理方案 02 的 B'）。
  - 所以桩驱动的测试和拆分前一样执行真实逻辑。
  - `_with_retry_answers` 和 `_ensure_writing_length` 原来写的是 `AISolver.xxx(self, ...)`，保持不动。
- **原来的局部变量 `ai_response` 改为字段 `run.ai_response`**：
  - `_get_ai_response` 每页先清空它，否则第 2 页会沿用第 1 页的回答。
  - 为此补了一项测试。
- **用脚本按行搬移**，只做这几类改写：
  - 缩进；
  - 循环层面的 `continue` / `break`；
  - 参数改读 `run` 字段；
  - 外层 `if` 改为提前返回。

  每步都去掉缩进后逐行比对新旧代码，确认没有别的差异。

## 3. 改动清单与核心符号

**`9cb1f34`（第 1 步，只加测试）**

- 新增 `tests/test_page_flow_paths.py`（73 项），按阶段固定各条提前返回、翻页、提交、SSO 重登、预取和官方答案的路径。
- `StopAtEveryCheckpointTests` 从第 N 次 `_should_stop` 起返回 True，然后检查：
  - 结果是 False；
  - 没有登记内容哈希；
  - 停止之后不再解析、点击、作答或提交。

**`ab9ffaf`（第 2 步）**

- `_TabRun` 及其方法 `note`、`update_submit_state`、`refresh_page_keys`。
- 函数内的局部变量改为 `run.*`。
- 补 2 项测试：
  - `test_official_answers_drop_prefetch`
  - `test_vocabulary_tab_switch_drops_prefetch_for_remaining_questions`

  改写时漏了 3 处 `prefetch = None`，其中 2 处原有测试抓不到，所以补了这两项。

**`06f5f66`（第 3 步）**

- 主函数只剩逐页循环，25 行。
- 新增模块常量 `_LOOP_CONTINUE` / `_LOOP_BREAK`。
- 拆出的阶段方法：
  - `_enter_tab_content`
  - `_process_tab_page`
  - `_prepare_tab_page`
  - `_parse_tab_page`
  - `_run_special_handlers`
  - `_split_page_questions`
  - `_answer_record_questions`
  - `_answer_normal_questions`
  - `_submit_self_check_page`
  - `_go_to_next_page`
  - `_submit_or_finish_tab`

**`08de563`（第 4 步）**

- `_answer_normal_questions` 拆成以下子方法：
  - `_answer_from_official_api`
  - `_prepare_ai_context`
  - `_answer_large_fills`
  - `_get_ai_response`
  - `_write_answers`
  - `_prepare_answer`：逐题从整页回答里取答案，排序题校正、写作题扩写都在这里。
- 录音题、普通题外层的 `if` 改为提前返回。
- `_TabRun` 新增字段 `ai_response`。
- 补 2 项测试：
  - `test_each_page_asks_ai_for_its_own_answer`
  - `test_official_answers_skip_ai_context`

**文档（下一个提交）**

- `docs/CODEBASE_GUIDE.md` 新增「一般播放器当前页的处理流程」，列出各阶段方法和返回值约定。
- 方案 01 的状态和执行记录。
- 本记录，以及 README 的快照与索引。

**拆完后的行数**

- 主函数 25 行。
- 最长的是 `_answer_record_questions`（69 行），其次是 `_submit_or_finish_tab`、`_write_answers`、`_prepare_ai_context`（约 60 行）。
- 改普通题写入逻辑时，只需要读 `_write_answers` 和 `_prepare_answer`（约 85 行）。

## 4. 验证与测试结果

- **全量单测**（设置 `UNIPUS_TEST_CHROMEDRIVER`），每步都全部通过：
  - 基线 591 项；
  - 第 1 步 664 项；
  - 第 2、3 步 666 项；
  - 第 4 步 668 项。
- **相关测试文件，第 4 步后全部通过**：
  - `test_page_flow_paths` 77
  - `test_task_safety` 76
  - `test_homework` 26
  - `test_legacy_question_progress` 6
  - `test_sso_relogin` 50
  - `test_writing_requirements` 20
  - `test_text_write_fallback` 8
  - `test_solver_wiring` 9
  - `test_dropdown_select` 21
  - `test_issue75_fixes` 9
- **覆盖率**：`coverage` 用 `pip install --target` 装在临时目录，没装进 `.venv`。补测试前 `page_flow.py` 是 40%，补完后 60%。函数内没覆盖的只剩个别单行分支。
- **故意改坏代码，确认测试能发现**（验证完都已还原）：
  - 拆分前的代码上，把 4 处停止检查后的 `return False` 改成 `pass`：都有测试失败。
  - 第 4 步的代码上，下面 4 处改动都有测试失败：
    - 去掉每页清空 `run.ai_response`；
    - 去掉 `_prepare_ai_context` 的提前返回；
    - 去掉录音题的提前返回；
    - `_prepare_answer` 不登记进 `REAL_METHODS`。
- **新补的 4 项测试，在拆分前的代码上也通过**：说明它们只是固定原有行为，没有把新行为写进测试。
- **逐行比对**：第 3、4 步去掉缩进后，按行做多重集比对，只有上面列出的几类差异。
- **重打 exe**：结果见第 6 节。
- **真实账号实测**（用户反馈，2026-12-14）：
  - 用重打后的 exe 跑了写作题，得 72 分（修复字数问题前，同类写作题是 46 分、77 词）；
  - 用户说「目前无问题」。
- **没确认的部分**：
  - 用户没有贴日志，所以没有核对写作题的字数和各阶段的输出；
  - 普通选择/填空、含录音题的任务是否各跑了一个，用户没有单独说明。

## 5. 后续注意事项与待办

- **改 `page_flow.py` 的当前页流程时**：
  - 先看 `CODEBASE_GUIDE` 的阶段表，只读相关的阶段方法；
  - 新增阶段方法要登记进 `REAL_METHODS`；
  - 有新的提前返回路径，要在 `tests/test_page_flow_paths.py` 补一项测试。
- **页面级的新状态放进 `_TabRun`**：放在「页面级」分组里，并确认每页会重新赋值或清空，参照 `ai_response` 的做法。
- **整理方案 01 的 4.3（`answer_executor.py` 按题型拆成 mixin）和 4.4（`parser_strategies.py` 拆成包）还没开始**。4.2 其他长函数不排期：要改哪个，就先单独提交拆小它。

## 6. 重打 exe

- **打包前**：确认 `UnipusAI-Helper-Redo-FastStartup.exe` 没在运行，备份 dist 的 `logs/` 与 `config.json` 到 `logs/dist-backup/FastStartup-logs-20261214-split01/`。
- **打包**：`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 退出码 0，「EXE 自检通过：Torch 2.15.0+cpu，Whisper 20250625」。日志在 `logs/build-20261214-split01.log`。
- **打包后**：`config.json` 与备份完全一致，`logs/` 已恢复。
- **自检**：`--smoke-test` 退出码 0，stderr 为空，`qml_files`、`config_editor`、`low_score_redo` 等都为真。
- **说明**：自检不会走到 `page_flow` 的作答流程，作答行为要靠真实账号实测确认。
