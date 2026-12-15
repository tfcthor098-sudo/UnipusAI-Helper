# 改进方案：配置修改免重启热生效（Hot Reload）

- **日期**：2026-12-11
- **基线状态**：`feat/fast-startup-and-study-features` @ `4e9bfcf`
- **需求来源**：用户反馈「当前软件在修改配置时，每次修改都需要重启才能生效，太麻烦」
- **核心目标**：
  1. 在「配置」窗口点击「保存配置」后，**绝大多数配置项（AI 接口/模型/温度/Max Tokens、识图开关、调试模式、达标分阈值、学习节奏与速度、跟读跳过模式、TTS 引擎/音色/代理、官方答案接口开关）立即热生效，无需重启软件**；
  2. `browser`（edge / chrome）等依赖已启动浏览器进程的选项：若尚未启动浏览器则立即生效；若浏览器已运行则**无需重启整个软件**，明确提示点击主界面「重启浏览器」即可切换；
  3. 热更新过程中**严守运行态安全**：不覆盖当前已登录账号的 `username`/`password`，不丢失正在进行中的 AI 对话/材料上下文，不与进行中的网络请求产生竞态崩溃。
- **目标读者**：Claude（按本方案实施代码修改、补齐单元测试、更新 `docs/handoff/` 并重新打包交付）

---

## 第一部分：现状审计（为什么当前所有配置都要重启）

### 1.1 根因一：保存链路到磁盘即终止，未回流内存

- `unipus_helper/native_ui.py`：`NativeModernGUI.mainloop`（第 734 行）创建 `ConfigEditor(PROJECT_ROOT / "config.json")`，未向其传入任何运行时回调或控制器引用。
- `ConfigEditor.save`（`native_ui.py:113-171`）校验通过后仅调用 `save_config(self.path, data)` 写入磁盘，随后直接发出写死文案：
  `"配置已保存，重新启动后生效"`。
- `unipus_helper/qml/ConfigEditor.qml` 第 52 行、第 155 行也写死了「保存后重新启动生效」提示。

### 1.2 根因二：多处子组件在 `__init__` 时将配置拍成快照，不会随 `config` 自动刷新

即使把新的 `Config` 赋回 `bot.config` / `solver.config`，以下 8 处初始化快照仍会停留在旧配置：

| 运行时组件 | 代码位置 | 初始化时缓存的旧状态 | 涉及配置项 |
| --- | --- | --- | --- |
| `app_runtime.DEBUG_MODE` | `app_runtime.py:117, 283-284` | 仅在 `Config.from_json` 时更新全局标志 | `debug_mode` |
| `UCampusBot` | `ucampus_bot.py:44-49, 442-443` | `self.config`（**注意：持有当前已登录账号的 `username`/`password`**）、`self.browser = get_spec(...)` | `browser`, `url`, `token_full` 及全部字段 |
| `AISolver` | `solver/solver.py:46-89` | `self.config`、`self.ai_client.reading_pause`（仅在 `__init__` 时按 `study_pacing_enabled` 绑定） | `screenshot`, `score_threshold`, `record_score_threshold`, `skip_record_mode`, `study_pacing_enabled`, `reading_speed_wpm` |
| `OpenAICompatibleClient` | `ai_client.py:29-36` | `self.config`、`self.enabled`、`self.client = OpenAI(...)` | `api_key`, `base_url`, `model`, `temperature`, `max_tokens` |
| `VideoHandler` | `content_handlers.py:339-356` | `self.config`、`self.analyzer_client = OpenAI(...)` | `api_key`, `base_url`, `model`, `temperature`, `max_tokens` |
| `TTSEngine` | `tts.py:26-33` | `self.engine`、`self.voice`、`self.proxy`、`_cache`、`_edge_failures`（与 `executor.tts` / `publish_executor.tts` 共享同一实例） | `tts_engine`, `tts_voice`, `tts_proxy` |
| `OfficialAnswerProvider` | `answer_api.py:745-763` | `self.config`、`self.enabled`、`self.secret`、`self.host`、`self.timeout`、`self._configured_open_id`、`self.cache.enabled`、`self._disabled_reason`、`self.reason` | `answer_api_enabled`, `answer_api_cache`, `answer_api_open_id`, `answer_api_secret`, `answer_api_host`, `answer_api_timeout` |
| `AnswerExecutor` / `PublishAnswerExecutor` | `answer_executor.py:59-69`, `publish/executor.py:38-39` | `self.config`、`self.typing_interval`（仅在 `__init__` 计算一次） | `study_pacing_enabled`, `typing_speed_cpm` |
| `WorkbenchController` / `NativeBridge` | `workbench_controller.py:107-160, 311-354` | `_api_status` / `_api_ok` / `_api_fail`（旧接口检测结果）、UI 快照缓存 | `model`, `api_key`, `base_url`, `answer_api_enabled`, `score_threshold`, `debug_mode` |

---

## 第二部分：配置项分类与生效策略

将全部配置项分为 2 类，给用户清晰、诚实、零歧义的反馈：

### 2.1 保存后立即热生效（绝大部分常用项）

- **AI 接口与生成参数**：`api_key`、`base_url`、`model`、`temperature`、`max_tokens`
  - 同步刷新 `OpenAICompatibleClient` 与 `VideoHandler.analyzer_client`；
  - 若 `api_key`/`base_url`/`model` 任一变化，重置工作台 API 检测状态为「未检测」（若清空则为「未配置 API」），侧栏模型名称立即刷新。
- **识图 / 调试 / 跟读跳过**：`screenshot`、`debug_mode`、`skip_record_mode`
  - 下一次题目处理或截图判断立即读到最新值。
- **学习节奏测试**：`study_pacing_enabled`、`reading_speed_wpm`、`typing_speed_cpm`
  - 立即同步更新 `ai_client.reading_pause`（开启则挂上 `solver._wait_for_reading_passage`，关闭则置 `None`）以及 `executor.typing_interval`、`publish_executor.typing_interval`。
- **低分重做达标分**：`score_threshold`、`record_score_threshold`
  - `WorkbenchController.snapshot()` 立刻按新阈值重算任务列表的 `score_abnormal` 与 `redo_selectable`（低分标红、重做筛选实时变化）。
- **TTS 语音合成**：`tts_engine`、`tts_voice`、`tts_proxy`
  - 原地刷新 `solver.tts_engine`（由于 `executor.tts` 与 `publish_executor.tts` 指向同一对象，三处同步生效），配置变更时清空内存音频缓存 `_cache` 并归零 `_edge_failures`。
- **官方答案接口**：`answer_api_enabled`（及 JSON 中的 `answer_api_cache` / `answer_api_open_id` / `answer_api_secret` / `answer_api_host` / `answer_api_timeout`）
  - 原地刷新 `solver.answer_api` 状态与开关，顶部状态栏 `answerApiEnabled` 同步刷新。

### 2.2 仅在浏览器/会话边界生效（无需重启整个软件）

- **`browser`（edge / chrome）**：
  - 立即更新 `bot.browser = get_spec(new_config.browser)`；
  - 若当前**尚未启动浏览器**（`driver is None`）：下次登录直接启动新浏览器，**无需任何重启**；
  - 若当前**浏览器已启动**：提示用户「配置已生效；浏览器类型切换将在点击『重启浏览器』后生效」（无需退出重开整个软件）。
- **`url` / `token_full`**：
  - 立即更新到 `bot.config`；未登录时下次登录直接生效，已登录状态下在重登或「重启浏览器」时生效。

---

## 第三部分：详细设计方案

### 3.1 `Config.from_dict(data)` 与统一构建入口（`unipus_helper/app_runtime.py`）

1. 将 `Config.from_json(path)` 中的校验与构造逻辑拆出为类方法 `Config.from_dict(data: dict) -> Config`，`Config.from_json(path)` 内部读文件后调用 `cls.from_dict(data)`。
   - 这样可以确保热更新时**经过与冷启动完全一致的校验与归一化逻辑**，同时继续同步更新 `app_runtime.DEBUG_MODE = bool(data.get("debug_mode", False))`。
   - **重要兼容**：`Config.from_json` 行为、异常文案、默认值保持 100% 不变。

### 3.2 各核心组件新增原地热更新方法 `apply_config(config: Config)`

采用**原地更新（in-place update）而非销毁重建组件**，确保：
- `ai_client` 已积累的 `conversation_history` / `material_messages` / `accumulated_passages` 不丢失；
- 正在进行中的单次 HTTP/AI/答案接口请求仍持有局部对象引用，不会因热更新崩溃；
- 下一次题目或操作自动使用新配置。

具体需要添加的 `apply_config` 方法：

1. **`OpenAICompatibleClient.apply_config(self, config: Config)`**（`unipus_helper/ai_client.py`）：
   - 比较旧/新 `(api_key, base_url, model)`：
     - 更新 `self.config = config`；
     - 重新计算 `self.enabled`；
     - 若 `not self.enabled` 则 `self.client = None`；若 `self.client is None` 或 `api_key`/`base_url` 变化，则重建 `OpenAI(api_key=config.api_key, base_url=config.base_url)`；
     - 保留 `conversation_history`、`material_messages`、`current_chapter_id`、`accumulated_passages`、`reading_pause` 不动。
   - 提示：`ask()` 中读 `self.client` 时先取局部引用 `client = self.client` 再调用，避免极端并发下 `self.client` 被置 `None` 触发 `AttributeError`。

2. **`VideoHandler.apply_config(self, config: Config)`**（`unipus_helper/content_handlers.py`）：
   - 更新 `self.config = config`；
   - 按新配置同步更新 `self.analyzer_client`（仅当 `api_key`/`base_url`/`model` 完整配置时创建/重建 `OpenAI(...)`，否则置 `None`）。

3. **`TTSEngine.apply_config(self, engine: str, voice: str = "", proxy: str = "")`**（`unipus_helper/tts.py`）：
   - 归一化新值 `new_engine`、`new_voice`、`new_proxy`（注意 `proxy` 留空时仍回退 `os.environ.get("UNIPUS_TTS_PROXY", "")`）；
   - 若三者任一发生变化：更新属性、清空 `self._cache.clear()`、重置 `self._edge_failures = 0`、`self.last_error = ""`。

4. **`OfficialAnswerProvider.apply_config(self, config: Any)`**（`unipus_helper/answer_api.py`）：
   - 更新 `self.config`、`self.enabled`、`self.secret`、`self.host`、`self.timeout`、`self._configured_open_id`；
   - 更新 `self.cache.enabled = _truthy(getattr(config, "answer_api_cache", True))`（保留缓存目录与已有缓存文件）；
   - 若从关闭切为开启，且非依赖缺失导致的停用，更新 `self.reason = "尚未准备"`；若切为关闭，更新 `self.reason = "已在配置里关闭官方答案接口"`，并安全重置当次未消费态 `self.active = False` / `self.abandoned = False`（不清除 `stats`）。

5. **`AnswerExecutor.apply_config(self, config: Any)`**（`unipus_helper/answer_executor.py`，`PublishAnswerExecutor` 继承自动复用）：
   - 更新 `self.config = config`；
   - 重新计算 `self.typing_interval`：
     ```python
     self.typing_interval = 0.0
     if getattr(config, 'study_pacing_enabled', False):
         from unipus_helper.study_pacing import typing_interval_seconds
         self.typing_interval = typing_interval_seconds(
             getattr(config, 'typing_speed_cpm', 180))
     ```

6. **`AISolver.apply_config(self, config: Config)`**（`unipus_helper/solver/solver.py`）：
   - 更新 `self.config = config`；
   - 依次向下传播（全部做 `getattr` / `hasattr` 防御，兼容单测里的轻量 mock solver）：
     - `self.ai_client.apply_config(config)`
     - 同步阅读节奏钩子：
       `self.ai_client.reading_pause = self._wait_for_reading_passage if getattr(config, 'study_pacing_enabled', False) else None`
     - `self.tts_engine.apply_config(getattr(config, 'tts_engine', 'auto'), getattr(config, 'tts_voice', ''), getattr(config, 'tts_proxy', ''))`
     - `self.executor.apply_config(config)`
     - `self.publish_executor.apply_config(config)`
     - `self.video_handler.apply_config(config)`
     - `self.answer_api.apply_config(config)`

7. **`UCampusBot.apply_config(self, new_config: Config) -> dict`**（`unipus_helper/ucampus_bot.py`）：
   - **关键防踩坑（保留当前登录账号凭据！）**：
     - `config.json` 中不再保存账号密码（由「账号管理」维护），`UCampusBot.activate_account()` 才把当前登录账号的 `username`/`password` 注入 `self.config`。
     - 因此必须保留当前的 `username` 与 `password`：
       ```python
       current = getattr(self, 'config', None)
       merged = dataclass_replace(
           new_config,
           username=getattr(current, 'username', '') if current is not None else new_config.username,
           password=getattr(current, 'password', '') if current is not None else new_config.password,
       )
       ```
   - 对比变更项并返回摘要字典，例如：
     - `browser_changed = (old_browser != merged.browser)`
     - `needs_browser_restart = browser_changed and (self.driver is not None)`
     - `auth_changed = (old_url != merged.url) or (old_token != merged.token_full)`
     - `ai_changed = (old_api_key, old_base_url, old_model) != (merged.api_key, merged.base_url, merged.model)`
   - 更新 `self.config = merged` 与 `self.browser = get_spec(merged.browser)`。

### 3.3 `WorkbenchController.apply_config(self, raw_data: dict) -> dict`（`unipus_helper/workbench_controller.py`）

新增集中协调入口，负责线程安全地把保存后的配置字典应用到全链路：

1. 调用 `Config.from_dict(raw_data)` 构建校验后的 `new_config`（同时刷新 `app_runtime.DEBUG_MODE`）。
2. 在 `with self._lock:` 中：
   - 记录旧状态：是否有运行中的任务 `busy = (self._operation is not None)`；
   - 若 `self.bot` 支持 `apply_config`，调用 `info = self.bot.apply_config(new_config)` 并取合并后的 `active_config = self.bot.config`；否则做兼容性回退（保留现有 `username`/`password` 后赋值 `self.bot.config`）；
   - 若 `self.solver` 非 `None`：调用 `self.solver.apply_config(active_config)`（若测试替身无 `apply_config` 则直接设 `self.solver.config = active_config`）；
   - 若 `ai_changed` 为真：重置 `_api_testing = False`（不打断正在跑的检测，或仅在非 testing 时重置）、更新 `_api_status` / `_api_ok` / `_api_fail` 为 `"未检测"`（已配置 AI）或 `"未配置 API"`（未配置 AI）；
   - 写一条清晰的运行日志（如 `配置已热更新并立即生效`；若换了浏览器且浏览器已启动则补充提示）。
3. 组装面向用户的精准提示语返回：
   - 正常情况：`"配置已保存并立即生效"`
   - 任务运行中保存：`"配置已保存，已立即生效（进行中的步骤完成后将按新配置执行）"`
   - 浏览器已启动且修改了 `browser`：`"配置已保存并生效；切换浏览器需点击「重启浏览器」后生效"`（无需重启软件）
   - 若仅改了 `url` / `token_full` 且已登录：`"配置已保存；登录地址/Token 将在下次登录或重启浏览器时生效"`

### 3.4 `ConfigEditor` & QML 窗口体验补全（`unipus_helper/native_ui.py`, `unipus_helper/qml/ConfigEditor.qml`, `Main.qml`）

1. **`ConfigEditor`（`native_ui.py:95-172`）**：
   - `__init__(self, path, first_run=False, on_saved=None)`：新增可选回调 `on_saved`（默认 `None`，保持现有单测 `ConfigEditor(path)` 和 `setup_first_run()` 100% 兼容）。
   - `NativeModernGUI.mainloop`（第 734 行）创建 `ConfigEditor` 时传入回调：
     ```python
     def on_config_saved(data):
         result = self.apply_config(data)
         bridge.refresh(force=True)
         return result
     config_editor = ConfigEditor(PROJECT_ROOT / "config.json", on_saved=on_config_saved)
     ```
   - `ConfigEditor.save(values)` 写盘成功后：
     - 若 `self.first_run`：保持原行为，发射 `self.saved.emit("配置已保存", True)`；
     - 若 `callable(self._on_saved)`：调用并读取返回的提示文案（异常时妥善捕获并回退提示 `"配置已保存，热更新失败（重启后生效）：..."`，不丢已落盘的配置）；
     - 发射 `self.valuesChanged.emit()`。
   - **新增 `valuesChanged = Signal()` 与 `@Slot() def reload(self)`**：
     - 将 `@Property("QVariantMap", constant=True)` 改为 `@Property("QVariantMap", notify=valuesChanged)`；
     - `reload()` 重新从 `self.path` 读取配置并 `valuesChanged.emit()`，解决 `Main.qml` 中复用隐藏窗口时“改了一半未保存关闭，再打开残留脏值”的问题。
2. **`ConfigEditor.qml`**：
   - 第 52 行提示改为：
     `"设置模型、作答策略和浏览器，保存后立即生效（切换浏览器需重启浏览器）；账号请在「账号管理」中维护"`；
   - 第 155 行提示改为：
     `"仅用于测试作答节奏；中文阅读按字数估算。速度设为 30–600，保存后立即生效。"`；
   - 监听 `onVisibleChanged`：窗口重新打开（`visible && !configEditor.firstRun`）时清空旧 `window.notice = ""` 并调用 `configEditor.reload()`，同时确保表单控件能重新同步到最新 `configEditor.values`（注意 QML 中用户输入后会打破单向属性绑定，建议增加 `function syncFromConfig()` 在 `reload()` / `onValuesChanged` 时显式把各输入框、勾选框和下拉框重置为 `configEditor.values`）。
3. **测试兼容性注意**：
   - `tests/test_accounts.py`、`tests/test_log_selection_qml.py`、`tests/test_system_tray.py`、`tests/test_question_details_qml.py`、`tests/test_task_grade_qml.py` 中的 `StaticConfig` / mock `configEditor` **没有** `reload()` 方法！
   - 因此在 `ConfigEditor.qml` 中调用 `reload()` 时**必须先判存在**：
     `if (typeof configEditor.reload === "function") configEditor.reload()`！

---

## 第四部分：单测避坑清单与新增测试用例

### 4.1 现有单测兼容约束（务必保持全绿）

1. **`tests/test_no_live_score_control.py:39`**：
   - 直接调用 `ConfigEditor(path)`（不传 `on_saved`）并调 `editor.save({})`，断言 `editor.completed` 为 `True` 且移除旧键 `target_accuracy`。`on_saved` 必须是默认 `None` 的可选参数。
2. **QML 夹具测试（5 个文件）**：
   - `tests/test_accounts.py:239`、`tests/test_log_selection_qml.py:53`、`tests/test_question_details_qml.py:52`、`tests/test_system_tray.py:64`、`tests/test_task_grade_qml.py:68` 注入的 `StaticConfig` 只有 `values` 和 `firstRun` 属性，没有 `reload()` 槽函数；QML 中必须做 `typeof configEditor.reload === "function"` 保护，且不要把 `valuesChanged` 当成强制依赖阻塞 QML 加载。
3. **`tests/test_pr84_parser_executor_fixes.py:447-453`**：
   - 断言 `ConfigEditor.qml` 保留 `sequences: [StandardKey.Save]` 和 `sequences: [StandardKey.Close]`，修改 QML 时勿改动快捷键写法。
4. **`tests/test_core_modules.py:327-350`**：
   - 测 `load_config` / `save_config` 往返与 `answer_api_enabled` 归一化，保持不变。
5. **模块单向依赖**：
   - 子模块不得 `import UnipusAI_Helper`；`app_runtime.py` 不反向 import `solver` / `ucampus_bot`。

### 4.2 建议新增的单元测试（建议新建 `tests/test_config_hot_reload.py`）

1. **`Config.from_dict` 与 `DEBUG_MODE` 同步**：
   - 验证 `Config.from_dict({"debug_mode": True, ...})` 与 `Config.from_json` 校验规则完全一致，且 `app_runtime.DEBUG_MODE` 实时翻转 `False -> True -> False`。
2. **账号凭据保护（核心防回归）**：
   - 模拟 `bot` 已通过 `activate_account("13800138000", "secret")` 登录，此时 `config.json` 中 `username=""`、`password=""`；
   - 执行 `controller.apply_config(...)` 修改 `model` / `screenshot` 后，断言 `bot.config.username == "13800138000"`、`bot.config.password == "secret"` 且 `solver.config` 同步保留凭据。
3. **各子组件热生效验证**：
   - **AI 客户端**：从无 AI 配置热更新为已配置 AI → `ai_client.enabled == True`、`ai_client.client` 已创建、原有 `conversation_history` 与 `material_messages` 完好保留；再改 `model`/`temperature`/`max_tokens` 或 `api_key` 后 `client` 同步更新且 `WorkbenchController` 重置 `_api_status == "未检测"`。
   - **视频弹题客户端**：`video_handler.config` 与 `video_handler.analyzer_client` 同步刷新。
   - **学习节奏**：从关闭热开启 `study_pacing_enabled=True, reading_speed_wpm=300, typing_speed_cpm=240` → `ai_client.reading_pause` 绑定为 `solver._wait_for_reading_passage`，`executor.typing_interval` 与 `publish_executor.typing_interval` 同步更新为 `60 / 240`；再热关闭后 `reading_pause is None` 且 `typing_interval == 0.0`。
   - **TTS**：修改 `tts_engine` / `tts_voice` / `tts_proxy` → `solver.tts_engine`（同时即 `executor.tts` / `publish_executor.tts`）属性立即更新、`_cache` 清空、`_edge_failures` 归零。
   - **官方答案接口**：热切换 `answer_api_enabled` `False <-> True` → `solver.answer_api.enabled` 同步切换，`snapshot()["answerApiEnabled"]` 同步变化。
   - **低分阈值**：热修改 `score_threshold`（例如 `80 -> 95`）→ 已扫描任务中 90 分任务在 `controller.snapshot()` 中立即变为 `score_abnormal=True`、`redo_selectable=True`。
   - **识图开关 & 跟读跳过**：热修改 `screenshot`、`skip_record_mode` → `solver.config.screenshot` 与 `solver._skip_record_mode()` 立即反映新值。
4. **浏览器切换提示区分**：
   - `driver is None` 时修改 `browser: "edge" -> "chrome"`：`bot.browser.key == "chrome"`，提示「配置已保存并立即生效」；
   - `driver` 已存在时修改 `browser: "edge" -> "chrome"`：`bot.browser.key == "chrome"`，提示包含「重启浏览器」。
5. **`ConfigEditor` 回调与 `reload()`**：
   - `ConfigEditor(path, on_saved=cb).save(...)` 触发回调并返回回调提示语；
   - 修改 `config.json` 后调用 `editor.reload()` 正确更新 `editor.values` 并发射 `valuesChanged`。

---

## 第五部分：验证与交付清单

1. 全量单元测试（含无头 Chrome DOM 夹具）：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
2. 重新打包 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`：
   - 确认没有进程占用目标目录，保留其中的 `config.json` 与 `logs\`；
   - 以 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 构建并用 `QT_QPA_PLATFORM=offscreen` 运行 `--smoke-test` 验证退出码 `0`。
3. 新增 `docs/handoff/2026-12-11_<主题>.md` 并同步更新 `docs/handoff/README.md`。
4. 保持工作区既有未跟踪本地调试文件及未提交改动完好，不覆盖、不误删。
