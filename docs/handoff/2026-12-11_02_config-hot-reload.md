# 2026-12-11 配置保存后免重启热生效（Hot Reload）

- **日期**：2026-12-11
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `bf4e193`
- **工作区状态**：已提交并推送，已重打 exe 并通过 `--smoke-test`；待用户在真实账号下实测
- **记录人**：Claude
- **实施方案**：[../plans/2026-12-11_02_config-hot-reload.md](../plans/2026-12-11_02_config-hot-reload.md)（用户提供，未纳入提交）

## 1. 背景与问题

用户反馈：在「配置」窗口改任何一项都要重启软件才生效。

## 2. 根因与设计决策

- **保存链路写完磁盘就结束了**：`ConfigEditor.save` 只调用 `save_config` 写盘，没有通知运行中的程序，提示语也是写死的「重新启动后生效」。
- **组件在 `__init__` 时缓存了配置**：`OpenAICompatibleClient.client`、`VideoHandler.analyzer_client`、`TTSEngine` 的引擎/音色/代理、`OfficialAnswerProvider` 的开关/密钥/超时、两个执行器的 `typing_interval`、`ai_client.reading_pause`、`UCampusBot.browser`，只换 `config` 引用不会刷新这些值。
- **方案：原地更新，不重建组件**。各组件新增 `apply_config`，只替换配置相关字段。AI 对话历史、阅读材料、已处理记录都保留；正在进行的请求用的是局部引用，不受影响。
- **账号凭据必须保留**：`config.json` 里不存账号密码，当前账号的密码是 `activate_account` 写进 `bot.config` 的。`UCampusBot.apply_config` 用 `dataclass_replace` 把当前的 `username`/`password` 合并进新配置，否则后续 SSO 自动重登会拿到空账号。
- **校验与冷启动一致**：拆出 `Config.from_dict`，`from_json` 改为调用它；热更新前先读回刚写入的文件，再交给 `from_dict`。所以热更新和冷启动看到的内容完全一致，包括 `token_full` 去引号。
- **浏览器类型不动正在运行的浏览器**：只更新 `bot.browser`。浏览器还没启动时，下次登录直接用新浏览器；已经启动时，提示点「重启浏览器」，不用重启软件。`url`/`token_full` 在已登录状态下要到下次登录或重启浏览器时才生效。

## 3. 改动清单与核心符号

- `unipus_helper/app_runtime.py`：新增 `Config.from_dict(data)`（不修改传入的字典，同时刷新 `DEBUG_MODE`），`from_json` 读文件后转调它，异常文案和默认值不变。
- `unipus_helper/ai_client.py`：新增 `OpenAICompatibleClient.apply_config`，只在 `api_key`/`base_url` 变化或客户端为空时重建 `OpenAI`，AI 未配置时置 `None`。`ask()` 开头取局部 `client`/`config`，整次请求都用这两个局部引用。
- `unipus_helper/content_handlers.py`：新增 `VideoHandler.apply_config`；`_intelligent_select_answer` 改用局部 `analyzer_client`/`config`。
- `unipus_helper/tts.py`：新增 `TTSEngine.apply_config(engine, voice, proxy)`。值有变化时清空 `_cache`，把 `_edge_failures` 归零，并返回是否变化。`proxy` 留空时仍回退环境变量 `UNIPUS_TTS_PROXY`。
- `unipus_helper/answer_api.py`：新增 `OfficialAnswerProvider.apply_config`，刷新开关、密钥、地址、超时（限制在 5–120 秒）、`open_id` 和 `cache.enabled`。关闭时同时清掉 `active`/`abandoned`，`stats` 和缓存文件保留。因缺依赖停用的（`_disabled_reason`）不会被重新打开。
- `unipus_helper/answer_executor.py`：把 `typing_interval` 的计算移到新方法 `AnswerExecutor.apply_config`，`__init__` 也调用它，`PublishAnswerExecutor` 继承复用。
- `unipus_helper/solver/solver.py`：新增 `AISolver.apply_config`，依次下发到 `ai_client`（同时挂上或卸下 `reading_pause`）、`tts_engine`、`executor`、`publish_executor`、`video_handler`、`answer_api`，每个组件都先做存在性检查。
- `unipus_helper/ucampus_bot.py`：新增 `UCampusBot.apply_config(new_config) -> dict`，保留当前账号凭据，更新 `config`/`browser`，返回 `browser_changed`/`browser_running`/`needs_browser_restart`/`auth_changed`/`ai_changed`。
- `unipus_helper/workbench_controller.py`：
  - 新增 `WorkbenchController.apply_config(raw_data) -> {"ok", "message"}`，在锁内依次更新 bot 和 solver。如果 bot 没有 `apply_config`，回退为手动保留凭据后赋值。AI 接口（key/地址/模型）变化时，检测状态重置为「未检测」或「未配置 API」。返回的提示语分四种：浏览器已启动且改了浏览器类型、已登录时改了地址或 Token、任务进行中、一般情况。
  - 新增 `_api_generation`：`_probe_api` 在开始时记下代号，配置变更后代号不一致的旧检测结果直接丢弃，`_api_testing` 也不由旧线程清零。
  - 新增 `_sync_solver_config(solver)`：`_login_account`、`_restart_browser` 拿到新 solver 后，如果它的 `config` 不是 `bot.config` 这个对象（说明登录期间保存过配置），就补一次 `apply_config`。
- `unipus_helper/native_ui.py`：
  - `ConfigEditor.__init__(path, first_run=False, on_saved=None)`；新增 `valuesChanged` 信号，`values` 改为 `notify=valuesChanged`；新增 `@Slot reload()`。
  - `save()` 写盘后调用 `_apply_saved()`：读回文件，再调 `on_saved`，回调可以返回字符串或字典。回调出异常时提示「配置已保存，热更新失败（重启后生效）」，已写盘的配置保留。没有回调时（只有测试会这样）仍提示「重新启动后生效」。首次运行的提示不变。
  - `NativeModernGUI.mainloop` 传入 `on_config_saved`，回调里调用 `self.apply_config(data)` 和 `bridge.refresh(force=True)`。
- `unipus_helper/qml/ConfigEditor.qml`：两处「重启生效」提示改成「立即生效」。新增 `textValue()`、`syncFromConfig()`、`onVisibleChanged`：窗口再次打开时（首次运行除外）清空提示，再 `configEditor.reload()`（调用前先判断方法存在，测试替身 `StaticConfig` 没有这个方法），最后把所有输入框、勾选框、下拉框同步回磁盘上的值，丢掉上次没保存的修改。快捷键写法没动。
- `tests/test_config_hot_reload.py`（新增，22 项）：
  - `from_dict` 与 `from_json` 结果一致，`DEBUG_MODE` 跟着翻转，校验文案不变；
  - 热更新后账号凭据保留；AI 客户端原地更新且上下文保留，只改生成参数时不重建客户端，检测状态正确重置；
  - 视频弹题客户端、学习节奏开关、共享的 TTS 实例和缓存清理、官方答案接口开关（包括依赖缺失时保持停用）都生效；改达标分后任务立即标红并可选重做；识图开关和跟读跳过生效；
  - 浏览器、登录地址、任务进行中三种提示语正确；旧的接口检测结果被丢弃；登录期间新建的 solver 能补上新配置；bot 没有 `apply_config` 时的回退路径正常；
  - `ConfigEditor` 回调、回调失败、无回调、`reload`；QML 窗口再次打开时丢掉未保存的修改且没有 QML 警告。

## 4. 验证与测试结果

- 全量单测：`QT_QPA_PLATFORM=offscreen`，设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，**531 项通过**（原 509 项，新增 22 项），没有跳过或失败。
- 重新打包：先手动备份发布目录的 `logs\`，再运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`，`--smoke-test` 通过。`config.json` 由脚本保留，`logs\` 打包后已恢复。
- **未运行**：真实账号下打开配置窗口改模型、阈值、TTS、浏览器后的实际效果（需要用户账号和真实课程）；源码 GUI 手动点击保存（只用离屏 QML 测试覆盖了窗口同步逻辑）。

## 5. 后续注意事项与待办

- 以后新增配置项，要在对应组件的 `apply_config` 里同步它在 `__init__` 中缓存的派生值，并在 `tests/test_config_hot_reload.py` 补用例；只在使用时读取 `self.config.xxx` 的字段不用额外处理。
- 极端竞态：`activate_account` 里 `self.config = replace(self.config, username=...)` 这一读一写之间如果恰好发生热更新，新配置可能被覆盖（窗口极小，没有处理）。登录完成后由 `_sync_solver_config` 兜底同步 solver，但兜底不了 bot 本身。
- 任务进行中保存配置：当前这一题的请求用的还是旧客户端，下一题才用新配置。这是设计如此，提示语已说明。
