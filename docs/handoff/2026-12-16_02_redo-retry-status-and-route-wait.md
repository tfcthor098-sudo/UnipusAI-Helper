# 2026-12-16 低分自动复重做受阻误标「无法重做」与旧版播放器根路由卡住

- **日期**：2026-12-16
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `b2117a1`（上一轮「任务处理」轮次折叠页，本次先把它单独提交）
- **工作区状态**：代码已提交（提交号见 README 快照）
- **记录人**：Claude（方案由 Gemini 撰写：[../plans/2026-12-16_redo-retry-status-and-route-wait-fix.md](../plans/2026-12-16_redo-retry-status-and-route-wait-fix.md)）

## 1. 背景与问题

日志 `ucampus_2026-12-16_14-43-06.log`（已备份到 `logs\dist-backup\FastStartup-logs-20261216-redo-retry\`）：`score_threshold = 90`，两项写作题 `Unit 2 / Career skills / Writing task`（19 → 70 分）与 `Unit 3 / Career skills / Writing task`（46 → 78 → 76 分）都已重做提交并出分，但「任务处理」页显示 `无法重做` + `重做入口未确认，已保留原成绩`，同时旁边又是 `19 → 70 分`、右侧还亮着「重做低分」。

过程：首次重做出分仍低于 90 → 同轮自动复重做 → 提交按钮刚消失就 0 秒重进目录点任务 → 旧版播放器 URL 停在 `#/course-v2:.../`（没进 `/courseware/...`），3 秒 + 8 秒后报 `redo_unconfirmed`。

## 2. 根因与设计决策

- **A. 状态覆写**：`process_selected_tabs` 的低分重试循环在后续重试返回 `redo_unavailable` / `redo_unconfirmed` 时执行 `status = retry_status`，把本轮已成功的 `'done'` 改掉，转进「首轮就未确认」的分支：计入 `already_completed_count`、回调 `on_task_skip_finished` 写死「已保留原成绩」。
  - 改为只记 `retry_redo_stop`，`status` 保持 `'done'`，走完成分支、调 `on_task_done`；`auth_failed` 照旧覆写并中断批次。首轮就未确认/不可重做（`status` 一开始就不是 `'done'`）的路径完全不变。
  - 完成分支按 `retry_redo_stop` 设置 `redo_unavailable` / `redo_unconfirmed`（两个都写成布尔值，不用 pop）、`status_text`（「已完成（低分，平台限制再次重做）」/「已完成（低分，再次重做入口未确认）」）和 `_retry_stop_reason`；没有受阻时照旧清掉三个标记。
  - `WorkbenchController._task_done` 读取并 pop `_retry_stop_reason`，给运行记录写 `detail`（「已完成本次作答，后续自动重做未确认入口」/「…平台限制再次重做」），主记录仍是 `redone` / `done`，另补一条 warning 日志带最新得分。
  - 计数修正：原来 `_batch_initially_completed` 后面是 `if` 不是 `elif`，重做完成的任务同时计入「已完成任务重跑」和「本次新完成」。改成互斥。**与方案的差别**：方案写 `elif redo_unavailable → 已完成跳过`；新任务首次提交成功、只是复重做被平台限制时也会带 `redo_unavailable`，按方案会被算成「已完成跳过」，所以加了 `and not retry_stop`，这种情况算「本次新完成」。
- **B. 徽章文案**：`run_history.OUTCOME_LABELS["skip_finished"]` 一律「无法重做」，但 `redo_unconfirmed` 的任务 `canRedo=True`。新增 `_resolve_outcome_label`：`skip_finished` + 仅 `redo_unconfirmed` → 「入口未确认」，其余不变。`record_task_outcome` 在同步任务状态后刷新文案。
  - **与方案的差别**：`_hydrate_task_item` 只在当前任务仍带 `redo_unavailable` 或 `redo_unconfirmed` 时刷新文案；任务之后重做成功、两个标记都被清掉时保留当轮记录的文案（否则旧轮次的「入口未确认」会被算成「无法重做」）。
- **C. 根路由卡住**：
  - 模块级纯函数 `_is_explorationpc_root_route(url)`：URL 含 `/_explorationpc_default/`、fragment 以 `course-v2:` 开头且不含 `/courseware/`。做成模块级函数，`MagicMock(spec=AISolver)` 桩吞不掉。
  - `_wait_completed_task_redo_entry`：基础等待到期时，若诊断显示停在根路由或 `spinning=True`，打印「页面仍在加载课程路由/界面，延长等待 10 秒…」并只延长一次（`REDO_ROUTE_GRACE_SECONDS = 10.0`）；`REDO_ENTRY_WAIT_SECONDS < 1` 或常量不是数字（测试桩）时不延长。
  - 新增 `TaskFlowMixin._reopen_task_stuck_on_root_route`：目录任务分支第一次 `_prepare_selected_low_score_redo` 失败、`_last_tab_outcome == 'redo_unconfirmed'` 且诊断 URL 是根路由时，回 `course_home_url` 重新点一次目录（刷新没用，URL 里没有任务路由），再查一次入口；只重进一次。经 `AISolver.xxx(self)` 调用。手动点「重做低分」碰到同样情况也会走这条恢复。
  - 低分复重做开始前 `LOW_SCORE_RETRY_SETTLE_SECONDS = 1.5` 秒稳定等待（常量不是数字时跳过，测试桩不受影响）。
  - `REDO_ENTRY_JS` 诊断加 `readyState`、`spinning`（`.ant-spin-spinning` / `[aria-busy="true"]` 可见）、`bodyHead`（正文前 120 字）；`_report_redo_entry_unconfirmed` 在 `direct=…` 之后追加 ` state=complete/spin=False body="…"`（正文截 80 字），旧诊断没有这些字段时不追加。

## 3. 改动清单与核心符号

- `unipus_helper/solver/task_flow.py`：`_is_explorationpc_root_route`；`TaskFlowMixin.process_selected_tabs`（`retry_redo_stop`、稳定等待）；`REDO_ENTRY_JS`；`_report_redo_entry_unconfirmed`；`REDO_ROUTE_GRACE_SECONDS`、`LOW_SCORE_RETRY_SETTLE_SECONDS`；`_wait_completed_task_redo_entry`（`grace_used`）；新增 `_reopen_task_stuck_on_root_route`；`_process_selected_tab` 目录分支。1068 行，超过默认 1000 行。
- `unipus_helper/workbench_controller.py`：`WorkbenchController._task_done`。
- `unipus_helper/run_history.py`：`_resolve_outcome_label`、`record_task_outcome`、`_hydrate_task_item`。
- `scripts/size_budget.json`：登记 `task_flow.py` 上限 1168（当时 1068 行）。
- 测试：
  - `tests/test_task_safety.py`：首轮重做成功后复重做 `redo_unconfirmed` / `redo_unavailable` 不覆写、走 `on_task_done`、轮次记录 `redone` + 「重做完成」+ `19 → 70 分` + `detail` + `canRedo`；新任务同样情况记 `done`、只计「本次新完成」。
  - `tests/test_redo_controls.py`：`ExplorationRootRouteTests`（路由判定正反例；根路由 / 转圈各宽限一次后找到入口；宽限只一次；已进任务页或基础等待 < 1 秒不宽限；目录重进一次后恢复、仍卡住只重进一次、任务页未确认不重进，均用假时钟毫秒级完成）；诊断后缀离线用例；无头 Chrome 用例确认 `spinning` / `readyState` / `bodyHead`。
  - `tests/test_task_runs_and_log_accordion.py`：「无法重做」与「入口未确认」区分及跟随当前任务刷新；`_task_done` 重做任务只计一次。

## 4. 验证与测试结果

- 定向：`test_task_safety`、`test_redo_controls`（42 项，含无头 Chrome）、`test_task_runs_and_log_accordion` 通过。
- 反证：恢复 `status = retry_status` 覆写、计数改回 `if`、徽章改回「无法重做」→ 6 项失败；关掉宽限等待和目录重进 → `ExplorationRootRouteTests` 5 项失败；还原后通过。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（含无头 Chrome）→ 848 项通过（原 834 项 + 新增 14 项），无跳过。
- 上一轮改动先单独提交为 `b2117a1`（共用的 `workbench_controller.py` / `run_history.py` / `size_budget.json` / 轮次测试先剔除本次修改再暂存），在临时工作树单独跑全量 → 834 项通过，随后删除工作树。
- `scripts/size_report.py`：`task_flow.py` 1068（已登记 1168）；`process_selected_tabs` 317/333；`workbench_controller.py` 1406/1497；近 30 天修改次数 `task_flow.py` 3 次、`workbench_controller.py` 11 次。
- 打包：确认打包版没在运行，发布目录 `logs\` 备份到 `logs\dist-backup\FastStartup-logs-20261216-redo-retry\`；`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 构建成功、EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625）；`config.json` 打包前后 SHA-256 一致，`logs\` 已从备份补回；用 PyInstaller 读包确认 `task_flow`（`_reopen_task_stuck_on_root_route`、`LOW_SCORE_RETRY_SETTLE_SECONDS`）、`run_history`（「入口未确认」）、`workbench_controller`（「已完成本次作答，后续自动重做未确认入口」）都是新代码。
- **未运行**：真实账号重跑（写作题复重做、根路由宽限与目录重进都没有在真实页面验证）。

## 5. 后续注意事项与待办

- **待真实账号实测**：
  1. 首次重做出分后若复重做仍卡在根路由，日志应先出现「页面仍在加载课程路由/界面，延长等待 10 秒…」，仍不行再出现「播放器停留在课程根路由未进入具体任务页，返回目录重新打开一次…」；
  2. 即使最后仍未确认入口，「任务处理」里应是「重做完成」+ `19 → 70 分` + 「已完成本次作答，后续自动重做未确认入口」，右侧仍可「重做低分」；
  3. 再报未确认就把「重做入口未确认（…）」整行发回，重点看末尾 `state=…/spin=…` 和 `body="…"`：转圈/空白是加载慢，有文字是平台弹了提示。
- 写作题 `score_threshold = 90` 偏高：iCorrect 写作常在 70–85 分，90 几乎必连刷 3 次，且可能降分（Unit 3 78 → 76）。可酌情调到 80，未改默认配置。
- 写作题逐字输入 6–7 分钟后回读为空、再靠 JS 同步写入（方案「附带观察」第 2 条），属于输入执行器问题，本次未改 `executor/text.py`。
- `task_flow.py` 已超 1000 行（登记 1168），拆不拆由用户决定。
