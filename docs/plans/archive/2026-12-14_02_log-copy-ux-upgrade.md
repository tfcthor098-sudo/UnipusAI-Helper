# 改进方案：运行日志复制体验全面升级（套餐 ② + 4A）

- **日期**：2026-12-14
- **基线状态**：`feat/fast-startup-and-study-features` @ `d78faf3`
- **需求来源**：用户反馈当前运行日志复制功能不够完善，在对比当下主流桌面端/开发者工具日志复制模式后，明确选定 **「套餐 ② + 4A」** 组合：
  1. **分裂下拉按钮（Split Button）**：多作用域一键复制（本区 / 全部分区时间线 / 最近 N 条 / 导出文件 / 打开本地日志目录）
  2. **行级悬停微按钮（Hover Quick-Copy）+ 即时 `✓` 反馈**：单行 1 次点击完成复制，按钮就地变绿勾反馈
  3. **桌面原生右键菜单（Context Menu）**：支持复制所选 / 复制本行 / 仅复制正文 / 复制前后 ±10 条跨区上下文等
  4. **列表 / 文本模式一键切换（4A）**：支持在结构化列表与只读 `TextArea` 纯文本流间一键切换，自由划选行内任意局部文字或跨行片段
  5. **AI 排查导向「一键 AI 排查包」**：脱敏运行环境 + 任务进度 + 异常诊断报告 + 智能裁剪的跨区时间线日志，Markdown 格式化，直接粘贴给 AI 排查
- **目标读者**：Claude（按本方案实施代码修改、补齐单元测试、更新 `docs/handoff/` 并重新打包交付）

---

## 第一部分：现状审计与痛点定位

| 涉及文件 | 现状能力 | 当前不足 |
| --- | --- | --- |
| `unipus_helper/log_sections.py` | 5 个日志分区、`scrub_paths`、`format_entry_line`、`format_section_copy`、`format_selected_entries`、`build_incident_report` | 无跨分区时间线合并格式、无「仅正文」格式、无「前后上下文」提取、无面向 AI 的综合排查包生成 |
| `unipus_helper/workbench_controller.py` | `_add_log` 脱敏入队（每区保留 500 条）、`_record_incident` / `_render_incident` 自动生成异常报告 | 日志文件路径提取与运行环境/进度组装内联在 `_render_incident` 内部，未复用到通用复制接口 |
| `unipus_helper/native_ui.py` | `LogListModel` 增量更新；`NativeBridge` 提供 `copyLogs`、`copyIncident`、`copySelectedLogs` | 缺少单行复制、仅正文复制、上下文复制、全部时间线/最近 N 条复制、AI 排查包复制、导出日志与打开日志目录等 Slot |
| `unipus_helper/qml/LogView.qml` | 整行点选 / 橡皮筋拖动框选（含热区自动滚屏）/ `Shift` / `Ctrl` / `Ctrl+A` / `Ctrl+C` / `Esc` | 无行尾悬停一键复制与即时 `✓` 反馈；无右键上下文菜单；`UiText` 禁用选字导致无法复制局部文本 |
| `unipus_helper/qml/Main.qml` | 顶部工具栏有 5 个分区胶囊 + `复制所选`（窄屏回退左下角浮动）+ `复制本区日志` | 无「列表 / 文本」模式切换；无分裂下拉菜单；主按钮点击后无自身即时视觉反馈（仅改顶部 `notice` 文本条） |

---

## 第二部分：详细改造方案

### 2.1 日志格式化与打包层（`unipus_helper/log_sections.py`）

保留现有函数签名与输出格式 100% 向后兼容，新增以下纯函数（无副作用，便于单测）：

1. **`format_selected_entries(section_id, entries, selected_ids, *, message_only=False)`**
   - 给现有函数增加默认参数 `message_only=False`（默认行为与旧测试完全一致）。
   - 当 `message_only=True` 时，每行只输出 `str(row.get("message", ""))`，不含时间、级别与来源标签，满足「仅复制内容正文」。

2. **`format_single_entry(section_id, entries, log_id, *, message_only=False)` -> `(text, found)`**
   - 在 `entries` 中定位 `id == int(log_id)` 的记录；未找到返回 `("", False)`。
   - `message_only=True` 返回纯 `message`；否则返回 `format_entry_line(row, with_source=section_id == "issue" and not row.get("incidentId"))`。

3. **`format_entry_context(entries, target_id, *, before=10, after=10)` -> `(text, count)`**
   - 跨全部分区过滤掉 `incidentId` 摘要占位行，按全局 `id` 升序排列，找到 `target_id` 所在位置 `idx`（若 `target_id` 本身就是诊断摘要行，则按最接近的 `id` 位置切取前后窗口并包含该行）。
   - 切片 `[max(0, idx - before) : idx + after + 1]`，每行带来源分区 `format_entry_line(row, with_source=True)`，并在目标行前加 `>>> ` 高亮标记（其他行前补 4 个空格对齐，或保持简洁仅目标行加 `>>> `）。
   - 头部附带 2 行简短说明：`【UnipusAI-Helper 日志上下文（目标行前后各 10 条 · 跨分区时间线）】`。

4. **`format_timeline_copy(entries, incidents=(), *, version="", now=None, limit=None)` -> `(text, count)`**
   - 跨全部分区合并非 `incidentId` 摘要行的所有日志（按原始全局 `id` 顺序）。
   - `limit` 为正整数时（如 50、200）截取末尾 `limit` 条；标题区分「全部日志（时间线）」与「最近 {limit} 条日志（时间线）」。
   - 每行均调用 `format_entry_line(row, with_source=True)`，清晰标明来自哪个分区。
   - 若 `limit is None` 且存在 `incidents`，在末尾附上诊断报告（同 `format_section_copy("issue", ...)` 风格）。
   - 全文经 `scrub_paths(...)` 处理。

5. **`format_plain_section_text(section_id, entries)` -> `str`**
   - 供 **4A 文本模式** 显示使用：把当前分区内所有日志拼成纯净逐行文本（不含复制头与版本说明，方便用户像终端/记事本一样直接划词），每行用 `format_entry_line(row, with_source=section_id == "issue" and not row.get("incidentId"))`。

6. **`format_ai_diagnostic_bundle(entries, incidents=(), *, environment=(), progress="", status="", operation=None, version="", log_file="", now=None, max_lines=120)` -> `str`**
   - 面向直接粘贴给 AI 排查的结构化 Markdown 包，结构如下：
     - 标题：`# UnipusAI-Helper AI 排查包`（含版本、生成时间、当前状态、触发操作）
     - `## 运行环境`（复用 `environment_lines`）
     - `## 任务进度`（若有）
     - `## 关键日志（跨分区时间线）`（包在 ```` ```text ... ``` ```` 代码块内）：
       - 过滤掉 `incidentId` 摘要行，若总条数 `<= max_lines` 全部保留；
       - 若超过 `max_lines`，执行**智能保真裁剪**：保留开头前 10 条（启动/环境基线）+ 所有 `error`/`warning` 及其前后各 3 条上下文 + 末尾最近 40 条，中间连续被省去的常规 `info` 行合并为一条 `...（已省略 N 条常规信息日志）...`；若仍超 `max_lines`，优先保留尾部和错误窗口。
     - `## 异常诊断报告`（若有 `incidents`，附上最近最多 3 份完整报告，避免超长；若多于 3 份注明总数）
     - `## 详细日志文件`（若有磁盘日志路径，经 `scrub_paths` 脱敏后列出）
   - 全文最终再次经过 `scrub_paths(...)` 兜底脱敏。

---

### 2.2 控制器辅助信息复用（`unipus_helper/workbench_controller.py`）

为避免 `_render_incident` 和 AI 排查包重复拼装环境/进度/日志路径，抽出 3 个轻量辅助方法：

1. `log_file_path(self) -> str`：从 `self.logger.handlers` 提取 `ucampus_*.log` 的 `baseFilename`；若当前无文件 handler（如测试环境或刚启动），返回 `""`。
2. `logs_directory(self) -> Path`：优先返回 `Path(self.log_file_path()).parent`；若为空则返回 `PROJECT_ROOT / "logs"`（调用打开目录前确保目录存在或给出清晰提示）。
3. `diagnostic_context(self) -> dict`：在 `self._lock` 下统一返回 `environment`（`environment_lines(...)`）、`progress` 字符串、`status`、`operation`、`version`、`log_file`，同时供 `_render_incident` 与 `NativeBridge.copyAiBundle()` 复用（并对返回内容调用 `self._redact` + `scrub_paths`）。

---

### 2.3 Python ↔ QML 桥接层（`unipus_helper/native_ui.py`）

在 `NativeBridge` 中：
- **严格保留现有 Slot 及其文案/返回值不变**：`copyLogs()`、`copyIncident(int)`、`copySelectedLogs(QVariantList)`。
- 新增只读属性 / Slot：
  1. `@Property(str, notify=changed) def sectionPlainText(self)`（或 `@Slot(result=str) def getSectionPlainText(self)`）：返回当前分区 `format_plain_section_text(...)`；**建议用 `@Slot(result=str)` 按需拉取**，避免在列表模式下每 250ms 轮询时白白拼接几百行大字符串。再配一个轻量 `@Property(int, notify=changed) def sectionLogVersion(self)`（或直接观察 `log_model` 的 `rowsInserted`/`rowsRemoved`/`modelReset`/`dataChanged`），仅在文本模式可见时触发刷新判断。
  2. `@Slot(int, bool, result=bool) def copySingleLog(self, log_id, message_only=False)`：复制单条日志（含时间级别或仅正文），写入剪贴板并更新 `notice`（如「已复制该条日志」/「已复制该条日志正文」）。
  3. `@Slot("QVariantList", result=int) def copySelectedMessages(self, log_ids)`：仅复制所选行的内容正文（不含时间与级别），写入剪贴板并更新 `notice`（如「已复制选中的 N 条日志正文」）。
  4. `@Slot(int, int, result=int) def copyLogContext(self, log_id, radius=10)`：跨分区复制目标行前后各 `radius` 条上下文，写入剪贴板并更新 `notice`（如「已复制目标行前后共 N 条上下文日志（跨分区）」）。
  5. `@Slot(int, result=int) def copyAllTimeline(self, limit=0)`：`limit <= 0` 复制全部分区时间线，否则复制最近 `limit` 条；空日志时不覆写剪贴板并提示「当前暂无可复制的日志」。
  6. `@Slot(result=bool) def copyAiBundle(self)`：调用 `controller.diagnostic_context()` + `format_ai_diagnostic_bundle(...)`（同时经 `controller._redact` 与 `scrub_paths`），写入剪贴板并更新 `notice`：「已复制 AI 排查包（含环境、时间线日志与诊断报告），可直接粘贴给 AI」。
  7. `@Slot(str, result=bool) def exportLogs(self, scope="timeline")`：
     - `scope="section"` 导出当前分区，`scope="timeline"` 导出全部时间线，`scope="ai"` 导出 AI 排查包；
     - 用 `QFileDialog.getSaveFileName` 弹出保存框，默认路径 `logs_directory() / f"UnipusAI-Helper-logs-{now:%Y%m%d-%H%M%S}.log"`（AI 排查包默认 `.md`）；
     - 写入 UTF-8 文本，更新 `notice`（如「已导出日志到 ...」）；用户取消则静默返回 `False`。
     - 注意把弹窗调用抽成可替换辅助方法（如 `_choose_export_path(default_path, file_filter)`），便于单测 mock，避免测试阻塞在原生文件对话框。
  8. `@Slot(result=bool) def openLogsFolder(self)`：
     - 获取 `controller.logs_directory()`，必要时 `mkdir(parents=True, exist_ok=True)`；
     - 调用 `QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))`（同样抽成 `_open_local_path(path)` 方便单测 mock），并更新 `notice`。

---

### 2.4 UI 交互与组件设计（`unipus_helper/qml/`）

> **图标复用核查**：`unipus_helper/qml/icons/` 已内置 `copy`、`check`、`list`、`logs`、`page`、`close`（均带 `-light.svg` 暗色变体）。无需新增 SVG 资产即可完成全部视觉设计；下拉指示符用清晰字符 `▾`（或 QML `Canvas`/字体符号），避免出现缺失图标警告。

#### A. 分裂下拉复制按钮（`Main.qml` + 建议新增 `LogCopyMenu.qml` 或封装在 `LogSplitCopyButton.qml`）

- 顶部日志工具栏右侧，将原独立「复制本区日志」按钮升级为**分裂按钮组**（视觉一体、圆角无缝拼接，中间 1px `Theme.line` 分隔线）：
  - **左侧主按钮**（**保留 `objectName: "copyLogs"`**，确保现有测试完全兼容）：
    - 文案：「复制本区日志」，点击仍执行 `workbench.copyLogs()`。
    - **即时微反馈**：点击复制成功后，按钮图标在 1.5 秒内由 `copy` 切为 `check`，文字切为「已复制」并微调为 `Theme.success` 色，计时器到期后自动复原（任何其他菜单项复制成功也触发同一反馈状态）。
  - **右侧下拉触发按钮**（`objectName: "copyLogsMenuTrigger"`，宽度 ~32px，与主按钮等高 40px，图标/文字 `▾`，ToolTip：「更多复制与导出选项」）：
    - 点击弹出**自定义暗色主题 `Menu`**（`objectName: "copyLogsMenu"`，背景 `Theme.raised`，边框 `Theme.line`，悬停项 `Theme.hover`，文字 `Theme.ink`，杜绝 Qt Basic 样式白底违和感），菜单项按使用频率排列：
      1. `一键复制 AI 排查包`（`objectName: "menuCopyAiBundle"`）—— 含环境、关键时间线与诊断报告
      2. `复制本区日志`（`objectName: "menuCopySection"`）
      3. `复制全部分区（时间线）`（`objectName: "menuCopyAllTimeline"`）
      4. `复制最近 50 条（时间线）`（`objectName: "menuCopyRecent50"`）
      5. `复制最近 200 条（时间线）`（`objectName: "menuCopyRecent200"`）
      6. *(MenuSeparator)*
      7. `导出全部日志到文件…`（`objectName: "menuExportLogs"`）
      8. `打开本地日志目录`（`objectName: "menuOpenLogsFolder"`）

#### B. 列表 / 文本模式一键切换（4A · `Main.qml` + 新增 `LogTextPane.qml`）

1. **工具栏分段切换控件**（放在分区胶囊右侧、`Item { Layout.fillWidth: true }` 之后、选区/复制按钮之前）：
   - `objectName: "logViewModeToggle"`，圆角 8px 的紧凑容器（`Theme.raised` 底色、`Theme.line` 边框，内含两个分段按钮）：
     - `列表`（`objectName: "logModeList"`，选中态 `Theme.navigation`）
     - `文本`（`objectName: "logModeText"`，选中态 `Theme.navigation`）
   - 状态保存在 `Main.qml` 属性 `property string logViewMode: "list"`（`"list"` | `"text"`）。
   - **窄屏防溢出兼容（关键！）**：更新 `Main.qml` 的 `logSelectionInToolbar` 计算公式，把 `logViewModeToggle.implicitWidth` 和 `copyLogsMenuTrigger.implicitWidth`（以及额外 spacing）计入已占宽度，确保 960px 窄窗时选区按钮正确落到 `logSelectionFloating`、顶部工具栏右边缘绝不超出窗口宽度。
   - 当处于 `"text"` 模式时，`clearLogSelectionButton` / `copySelectedLogsButton` / `logSelectionFloating` 不显示（文本模式下用户直接用 `TextArea` 原生划词与 `Ctrl+C`）。

2. **纯文本流视图 `unipus_helper/qml/LogTextPane.qml`**：
   - 与 `LogView` 在同一张日志卡片 `Rectangle` 内互斥显示（`visible: window.logViewMode === "text"`），`objectName: "logTextPane"`。
   - 内嵌 `ScrollView` + `TextArea`（`objectName: "logTextArea"`）：
     - `readOnly: true`、`selectByMouse: true`、`textFormat: TextEdit.PlainText`、`wrapMode: TextEdit.Wrap`
     - `color: Theme.ink`、`selectionColor: Theme.accentFill`、`selectedTextColor: "white"`
     - 字体使用等宽优先或与 `Theme.fontFamily` 一致的清晰字体（`font.pixelSize: 13`，`renderType: TextEdit.NativeRendering`）
     - 空分区时居中显示与列表模式一致的 `emptyText`。
   - **核心防打断刷新机制（防止后台 250ms 刷新冲掉用户划选的文字）**：
     - 进入文本模式或切换分区时：立即调用 `syncText(true)` 拉取 `workbench.getSectionPlainText()` 并滚到底部，清空 `hasPendingUpdates`。
     - 当 `logModel` 有增删改且当前处于文本模式时：
       - 若用户**正在划选文字**（`textArea.selectedText.length > 0`）或**未滚动到底部**（`!atBottom`）：**绝不覆写 `textArea.text`**，仅置 `hasPendingUpdates = true`，在右下角浮出提示胶囊 `有新日志 · 点击刷新并回到最新`（`objectName: "logTextRefreshBanner"`）；
       - 若用户没有选区且位于底部：安全同步最新文本并保持在底部。
   - **文本模式右键菜单**：右键弹出暗色 `Menu`：
     - `复制所选文字`（仅在 `selectedText.length > 0` 时启用）
     - `全选本区文本`（`Ctrl+A`）
     - *(分隔线)*
     - `复制本区日志（带头部信息）`
     - `一键复制 AI 排查包`
     - `切回列表模式`

#### C. 行级悬停微按钮 + 即时 `✓` 反馈（`unipus_helper/qml/LogView.qml`）

1. 在 `LogView` 根部新增：
   - `property int lastCopiedLogId: -1`
   - `Timer { id: copiedFeedbackTimer; interval: 1500; onTriggered: view.lastCopiedLogId = -1 }`
   - 新增信号：`signal copyLineRequested(int logId, bool messageOnly)`、`signal copyContextRequested(int logId)`、`signal copySectionRequested()`、`signal copyAiBundleRequested()`、`signal copyAllTimelineRequested()`、`signal copySelectedMessagesRequested(var logIds)`、`signal switchToTextModeRequested()`、`signal openLogsFolderRequested()`。
2. 在每行 `delegate`（`logRow`）内：
   - 挂载 `HoverHandler { id: rowHover }`（**绝不使用吞事件的 `MouseArea` 盖住整行**，以免干扰 `selectArea` 的点击和拖动框选！）。
   - 悬停态微亮底色（非选中行在 `rowHover.hovered` 时可给极轻的 `Theme.hover` 15%~25% 透明底纹，提升扫读定位感）。
   - 在行尾 `copyIncident` 按钮左侧放入 1 个极简悬停复制按钮（保持单行极简，不堆多按钮）：
     - `objectName: "copyLine_" + logRow.logId`
     - `visible: rowHover.hovered || hovered || view.lastCopiedLogId === logRow.logId`
     - `quiet: true`、`implicitHeight: 28`、`implicitWidth: 28`（仅图标，无多余文字占位）
     - 图标：`view.lastCopiedLogId === logRow.logId ? "check" : "copy"`；已复制态可叠加浅绿底纹 `Theme.successSurface`
     - `hint`: `"复制本行日志"`（已复制态显示 `"已复制"`）
     - `onClicked`: 触发 `view.copyLineRequested(logRow.logId, false)`，设置 `view.lastCopiedLogId = logRow.logId` 并 `copiedFeedbackTimer.restart()`；**不改变当前多选状态**（同 `copyIncident` 行为）。
   - **层级保障**：该按钮在 `delegate` 内（属于 `contentItem`，`z: 1`），天然高于底层框选层 `selectArea`（`z: 0`），点击时不会触发 `selectArea.onPressed`，同时未悬停时 `visible: false`，完全不拦截中段拖选。

#### D. 桌面原生右键上下文菜单（`unipus_helper/qml/LogView.qml`）

1. 修改 `selectArea`：
   - `acceptedButtons: Qt.LeftButton | Qt.RightButton`
   - 在 `onPressed` 最开头判断 `if (mouse.button === Qt.RightButton)`：
     - 不进入框选，直接调用 `openContextMenu(mouse.x, mouse.y)` 并 `return`；
     - `onPositionChanged` / `onReleased` 仅响应左键拖动状态（`dragging` 不会在右键时置真）。
2. `openContextMenu(x, y)` 动态逻辑：
   - 用 `view.rowAt(y, false)` 找到鼠标下方的行索引 `row` 及对应 `logId` / `incidentId`。
   - 记录菜单上下文状态：`menuRowId`、`menuIncidentId`、`menuInSelection = (menuRowId >= 0 && view.isSelected(menuRowId))`。
   - **关键桌面习惯**：
     - 如果右键点在**已多选的某一行**上：**保持原有多选不动**，菜单展示针对选区的动作；
     - 如果右键点在**未选中的某一行**上：不强制覆盖或清空已有选区（或仅以该行为右键目标行），菜单展示针对该行的动作；
     - 如果右键点在空白处：只展示通用区级动作。
3. 菜单项编排（暗色 `Menu`，`objectName: "logContextMenu"`）：
   - **当 `menuInSelection && view.selectedCount > 0`**：
     - `复制所选（N 条）`（`Ctrl+C`）→ `view.copySelection()`
     - `仅复制所选正文（N 条）` → `view.copySelectedMessagesRequested(view.selectedIdList())`
     - `取消选择`（`Esc`）→ `view.clearSelection()`
   - **当 `!menuInSelection && menuRowId >= 0`**：
     - *(若 `menuIncidentId > 0`)* `复制完整异常诊断报告` → `view.copyIncidentRequested(menuIncidentId)`
     - `复制本行` → `view.copyLineRequested(menuRowId, false)`
     - `仅复制本行正文` → `view.copyLineRequested(menuRowId, true)`
     - `复制前后上下文（±10 条 · 跨分区）` → `view.copyContextRequested(menuRowId)`
   - *(MenuSeparator)*
   - **通用项（始终可用）**：
     - `复制本区日志` → `view.copySectionRequested()`
     - `一键复制 AI 排查包` → `view.copyAiBundleRequested()`
     - `复制全部分区（时间线）` → `view.copyAllTimelineRequested()`
     - `切换到文本模式（自由划词）` → `view.switchToTextModeRequested()`
     - `打开本地日志目录` → `view.openLogsFolderRequested()`

---

## 第三部分：现有单测避坑清单

以下既有断言在改造时必须全部保持通过，不可破坏：

1. **`tests/test_log_sections.py`**
   - `format_section_copy("issue" / "task_info" / "task_result", ...)` 的标题格式、计数文案、诊断报告拼接格式不可变动。
   - `format_selected_entries(section_id, entries, selected_ids)` 现有 3 参数调用必须原样返回 `(text, count)`，且异常区来源标记与诊断摘要行行为不变。
   - `bridge.copyLogs()`、`bridge.copyIncident(id)`、`bridge.copySelectedLogs(ids)` 的剪贴板内容和 `bridge.notice` 文案（如 `"已复制选中的 2 条日志"`、含 `"重新选择"`）不能改变。
2. **`tests/test_log_selection_qml.py`**
   - 依赖的 `objectName` 必须严格保留：
     - `allActivity`、`logSection_<id>`、`log_<id>`、`logRubberBand`、`copyIncident_<id>`
     - `copyLogs`、`copySelectedLogs`、`clearLogSelection`、`copySelectedLogsFloating`、`clearLogSelectionFloating`
   - `test_selection_actions_never_overflow_toolbar`：在 `960x640` 和 `1800x900` 两个窗口尺寸下，校验工具栏最右侧按钮（现在是分裂按钮整体，含 `copyLogsMenuTrigger`）右边缘 `<= window.width`，且 960px 时 `copySelectedLogs` 显示在 `Floating`，1800px 时显示在顶部工具栏。
     - **注意**：`assert_toolbar_fits` 目前查的是 `copyLogs` 的右边缘；建议同时保持 `copyLogsMenuTrigger` 也不超出窗口宽度，并在新测试中直接断言 `copyLogsMenuTrigger` 的右边缘 `<= window.width`。
   - `test_drag_selects_range_and_survives_new_logs`：模拟从某行 `width * 0.45` 处拖动框选，行尾 `copyLine_<id>` 按钮位于最右侧且非悬停时 `visible: false`，不得干扰中段拖动。
   - `test_incident_copy_button_is_not_blocked_by_selection_layer`：诊断报告行尾的 `copyIncident_<id>` 必须依然正常可见可点，且点击后不增加 `selectedCount`。
3. **`tests/test_qml_smoke.py`**
   - 会遍历 `unipus_helper/qml/*.qml` 独立编译检查每一个 QML 文件。
   - 新增的任何组件（如 `LogTextPane.qml`、`LogCopyMenu.qml`）绝不可直接引用 `Main.qml` 中的外部 `id`（如 `window`、`workbench`、`activity`），所有数据和回调必须通过 `property` / `signal` 传入，保证独立编译零报错。
4. **Windows 无头/离屏测试注意**
   - `NativeBridge.exportLogs` 和 `openLogsFolder` 不能在单元测试里真实弹阻塞型系统文件框或拉起资源管理器，务必通过可 patch 的内部方法调用，单测里做 mock 验证。

---

## 第四部分：新增回归测试用例清单

### 4.1 单元测试（`tests/test_log_sections.py` 扩展）
1. `format_selected_entries(..., message_only=True)`：仅输出正文，去除时间、级别与来源。
2. `format_single_entry`：常规行、异常区来源行、仅正文模式、不存在 id 的安全兜底。
3. `format_entry_context`：跨分区按时间线取目标行前后窗口，目标行带 `>>> ` 标记，忽略诊断摘要行，边界（首行/末行）不越界。
4. `format_timeline_copy`：全部分区按时间顺序合并且每行带来源分区；`limit=50` 准确截断到最新 50 条；路径脱敏生效；完整模式附诊断报告。
5. `format_ai_diagnostic_bundle`：
   - 含环境、进度、关键日志代码块、异常诊断报告、脱敏后日志路径；
   - 超长日志（如 300 条常规 info + 中间 2 条 error）触发智能裁剪，首部基线、error 及其 ±3 条上下文、尾部最新日志全部保留，中间常规 info 合并为省略提示行；
   - 密码 / API Key / 本机家目录绝对不出现在输出中。
6. `NativeBridge` 新 Slot 测试：`copySingleLog`、`copySelectedMessages`、`copyLogContext`、`copyAllTimeline(0/50)`、`copyAiBundle`、`exportLogs`（mock 文件框写临时文件校验内容）、`openLogsFolder`（mock 打开目录校验路径）。

### 4.2 QML 离屏交互测试（`tests/test_log_selection_qml.py` 扩展）
1. **分裂下拉按钮与菜单**：点击 `copyLogsMenuTrigger` 打开 `copyLogsMenu`，分别触发「一键复制 AI 排查包」「复制全部分区（时间线）」「复制最近 50 条」，校验剪贴板内容、按钮即时 `已复制` 反馈状态及 960px 窄窗工具栏不溢出（含 `copyLogsMenuTrigger`）。
2. **4A 列表 / 文本模式切换**：
   - 点击 `logModeText` 切到 `logTextPane`，`logTextArea.text` 包含当前分区日志且可选中局部子串（如 `select(start, end)` + `Ctrl+C` 只复制局部字符）；
   - 在有划选文本时后台追加新日志并 `bridge.refresh()`，校验 `logTextArea` 选区与文本**不被冲掉**且出现刷新提示；
   - 点击刷新提示后同步新日志，再切回 `logModeList` 列表恢复正常。
3. **行级 Hover 复制按钮**：定位行尾 `copyLine_<id>`，触发点击后剪贴板为该行日志、不改变 `selectedCount`、`lastCopiedLogId` 切为该行 id。
4. **原生右键菜单**：
   - 无选区右键某行 → 显示「复制本行 / 仅复制本行正文 / 复制前后上下文」并校验执行结果；
   - 多选 3 行后右键其中一行 → **保留原 3 行选区不清空**，执行「仅复制所选正文（3 条）」校验剪贴板无时间与级别前缀。

---

## 第五部分：验证与交付清单（供 Claude 执行）

1. **跑直接相关单测**：
   - `.venv\Scripts\python.exe -m unittest tests.test_log_sections tests.test_log_selection_qml tests.test_qml_smoke`
2. **跑全量单测**：
   - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
3. **检查工作区干净度**：
   - `git status` / `git diff --stat`（切勿改动或清理 `GEMINI.md` 及用户本地调试文件 `_debug/`、`headless_*.py` 等）
4. **重新打包并自检**（用户日常运行打包版）：
   - 运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`（保留其中 `config.json`）
   - 对打包后的 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe` 运行 `--smoke-test`
5. **更新交接文档**：
   - 在 `docs/handoff/` 新增工作记录并同步更新 `docs/handoff/README.md`。

---

## 第六部分：执行记录（2026-12-14，Claude）

- 已实施，见 [../handoff/2026-12-14_10_log-copy-ux.md](../handoff/2026-12-14_10_log-copy-ux.md)。基线 `d78faf3` 之后的代码裁剪没有动日志相关的文件，本方案对这些文件的描述仍然有效。
- 主要偏差：
  - 960px 时分区胶囊就占了 544px，切换控件和分裂按钮放不进同一行，所以改为按宽度分四档（`logToolsTier`），最窄时切换收进 ▾ 菜单；
  - AI 排查包裁剪的优先级定为「最新 40 条 → 错误窗口 → 开头 10 条 → 提醒窗口」；
  - ▾ 菜单多了「导出 AI 排查包到文件…」和「切换到文本/列表模式」；
  - 文本模式同步后把光标放到末尾，避免缩放时被拉回顶部。
- 新增测试 23 项，全量 706 项通过。
