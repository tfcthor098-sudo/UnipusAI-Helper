# 2026-12-16 多模型方案管理、主界面 UI 重塑（左右分栏）与运行中排队下一轮实施方案

- **日期**：2026-12-16
- **撰写人**：Gemini（供 Claude 按步实施、验证、更新 handoff 并重打 exe）
- **交互原型参考**：用户已通过交互式 HTML 原型确认全部布局、交互与边界行为（会话内 `ui-redesign-prototype.html`）
- **目标版本基线**：`feat/fast-startup-and-study-features`（最新 904 项全量单测通过基线）

---

## 1. 需求背景与三大目标

用户提出三项核心体验痛点，并已通过问答与交互原型确认最终形态：

1. **多模型方案保存与一键秒切**
   - *现状*：`ConfigEditor.qml` 只能填写一套 `api_key` / `base_url` / `model` / `max_tokens` / `temperature`，且 15 项表单平铺在单张「连接设置」卡片里；每次切换模型（如 DeepSeek ↔ Gemini ↔ GPT-4o）都必须重新覆盖填写配置。
   - *目标*：
     - 配置窗口改为 **左侧 4 分组导航 + 右侧内容区**（`AI 模型方案` / `作答与评分` / `语音与学习节奏` / `浏览器与登录`），支持保存多个命名模型方案（新增 / 编辑 / 复制 / 删除 / 设为当前使用）、API Key 显示/隐藏切换，以及浏览器/TTS 引擎改用下拉框。
     - **主界面右上角顶栏**增加模型一键快切下拉菜单：点击当前模型名即可直接切换已保存模型并立即热生效（无需打开配置窗口），底部提供「管理 / 新增模型配置…」直达配置窗口。
     - **100% 向后兼容 `config.json`**：保留顶层 `api_key` / `base_url` / `model` / `max_tokens` / `temperature` 与当前启用方案双向同步；首次加载旧版 `config.json` 自动迁移为默认方案，打包升级保留 `config.json` 不丢方案。

2. **三页 UI 全面重塑与视觉降噪（课程任务 + 任务处理 + 运行日志）**
   - *现状*：
     - 「运行日志」采用三段折叠手风琴，5 个分区 Tab 悬空在折叠轮次上方（逻辑倒置），展开后上/下段轮次 + 表头 + 子栏把正文挤成不足 200px 窄缝；每行 `LogRunRow` 横向堆 7 个控件与多色胶囊。
     - 「任务处理」采用表格嵌套表格，0 项的重做按钮长期占位，满屏彩色实心/描边胶囊噪音极高。
     - 「课程任务」上下堆叠 7 层（大标题 + 72px `CourseOverview` 卡片 + 5 个等重按钮 + 筛选搜索 + 快捷勾选条 + 表头 + 76px 底栏），吃掉 420px+ 高度，且「清空选择」同屏重复 3 次。
   - *目标*：
     - **「运行日志」与「任务处理」统一重构为左右分栏（Master-Detail）**：左侧固定窄栏选轮次（干净 2 行摘要 + 状态点 + 悬停快捷操作），右侧全高面板展示明细或日志正文（日志分区下划线 Tab 直接紧贴日志上方、行高压缩提升信息密度、多选操作收进底部居中浮动胶囊）。
     - **「任务处理」按需渲染操作按钮**：仅当 `redoLowCount > 0` / `redoSkippedCount > 0` 时显示对应重做按钮，消灭 `(0 项)` 噪音；保持与「运行日志」的双向跳转。
     - **「课程任务」压缩为 3 层头部**：`CourseOverview` 内联进 52px 顶栏进度摘要；扫描按钮与搜索框合并为一行；统一克制的暗色语义色板（小圆点 + 低透明轻底色徽章，替换刺眼实心亮橙块与过多嵌套圆角边框）。

3. **运行中自由挑选下一轮任务 + 当前轮结束后自动接力**
   - *现状*：`WorkbenchController.set_selection` / `toggle_selection` / `select_tasks` 在 `self._operation` 非空时一律拒绝，前端 `TaskRow.editable: !window.busy` 锁死整张列表，导致处理期间无法预选下一批任务。
   - *目标*：
     - 执行 `run` / `rescore` / `quick` 期间，课程任务列表保持可交互：当前轮正在处理的任务显示蓝色 `本轮处理中` 并锁定防重复；其余符合安全护栏的任务可自由勾选进 **下一轮队列**（紫色 `下一轮` 标记），支持全选 / 选未完成必修 / 选低分重做 / 清空下一轮。
     - 当前轮**正常完成**且下一轮队列非空时：先正常结算归档本轮（独立 `runId` 写入「任务处理」和「运行日志」），随即无缝自动开启新的一轮（`自动接力处理`）；**不强行切走用户当前所在页面**（若正在日志页则自动跟踪新轮日志）。
     - **安全边界**：用户手动点击「停止处理」或本轮发生异常中断时，**严禁自动启动下一轮**，并把预选队列保留合并回普通勾选 `self._selected`（写明日志提示），不让用户白选。

---

## 2. 架构与数据模型设计

### 2.1 模块拆分规划（严守代码体量预算）

查看 `scripts/size_budget.json` 当前状态：
- `unipus_helper/workbench_controller.py`：当前 1420 行（上限 1497，余量 77 行）
- `unipus_helper/native_ui.py`：当前 1092 行（上限 1192，余量 100 行）

为避免把两大核心文件继续撑爆，**新增独立零依赖纯模块与 QML 子组件**：

| 文件 | 操作 | 职责 |
| --- | --- | --- |
| `unipus_helper/model_profiles.py` | **新增**（~180 行） | 多模型方案数据结构归一化、旧版 `config.json` 自动迁移、主字段双向同步、CRUD 与校验、脱敏展示摘要（零 Qt/Selenium 依赖） |
| `unipus_helper/native_ui.py` | 修改 | `ConfigEditor` 接入 `model_profiles`、支持切换与保存多模型；`NativeBridge` 新增模型方案列表/快速切换槽与下一轮队列属性/槽（尽量精简，若超 1192 行按 `AGENTS.md` 调高预算并报告） |
| `unipus_helper/workbench_controller.py` | 修改 | 拆分 `_active_task_ids` 与 `_queued_next_ids`；运行中允许预选下一轮；`_run_operation` 正常结束后自动接力；停止/异常时暂停接力并保留预选（若超 1497 行按 `AGENTS.md` 调高预算并报告） |
| `unipus_helper/app_runtime.py` | 轻微修改 | `Config` 新增可选 `model_profile_name: str = ""`（只读展示名，缺省回退 `model`），`Config.from_dict` 仍只读顶层 `api_key/base_url/model/max_tokens/temperature`（零破坏） |
| `config.example.json` | 修改 | 补充 `active_model_id` 与 `model_profiles` 示例结构 |
| `unipus_helper/qml/Theme.qml` | 修改 | 精炼暗色阶与低饱和语义色（新增 `queue` / `queueBg` / `queueRow`、`reqBg`、`errBg`、`warnBg` 等统一 token） |
| `unipus_helper/qml/ConfigEditor.qml` | 重构 | 左侧 4 分组导航 + 右侧内容区（全组常驻实例化保单测兼容）；AI 模型方案 CRUD + 显示/隐藏 API Key + 浏览器/TTS 下拉框 |
| `unipus_helper/qml/AccountSummary.qml` | 重构 | 升级为紧凑顶栏状态胶囊组：账号状态 + **可点击下拉的模型一键快切器** + API 连通状态测试按钮 |
| `unipus_helper/qml/TaskHistoryView.qml` | 重构 | 左右分栏 Master-Detail（左侧 276px 轮次列表 + 右侧全高轮次明细，按需显示非零重做按钮） |
| `unipus_helper/qml/LogWorkspace.qml` | **新增** | 独立的运行日志左右分栏组件（左侧 260px 轮次列表 + 右侧工具行 + 5 分区下划线 Tab + `LogView`/`LogTextPane` + 底部居中浮动选区胶囊）；零全局上下文引用，同时瘦身 `Main.qml` |
| `unipus_helper/qml/LogRunRow.qml` | 精简重构 | 适配左侧 260px 窄栏轮次项（2 行结构 + 状态圆点 + 悬停浮现单轮「复制 / AI包」） |
| `unipus_helper/qml/LogView.qml` | 微调 | 压缩单行高度（44px → 32~34px）、时间列等宽暗灰、微调左色条与行间距 |
| `unipus_helper/qml/TaskRow.qml` | 重塑 | 支持 `inActiveRound`（蓝标锁定）与 `queuedNext`（紫标下一轮）；替换亮橙实心块为克制轻底色标签，状态改用小圆点 + 文字 |
| `unipus_helper/qml/Main.qml` | 重塑 | 精简 52px 顶栏（内联单元进度，移除 `CourseOverview` 巨型卡片占用）、合并扫描与搜索行、接入运行中进度横幅与下一轮底栏、日志页改用 `LogWorkspace`、自动接力不强行抢切页面 |
| `unipus_helper/qml/CourseOverview.qml` | 保留或内联 | 若不再在 `Main.qml` 使用，可保留文件（防止外部引用或 smoke 变更）或确认无测试引用后清理 |

---

## 3. 详细实施方案

### 模块 A：多模型方案管理与顶栏一键秒切

#### A.1 `config.json` 存储结构与向后兼容（`unipus_helper/model_profiles.py`）

在 `config.json` 中新增两个顶层键，并**始终保持顶层兼容字段同步**：

```json
{
  "api_key": "sk-xxx",
  "base_url": "https://api.deepseek.com/v1",
  "model": "deepseek-chat",
  "max_tokens": 32768,
  "temperature": 0.3,
  "active_model_id": "profile-1",
  "model_profiles": [
    {
      "id": "profile-1",
      "name": "DeepSeek V3 主力",
      "api_key": "sk-xxx",
      "base_url": "https://api.deepseek.com/v1",
      "model": "deepseek-chat",
      "max_tokens": 32768,
      "temperature": 0.3
    }
  ]
}
```

`unipus_helper/model_profiles.py` 需提供以下纯函数：

1. **`normalize_model_profiles(cfg: dict) -> dict`**（不修改传入 dict，返回归一化副本）：
   - 若 `cfg` 没有 `model_profiles` 或不是有效列表：
     - 当顶层 `api_key` / `base_url` / `model` 任一非空时，自动迁移生成 1 条默认方案（`id="default"`，`name = model or "默认模型"`，继承顶层 5 字段），`active_model_id = "default"`；
     - 若顶层全空，生成空列表 `model_profiles = []`，`active_model_id = ""`。
   - 若 `cfg` 已有 `model_profiles`：
     - 清洗每条记录（补全唯一 `id`、`name` 截断 <= 40 字、`api_key/base_url/model` 去首尾空白、`max_tokens` 默认 32768、`temperature` 默认 0.3）；
     - 若外部手动改过 `config.json` 顶层的 `api_key`/`base_url`/`model`（如单测直接覆盖磁盘 `config.json` 写 `model="disk-model"` 但未改 `model_profiles`，或旧格式覆写），**检测方式**：
       - 如果磁盘原始 dict 不含 `model_profiles`，走上方迁移逻辑；
       - 如果磁盘包含 `model_profiles` 且 `active_model_id` 有效，以 active profile 同步回顶层 5 字段；若 `active_model_id` 缺失或不在列表中，默认取第 1 条（列表为空则 `""`）。
2. **`sync_active_profile_to_top(cfg: dict) -> dict`**：
   - 将 `active_model_id` 对应的方案的 `api_key` / `base_url` / `model` / `max_tokens` / `temperature` 覆写到 `cfg` 顶层；若无启用方案或方案列表为空，保留顶层值（允许用户清空 AI 只用官方答案接口）。
3. **`validate_model_profiles(profiles: list[dict], active_id: str) -> tuple[bool, str]`**：
   - 复用原有 AI 字段完整性规则：每条已保存方案若填写了 `api_key`/`base_url`/`model` 中的任意 1~2 项但未填全 3 项，返回 `(False, f"模型方案「{name}」请补全：{缺失项}")`；
   - `temperature` 必须在 `0 <= t <= 2`，`max_tokens` 必须为正整数（解析失败或越界给明确中文提示）。
4. **`activate_model_profile(cfg: dict, profile_id: str) -> tuple[dict, dict]`**：
   - 找到目标 `profile_id`，置 `active_model_id = profile_id` 并同步顶层 5 字段，返回 `(new_cfg, activated_profile)`；找不到抛 `ValueError("所选模型方案不存在")`。
5. **`public_profile_summaries(cfg: dict) -> list[dict]`**：
   - 生成供主界面 `AccountSummary` 下拉列表使用的**不含明文 `api_key`** 的安全视图：`[{"id", "name", "model", "host", "active", "configured"}]`（`host` 用 `urllib.parse.urlparse(base_url).netloc` 提取）。
   - **安全要点**：`NativeBridge.state` 传给主界面的下拉列表**绝不暴露完整 `api_key`**，明文 `api_key` 只留在 `ConfigEditor.values`（配置窗口本地编辑用）。

#### A.2 `ConfigEditor` 与 `NativeBridge` 接线（`unipus_helper/native_ui.py`）

1. **`load_config(path)`**：读盘并合并 `DEFAULT_CONFIG` 后，调用 `normalize_model_profiles(merged)`。
2. **`ConfigEditor.save(values)`**：
   - 兼容两种调用来源：
     - **新版 `ConfigEditor.qml`**：传入的 `values` 含 `model_profiles`（list）与 `active_model_id`（str），调用 `validate_model_profiles` 校验并 `sync_active_profile_to_top`；
     - **旧版单测直接调 `editor.save({"api_key": ..., "base_url": ..., "model": ...})`**（不含 `model_profiles` 键）：同步更新当前 `active_model_id` 对应的方案（若列表为空且 AI 字段非空则新建 1 条默认方案），再走原有校验与落盘逻辑！**确保所有既有 `ConfigEditor` 单测 100% 不破坏。**
3. **新增一键秒切槽**：
   - 在 `ConfigEditor` 上新增 `@Slot(str, result=bool) def activateModelProfile(self, profile_id)`：
     1. 先从磁盘 `load_config(self.path)` 读最新配置（避免丢掉其他字段）；
     2. 调用 `activate_model_profile(cfg, profile_id)`；
     3. 调 `save_config(self.path, new_cfg)` 落盘并更新 `self.cfg`；
     4. 调 `self._apply_saved()` 触发 `WorkbenchController.apply_config` 热更新 + 重置接口检测状态；
     5. 发出 `self.valuesChanged.emit()`，保证下次打开配置窗口时看到已切换后的最新状态；
     6. 通知主界面 toast 提示（如 `已切换模型为「Gemini 2.5 Flash」并立即生效`）。
   - 在 `NativeModernGUI.mainloop` 中把 `config_editor`（或绑定 `switch_model_profile` 回调）接给 `NativeBridge`，在 `NativeBridge` 暴露：
     - `@Slot(str, result=bool) def switchModelProfile(self, profile_id)`：转发到 `config_editor.activateModelProfile(profile_id)`，成功则 `self._set_notice(...)` 并 `self.refresh(force=True)`；
     - 在 `WorkbenchController.snapshot()` 或 `NativeBridge.state` 中输出：
       - `modelProfiles`: `public_profile_summaries(cfg)`
       - `activeModelId`: `str`
       - `activeModelName`: 当前方案自定义名（若无自定义名则回退 `config.model` 或 `"未配置"`）
   - 特别注意：`WorkbenchController.apply_config(raw_data)` 收到热更新时，同步刷新自身缓存的 `self._model_profiles_summary` / `self._active_model_id` / `self._active_model_name`（同时保留 `bot.config` 账号密码、重置 `_api_generation` 与 `_api_status` 的既有逻辑不变）。

#### A.3 `ConfigEditor.qml` 分组重构与单测兼容要点

- 窗口尺寸：`width: 860; height: 640; minimumWidth: 680; minimumHeight: 520`
- 左侧 168px 分组导航栏：
  1. `models`：**AI 模型方案**（默认选中）
  2. `scoring`：**作答与评分**（录音/其余达标分、跟读跳过、识图模式、官方答案接口）
  3. `tts`：**语音与学习节奏**（TTS 引擎下拉框 `auto/edge/sapi/off`、音色、代理、学习节奏开关与阅读/打字速度）
  4. `browser`：**浏览器与登录**（浏览器下拉框 `edge/chrome`、登录地址、Token、调试模式）
- **关键避坑（必须遵守）**：
  - 4 个分组面板**不要用 `Loader` 动态销毁**，而是用 4 个常驻的 `ColumnLayout { visible: window.activeTab === "..." }` 放在右侧 `ScrollView` 内！这样 `tests/test_config_hot_reload.py` 用 `find("field_model")` 和 `find("field_debug_mode")` 在任何标签页下都能稳定找到控件。
  - 保持所有既有 `objectName` 不变：`field_url`、`field_api_key`、`field_base_url`、`field_model`、`field_max_tokens`、`field_temperature`、`field_record_score_threshold`、`field_score_threshold`、`field_tts_engine`、`field_tts_voice`、`field_tts_proxy`、`field_browser`、`field_token_full`、`field_debug_mode`、`field_screenshot`、`field_answer_api_enabled`、`field_study_pacing_enabled`、`field_reading_speed_wpm`、`field_typing_speed_cpm`、`field_skip_record_mode`、`saveButton`。
  - 保持快捷键写法完全不变（`test_pr84_parser_executor_fixes.py` 字面量检查）：
    - `Shortcut { sequences: [StandardKey.Save]; onActivated: window.saveSettings() }`
    - `Shortcut { sequences: [StandardKey.Close]; onActivated: window.close() }`
  - `AI 模型方案` 面板交互：
    - 上方已保存方案列表（`objectName: "modelProfileList"`，每行 `objectName: "modelProfile_" + index`，点击选中编辑，行尾非当前方案有「设为当前」按钮 `objectName: "activateModelProfile_" + index`，右上角 `+ 新增模型` `objectName: "addModelProfile"`）；
    - 下方当前选中方案编辑卡：方案名称（`field_profile_name`）、模型名称（`field_model`）、API 地址（`field_base_url`）、API Key（`field_api_key` + 右侧显示/隐藏按钮 `toggleApiKeyMask`）、最大 Token 数（`field_max_tokens`）、温度（`field_temperature`）；编辑卡右上角有「复制一份」（`duplicateModelProfile`）与「删除」（`deleteModelProfile`，仅剩 1 条或列表空时合理处理，允许清空最后一条字段但不崩）。
    - 当 `model_profiles` 为空（首次运行）时，自动初始化一条空白编辑草稿让用户直接填写，不会出现「没有表单可填」的死胡同。
    - `onVisibleChanged` 重新打开时执行 `configEditor.reload()` + `syncFromConfig()`，完整丢弃未保存的模型增删改，并同步更新 `field_model` 等控件的值。

---

### 模块 B：运行中自由预选下一轮 + 完成后自动接力

#### B.1 后端状态机设计（`unipus_helper/workbench_controller.py`）

1. **新增实例状态**（在 `WorkbenchController.__init__` 初始化，均受 `self._lock` 保护）：
   ```python
   self._active_task_ids = set()   # 本轮正在执行的任务 ID 快照（不可重复入下一轮）
   self._queued_next_ids = set()   # 运行期间用户预选的下一轮任务 ID
   ```
2. **明确允许排队的运行态常量**：
   ```python
   _QUEUEABLE_OPERATIONS = ("run", "rescore", "quick")
   ```
   - 仅当 `self._operation in _QUEUEABLE_OPERATIONS` 时，允许用户修改下一轮队列；
   - 当 `self._operation in ("login", "scan", "scan_unit", "scan_homework", "restart")` 时，仍返回 `{"ok": False, "error": "请等待当前操作完成。"}`（因为登录/扫描/重启会清空或重建 `self._tasks`）。
3. **统一选择接口无缝支持运行态**（复用 `set_selection`、`toggle_selection`、`select_tasks`，并新增 `clear_next_queue`）：
   - 新增内部辅助方法 `_can_queue_task(task, threshold)`：
     - 满足 `selectable_task(task, self._exclude_ungraded)`
     - 不在 `self._active_task_ids`
     - 非已提交作业（`not is_submitted_homework(task)`）
     - 未完成 OR 满足 `self._is_redo_candidate(task, threshold)`（严守高分防误重做护栏！）
   - 当 `self._operation is None`（空闲）：保持现有逻辑，操作 `self._selected` 与 `task["redo_requested"]`。
   - 当 `self._operation in _QUEUEABLE_OPERATIONS`（处理/查分/当前页运行中）：
     - `set_selection(ids, selected)`：只修改 `self._queued_next_ids`（**绝对不碰 `self._selected`，也暂不改 `task["redo_requested"]` 以免干扰正在跑的 solver**；低分重做标记在接力启动那一刻统一设置！）。
     - `toggle_selection(ids)`：针对 `valid_ids`（过滤掉 `_active_task_ids` 与不符合护栏的项）切换 `self._queued_next_ids`。
     - `select_tasks(mode, ids)`：支持 `"all"` / `"required"` / `"pending"` / `"redo"` / `"none"`，操作对象改为 `self._queued_next_ids`。
     - `clear_next_queue()`：清空 `self._queued_next_ids`。
   - **`set_exclude_ungraded(enabled)`**：
     - 在 `_QUEUEABLE_OPERATIONS` 期间也允许切换（只过滤 `self._queued_next_ids` 中的不计分任务，不影响本轮已冻结的 `_active_task_ids`）；在登录/扫描期间仍拒绝。
4. **启动与接力闭环（`_launch_operation` 与 `_run_operation`）**：
   - 在 `_launch_operation(action, tasks=..., ...)` 锁内：
     - 若 `action in ("run", "rescore")`：`self._active_task_ids = {t["id"] for t in tasks}`；同时把这些 ID 从 `self._queued_next_ids` 剔除（防御性去重）。
     - 其他 action：`self._active_task_ids = set()`。
   - 在 `_run_operation(action)` 结束阶段（`try` 正常结束 / `except` 异常结束 / `finally`）：
     - **核心顺序（非常关键！）**：
       1. 先执行本轮日志与轮次收尾：`self._finish_log_run(status=...)`（保证本轮历史与日志完整归档、触发本轮 `runSummarySeq` 自增）。
       2. 检查是否触发自动接力（在 `self._lock` 内原子判定，放在 `finally` 释放 `_operation` 之前或同一锁内）：
          - **条件**：`not self._closed.is_set()` 且 `not stopped` 且 `not failed`（未抛异常）且 `action in _QUEUEABLE_OPERATIONS` 且 `bool(self._queued_next_ids)`。
          - **过滤仍可执行的下一轮任务**：按 `self._tasks` 顺序筛选 `t["id"] in self._queued_next_ids`，再次核验 `selectable_task`、`not is_submitted_homework`、以及（未完成 或 `_is_redo_candidate`）；对低分已完成任务置 `t["redo_requested"] = True`，其余清 `redo_requested`。
          - **若过滤后 `next_tasks` 非空**：
            - 清空 `self._queued_next_ids`；
            - 记录一条清晰提示日志（在下一轮开始或交接日志中）：`上一轮已结束，自动接力开启下一轮处理（共 N 项任务）`；
            - **直接在同一锁内调用 `self._launch_operation("run", tasks=next_tasks, action_label="自动接力处理", explicit_ids=[t["id"] for t in next_tasks])`**（启动新工作线程处理新轮次，当前旧线程直接 `return` 退出，`finally` 不可把新启动的 `self._operation` 清回 `None`！）。
            - **线程防竞态要点**：用局部标志 `relayed = True` 控制 `finally` 块——仅当 `not relayed` 时才清空 `self._operation` / `self._active_task_ids` / `self._explicit_*_ids` / `self._current_run`！这是最关键的并发安全点，避免旧线程 `finally` 误杀新线程的 `_operation`！
       3. **若 `stopped` 或 `failed`（手动停止或异常中断）且 `self._queued_next_ids` 非空**：
          - **绝不启动下一轮！**
          - 将 `self._queued_next_ids` 中符合安全护栏的 ID 合并进 `self._selected`（低分项补 `redo_requested = True`），然后清空 `self._queued_next_ids`；
          - 记一条提醒日志（`section="task"`，`level="warning"`）：
            - 手动停止：`已停止当前轮次，未自动开始下一轮；预选的 N 项下一轮任务已保留勾选。`
            - 异常中断：`当前轮次因异常中断，已暂停自动接力；预选的 N 项下一轮任务已保留勾选，排查后可手动点击「开始处理」。`
   - 在 `login_account` / `_restart_browser` / `scan` 重建 `self._tasks` 时，同步清空 `self._active_task_ids` 与 `self._queued_next_ids`。
5. **`snapshot()` 新增字段**：
   - 每个 task 行字典新增：
     - `"inActiveRound": t["id"] in self._active_task_ids`
     - `"queuedNext": t["id"] in self._queued_next_ids`
   - 顶层字典新增：
     - `"canQueueNext": self._operation in _QUEUEABLE_OPERATIONS`
     - `"queuedNextCount": len(self._queued_next_ids)`
     - `"activeTaskCount": len(self._active_task_ids)`

#### B.2 `NativeBridge` 与 QML 交互细节

1. **`TaskListModel.fields`** 新增 `"inActiveRound"`、`"queuedNext"` 两个 role；`NativeBridge.refresh()` 同步透传，并且：
   - 当 `state["canQueueNext"]` 为真时，`row["chosen"] = bool(t["queuedNext"])`，`row["selectable"] = (not t["inActiveRound"]) and selectable_task(...) and (not high_score_done)`（或在 `TaskRow.qml` 中按 `inActiveRound` 锁定复选框），同时 `summary` 新增 `queuedNext`、`queuedVisible`、`queuedHidden`、`canQueueNext`。
   - 保持空闲时的 `summary` 所有既有字段名与含义 100% 不变。
2. **`NativeBridge` 新增槽**：
   - `@Slot() def clearNextQueue(self)`：调用 `self.controller.clear_next_queue()` 并刷新。
3. **`Main.qml` 页面跳转策略优化**：
   - 点「开始处理」时仍可切到运行日志（或保持现有 `startProcessing`），但**取消 `returnToTasksWhenIdle` 强制抢页跳回的侵入行为**——如果用户处理中途自己切回「课程任务」挑选下一轮，自动接力开启新轮次时**不把用户拉走**；
   - 如果用户当前正停在「运行日志」页（`currentPage === 1`）且正在查看上一轮或处于运行态，当 `appState.activeRunId` 切换为新接力轮次时，自动 `workbench.chooseLogRun(appState.activeRunId)` 实时跟随新轮日志！
4. **`课程任务` 运行中横幅与底栏**：
   - 仅当 `window.busy && window.appState.canQueueNext` 时，在任务列表上方显示一行紧凑 38px 蓝色进度条（`objectName: "runningQueueBanner"`）：本轮名称/进度条 + 已排下一轮徽章 +「查看实时日志」快捷链接；
   - 底部 `taskActions` 栏在运行中（`canQueueNext`）时：
     - 左侧显示 `下一轮已预选 N 项（本轮完成后自动开始）`（0 项时提示 `可直接勾选其他任务，本轮完成后自动接力`）+ `清空下一轮` 按钮；
     - 右侧保持红色 `停止处理` 按钮（`objectName: "startTasks"`）；
     - 空闲时保持「清空（`cancelAllSelected`）+ `selectionToggle` + 排除不计分 + 重新查分 + 开始处理」。

---

### 模块 C：三页 UI 重塑与左右分栏（Master-Detail）

#### C.1 统一暗色设计语言（`unipus_helper/qml/Theme.qml`）

保留全部既有属性名（向后兼容所有 QML 组件），优化色值对比度与层级清晰度，并新增低饱和轻语义色 token：
- 背景三层级：`canvas: "#111215"`（最深底/日志正文底）、`sidebar: "#16171b"`、`surface: "#1b1c21"`、`raised: "#23252c"`、`hover: "#2a2d36"`
- 线条：`subtleLine: "#262830"`、`line: "#323540"`、`selection: "#1e2d42"`、`selectionLine: "#385882"`
- 文字：`ink: "#f1f2f5"`、`secondary: "#b9bcc8"`、`muted: "#7e8394"`
- 主色与语义色：`accent: "#5ba4ff"`、`accentFill: "#1b74e4"`、`accentPressed: "#1463c8"`、`success: "#5cd08a"`、`successSurface: "#1b3326"`、`warning: "#e8b863"`、`warningSurface: "#332a19"`、`error: "#f27c78"`、`errorSurface: "#3a2022"`、`compulsory: "#f09c42"`、`compulsorySurface: "#332516"`、`queue: "#b69bff"`、`queueSurface: "#29223a"`

#### C.2 「课程任务」页（`Main.qml` Page 0 + `TaskRow.qml` + `AccountSummary.qml`）

- **精简 52px 顶栏**：
  - 左侧：当前页标题（16px DemiBold）+ `currentPage === 0` 时内联展示单元进度（`已完成 X/Y · Z%` + 80px 细 `ProgressTrack`，取代 72px 独立 `CourseOverview` 卡片，直接释放 ~88px 垂直高度）。
  - 右侧：`AccountSummary.qml` 升级为单行紧凑胶囊组（账号状态点+名称+状态 | **可点击下拉的模型快切按钮 `objectName: "modelSwitcher"`** | API 测试小按钮 `objectName: "apiStatus"`）。
- **合并工具条（44px）**：
  - 左侧：`扫描全部单元`（主色）+ `扫描当前单元` + `扫描作业` + `处理当前页` + 静默 `重启浏览器`；
  - 右侧直接放置搜索框 `taskSearch`（220px）；
  - 紧接下方 38px 过滤与快捷条：5 个紧凑筛选按钮（`filter_all/pending/required/redo/done`）+ 右侧轻量文字操作 `选择未完成必修`（`selectPending`）与 `选择低分重做`（`selectLowScore`）；移除上方冗余的「清空全部选择」条（保留表头全选框 `selectAllTasks` 在表头左端）。
- **克制的 `TaskRow.qml`（单行 44px）**：
  - 复选框 + 任务名（运行中附 `本轮` / `下一轮` 轻标签）+ 必修轻底色小标（不再用亮橙实心块）+ 计分文本 + 等宽数字分数（`scoreLabel_<id>`，仅文字变色，不再套厚重色块）+ 状态圆点与文字 + 静默「详情」（`questionDetails_<id>`）。
- **精简底栏（56px，`objectName: "taskActions"`）**：
  - 保留 `selectionToggle`（紧凑 24px 状态/快捷切换框）与 `cancelAllSelected`（有已选时显示「清空」），确保 `tests/test_system_tray.py` 全量通过且视觉不臃肿。

#### C.3 「任务处理」页（`unipus_helper/qml/TaskHistoryView.qml`）

彻底移除嵌套手风琴表格，改为 **左右分栏 Master-Detail**（零全局上下文引用）：
- **左侧栏（`width: root.compact ? 236 : 276`）**：
  - 顶部 3 档紧凑筛选条（`taskRunFilter_all` / `taskRunFilter_actionable` / `taskRunFilter_error`）；
  - 轮次 `ListView`（`objectName: "taskRunsList"`），每项 `objectName: "taskRunRow_" + runId`（内含点击区 `taskRunToggle_" + runId`）：
    - 仅显示 2 行：第 1 行（状态圆点 + 轮次标题 + 任务数），第 2 行（精简结果摘要 + 开始时间）；选中态左侧 3px `Theme.accent` 竖条 + `Theme.selection` 底色。
  - 默认自动选中最新一轮（`runs[0].id`）；支持 `selectRun(runId)`（兼容旧方法名 `expandRun(runId)` 作为别名！这样 `Main.qml` 与托盘通知点击无缝衔接）。
- **右侧明细面板（`Layout.fillWidth: true; Layout.fillHeight: true`，`objectName: "taskRunDetailPane"`）**：
  - 头部栏：当前轮次标题、状态轻徽章、起止时间 + **按需显示的操作按钮**：
    - `runRedoLow_<id>`：`visible: (selectedRun.redoLowCount || 0) > 0`
    - `runRedoSkipped_<id>`：`visible: (selectedRun.redoSkippedCount || 0) > 0`
    - `runRescoreAll_<id>`：`visible: (selectedRun.rescoreCount || 0) > 0`
    - `runOpenLog_<id>`：「查看报错日志 / 查看本轮日志」
  - 中断原因红条（仅 `errorMessage !== ""` 时显示）；
  - 任务点 `ListView`：整洁展示所属单元/小节、任务名、原因说明、状态圆点、等宽分数，以及行尾按需显示的 `taskRunRedo_<runId>_<idx>` 与 `taskRunRescore_<runId>_<idx>`。

#### C.4 「运行日志」页（新增 `unipus_helper/qml/LogWorkspace.qml` + 重构 `LogRunRow.qml` + 调优 `LogView.qml`）

彻底移除 `Main.qml` 中臃肿的三段手风琴与顶部悬空分区栏，整体封装为独立 `LogWorkspace.qml`（左右分栏 Master-Detail）：
- **左侧轮次栏（`width: compact ? 220 : 260`，当 `hasLogRuns` 为真时显示；无操作轮次刚启动时隐藏左侧栏、右侧全宽展示基础日志）**：
  - 顶部标题「运行轮次」+ 极简 `全部 / 异常` 筛选；
  - 轮次 `ListView`：每项使用精简后的 `LogRunRow.qml`（`objectName: "logRunRow_" + runId`、点击区 `logRunToggle_" + runId`），平时只展示状态圆点 + 轮次名 + 条数/红色错误数 + 时间；**仅悬停（或当前选中）时在右下角显示轻量的 `复制`（`copyRunLogs_<id>`）与 `AI包`（`copyRunAi_<id>`）**，告别 7 控件横向挤压。
  - 存在操作轮次且进入日志页时：如果 `activeLogRunId < 0`，自动选中最新一轮（`logRuns[0].id`），右侧立即展示该轮日志，**不再出现「展开前一片空白」或「展开后窄缝阅读」**！
- **右侧全高日志工作区（`Layout.fillWidth: true; Layout.fillHeight: true`）**：
  - **第 1 行（44px 上下文与工具栏）**：
    - 左：当前轮次标题 + `查看本轮任务点`（`objectName: "logJumpToTaskRun"`，仅 `kind === "task"` 显示）；
    - 右：列表/文本分段切换（`objectName: "logViewModeToggle"`，含 `logModeList` / `logModeText`）+ 一键「AI 排查包」快捷按钮 + 分裂复制按钮（`copyLogsGroup` / `copyLogs` / `copyLogsMenuTrigger` / `copyLogsMenu`，完整保留全部菜单项 `objectName`）。
  - **第 2 行（36px 分区下划线 Tab 栏，`objectName: "logSections"`）**：
    - **紧贴日志内容正上方！** 渲染全部 5 个分区（`logSection_<id>`），当前选中分区底部 2px 蓝色高亮条，异常/提醒有计数时用克制红/琥珀色数字提示。
  - **日志主体（占据全部剩余高度）**：
    - `LogView`（`objectName: "allActivity"`）：行高压缩为 `Math.max(32, messageColumn.implicitHeight + 12)`，上下 padding 从 12px 降到 6px，单屏展示条数翻倍；保留全部框选、右键菜单、行尾悬停复制、异常诊断报告「复制报告」按钮。
    - `LogTextPane`（`objectName: "logTextPane"`，含 `logTextArea` / `logTextRefreshBanner`）：保持原有防覆写划词逻辑不变。
    - 选中日志行时，底部居中浮现圆角胶囊（`objectName: "logSelectionFloating"`，含 `copySelectedLogsFloating` 与 `clearLogSelectionFloating`），不撑动顶部工具栏宽度。

---

## 4. 现有单测避坑清单（实施前必读）

以下是全仓库已扫描出的全部强依赖点，实施时必须逐项照顾：

1. **`tests/test_pr84_parser_executor_fixes.py`（L447–453）**
   - 直接读取 `ConfigEditor.qml` 源码字符串，断言包含 `sequences: [StandardKey.Save]` 与 `sequences: [StandardKey.Close]`，且不包含单数 `sequence:`。重构 `ConfigEditor.qml` 时原样保留这两行。
2. **`tests/test_config_hot_reload.py`（L350–398）**
   - 离屏加载 `ConfigEditor.qml`，查找 `field_model` 与 `field_debug_mode`，测试改磁盘 `config.json` 后把窗口 `visible` 从 `false` 切 `true` 能重载磁盘值并清空 `notice`，且零 QML 警告。
   - **必守**：4 个分组面板不能用 `Loader` 懒加载销毁，必须常驻（通过 `visible` 切换）；`StaticConfig` 测试桩没有 `reload()` 与多模型槽，QML 里调用前必须 `typeof configEditor.xxx === "function"` 判空。
3. **`tests/test_system_tray.py`（L135–165）**
   - 直接查找 `cancelAllSelected` 与 `selectionToggle` 并模拟点击清空所有单元已选任务。
   - **必守**：在精简底栏中保留这两个 `objectName` 与完整清空行为。
4. **`tests/test_task_grade_qml.py`（L79–118）**
   - 查找 `rescoreTasks`、`taskList`、`scoreLabel_<taskId>`、`questionDetails_<taskId>`、`taskQuestionDialog`、`taskScoreReason`。重构 `TaskRow.qml` 时必须保留这些 `objectName` 和点击弹窗接线。
5. **`tests/test_log_selection_qml.py`**
   - 查找 `allActivity`、`logRubberBand`、`copySelectedLogs`/`copySelectedLogsFloating`、`clearLogSelection`/`clearLogSelectionFloating`、`logSections`、`logSection_<id>`、`copyLogs`、`copyLogsMenuTrigger`、`copyLogsMenu`、`logViewModeToggle`、`logTextPane`、`logTextArea`、`logTextRefreshBanner`、`logContextMenu`。
   - **必守**：全部保留在 `LogWorkspace.qml` / `LogView.qml` / `LogTextPane.qml` 中，并确保 960px 宽度下右侧工具栏不溢出右边界。
6. **`tests/test_task_runs_and_log_accordion.py`（L481–562）**
   - 后端单测（L1–415）全部保持 100% 不改且通过；
   - QML 单测（`TaskRunsAndLogAccordionQmlTests`）原本断言旧版折叠态（`activeLogRunId == -1`、`taskRunDetail_1.isVisible() == False`、`collapseExpandedLogRun`）。因本次按用户明确要求升级为 **Master-Detail 左右分栏**，需同步更新这 2 个 QML 测试用例，改为断言：默认自动选中最新轮、点击左侧轮次切换右侧明细/日志、不切换也可点击单轮复制、双向跳转（`runOpenLog_1` ↔ `logJumpToTaskRun`）、960/1280/1800 三档宽度无溢出且零警告。
7. **`tests/test_qml_smoke.py`**
   - 会对 `unipus_helper/qml/*.qml` **逐文件独立编译**。所有新建/修改组件（`LogWorkspace.qml`、`LogRunRow.qml`、`TaskHistoryView.qml`、`AccountSummary.qml`）严禁在内部直接引用全局上下文 `workbench` / `configEditor` / `taskModel` / `logModel`（仅 `Main.qml` 与 `ConfigEditor.qml` 入口窗体允许）。
8. **`tests/test_code_size_budget.py` & `scripts/size_budget.json`**
   - 任何生产 `.py` 文件或函数超过预算都会让单测失败。优先把多模型逻辑放进全新的 `unipus_helper/model_profiles.py`；若 `workbench_controller.py` 或 `native_ui.py` 仍有小幅超出，按 `AGENTS.md` 在 `scripts/size_budget.json` 调高上限（文件 +100 行，写清 `reason`）并在交付时附 `python scripts/size_report.py` 数据。
9. **换行符规范（`AGENTS.md`）**
   - 全仓库统一 LF，若使用 Python 脚本写文件务必带 `newline="\n"`。

---

## 5. 新增回归测试用例清单

建议新增两个独立测试文件，确保核心逻辑与反证验证完备：

### 5.1 `tests/test_model_profiles.py`（多模型方案与顶栏秒切）
1. **旧版 `config.json` 自动迁移**：仅含顶层 `api_key`/`base_url`/`model` 时，`load_config` 自动生成 1 条默认方案且保持顶层字段完全一致；全空配置不生成假方案。
2. **多模型 CRUD 与顶层同步**：保存 3 个模型方案并切换 `active_model_id`，顶层 `api_key`/`base_url`/`model`/`max_tokens`/`temperature` 同步更新；不完整方案校验报错拦截、非法 `temperature`/`max_tokens` 报错拦截。
3. **不暴露明文 API Key**：`public_profile_summaries` 绝不包含 `api_key` 字段，只暴露 `id/name/model/host/active/configured`。
4. **顶栏一键秒切热生效**：调用 `bridge.switchModelProfile(id2)` 后，磁盘 `config.json` 更新、`bot.config` 与 `solver.ai_client` 热更新、`api_generation` 递增且 `apiStatus` 重置为「未检测」、账号凭据保留。
5. **QML 离屏集成测试（`ConfigEditor.qml` + `Main.qml`）**：
   - 在 `ConfigEditor.qml` 中新增、复制、编辑、切换、删除模型方案并保存；
   - 在 `Main.qml` 点击 `modelSwitcher` 下拉切模型，顶栏显示立即更新且零 QML 警告。

### 5.2 `tests/test_next_round_queue.py`（运行中排队下一轮与自动接力）
1. **运行中允许预选下一轮且不污染本轮**：`run` 执行期间，调用 `set_selection` / `toggle_selection` / `select_tasks` 写入 `_queued_next_ids`，`_active_task_ids` 不可被重复加入，高分已完成与已提交作业仍被安全护栏拒绝，`_selected` 不受干扰。
2. **登录/扫描期间仍保持锁定**：`login` / `scan` / `scan_homework` 期间修改选择仍返回 `ok=False`。
3. **本轮正常结束自动接力新轮次**：模拟 Round 1 跑完且 `_queued_next_ids` 有 2 项任务（含 1 项低分已完成需重做），验证：
   - Round 1 完整归档为 `runId=1`（`status="done"`）；
   - 自动启动 Round 2（`runId=2`，`actionName="自动接力处理"`，低分项自动带 `redo_requested=True`）；
   - 两轮日志严格隔离在各自 `runId` 桶中；
   - 结束后 `_operation` 干净归 `None`（验证无旧线程 `finally` 误杀竞态）。
4. **手动停止绝不自动接力且保留预选**：Round 1 运行中预选 2 项后调用 `stop()`，验证 Round 2 不会启动，且 2 项预选任务保留在 `self._selected` 中并有提醒日志。
5. **异常中断绝不自动接力且保留预选**：Round 1 抛浏览器异常时，Round 2 不启动，预选任务保留在 `self._selected` 并写明日志。
6. **QML 离屏验证**：运行态下 `Main.qml` 显示 `runningQueueBanner`，`TaskRow` 正确区分 `本轮`（不可再勾）与 `下一轮`（可自由勾选/清空），零 QML 警告。

---

## 6. 建议实施顺序与交付验证清单（供 Claude 执行）

建议按以下 4 阶段分步推进、每阶段即跑定向单测，降低联调复杂度：

1. **阶段 1：多模型后端 + `ConfigEditor` 接线**
   - 新增 `unipus_helper/model_profiles.py`，接入 `native_ui.py`、`workbench_controller.py`、`app_runtime.py`、`config.example.json`。
   - 跑 `tests.test_model_profiles` + `tests.test_config_hot_reload`。
2. **阶段 2：运行中下一轮队列与自动接力后端**
   - 改造 `workbench_controller.py` 与 `native_ui.py` 桥接。
   - 跑 `tests.test_next_round_queue` + `tests.test_redo_selection` + `tests.test_task_runs_and_log_accordion`（后端部分）。
3. **阶段 3：QML 全面重塑**
   - 更新 `Theme.qml` → 重构 `ConfigEditor.qml` → 重构 `AccountSummary.qml` → 重构 `TaskRow.qml` → 重构 `TaskHistoryView.qml` → 新增 `LogWorkspace.qml` 并精简 `LogRunRow.qml` / `LogView.qml` → 重塑 `Main.qml`。
   - 跑全部 QML 离屏单测：`test_qml_smoke`、`test_config_hot_reload`、`test_log_selection_qml`、`test_task_runs_and_log_accordion`、`test_system_tray`、`test_task_grade_qml`、`test_question_details_qml`、`test_accounts`、`test_model_profiles`、`test_next_round_queue`、`test_pr84_parser_executor_fixes`。
   - 离屏截图检查（`960×640` 与 `1280×820` 两种窗口尺寸）核对无截断、无重叠、无溢出。
4. **阶段 4：全量验收、文档与重新打包**
   - 设 `UNIPUS_TEST_CHROMEDRIVER` 运行全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`；
   - 运行 `python scripts/size_report.py` 确认全部在预算内（若有预算调整，交付时报告行数与近期修改次数）；
   - 更新 `docs/CODEBASE_GUIDE.md`、在 `docs/handoff/` 新增工作记录并同步更新 `docs/handoff/README.md`；
   - 保留 `dist\UnipusAI-Helper-Redo-FastStartup\config.json`（及 `logs\`），运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重新打包并执行 `--smoke-test` 自检。
