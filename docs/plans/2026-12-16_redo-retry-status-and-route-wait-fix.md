# 2026-12-16 低分重做二次重试误标「无法重做 / 已保留原成绩」与旧版播放器根路由卡顿修复方案

- **日期**：2026-12-16
- **撰写人**：Gemini（日志排查与方案）→ 交由 Claude 实施、测试、更新 handoff 与重新打包
- **基线日志**：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-16_14-43-06.log`（及历史对照日志 `logs\dist-backup\FastStartup-logs-20261214-*\ucampus_2026-12-14_*.log`）
- **用户配置基线**：`dist\UnipusAI-Helper-Redo-FastStartup\config.json`（`score_threshold = 90.0`，`study_pacing_enabled = true`，`typing_speed_cpm = 180`）
- **排查对象**：本轮批量处理中的 2 项写作任务在「任务处理」页均显示 **`无法重做` + `重做入口未确认，已保留原成绩`**，但分数徽章却同时显示 **`19 → 70 分`** 与 **`46 → 76 分`**，右侧仍亮着 **`重做低分`** 按钮：
  1. `Unit 2 / Career skills / Writing task`（原 19 分 → 新 70 分）
  2. `Unit 3 / Career skills / Writing task`（原 46 分 → 中间 78 分 → 新 76 分）

---

## 一、现象与时间线

**核心结论先行：这两项任务其实都已经重做成功并真实提分了**（Unit 2 从 19 提至 70 分；Unit 3 从 46 提至 78 再覆写为 76 分）。界面之所以显示「无法重做 / 重做入口未确认，已保留原成绩」，是因为 **得分低于 `score_threshold = 90.0` 触发了同轮次自动复重做**，在后续自动复重做时遇到旧版播放器停在根路由未跳转 `/courseware/...` 导致 8 秒超时，随后代码又把已成功的 `'done'` 覆写成了 `'redo_unconfirmed'` 并套用了错误的 UI 文案。

### 1.1 精确执行时间线（`ucampus_2026-12-16_14-43-06.log`）

| 任务 | 轮次内尝试 | 时间段 | 日志行号 | 实际发生的过程与结果 |
| --- | --- | --- | --- | --- |
| **Unit 2 / Writing task**（原有 19 分） | **第 1 次重做** | `14:47:18`–`14:54:42` | L727–L831 | 4 秒进入页面 → `direct_editable` 直接放行 → AI 写作 173 词 → 提交完成 → **播放器返回 70 分**（`19 → 70` 已落库） |
| Unit 2 / Writing task | **自动复重做第 2/3 次**（因 `70 < 90`） | `14:54:42`–`14:54:58` | L831–L855 | 立刻 `driver.get(course_home_url)` 重进目录并点击任务 → 3s 固定等待 + 8s 重做入口轮询（共 ~11s）→ **URL 仍停在 `#/course-v2:.../` 根路由（无 `/courseware/...`）**，仅见顶栏 2 个控件 → 报 `redo_unconfirmed` |
| **Unit 3 / Writing task**（原有 46 分） | **第 1 次重做** | `14:54:59`–`15:03:39` | L858–L967 | 4 秒进入页面 → `direct_editable` 直接放行 → AI 写作 203 词 → 提交完成 → **播放器返回 78 分**（`46 → 78`） |
| Unit 3 / Writing task | **自动复重做第 2/3 次**（因 `78 < 90`） | `15:03:39`–`15:11:25` | L967–L1081 | 4 秒重进页面 → `direct_editable` 直接放行 → AI 写作 210 词 → 提交完成 → **播放器返回 76 分**（反而比 78 降 2 分） |
| Unit 3 / Writing task | **自动复重做第 3/3 次**（因 `76 < 90`） | `15:11:25`–`15:11:39` | L1081–L1105 | 立刻重进目录点击任务 → 3s + 8s 后 **URL 同样停在 `#/course-v2:.../` 根路由（无 `/courseware/...`）** → 报 `redo_unconfirmed` |
| 后续任务对照 | `Unit 4 · Lead-in` 等 | `15:11:40` 起 | L1108–L1794 | 紧接在 `15:11:39` 失败 1 秒后打开 Unit 4 / Unit 5 任务全部在 4 秒内正常加载完成 |

### 1.2 关键 URL 与控件对照（实锤页面未进 `/courseware/...` 子路由）

- **历史正常加载完成态**（`ucampus_2026-12-14_14-01-01.log:1064`、`ucampus_2026-12-14_19-10-27.log:1761`）：
  ```text
  url=.../_explorationpc_default/pc.html?cid=1862698299552702464&...&courseResourceId=20001421420#/course-v2:7638a0e510125b4+ydylgjkwhswjjkc_2+20240704/courseware/73f18100c002750/747f5a40a00223c/747f5a40b04223c/747f5a40b05223c
  iframe=1
  可见控件 5 个：a.ant-breadcrumb-link | span.anticon.anticon-list.pc-slider-triggerButton:"list" | a.course-page-tip-detail:"作答详情" | div.course-page-buttons:"提 交" | a.btn:"提 交"
  ```
- **本次两次自动复重做失败态**（`ucampus_2026-12-16_14-43-06.log:843, 1093`）：
  ```text
  url=.../_explorationpc_default/pc.html?cid=1862698299552702464&...&courseResourceId=20001421420#/course-v2:7638a0e510125b4+ydylgjkwhswjjkc_2+20240704/
  iframe=1
  可见控件 2 个：a.ant-breadcrumb-link:"“一带一路”国家跨文化商务交际教程（第二版）" | span.anticon.anticon-list.pc-slider-triggerButton:"list"
  direct=submit:False/editable:0/video:0/shell:True/tip:False
  ```

**关键判读**：
1. `iframe=1` 在正常加载态也恒为 `1`（播放器自带辅助 iframe），并非题目藏在 iframe 里。
2. `shell:True` 是因为外层壳 `.layout-container` / `.layoutBody-container` 在根路由即已挂载，不代表题页内容已渲染。
3. query 参数完全是课程级的（不含具体任务 ID），具体任务完全靠 `#/course-v2:.../courseware/<4段ID>` 路由决定。停在 `#/course-v2:.../` 意味着**前端 SPA 尚未跳转进入具体任务页（加载慢超过 11 秒，或刚提交完立刻重进同一任务时路由重定向丢失/卡死在根壳）**，而不是平台限制了写作题重做。

---

## 二、根因与代码位置

排查定位出 **3 处确定性代码问题**：

### 根因 1：后续自动复重做失败时，覆写了已成功的 `status = 'done'`，导致统计与 UI 错报「已保留原成绩」

- **代码位置**：
  - `unipus_helper/solver/task_flow.py` `TaskFlowMixin.process_selected_tabs`（L141–L263）
  - `unipus_helper/workbench_controller.py` `WorkbenchController._task_done`（L1063–L1096）、`_task_skip_finished`（L1119–L1134）
- **问题链**：
  1. 本轮第 1 次（或第 1~2 次）作答已经 `status == 'done'` 且刷新了成绩（`19 → 70`、`46 → 78 → 76`）。
  2. 进入 `while score is not None and self._score_is_abnormal(score) and retries < 3:` 后，第 2/3 次或第 3/3 次返回 `retry_status = 'redo_unconfirmed'`。
  3. L185 与 L204 执行 `status = retry_status`，把已经成功的 `'done'` 覆盖为 `'redo_unconfirmed'`，同时 L206 又把 `tab['score']` 更新为新分数 `70` / `76`。
  4. 结果跳过 `if status == 'done':`（L210），转入 `elif status in ('redo_unavailable', 'redo_unconfirmed'):`（L247）：
     - 把本次已成功重做的任务错计入 `already_completed_count += 1`（而非 `redone_completed_count += 1`）；
     - 回调 `on_task_skip_finished(tab)` → `_task_skip_finished` 写死 `"skip_finished"` + `detail="重做入口未确认，已保留原成绩"`，与旁边显示的 `19 → 70 分` / `46 → 76 分` 直接矛盾。
  5. 顺带在 `_task_done`（`workbench_controller.py:1068-1073`）里还存在一个计数小坑：`if task.get("_batch_initially_completed"):` 后面不是 `elif`，导致重做完成的任务同时给 `_redone_completed` 和 `_newly_completed`（或 `_already_completed`）各加了 1。

### 根因 2：`run_history.py` 把 `redo_unconfirmed` 与 `redo_unavailable` 混成同一个徽章文案「无法重做」

- **代码位置**：`unipus_helper/run_history.py` `OUTCOME_LABELS`（L35）、`record_task_outcome`（L167–L173）、`_hydrate_task_item`（L253–L317）
- **问题**：
  - `OUTCOME_LABELS["skip_finished"] = "无法重做"`。
  - 当任务因 `redo_unconfirmed=True`（但 `redo_unavailable=False`）走 `skip_finished` 时，`_hydrate_task_item` 允许再次重试（`canRedo = True`），右侧渲染可点击的 **`重做低分`** 按钮，而左侧徽章却写着 **`无法重做`**，用户必然困惑。

### 根因 3：旧版播放器停在 `#/course-v2:.../` 根路由时无延迟宽限、无重进恢复，且诊断缺少 `readyState` / `spinning` / `bodyHead`

- **代码位置**：`unipus_helper/solver/task_flow.py` `REDO_ENTRY_JS`（L377–L435）、`_report_redo_entry_unconfirmed`（L551–L577）、`_wait_completed_task_redo_entry`（L579–L619）、`_process_selected_tab`（L868–L945）
- **问题**：
  1. 低分自动重试在 `提交按钮已消失，提交完成` 后 0 秒立刻 `driver.get(course_home_url)` 重进同一任务，没有给播放器留短暂的提交后状态同步缓冲。
  2. 点击目录进入 `_explorationpc_default/pc.html` 后，只等固定 3 秒 + `REDO_ENTRY_WAIT_SECONDS = 8.0` 秒。一旦 SPA 停留在课程根路由 `#/course-v2:.../`（尚未跳转到 `/courseware/...`），8 秒一到即放弃。
  3. 即使想靠 `driver.refresh()` 恢复也无效，因为当前 URL `#/course-v2:.../` 根本不含任务路由 `/courseware/<id>`，只能回到 `course_home_url` 重新点击一次目录项。
  4. `_report_redo_entry_unconfirmed` 没采集 `readyState`、`spinning`（`.ant-spin-spinning` / `[aria-busy="true"]`）和页面正文前 120 字，若后续再次复现无法一眼分辨「仍在转圈加载」还是「平台弹了无按钮错误提示」。

### 附带观察（仅记录，不混入本次修复）

1. **写作题 `score_threshold = 90.0` 偏高**：U 校园 iCorrect 英语写作智能批改在 70–85 分区间很常见，阈值设 90 几乎必触发 3 次连刷，且存在波动降分风险（如 Unit 3 `78 → 76`）。可在回复中提醒用户酌情将阈值调到 80 或手动确认写作题得分，不改默认配置语义。
2. **写作题逐字输入耗时 6–7 分钟后回读为空再走 JS 同步**：3 次写作题均出现 `逐字输入后回读不一致: 当前长度=0, 期望长度=1022~1240 ... 输入框为空` → `长文本输入未匹配，重试 JS 同步值` 成功写入。这说明该编辑器在 `send_keys` 逐字输入时未正确写入底层值（耗时 6–7 分钟白等），属于独立的输入执行器优化议题，本次不混改 `executor/text.py`。

---

## 三、详细修复方案

本次修改涉及 3 个生产文件（`unipus_helper/solver/task_flow.py`、`unipus_helper/workbench_controller.py`、`unipus_helper/run_history.py`），**无需修改 QML 布局**，零破坏既有对外接口与主列表安全护栏。

> **代码体量预算提醒**：`unipus_helper/solver/task_flow.py` 当前已 **997 行**（默认文件上限 `1000` 行，尚未登记在 `scripts/size_budget.json`）；`TaskFlowMixin.process_selected_tabs` 当前在 `scripts/size_budget.json` 上限为 `333` 行（原 303 行）。请按 `AGENTS.md` 规则：
> - 新增的辅助函数尽量精简，避免让 `process_selected_tabs` 超过 `333` 行；
> - 若 `task_flow.py` 超过 1000 行，在同一个提交里将其登记进 `scripts/size_budget.json`（上限取新行数 + 100，写明 `reason`），并在交付报告中附 `python scripts/size_report.py` 的近期修改次数。

### 3.1 修复「已成功提交后的自动复重做失败」状态覆写（`task_flow.py` + `workbench_controller.py`）

1. **`unipus_helper/solver/task_flow.py` — `process_selected_tabs`（L141–L263）**：
   - 当首轮（`status == 'done'`）已经成功完成并读到低分、进入 `while ... retries < 3:` 自动重试循环后，若某次后续重试返回 `retry_status in ('redo_unavailable', 'redo_unconfirmed')`：
     - **保留 `status = 'done'`**（不再执行 `status = retry_status` 覆写！）；
     - 注意：`retry_status == 'auth_failed'` 仍保持原逻辑（置 `status = 'auth_failed'`、`auth_failed = True`、中断批次）；
     - 新增一个局部变量（如 `retry_redo_stop = None`），当 `retry_status in ('redo_unavailable', 'redo_unconfirmed')` 时记录 `retry_redo_stop = retry_status`，保留当前已拿到的最新 `score`。
   - 在 `if status == 'done':` 分支（L210–L237）：
     - 正常累加 `redone_completed_count`（若 `was_completed`）或 `done_count`（否则）；
     - 正常 `confirm_task_score(tab, score, 'player')` 与 `tab['session_score'] = score`；
     - 根据 `retry_redo_stop` 精确设置重做标记和状态文案（**不要**用无条件 `pop` 抹掉 `retry_redo_stop` 带来的标记）：
       - `retry_redo_stop == 'redo_unavailable'`：`tab['redo_unavailable'] = True`、`tab.pop('redo_unconfirmed', None)`、`tab['status_text'] = '已完成（低分，平台限制再次重做）'`、`tab['_retry_stop_reason'] = 'redo_unavailable'`；
       - `retry_redo_stop == 'redo_unconfirmed'`：`tab['redo_unconfirmed'] = True`、`tab.pop('redo_unavailable', None)`、`tab['status_text'] = '已完成（低分，再次重做入口未确认）'`、`tab['_retry_stop_reason'] = 'redo_unconfirmed'`；
       - 否则保持原有逻辑：`tab['status_text'] = '已完成（低分，重做未确认）' if retry_failed else '已完成'`，清除 `redo_unavailable` / `redo_unconfirmed` / `_retry_stop_reason`。
     - 依然调用 `on_task_done(tab)`（**不走** `on_task_skip_finished`）。
   - **首轮直接未确认/不可重做（`status` 一开始就不是 `'done'`）保持 100% 原逻辑**：依然走 L247 `elif status in ('redo_unavailable', 'redo_unconfirmed'):`，调用 `on_task_skip_finished(tab)`，不破坏任何既有测试与安全护栏。
   - 另在 `while ... retries < 3:` 重试循环开始 `AISolver._run_tracked_tab` 前加短暂提交后稳定等待：
     - 新增类常量 `LOW_SCORE_RETRY_SETTLE_SECONDS = 1.5`（单测可按需置 0；`if self.LOW_SCORE_RETRY_SETTLE_SECONDS > 0 and self.stop_requested.wait(self.LOW_SCORE_RETRY_SETTLE_SECONDS): break`），避免提交按钮刚消失就 0 秒跳转目录。

2. **`unipus_helper/workbench_controller.py` — `_task_done`（L1063–L1096）**：
   - 修复 L1068–L1073 的计数条件为互斥 `if / elif / else`：
     ```python
     if task.get("_batch_initially_completed"):
         self._redone_completed += 1
     elif task.get("redo_unavailable"):
         self._already_completed += 1
     else:
         self._newly_completed += 1
     ```
     （注意检查现有单测对 `_newly_completed` / `_redone_completed` 的断言，确认 `elif` 不会影响任何单测。）
   - 读取并清理 `retry_stop = task.pop("_retry_stop_reason", "")`：
     - 若 `retry_stop == "redo_unconfirmed"`：`detail = "已完成本次作答，后续自动重做未确认入口"`；
     - 若 `retry_stop == "redo_unavailable"`：`detail = "已完成本次作答，平台限制再次重做"`；
     - 否则 `detail = ""`。
   - 对 `task.get("_batch_initially_completed")`：
     - `self._record_run_task(task, "redone", detail=detail)`；
     - 日志文案在有 `detail` 时附带最新分数与提醒（`level="warning"` 或补充一条 warning 日志，保留主完成记录为 `"redone"`）。
   - 对非 `_batch_initially_completed`（首次完成但自动重做受阻）：
     - `self._record_run_task(task, "done", detail=detail)`；
     - 同步在日志中附带 `detail`。

### 3.2 区分 `无法重做` 与 `入口未确认` 徽章文案（`run_history.py`）

- **代码位置**：`unipus_helper/run_history.py`
- **具体修改**：
  - 保留 `OUTCOME_LABELS["skip_finished"] = "无法重做"`（兼容 `redo_unavailable=True` 的既有预期）。
  - 新增纯辅助函数 `_resolve_outcome_label(outcome, *, redo_unavailable=False, redo_unconfirmed=False) -> str`：
    - 当 `outcome == "skip_finished"` 且 `not redo_unavailable` 且 `redo_unconfirmed` 时，返回 **`"入口未确认"`**；
    - 其余情况返回 `OUTCOME_LABELS.get(outcome, str(outcome))`。
  - 在 `record_task_outcome`（sync 之后）与 `_hydrate_task_item`（实时同步 `current_task` 之后）统一用 `_resolve_outcome_label` 刷新 `outcomeLabel`。
  - 效果：
    - 平台明确限制重做（`redo_unavailable=True`）：徽章显示 **`无法重做`**，右侧无重做按钮（`canRedo=False`）；
    - 首轮重做入口未确认（`redo_unconfirmed=True`）：徽章显示 **`入口未确认`**，副标题显示 `重做入口未确认，已保留原成绩`，右侧 **`重做低分`** 按钮可点，语义完全自洽；
    - 首轮已重做成功、仅二次自动重做未确认（本次故障场景）：`outcome = "redone"`，徽章显示 **`重做完成`**，分数显示 **`19 → 70 分`**，副标题显示 `已完成本次作答，后续自动重做未确认入口`，右侧 **`重做低分`** 按钮可点。

### 3.3 修复旧版播放器根路由卡顿等待、自动重进恢复与诊断补全（`task_flow.py`）

1. **补全 `REDO_ENTRY_JS` 失败诊断字段**（仅在 `if (!button)` 分支内）：
   - 新增：
     - `readyState: document.readyState || ''`
     - `spinning: Array.from(document.querySelectorAll('.ant-spin-spinning, [aria-busy="true"]')).some(visible)`
     - `bodyHead: (document.body ? (document.body.innerText || '') : '').replace(/\s+/g, ' ').trim().slice(0, 120)`
   - 注意遵循单反斜杠原始字符串规范（`/\s+/g` 不可写成 `\\s`，且绝不加 `.click(` 到 `DIRECT_REDO_READY_JS`）。

2. **增强 `_report_redo_entry_unconfirmed` 诊断输出**：
   - 保持现有日志前缀、控件格式和 `direct=...` 字段顺序完全不变（避免破坏 `test_redo_controls.py` 断言）。
   - 仅当 `diag` 中存在 `readyState` / `spinning` / `bodyHead` 时在日志末尾追加精简后缀：
     - 例如：`state=complete/spin=True body="加载中..."`（`bodyHead` 截取前 80 字，去掉换行）。

3. **识别旧版播放器根路由并提供延迟宽限 + 1 次目录重进恢复**：
   - 新增静态/类方法 `_is_explorationpc_root_route(url: str) -> bool`：
     - 当 `url` 包含 `/_explorationpc_default/` 且 fragment（`urlsplit(url).fragment`）匹配 `course-v2:`（或 `course` 课程根路径）但**不包含** `/courseware/` 时返回 `True`。
   - 在 `_wait_completed_task_redo_entry()` 中：
     - 新增类常量 `REDO_ROUTE_GRACE_SECONDS = 10.0`。
     - 当基础 `deadline`（默认 8 秒）到期、尚未延长过、**且 `self.REDO_ENTRY_WAIT_SECONDS >= 1.0`**（防止把单测里 `REDO_ENTRY_WAIT_SECONDS = 0 / 0.03` 拖慢 10 秒！），且当前 `diag` 满足 `_is_explorationpc_root_route(diag.get('url', ''))` 或 `diag.get('spinning') is True` 时：
       - 打印一行提示：`页面仍在加载课程路由/界面，延长等待 {grace:g} 秒…`；
       - 将 `deadline` 延长一次 `self.REDO_ROUTE_GRACE_SECONDS` 继续轮询。
   - 在 `_process_selected_tab()` 目录任务分支（L904–L938）中：
     - 当第一次 `self._prepare_selected_low_score_redo(tab_name)` 返回 `False`、且 `self._tab_failure_status() == 'redo_unconfirmed'`、且 `course_home_url` 非空、且 `self._is_explorationpc_root_route(last_diag_url)` 为 `True` 时：
       - 说明旧版播放器 SPA 确实卡死在了课程根路由 `#/course-v2:.../`（没进 `/courseware/...`），此时执行 **最多 1 次目录重进恢复**：
         1. 打印提示：`播放器停留在课程根路由未进入具体任务页，返回目录重新打开一次…`；
         2. `self.driver.get(course_home_url)` → `stop_requested.wait(1.5)` → 重新调 `AISolver._click_directory_task(...)` → `stop_requested.wait(3)` → `AISolver._wait_auth_redirect_settle(self)`（及必要的 SSO 检查）；
         3. 重置 `self._last_tab_outcome = ''` 后再次调用 `self._prepare_selected_low_score_redo(tab_name)`。
       - 仅恢复 1 次，避免无限循环；若第 2 次仍未确认，正常返回 `'redo_unconfirmed'` 并留下增强后的诊断日志。

> **AISolver 接线检查**：如果在 `TaskFlowMixin` 新增类方法/静态方法并在其他方法里通过 `AISolver.xxx` 调用，注意遵守 `tests/test_solver_wiring.py` 规则；直接写成 `self._is_explorationpc_root_route(...)` 或模块级纯函数 `_is_explorationpc_root_route(url)` 更简单安全，且不增加 `AISolver` 接线负担（若设为模块级纯函数，也避免了 `MagicMock(spec=AISolver)` 桩吞掉调用的问题！）。**推荐 `_is_explorationpc_root_route(url: str) -> bool` 直接做成 `task_flow.py` 模块级纯函数。**

---

## 四、现有单测避坑清单

实施前务必核对以下既有测试，确保不踩坑：

1. **`tests/test_code_size_budget.py`**：
   - `unipus_helper/solver/task_flow.py` 现为 997 行（上限 1000），几乎必然超限；务必同步在 `scripts/size_budget.json` 的 `files` 中登记它（`limit = 新行数 + 100`）并填写 `reason`。
   - `TaskFlowMixin.process_selected_tabs` 上限为 `333` 行；改动需控制行数（或在超限时按规则调高 `limit = 新行数 + 30` 并写 `reason`）。
2. **`tests/test_task_safety.py`**：
   - `test_completed_low_score_task_uses_redo_button_and_finishes_if_unavailable`（L411）：首轮即 `redo_unavailable`，断言 `completed == []`、`skipped == ['task-0']`、`tab['score_abnormal']` 为 True。
   - `test_unconfirmed_completed_redo_preserves_score_and_remains_selectable`（L435）：首轮即 `redo_unconfirmed`，断言 `tab['score'] == 20`、`tab['redo_unconfirmed']` 为 True、`tab['redo_unavailable']` 为 False、`on_task_skip_finished` 被调用且任务仍可被 `select_tasks('redo', ...)` 选中。
   - `test_low_score_retry_reads_answer_analysis_independent_of_answer_api`（L349）与 `test_low_score_retry_clears_video_preprocess_caches_so_video_replays`（L379）：测试 `process_selected_tabs` 低分自动重试，注意 `LOW_SCORE_RETRY_SETTLE_SECONDS` 在 `solver_stub()` 下 `stop_requested.wait(1.5)` 如果用的是真实 `threading.Event()` 会真实等 1.5 秒；可在 `solver_stub()` 里把 `solver.LOW_SCORE_RETRY_SETTLE_SECONDS = 0`（或让 `test_task_safety.py` 的 `solver_stub()` 设为 0），避免把单测拖慢。
3. **`tests/test_redo_controls.py`**：
   - 多处设置 `solver.REDO_ENTRY_WAIT_SECONDS = 0` / `0.02` / `0.03` / `0.05` / `0.3`，必须保证 `REDO_ENTRY_WAIT_SECONDS < 1.0` 时**绝不**触发 `REDO_ROUTE_GRACE_SECONDS = 10.0` 延迟！
   - `test_non_dict_or_not_ready_direct_check_still_times_out_with_diagnostics`（L178）与 `test_unconfirmed_diagnostics_report_video_count_after_editable`（L205）断言日志包含 `a.btn:"提 交"` 及 `direct=submit:True/editable:0/video:1/shell:True/tip:True`，新增的 `state=` / `body=` 后缀必须放在 `direct=...` 之后，且在字段缺失时不输出多余内容。
   - `test_redo_entry_script_regexes_use_single_backslashes`（L258）断言 `REDO_ENTRY_JS` 不含 `\\s` 且含 `/\s+/g`。
4. **`tests/test_task_runs_and_log_accordion.py`**：
   - `test_hydrate_matches_tasks_across_rescan_id_changes_and_blocks_missing`（L101）对 `redo_unavailable=True` 使用 `"skip_finished"`，需确保其 `outcomeLabel` 仍为 `"无法重做"`。
   - `TaskRunActionsTests` 检查 `start_run_for_ids` 和 `snapshot()` 计数；修改 `_task_done` 计数逻辑时同步确认 `test_grade_sync.py`、`test_task_runs_and_log_accordion.py` 与 `test_redo_selection.py` 全部通过。
5. **`tests/test_solver_wiring.py`**：
   - 若在 `TaskFlowMixin` 新增被 `self.xxx` 调用的方法且被 `solver_stub()` 经过，注意是否需要加入 `REAL_METHODS`；将 `_is_explorationpc_root_route` 做成模块级纯函数可彻底避免测试桩接线问题。

---

## 五、新增回归用例清单

### 5.1 `tests/test_task_safety.py`
1. **首轮重做成功提分、二次自动重试 `redo_unconfirmed` 不覆写成功状态**：
   - 模拟 `was_completed=True`、原有 `score=19`、`score_threshold=90`；
   - 第 1 次 `_process_selected_tab` 返回 `'done'`，播放器读分 `70.0`；
   - 第 2 次自动重试返回 `'redo_unconfirmed'`；
   - 断言：调用了 `on_task_done`（**未**调用 `on_task_skip_finished`），`tab['score'] == 70.0`，`tab['redo_unconfirmed'] is True`，`tab['redo_unavailable'] is False`，`tab['_retry_stop_reason'] == 'redo_unconfirmed'`；控制器 `_task_done` 记录的 run item `outcome == 'redone'`、`outcomeLabel == '重做完成'`、`scoreChangeText == '19 → 70 分'`、`detail` 含「后续自动重做未确认入口」且 `canRedo is True`。
2. **首轮重做成功提分、二次自动重试 `redo_unavailable` 保留成功并锁定不可再重做**：
   - 同上但第 2 次返回 `'redo_unavailable'`；
   - 断言：调用 `on_task_done`（未调 `on_task_skip_finished`），`tab['score'] == 70.0`，`tab['redo_unavailable'] is True`，`tab['redo_unconfirmed'] is False`；run item `outcome == 'redone'`、`canRedo is False`、`detail` 含「平台限制再次重做」。
3. **新任务首次提交成功但低分、二次自动重试 `redo_unconfirmed` 保持 `outcome == 'done'`**：
   - `was_completed=False`，第 1 次 `'done'` 得 70 分，第 2 次 `'redo_unconfirmed'`；
   - 断言：调用 `on_task_done`，`tab['score'] == 70.0`，控制器记为 `outcome == 'done'` 且 `_newly_completed == 1`、`self._already_completed == 0`。

### 5.2 `tests/test_redo_controls.py`
4. **`_is_explorationpc_root_route` 路由判定单测**：
   - 正例：`.../_explorationpc_default/pc.html?cid=1#/course-v2:abc/`、`.../_explorationpc_default/pc.html#/course-v2:abc`；
   - 反例：已带 `/courseware/...` 的完整任务 URL、`ucloud.unipus.cn` 目录页、ipublish URL、空字符串。
5. **根路由 / `spinning=True` 时 `_wait_completed_task_redo_entry` 触发一次宽限延长并成功等出 `direct_editable`**（使用短 `REDO_ENTRY_WAIT_SECONDS=1.0` + `REDO_ROUTE_GRACE_SECONDS=0.5` 或 mock `time.monotonic` 保持毫秒级执行）。
6. **`_process_selected_tab` 在停留在根路由返回 `redo_unconfirmed` 时，从 `course_home_url` 自动重进 1 次并成功恢复**；若第 2 次仍未确认，仅重进 1 次即退出（绝不死循环）。
7. **增强诊断输出测试**：
   - 离线测试：`diag` 含 `readyState`/`spinning`/`bodyHead` 时，`_report_redo_entry_unconfirmed` 在 `direct=...` 后追加 `state=.../spin=...` 与 `body="..."`；
   - 无头 Chrome 测试（`RedoControlsBrowserTests`）：页面含 `.ant-spin-spinning` 与正文提示时，`REDO_ENTRY_JS` 返回 `spinning=True` 与 `bodyHead`。

### 5.3 `tests/test_task_runs_and_log_accordion.py`
8. **`skip_finished` 徽章区分 `无法重做` 与 `入口未确认`**：
   - `redo_unavailable=True` → `outcomeLabel == "无法重做"`，`canRedo is False`；
   - `redo_unconfirmed=True, redo_unavailable=False` → `outcomeLabel == "入口未确认"`，`canRedo is True`；
   - 确认 `_task_done` 处理已重做完成任务时 `_redone_completed` 与 `_newly_completed` 不再重复计数。

---

## 六、验证与交付清单（供 Claude 执行）

1. **定向单测**（带 `UNIPUS_TEST_CHROMEDRIVER`）：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest tests.test_task_safety tests.test_redo_controls tests.test_task_runs_and_log_accordion tests.test_redo_selection tests.test_solver_wiring tests.test_code_size_budget
   ```
2. **反证验证**：
   - 临时恢复 `process_selected_tabs` 里 `status = retry_status` 覆写，确认新增回归测试立即失败；恢复修复后通过。
3. **全量单测**（含无头 Chrome）：
   ```powershell
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
4. **代码体量检查**：运行 `python scripts/size_report.py`，确保 `tests/test_code_size_budget.py` 通过并在交付中说明预算变更（如有）。
5. **更新交接文档**：按 `AGENTS.md` 新增 `docs/handoff/2026-12-16_02_<主题>.md` 并更新 `docs/handoff/README.md` 快照与索引。
6. **重新打包并自检**：保留 `dist\UnipusAI-Helper-Redo-FastStartup\config.json`，设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重新打包，运行 `--smoke-test` 确认返回码 `0`。
