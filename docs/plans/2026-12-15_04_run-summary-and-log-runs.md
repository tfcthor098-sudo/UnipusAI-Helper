# 2026-12-15 新增「任务处理」轮次折叠页与运行日志按轮次折叠优化方案

- **编写日期**：2026-12-15（已按用户明确交互方案定稿）
- **编写人**：Gemini（只读排查与方案撰写，待 Claude 实施、验证与重打 exe）
- **基线提交**：`feat/fast-startup-and-study-features` @ `86a0062`（注：工作区当前另有 Claude/用户对 `solver/`、`content_handlers.py` 等文件的未提交改动，本方案涉及文件与之完全无交集，实施前先跑 `git status`，严禁覆盖或回退已有改动）
- **关联历史文档**：
  - `docs/handoff/2026-12-09_02_log-task-split.md`（日志五分区基础架构）
  - `docs/handoff/2026-12-14_10_log-copy-ux.md`（分裂复制按钮、列表/文本模式、AI 排查包与工具栏四档宽度适配）

---

## 1. 用户需求与交互定稿

用户明确提出两项高度统一的界面与功能优化：

1. **左侧导航栏新增「任务处理」分区**：
   - 记录每一轮任务处理（按时间 + 范围特征命名每一轮，最新轮次排在最前）；
   - **默认折叠**：用户未点击时只显示每轮任务的表格汇总行；
   - **点击展开**：展开后显示该轮任务具体包含的所有任务点明细（位置、名称、本轮结果、最新分数、跳过/失败原因）；
   - **就地操作**：用户可直接在「任务处理」界面对本轮中的**低分任务**或**跳过/未完成任务**发起重做处理，也可一键对本轮任务执行**重新查分**（彻底解决查分时忘记刚才选了哪些任务、以及主列表高分/无分已完成任务勾不上的痛点）；
   - **完成通知**：每轮任务结束后给出清晰通知（导航栏未读标记 + 顶部结果条可一键直达展开本轮 + 窗口在后台/托盘时弹桌面系统通知）。
2. **「运行日志」也按完全一致的「轮次折叠」逻辑设置**：
   - 每一轮操作（含任务处理、查分、当前页、扫描，以及独立的「启动与系统」基础组）在运行日志中都表现为一条可折叠的表格行；
   - **默认折叠**，只显示轮次名、时间、状态、错误/提醒红黄标、以及行尾快捷「复制本轮」「AI 排查包」按钮；
   - **点击后就地展开**显示该轮内部的详细日志（复用现有 5 分区、列表框选、右键菜单、行尾复制、文本自由划词与诊断报告复制）；
   - **严格隔离**：第 1 轮报错后用户直接开启第 2 轮，第 1 轮的报错、日志与诊断报告完整封存在第 1 轮折叠行中，**不与第 2 轮混杂、不被第 2 轮 500 条裁剪冲掉、不跨轮合并诊断报告**，随时点击第 1 轮即可单独查看或复制。

---

## 2. 统一核心模型：`RunRecord`（新建 `unipus_helper/run_history.py`）

为同时支撑「任务处理」与「运行日志」两个页面的轮次对称展示，并守住 `native_ui.py`（978/1000）与 `workbench_controller.py`（1222/1322）的代码体量预算，新建零 Qt / 零 Selenium 依赖的纯逻辑模块 **`unipus_helper/run_history.py`**。

### 2.1 轮次数据结构（`RunRecord`）

每次通过 `start_action(action)` 或从「任务处理」页发起重做/查分时，创建一个递增编号的 `RunRecord`（`id = 1, 2, 3...`；`id = 0` 保留给启动、登录、配置热更新、浏览器重启等系统级日志）：

```python
{
    "id": 2,                           # 递增轮次号（>=1）
    "action": "run",                   # run / quick / rescore / scan / scan_unit / scan_homework
    "kind": "task",                    # "task"（进「任务处理」页 +「运行日志」页）| "scan"（只进「运行日志」页）
    "actionName": "批量处理",           # 批量处理 / 重做处理 / 处理当前页 / 重新查分 / 扫描全部单元 / 扫描当前单元 / 扫描我的作业
    "title": "#2 · 20:15 · 批量处理 · Unit 1（3 项）",  # 按时间与特征自动生成的轮次名
    "startedAt": "20:15:02",
    "endedAt": "20:19:40",             # 进行中为空字符串
    "status": "done",                  # running / done / stopped / error
    "errorMessage": "",                # 异常退出时的脱敏摘要
    "hasError": False,                 # 本轮是否含 error 日志或异常中断
    "errorCount": 0,
    "warningCount": 0,
    "logCount": 0,
    "incidentCount": 0,
    "summaryText": "新完成 2 · 重做 1 · 跳过 1",  # 折叠行摘要
    "taskCount": 4,                    # 本轮任务点总数
    "redoLowCount": 1,                 # 实时计算：本轮可重做的低分任务数
    "redoSkippedCount": 1,             # 实时计算：本轮可重做的跳过/未完成/失败任务数
    "rescoreCount": 3,                 # 实时计算：本轮可只读查分的任务数
    "tasks": [                         # 本轮具体任务点列表（kind == "task" 时填充）
        {
            "taskId": "task-3",
            "taskKey": ["course_res", "u1", "Section A", "Reading comprehension"],  # 跨重扫稳定匹配键
            "title": "Reading comprehension",
            "unit": "Unit 1",
            "section": "Section A",
            "isHomework": False,
            "isScored": True,
            "outcome": "done",         # done / redone / filled / skipped / skip_finished / submitted_skip /
                                       # rescore_updated / rescore_unchanged / rescore_failed / rescore_skipped /
                                       # pending / error
            "outcomeLabel": "新完成",
            "detail": "",              # 如：跟读/录音跳过、平台限制重做、作业已作答待手动提交
            "skipReason": "",          # record / no_ai / already_completed / ""
            "scoreBefore": None,
            "scoreAfter": 65.0,        # 实时回填自最新扫描/查分结果
            "scoreText": "65 分",
            "scoreChangeText": "",     # 重做或查分分数变化时显示，如 "65 → 92 分"
            "hasScore": True,
            "scoreAbnormal": True,     # 实时回填
            "redoUnavailable": False,  # 实时回填
            "inCurrentTasks": True,    # 当前课程任务列表里仍能定位到该任务
            "canRedo": True,           # 当前是否可直接点击「重做」
            "redoKind": "low_score",   # "low_score" | "skipped" | ""
            "redoHint": "",            # 置灰或特殊提醒文案（如跳过录音配置提示、不在当前列表提示）
            "canRescore": True,        # 当前是否支持只读「查分」
        }
    ],
}
```

### 2.2 轮次自动命名规则（`build_run_title`）

按「编号 + 开始时间 + 类型 + 范围特征」生成直观短标题，确保未展开时一眼区分不同轮次：

| 操作场景 | 生成的轮次名称示例 |
| --- | --- |
| 同单元多任务批量处理 | `#2 · 20:15 · 批量处理 · Unit 1（3 项）` |
| 跨单元批量处理 | `#3 · 20:28 · 批量处理 · Unit 1 等 2 单元（5 项）` |
| 单任务批量处理 | `#4 · 20:32 · 批量处理 · Unit 1 · Reading comprehension` |
| 仅作业批量处理 | `#5 · 20:35 · 批量处理 · 我的作业（2 项）` |
| 从「任务处理」页发起重做 | `#6 · 20:42 · 重做处理 · Unit 1（2 项）` |
| 重新查分 | `#7 · 20:48 · 重新查分 · Unit 1（3 项）` |
| 处理当前页 | `#8 · 20:52 · 处理当前页` |
| 扫描课程 / 单元 / 作业 | `#1 · 20:10 · 扫描全部单元` / `扫描当前单元` / `扫描我的作业` |

### 2.3 跨重新扫描的稳定任务匹配键（`task_identity_key`）

- 现状隐患：`workbench_controller.py`（L570-571）每次重新扫描课程都会重新从 `task-0` 开始编 `id`，如果只存 `taskId`，重新扫描后在「任务处理」页点击旧轮次里的「重做 / 查分」可能错位。
- 方案：复用 `course_catalog.py` `_retain_scanned_scores` 的匹配逻辑：
  - 课程任务：`("course", resource_id, unit_id or unit_label, section, title)`；
  - 作业任务：`("homework", homework_id or title, homework_occurrence)`。
- 回填分数或执行重做/查分时，优先校验 `taskId` 对应任务的 `taskKey` 一致；若 `taskId` 已变，按唯一 `taskKey` 在当前 `self._tasks` 中重新解析到最新 `task` 对象；若切换账号/更换课程导致找不到，自动将 `inCurrentTasks = False`、`canRedo = False`、`canRescore = False`，界面置灰并提示「请先重新扫描课程」，**绝不误操作其他任务**。

---

## 3. 「任务处理」分区详细设计

### 3.1 导航栏入口与页面编号（`Main.qml`）

- **左侧导航栏顺序**：
  1. `账号管理`（`objectName: "accountsPage"`，`currentPage === 2`）
  2. `课程任务`（`objectName: "tasksPage"`，`currentPage === 0`）
  3. **`任务处理`**（`objectName: "taskRunsPage"`，`currentPage === 3`，图标 `iconName: "play"`，已有 `play.svg` / `play-light.svg`）
  4. `运行日志`（`objectName: "logsPage"`，`currentPage === 1`）
  5. `配置`（`objectName: "settingsPage"`）
- **保留 `0 / 1 / 2` 原编号不变**：确保现有所有离屏 QML 测试（`test_log_selection_qml.py` 写死 `currentPage = 1`、`test_system_tray.py` 写死 `currentPage = 0`）100% 兼容！
- **完成提示徽章**：
  - `NavItem` 本身已支持 `count` 属性（如 `allUnits` 的用法）。「任务处理」导航项在有轮次记录时显示轮次数，且当存在未查看的新完成轮次（`unreadRunCount > 0`）时高亮提示（或显示 `新完成` / 数字），用户点进「任务处理」页后自动清除未读标记。
  - 一轮 `run`（批量处理/重做处理）完成后：
    1. 顶部 `notice` 提示条显示本轮一句话汇总（如 `第 2 轮处理完成（Unit 1，3 项）：新完成 2、低分 1 · 点击「任务处理」查看明细或重做`），旁配快捷按钮 **`查看本轮明细`**（点一下跳到 `currentPage = 3` 并自动展开这一轮）；
    2. 当主窗口最小化、非激活或隐藏在系统托盘时，通过 `SystemTray.notify_run_finished(...)` 发送 Windows 系统通知（标题 `批量任务处理完成` / `已停止` / `中断，请检查`，正文含统计与前 3 项任务名）；用户点击系统通知气泡后，自动唤起主窗口、切到「任务处理」页并展开该轮！

### 3.2 「任务处理」页交互与表格结构（新建 `unipus_helper/qml/TaskHistoryView.qml`）

- 严格遵守 `test_qml_smoke.py` 规范：独立组件，仅通过 `property` 与 `signal` 与 `Main.qml` 交互，不直接引用 `window` / `workbench`。
- **顶部栏（`currentPage === 3`）**：
  - 页面主标题：`任务处理`，副标题：`按轮次记录已执行的任务，点击轮次行可展开查看任务点，并直接重做低分或跳过任务`；
  - 工具栏右侧：状态筛选胶囊（`全部` / `含低分或跳过` / `有异常`）+ `全部展开` / `全部折叠` 轻量按钮。
- **轮次折叠表格（默认全部折叠！）**：
  - **表头**（固定 36px，`Theme.raised`）：`轮次名称` | `任务数` | `处理结果` | `状态` | `快捷操作`。
  - **折叠行**（每轮 52px，鼠标悬停高亮，整行可点击切换展开/折叠，行尾按钮独立接点击不触发折叠）：
    - 左侧折叠箭头 `▸`（折叠）/ `▾`（展开） + 轮次名（如 `#2 · 20:15 · 批量处理 · Unit 1（3 项）`）+ 起止时间（如 `20:15:02 ~ 20:19:40`）；
    - 任务数：`3 项`；
    - 处理结果摘要：如 `新完成 2 · 低分 1 · 跳过 1`（含低分或异常时醒目着色）；
    - 状态徽章：`进行中`（蓝）/ `已完成`（绿）/ `已停止`（黄）/ `需检查`（红）；
    - 行尾快捷按钮（折叠状态下即可一步点用）：
      - `查分`（`objectName: "runRescore_" + run.id`，当 `rescoreCount > 0 && !busy && ready` 启用）
      - `看日志`（`objectName: "runOpenLog_" + run.id`，一键切到「运行日志」页并自动展开同一轮 `run.id`！）
  - **点击展开后的内容区**（紧接在该轮折叠行正下方，底色 `Theme.canvas`、左侧 2px `Theme.accent` 竖线区分层级）：
    1. **本轮批量操作条**（高度 40px）：
       - 左侧快捷按钮：
         - **`重做低分任务（N 项）`**（`objectName: "runRedoLow_" + run.id`，`run.redoLowCount > 0` 时启用，点击对本轮所有可重做低分项发起新一轮「重做处理」）；
         - **`重做跳过/未完成（M 项）`**（`objectName: "runRedoSkipped_" + run.id`，`run.redoSkippedCount > 0` 时启用，点击对本轮所有跳过/未完成/失败项发起新一轮「重做处理」）；
         - **`全部查分（K 项）`**（只读查分，核对本轮所有计分任务分数，查完实时更新本轮分数显示）；
       - 右侧：`查看本轮日志`（跳到运行日志并展开本轮）。
    2. **任务点明细表**（逐行列出该轮的每一个任务点）：
       - 列 1：**任务点名称**（上方小字显示 `Unit 1 / Section A`，下方正文显示任务标题；若有跳过/失败/手动提交说明，再加一行小字 `detail`）；
       - 列 2：**本轮结果徽章**（`新完成` 绿 / `重做完成` 绿 / `待手动提交` 黄 / `已跳过` 黄 / `无法重做` 灰 / `未处理` 灰 / `失败` 红 / 查分各状态）；
       - 列 3：**当前分数**（实时同步最新成绩，低分红底红字、达标绿底绿字、变化显示 `65 → 92 分`、暂无分数/不计分灰字）；
       - 列 4：**单任务操作按钮**：
         - 若 `item.canRedo`（低分可重做，或跳过/未完成/失败可重做）：显示 **`重做`** 按钮（`objectName: "taskRunRedo_" + run.id + "_" + index`，低分项标醒目提示；若因 `skip_record_mode` 跳过录音且当前仍开启跳过，hover 提示「当前配置为跳过录音，如需作答请先在配置里调整」）；
         - 若 `item.canRescore`（支持只读查分）：显示轻量 **`查分`** 按钮（`objectName: "taskRunRescore_" + run.id + "_" + index`）。
    - **空状态**：尚未运行过任何任务时，居中提示「还没有任务处理记录 · 在「课程任务」页选择任务并开始处理后，每轮记录会自动按轮次折叠显示在这里」+ 按钮「前往课程任务」。

### 3.3 后端重做与查分安全执行接口（`workbench_controller.py`）

1. **`start_run_for_ids(task_ids, *, action_label="重做处理")`**（供「任务处理」页单行/批量重做调用）：
   - 校验空闲、已就绪、未关闭；
   - 按 `task_ids`（或 `taskKey` 兜底）从当前 `self._tasks` 解析出真实任务对象，并严格过滤：
     - 排除已提交的作业（`is_submitted_homework(t)`，作业只能提交一次）；
     - 排除平台已确认不可重做的已完成任务（`status == "done" and redo_unavailable`）；
     - 排除已达标的高分已完成任务（`status == "done" and not _is_redo_candidate(t, threshold)`，**严守防误重做护栏**）；
     - 其余分为两类：
       - **低分已完成任务**（`_is_redo_candidate(t, threshold)`）：自动标记 `task["redo_requested"] = True`，触发 `AISolver` 的低分重做流程；
       - **跳过 / 未完成 / 失败任务**（`status != "done"`）：清除残留的 `redo_requested` 后直接执行。
   - 若过滤后为空，返回明确提示 `{"ok": False, "error": "没有可重做的任务（已达标、平台限制重做或作业已提交）。"}`；
   - 否则写入内部专用目标列表 `self._explicit_run_ids`（**不污染主列表的 `self._selected`**！），以 `action = "run"` 启动新的一轮 `RunRecord`（`actionName = action_label`，即 `重做处理`），复用全部现有 `AISolver.process_selected_tabs` / `_run_homework` / SSO 检查 / 补查成绩链路！
   - `finally` 里清空 `self._explicit_run_ids`。
2. **`start_rescore_for_ids(task_ids)`**（供「任务处理」页一键查分调用）：
   - 仅做**只读查分**（`action = "rescore"`），接受显式任务 ID 列表，不依赖也不改动 `self._selected`（彻底绕开主列表高分/无分已完成任务不能勾选的限制，且 **100% 保持 `test_redo_selection.py` 护栏不被破坏**）；
   - 过滤只保留当前仍在 `self._tasks` 中且可查分的任务（非不计分的课程任务，或已提交的作业），写入 `self._explicit_rescore_ids` 并复用 `_run_operation("rescore")`；
   - 查分完成后，因为 `snapshot()` 实时回填 `scoreAfter`，所有历史轮次里该任务的分数都会同步刷新！

---

## 4. 「运行日志」按轮次折叠详细设计

### 4.1 后端轮次隔离、防串味与防裁剪（`run_history.py` + `workbench_controller.py` + `log_sections.py`）

1. **每条日志绑定 `runId`**：
   - `runId = 0`：启动、环境检查、登录、浏览器重启、空闲期日志（在折叠列表底部归为一个固定分组：`启动与登录 · 会话基础`）；
   - `runId >= 1`：每次操作（批量处理、重做处理、处理当前页、重新查分、扫描）独立递增，执行期间所有日志（含 `print()` 经 `gui_log_queue` 异步进入的日志、本轮触发的 SSO 重登日志、异常诊断报告）全部打上本轮 `runId`。
2. **队列排空防跨轮串味（关键工程细节！）**：
   - `WorkbenchController` 新增 `_flush_log_queue()`：非阻塞排空 `gui_log_queue` 并调用 `_drain_captured_exceptions()`；
   - **新轮次开始前**（修改 `_active_log_run_id` 之前）先调 `_flush_log_queue()`，把上一轮末尾遗留在队列中的消息按旧 `runId` 落账，再切新 `runId`；
   - **本轮结束结算前**再调一次 `_flush_log_queue()`，确保本轮所有打印与异常堆栈都精准计入本轮 `errorCount` / `warningCount` / `logCount`。
3. **按 `(runId, section)` 分桶保留 500 条（第 2 轮绝不冲掉第 1 轮报错！）**：
   - `_append_log` 裁剪从「按全局 `section` 留 500 条」升级为「按 `(runId, section)` 桶各留 `MAX_LOGS_PER_SECTION = 500` 条」；
   - 整个会话最多保留 `MAX_LOG_RUNS = 20` 个操作轮次（不含 `runId = 0`）；超限时**优先淘汰最早的无错误轮次**，尽量保护报错轮次不被顶掉；
   - **兼容现有单测**：单测直接调 `_add_log` 505 次不走 `start_action` 时，全部落在 `(0, section)` 桶，仍精确保留 500 条，与 `test_each_section_keeps_its_own_history` / `test_500_entry_trim_keeps_model_in_sync_with_controller` 完全一致。
4. **异常诊断报告（`incidents`）严格绑定 `runId`**：
   - `_record_incident` 生成的每份报告和摘要行都记录 `"runId": current_run_id`；
   - **严禁跨轮合并**：`INCIDENT_MERGE_SECONDS`（10 秒合并窗口）必须要求 `incident.get("runId") == current_run_id`——第 1 轮报错后 2 秒内开第 2 轮再报错，会生成两份独立诊断报告；
   - **报告上下文隔离**：`_render_incident` 取「异常前 30 条 + 后 10 条」只取同一 `runId` 内的日志，不混入上一轮现场。
5. **复制与 AI 排查包支持单轮作用域（`log_sections.py`）**：
   - 所有现有纯函数保持原签名与未传 `run` 时的逐字输出不变，新增可选关键字参数 `run=None`：
     - `format_section_copy(..., run=None)`：头部追加 `| 轮次：{run['title']}`；
     - `format_timeline_copy(..., run=None)`：标题写明该轮次与起止时间；
     - `format_ai_diagnostic_bundle(..., run=None)`：顶部追加「日志范围：本轮标题 + 起止时间 + 状态」，且当 `run.get("tasks")` 非空时新增 `## 本轮任务清单` 小节，让 AI 排查单轮报错时直接掌握本轮任务清单与结果；
     - `format_entry_context(entries, target_id, ...)`：当目标日志 `runId > 0` 时，上下文窗口默认限定在同一 `runId` 内，不越界串到另一轮。

### 4.2 「运行日志」页手风琴折叠架构（`Main.qml` + 新建 `LogRunHeaderRow.qml`）

为完美落实用户的「**未点击时折叠只显示轮次表格行，点击后展开显示该轮日志**」，同时 **100% 保留** 现有 `LogView`（框选、自动滚屏、行尾复制、右键菜单）和 `LogTextPane`（自由划词）的无冲突滚动体验，以及 **零破坏** 960px 第一行工具栏和所有既有 QML 单测，采用**三段式单展开手风琴架构**：

1. **何时启用轮次折叠表格**：
   - 当 `logRunItems.length === 0`（刚启动、尚未跑过任何操作轮次，或运行既有 QML 离屏单测只直接 `_add_log` 时）：
     - 自动退化为直接显示原有的 `LogView` / `LogTextPane`（`expandedLogRunId === 0`），**确保 `tests/test_log_selection_qml.py` 全部 10+ 项既有测试零改动通过**！
   - 当至少产生过 1 个操作轮次（`logRunItems.length > 0`）：
     - 日志卡片内展示按时间倒序排列的**轮次折叠表格**（如 `#2 · 20:20 · 批量处理…`、`#1 · 20:10 · 批量处理…`、底部若 `runId=0` 有日志则附带 `启动与登录 · 会话基础`）：
     - **用户未点击展开时（`expandedLogRunId === -1`，默认折叠状态）**：
       - 所有轮次全部折叠，整齐呈现为一张表格，每行 48px，显示：
         - 折叠箭头 `▸` + 轮次名称与时间；
         - 统计徽章：总条数、提醒数（黄标）、**错误数（醒目红底红字，如 `2 错误`）**、诊断报告数；
         - 行尾一键操作按钮（无需展开即可点用！）：
           - **`复制日志`**（`objectName: "copyRunLogs_" + run.id`：一键复制该轮当前分区或全部分区时间线，绝不混入其他轮次！）
           - **`AI 排查包`**（`objectName: "copyRunAi_" + run.id`：当本轮有错误时高亮提示，一键复制只含该轮日志 + 该轮诊断报告 + 该轮任务清单的 AI 排查包！）
     - **用户点击某轮表格行后（`expandedLogRunId = run.id`，再点同一行则折叠回 `-1`）**：
       - 页面呈三段式 `ColumnLayout`：
         - **上段**：排在当前展开轮次之前的折叠轮次行（各 48px）；
         - **中段（就地展开区，`Layout.fillHeight: true`）**：当前展开轮次的高亮表头（箭头变为 `▾`）+ 正下方直接承载**唯一一个** `LogView`（`allActivity`）与 `LogTextPane`（`logTextPane`），自动过滤只显示该轮（`activeLogRunId = expandedLogRunId`）的日志！
         - **下段**：排在当前展开轮次之后的折叠轮次行（各 48px）。
       - 当展开轮次时，**顶部第一行原有的 5 个分区胶囊与分裂复制按钮自动联动到当前展开的轮次**：
         - 5 个分区计数自动更新为**仅本轮**的条数（例如第 1 轮：`任务信息 42`、`提醒与成功 3`、`异常与后续处理 2`）；
         - 切列表/文本模式、框选、行尾单行复制、右键上下文、分裂复制按钮全部只针对**本轮**；
         - ▾ 下拉菜单里文案自动显示本轮编号（如 `一键复制本轮 AI 排查包（#1）`），并保留 `复制全部轮次（总时间线）` 兜底选项；
       - 当全部折叠（`expandedLogRunId === -1`）时：
         - 顶部 5 个分区计数统计全部轮次；顶部分裂复制按钮复制全部轮次，每一轮行尾按钮复制对应的单独一轮；
       - **轮次行过多时的防挤占保护**：上段与下段折叠行各自放到带 `ScrollBar` 的限高容器（例如单侧最多占 144px，即约 3 行高，超过可独立滚动），保证中间展开的日志区永远有充裕的可视高度（在 640px 最小窗高下也至少留出 280px+ 给日志列表）。
2. **「开始处理」时的自动跳转配合**：
   - 用户在「课程任务」或「任务处理」页点击开始处理时，`startProcessing(action)` 切到「运行日志」页并自动展开**当前正在运行的这一轮**（方便实时看进度）；
   - 当任务结束切回或用户手动点进「运行日志」页查看历史时，可以随时点击折叠回总表视图，或点击第 1 轮（带红标 `2 错误`）就地展开/一键复制第 1 轮排查包！
   - 另：如果用户希望切到运行日志时**始终先看到折叠总表**，只需点击当前展开轮次的表头即可折叠；并且在顶部提供 `全部折叠` 按钮（当有展开项时显示在展开区右上角，一点收起回到总表）。

---

## 5. 文件改动清单与代码体量预算评估

对照 `python scripts/size_report.py` 当前基线：

| 文件 | 当前行数 | 上限 | 余量 | 预计增量 | 职责说明 |
| --- | ---: | ---: | ---: | ---: | --- |
| `unipus_helper/run_history.py`（**新建**） | 0 | 1000 | 1000 | ~260 行 | `RunRecord` 构造与命名、稳定 `taskKey` 匹配、实时分数与可重做/可查分状态回填、`(runId, section)` 分桶裁剪与轮次淘汰、按轮次过滤 logs/incidents |
| `unipus_helper/log_sections.py` | 429 | 1000 | 571 | ~45 行 | 各 `format_*` 函数增加可选 `run=None` 头部与 AI 排查包「本轮任务清单」小节；同轮上下文隔离 |
| `unipus_helper/workbench_controller.py` | 1222 | 1322 | 100 | ~85 行 | 接入 `run_history`、`_flush_log_queue`、`start_run_for_ids`、`start_rescore_for_ids`、各任务回调登记结果、`incidents` 绑定 `runId`、`snapshot()` 输出 `logRuns`/`taskRuns`/`runSummarySeq`（控制在 1322 预算内；新辅助抽短方法，`_run_operation` 不超 150 行） |
| `unipus_helper/native_ui.py` | 978 | 1000 | **22** | ~75 行 | `NativeBridge` 新增 `activeLogRunId`/`taskRuns`/`logRuns`/`unreadRunCount` 属性与 `chooseLogRun`/`copyRunLogs`/`copyRunAiBundle`/`redoRunTasks`/`rescoreRunTasks`/`markRunsRead` slots、`runFinished` 信号与托盘通知连接。**总行数预计 ~1053 行（超 1000 默认上限）** |
| `unipus_helper/system_tray.py` | 92 | 1000 | 908 | ~35 行 | 新增 `notify_run_finished` 与 `messageClicked` 回调 |
| `unipus_helper/qml/TaskHistoryView.qml`（**新建**） | 0 | — | — | ~260 行 | 左侧「任务处理」分区主界面：轮次折叠表格 + 展开任务点明细 + 单行/批量低分与跳过重做 + 本轮查分 + 跳转本轮日志（独立组件，零全局依赖） |
| `unipus_helper/qml/LogRunRow.qml`（**新建**） | 0 | — | — | ~115 行 | 运行日志折叠轮次表格行（含 `▸/▾`、命名与时间、条数/错误红标、行尾一键「复制日志」「AI 排查包」按钮，独立组件，零全局依赖） |
| `unipus_helper/qml/Main.qml` | 684 | — | — | ~130 行 | 导航栏加「任务处理」（`currentPage = 3`）、接入 `TaskHistoryView`、运行日志三段式手风琴承载 `LogRunRow` + `LogView`/`LogTextPane`、顶部完成摘要快捷跳转 |
| `unipus_helper/qml/LogView.qml` | 400 | — | — | ~5 行 | 增加 `runKey` 属性并在 `onRunKeyChanged` 时 `clearSelection()` |
| `unipus_helper/qml/LogTextPane.qml` | 123 | — | — | ~5 行 | 增加 `runKey` 属性并在 `onRunKeyChanged` 时取消选区并 `syncText(true)` |

> **体量预算处理提醒（按 `AGENTS.md` 规定）**：
> - `unipus_helper/native_ui.py` 当前余量仅 22 行，实施后预计到 ~1053 行。按 `AGENTS.md` 规范，不在同一个业务提交里顺手拆分它，而是在同提交里把它登记进 `scripts/size_budget.json`（上限按当前行数 + 100，写明 `reason`：新增「任务处理」轮次视图桥接、轮次级重做/查分与按轮次日志复制接口），并在交付时汇报 `python scripts/size_report.py` 指标。
> - `workbench_controller.py` 如因细节处理微超 1322 行，同样按 `AGENTS.md` 调整预算并说明；`_run_operation` 必须拆短辅助函数（如 `_begin_run` / `_finish_run` / `_record_run_task`），严控在 150 行以下。

---

## 6. 现有单测避坑清单（Claude 实施前必看）

1. **页面编号严禁改旧值**：`Main.qml` 中 `0=课程任务`、`1=运行日志`、`2=账号管理` 被 `tests/test_log_selection_qml.py` 和 `tests/test_system_tray.py` 直接设置，新增的「任务处理」页必须使用 **`currentPage = 3`**。
2. **`tests/test_redo_selection.py` 的 `object.__new__(WorkbenchController)` 极简构造**：
   - `controller_with_tasks()` 跳过 `__init__` 直接调 `snapshot()` / `_run_operation("scan")`。
   - **要求**：`WorkbenchController` 里读写所有新字段（`_log_runs`, `_current_run`, `_active_log_run_id`, `_run_summary_seq`, `_explicit_run_ids`, `_explicit_rescore_ids`）必须全部用 `getattr(self, ..., default)` 或 `self.__dict__.setdefault(...)`！
3. **`tests/test_redo_selection.py` 的勾选安全护栏**：
   - 禁止放宽 `set_selection` / `toggle_selection` / `select_tasks("all")` 去允许勾选普通高分已完成任务。
   - 「任务处理」页的查分与重做走专属入口 `start_rescore_for_ids` 和 `start_run_for_ids`（内部使用 `_explicit_*_ids`，不修改 `self._selected`），高分已完成任务绝不允许经 `start_run_for_ids` 重做。
4. **`tests/test_system_tray.py` 的极简桩 `SelectionController`**：
   - 仅实现了 `snapshot()` 和 `select_tasks()`。`NativeBridge` 必须通过 `state.get("logRuns", [])`、`state.get("taskRuns", [])` 读取数据，调用新控制器方法前先用 `hasattr` 校验。
5. **`tests/test_log_sections.py` 向后兼容**：
   - 所有 `format_*` 函数未传 `run` 时输出逐字不变；
   - 不走 `start_action` 直接 `_add_log` 505 次落在 `(0, section)` 桶，精确保持 500 条。
6. **`tests/test_log_selection_qml.py` 100% 兼容关键点**：
   - 该测试直接调用 `controller._add_log(...)` 60 次（没有产生任何操作轮次，`logRuns == []`），并在 `960 / 1100 / 1150 / 1280 / 1800` 五种宽度下校验工具栏 `logToolsTier` 与 `logViewModeToggle` 显隐、以及 `allActivity` 的框选/右键/文本模式。
   - **要求**：
     - 不在 `Main.qml` 第一行日志工具栏里塞任何新控件（`logToolsTier` 计算原样保留）；
     - `logRuns.length === 0` 时直接展示原 `allActivity` / `logTextPane`（隐藏折叠头），`test_log_selection_qml.py` 全部用例零修改通过！
7. **`tests/test_qml_smoke.py` 单文件编译护栏**：
   - `TaskHistoryView.qml` 和 `LogRunRow.qml` 不得直接访问 `window`、`workbench`、`taskModel`、`logModel`，只能用 `property` 和 `signal`。
8. **`tests/test_rescore.py` 直接调用 `_run_operation('rescore')`**：
   - `_begin_run` 必须在 `_run_operation` 入口具备幂等兜底，避免跳过 `start_action` 时缺少当前轮次记录。
9. **换行符规范（`AGENTS.md`）**：全部新增/修改文件保持 UTF-8 + LF。

---

## 7. 新增回归测试清单

建议新增 **`tests/test_task_runs_and_log_accordion.py`**，覆盖逻辑层、控制器层、桥接层与离屏 QML 交互：

1. **轮次命名与跨重扫定位测试（`run_history.py`）**：
   - 单单元、跨单元、单任务、仅作业、重做处理、重新查分、处理当前页、扫描分别生成符合规则的轮次标题；
   - 重新扫描导致 `taskId` 变化后，仍能通过 `taskKey` 正确回填最新分数并定位目标任务；
   - 切换课程/账号导致任务不再存在于当前列表时，`inCurrentTasks = False`、`canRedo = False`、`canRescore = False`，不会误匹配。
2. **日志轮次隔离、队列排空与诊断报告防合并测试**：
   - 第 1 轮报错生成诊断报告 #1，1 秒内立刻开启第 2 轮再报错：生成两份独立报告、不合并，且第 2 轮报告上下文不含第 1 轮日志；
   - 第 2 轮写入 550 条 `task_info` 日志时，第 1 轮的所有日志与报错 0 丢失；
   - 第 1 轮结束前 `gui_log_queue` 残留消息在开启第 2 轮前被排空并正确归入第 1 轮，不串味；
   - 超过 `MAX_LOG_RUNS`（20 轮）时优先淘汰最早的无错误轮次，保留含错轮次；
   - 指定第 1 轮复制本区日志 / 时间线 / AI 排查包，结果绝对不含第 2 轮日志，且 AI 排查包附带第 1 轮的「本轮任务清单」。
3. **「任务处理」页低分/跳过重做与查分接口测试**：
   - 一轮混合任务（新完成高分、低分可重做、低分平台不可重做、跳过、作业待手动提交、中断未处理）：
     - `start_run_for_ids` 重做低分项时自动设置 `redo_requested = True` 并生成标题为 `重做处理` 的新一轮；
     - `start_run_for_ids` 拒绝重做高分已完成任务、平台限制重做任务和已提交作业，且**不改动**主列表 `self._selected`；
     - `start_rescore_for_ids` 可对本轮「已完成但暂无分数」和「已完成高分」任务正常只读查分，查完后该历史轮次内的 `scoreAfter` 实时刷新。
4. **系统托盘完成通知测试**：
   - 窗口隐藏或非激活时，`notify_run_finished` 触发 `showMessage` 并含统计与前几项任务名；窗口激活在前台时不重复弹系统通知；触发 `messageClicked` 唤起主窗并回调跳转到「任务处理」页展开本轮。
5. **离屏 QML 交互测试**：
   - 导航栏出现「任务处理」（`taskRunsPage`），点击切换 `currentPage === 3`；
   - 「任务处理」页默认所有轮次处于折叠状态（任务点明细不可见），点击某轮表格行后展开显示具体任务点，再次点击折叠；点击「重做低分任务」与单行「重做」/「查分」正确触发桥接槽；点击「查看本轮日志」自动跳到「运行日志」页并展开对应轮次；
   - 「运行日志」页在存在多轮（第 1 轮报错 + 第 2 轮正常）时：
     - 默认折叠态只显示两轮表格行，第 1 轮显示错误红标；不展开直接点击第 1 轮行尾「AI 排查包」，剪贴板内容仅含第 1 轮报错与诊断报告、不含第 2 轮文字；
     - 点击第 1 轮行就地展开，`allActivity` 只显示第 1 轮日志、5 个分区计数只统计第 1 轮、切换文本模式只显示第 1 轮纯文本；再次点击第 1 轮行折叠收起；
     - `960 / 1280 / 1800` 三种宽度下「任务处理」页与「运行日志」页均无溢出且零 QML 警告。

---

## 8. 交付与验证清单（供 Claude 执行）

1. 先跑 `git status` 确认不触碰工作区已有的 `solver/` 等未提交改动；
2. 按本方案实施代码修改（新增 `run_history.py`、`TaskHistoryView.qml`、`LogRunRow.qml` 及控制器/桥接/托盘/日志联动）；
3. 运行定向测试：`test_task_runs_and_log_accordion`、`test_log_sections`、`test_log_selection_qml`、`test_system_tray`、`test_redo_selection`、`test_rescore`、`test_homework`、`test_qml_smoke`、`test_code_size_budget`；
4. 运行全量单元测试（设 `UNIPUS_TEST_CHROMEDRIVER`）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`；
5. 执行至少一次反证验证（例如去掉跨轮诊断报告隔离判断或放宽重做高分保护，确认对应单测立刻失败，恢复后通过）；
6. 运行 `python scripts/size_report.py`，若 `native_ui.py`（或 `workbench_controller.py`）超默认上限，按 `AGENTS.md` 在 `scripts/size_budget.json` 登记并向用户汇报；
7. 按 `docs/handoff/README.md` 新增本次工作记录并更新状态快照与索引；
8. 按 `docs/handoff/README.md` 重新打包 `UnipusAI-Helper-Redo-FastStartup`（保留 `config.json`）并运行 `--smoke-test` 自检。
