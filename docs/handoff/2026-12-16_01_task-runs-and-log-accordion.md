# 2026-12-16 新增「任务处理」轮次折叠页与运行日志按轮次折叠隔离

- **日期**：2026-12-16
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `a81abf7`
- **工作区状态**：未提交（待用户真机实测确认）
- **记录人**：Gemini（经用户明确授权直接实施；方案见 [../plans/2026-12-15_04_run-summary-and-log-runs.md](../plans/2026-12-15_04_run-summary-and-log-runs.md)）

## 1. 背景与问题

用户提出两项体验优化需求，并经 HTML 交互原型确认最终交互形态：

1. **任务完成后缺少通知与回看清单，查分找不到刚才选了哪些任务**：原逻辑跑完后静默切回课程任务页并取消了全部勾选，且主列表为防误重做禁止勾选高分/无分已完成任务，想给刚做完的任务查分或重做低分/跳过项只能去翻日志。
2. **多轮运行日志混在一起**：第 1 轮报错后若未及时复制就开启第 2 轮，两轮日志与诊断报告混在一起，且全局每区 500 条裁剪会把第 1 轮顶掉、10 秒内报错还会跨轮合并进同一份诊断报告。

用户确定交互形态：在左侧导航栏新增「任务处理」分页，按时间与范围特征命名每一轮，默认折叠为表格行、点击展开查看具体任务点并支持就地重做低分/跳过与查分；「运行日志」同步改为按轮次折叠展开。

## 2. 根因与设计决策

- **统一 `RunRecord` 模型（新建 `unipus_helper/run_history.py`）**：把轮次命名、跨重新扫描的稳定身份键（`task_identity_key` / `resolve_current_task`）、实时分数与可重做/可查分状态回填、`(runId, section)` 分桶裁剪与无错优先淘汰（`MAX_LOG_RUNS = 20`）抽成零 Qt/Selenium 依赖纯模块，打通「任务处理」与「运行日志」两页并减轻 `workbench_controller.py` / `native_ui.py` 膨胀。
- **不破坏主列表安全护栏**：`WorkbenchController` 新增 `start_run_for_ids`（仅允许低分可重做项并自动置 `redo_requested=True` 及未完成/跳过项，拒绝高分已完成、平台限制重做和已提交作业）与 `start_rescore_for_ids`（只读查分，支持刚完成但无分或高分的任务），均通过 `_explicit_*_ids` 执行，不改动 `self._selected`、不放宽 `set_selection` 护栏。
- **彻底隔离多轮日志与诊断报告**：
  - 每次开启/结束轮次先调 `_flush_log_queue()` 非阻塞排空 `gui_log_queue` 与 `_captured_exceptions`，防止上一轮末尾 `print()` 串入下一轮；
  - 日志按 `(runId, section)` 分桶保留 500 条，第 2 轮刷屏不冲掉第 1 轮；`runId = 0` 保留给启动/空闲期，兼容既有单测；
  - `_record_incident` 合并窗口增加 `runId` 一致性判断（绝不跨轮合并）；`_render_incident` 优先只取同轮日志（本轮尚无非错误前置日志时允许补带 `runId = 0`，仍排除其他操作轮次）。
- **三段式单展开手风琴（`Main.qml` + `LogRunRow.qml`）**：存在操作轮次时默认全部折叠，每轮行尾直接配「复制本轮」「AI 排查包」按钮；点击某轮在正下方就地展开唯一一个 `LogView` / `LogTextPane`，保留 5 分区、框选、右键、文本划词且无嵌套滚动冲突；尚未产生任何操作轮次时退化为直接展示原日志视图，零破坏既有 QML 单测与 960px 第一行工具栏。
- **导航页号与完成通知**：新增「任务处理」分页使用 `currentPage = 3`（保留 `0/1/2` 不变）；完成后提供导航栏未读徽章 + 顶部「查看明细」通知条 + 窗口在后台/托盘时 Windows 桌面通知（`SystemTray.notify_run_finished`，点击唤起窗口并展开该轮）。

## 3. 改动清单与核心符号

- `unipus_helper/run_history.py`（新增）：`MAX_LOG_RUNS`、`task_identity_key`、`build_run_title`、`create_run_record`、`record_task_outcome`、`finalize_run_record`、`hydrate_run_record`、`build_run_views`、`filter_entries_by_run`、`filter_incidents_by_run`、`trim_logs_for_bucket`、`prune_old_runs`。
- `unipus_helper/log_sections.py`：`format_section_copy` / `format_timeline_copy` / `format_ai_diagnostic_bundle` 支持可选 `run` 头部与「本轮任务清单」小节；`format_entry_context` 对正数 `runId` 限定同轮窗口。
- `unipus_helper/workbench_controller.py`：`_flush_log_queue`、`_begin_log_run`、`_finish_log_run`、`_record_run_task`、`_launch_operation`、`start_run_for_ids`、`start_rescore_for_ids`、`_operation_target_tasks`；`_append_log` 分桶裁剪；`_record_incident`/`_render_incident` 按 `runId` 隔离；各任务与查分回调记录逐项结果；`snapshot()` 输出 `taskRuns`/`logRuns`/`activeRunId`/`lastFinishedRunId`/`runSummarySeq`。
- `unipus_helper/native_ui.py`：`NativeBridge` 新增 `activeLogRunId` / `unreadRunCount` / `lastFinishedRun` / `runFinished` 信号及 `chooseLogRun` / `markRunsRead` / `redoRunTasks` / `rescoreRunTasks` / `copyRunLogs`；现有日志视图与复制接口自动跟随当前轮次作用域；`NativeModernGUI.mainloop` 绑定托盘完成通知与点击跳转。
- `unipus_helper/system_tray.py`：`notify_run_finished`、`_on_message_clicked`。
- QML：新增 `unipus_helper/qml/TaskHistoryView.qml`、`unipus_helper/qml/LogRunRow.qml`；更新 `unipus_helper/qml/Main.qml`（导航栏「任务处理」`currentPage = 3`、顶部完成横幅 `runFinishedBanner`、日志三段式手风琴）、`LogView.qml`、`LogTextPane.qml`（新增 `runKey`）。
- 预算与文档：`scripts/size_budget.json`（登记 `native_ui.py` 上限 1192、调高 `workbench_controller.py` 上限 1497）；`docs/CODEBASE_GUIDE.md`；`tests/test_task_runs_and_log_accordion.py`（新增 10 项单测）。

## 4. 验证与测试结果

- **定向测试**：`.venv\Scripts\python.exe -m unittest tests.test_task_runs_and_log_accordion tests.test_qml_smoke tests.test_log_sections tests.test_log_selection_qml tests.test_system_tray tests.test_redo_selection tests.test_rescore tests.test_code_size_budget` — **95 项全部通过**。
- **反证验证**：临时去掉 `workbench_controller.py` `_record_incident` 中的跨轮 `runId` 检查，运行 `test_incidents_never_merge_across_runs_and_context_is_isolated` 立即失败（`AssertionError: 1 != 2`）；恢复后通过。
- **全量测试（含无头 Chrome）**：设 `UNIPUS_TEST_CHROMEDRIVER=D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe` 运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` — **834 项全部通过**（原 824 + 新增 10，耗时 146s）。
- **代码体量检查**：`python scripts/size_report.py` 全部在预算内（`workbench_controller.py` 1397/1497，近 30 天改 11 次；`native_ui.py` 1092/1192，近 30 天改 10 次；所有函数均在 150 行内）。
- **重新打包与自检**：保留 `config.json` 重新打包 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`，离线运行 `--smoke-test` 返回 `EXIT=0` 且 `Main.qml` / `ConfigEditor.qml` / `account_page` / `low_score_redo` 均通过。
- **未运行项**：真实账号登录 U 校园实测（待用户打开新版打包程序体验「任务处理」重做/查分、后台托盘通知及多轮折叠日志复制）。

## 5. 后续注意事项与待办

- `workbench_controller.py`（1397 行，近期修改 11 次）与 `native_ui.py`（1092 行，近期修改 10 次）均已排在 `size_report.py` 拆分候选前两位，后续若用户决定拆分，应按 `docs/SPLITTING.md` 单开纯搬家提交，不在业务功能里顺手拆。
- `Main.qml` 页面编号 `0/1/2` 被既有测试直接引用，新增页面延续递增编号（当前 `3` 为「任务处理」），不要重排旧页号。
- `LogRunRow.qml` 与 `TaskHistoryView.qml` 仍需保持零全局上下文引用，以确保 `test_qml_smoke.py` 单文件编译通过。
