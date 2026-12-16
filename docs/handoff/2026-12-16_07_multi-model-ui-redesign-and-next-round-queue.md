# 2026-12-16 多模型方案、界面重排与「运行中预选下一轮」

- 方案：[docs/plans/2026-12-16_05_multi-model-ui-redesign-and-next-round-queue.md](../plans/2026-12-16_05_multi-model-ui-redesign-and-next-round-queue.md)（Claude 实施）
- 基线：`0a8865d`；用户离开电脑期间全权实施，打包版当时正在跑一轮任务（见同日 [08 记录](2026-12-16_08_round3-low-score-root-causes.md)）。

## 1. 背景与问题

1. 只能存一套 AI 配置，换模型要反复改 API Key / 地址 / 模型名。
2. 主界面在 960px 宽度下顶栏、搜索框溢出；「任务处理」轮次折叠表格和「运行日志」工具栏拥挤，找最新一轮要逐个展开。
3. 一轮任务运行中整张任务表锁死，只能等本轮结束再勾下一批，人不在电脑前就白白空等。

## 2. 设计决策

1. **多模型方案**（`model_profiles` + `active_model_id`）：顶层 `api_key/base_url/model/max_tokens/temperature` 始终等于启用方案，`Config.from_dict` 与旧版本程序只读顶层，零改动兼容。
   - 旧配置（没有列表，或列表为空但顶层手填了 AI 字段）自动迁移为 `id=default` 的方案；在配置窗口删光方案时保存同时清空顶层（= 只用官方答案接口），不会被迁移逻辑“复活”。
   - `Config.from_dict` 冷启动先 `normalize_model_profiles`，手改 `config.json` 的 `active_model_id` 也立即一致。
   - QML 只拿 `public_profile_summaries`（不含 API Key）；顶栏切换走 `NativeBridge.switchModelProfile` → `ConfigEditor.activateModelProfile`（读盘、切换、保存、热更新）。
2. **运行中预选下一轮**（`NextRoundQueueMixin`）：运行/重新查分/快速处理期间，任务表进入「预选」模式，本轮任务锁定显示「本轮处理中」，其余可勾成「下一轮」。
   - 本轮**正常结束**且未关闭程序 → 立即以「自动接力处理」开新一轮（独立轮次与日志，接力提示写在新一轮里）。
   - **手动停止 / 异常** → 不自动开，预选并回普通勾选并写一条警告日志。
   - 扫描类动作清空预选；已提交作业、已完成且非低分重做候选的任务不可预选。
3. **界面**：配置窗口改为左侧分组导航（模型 / 评分 / 语音 / 浏览器），模型方案可新增、复制、删除、启用；顶栏改为胶囊（账号、运行状态、模型一键切换菜单、API 状态），窄窗口时账号名、模型名、搜索框可收缩，进度条隐藏；「任务处理」改为主从布局（左轮次列表，右详情，默认选最新一轮）；「运行日志」拆出 `LogWorkspace`（左轮次列、右工具栏 + 下划线分区 + 浮动选区胶囊）；任务行 44px、轻量必修徽标、状态点；新增统一下拉框 `UiCombo`。

## 3. 改动清单与核心符号

- 新增 `unipus_helper/model_profiles.py`：`normalize_model_profiles`、`clean_profiles`、`sync_active_profile_to_top`、`validate_model_profiles`、`merge_top_into_active`、`activate_model_profile`、`public_profile_summaries`、`active_model_name`。
- 新增 `unipus_helper/next_round_queue.py`：`NextRoundQueueMixin`（`_queue_mode`、`_can_queue_task`、`_queue_*` 选择、`clear_next_queue`、`_mark_active_round`、`_queued_runnable_tasks`、`_settle_next_round`），`RELAY_LABEL = "自动接力处理"`。
- `unipus_helper/workbench_controller.py`：继承 `NextRoundQueueMixin`；快照加 `inActiveRound/queuedNext/queueable/canQueueNext/queuedNextCount/activeTaskCount`；选择类方法运行中转预选；`_launch_operation` 调 `_mark_active_round`；`_run_operation` 的 finally 先 `_settle_next_round`，没接力才清理 `_operation` 等状态。
- `unipus_helper/native_ui.py`：`load_config` 归一化；`ConfigEditor.save` 支持方案列表；新 slot `ConfigEditor.activateModelProfile`、`NativeBridge.switchModelProfile/clearNextQueue`；`refresh` 输出 `modelProfiles/activeModelId/activeModelName` 与预选字段。
- `unipus_helper/app_runtime.py`：`Config.from_dict` 先归一化模型方案。
- QML：`Theme.qml`（新色板）、新增 `UiCombo.qml`、`LogWorkspace.qml`；重写 `ConfigEditor.qml`、`AccountSummary.qml`、`TaskHistoryView.qml`、`LogRunRow.qml`、`Main.qml`；调整 `TaskRow.qml`、`LogView.qml`。`CourseOverview.qml` 文件保留未用。
- `config.example.json` 加 `active_model_id`、`model_profiles` 空值；`docs/CODEBASE_GUIDE.md` 补两个新模块与 QML 结构。

## 4. 验证与测试结果

- 新增 `tests/test_model_profiles.py`（11 项：迁移/空列表迁移/冷启动、校验、切换、不泄露 Key、配置窗口增删复制启用保存、顶栏一键切换热生效）、`tests/test_next_round_queue.py`（6 项：守卫、扫描/登录锁定、正常结束接力且两轮日志隔离、手动停止保留勾选、异常保留勾选、桥接勾选态）。
- 改写 `tests/test_log_selection_qml.py`（浮动胶囊、宽度分档）、`tests/test_task_runs_and_log_accordion.py`（主从布局选最新一轮、双向跳转、单轮复制、窄宽适配）。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设 `UNIPUS_TEST_CHROMEDRIVER`）926 项全部通过、0 跳过（含 08 记录的改动）。
- 离屏截图人工核对 960 / 1280 宽度下任务页（空闲 / 预选）、任务处理、运行日志、配置窗口无溢出，QML 0 警告。

## 5. 后续注意事项与待办

- **未验证**：真机外观（离屏截图字体为方框）、真实运行中预选与自动接力（离线测试已覆盖控制器逻辑）、旧 `config.json` 首次被新版保存后的迁移结果（单测覆盖）。
- 用户真机重点看：运行中勾任务应显示「下一轮」紫色标签、底部「清空下一轮」；本轮正常结束后日志新一轮第一行「上一轮已结束，自动接力开启下一轮处理（共 N 项任务）。」。
- 体量：`native_ui.py` 1155/1192、`workbench_controller.py` 1443/1497，余量都不多，仍是前两位拆分候选。
