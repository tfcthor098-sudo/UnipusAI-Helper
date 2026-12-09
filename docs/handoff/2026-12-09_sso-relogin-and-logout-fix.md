# 2026-12-09 修复做任务时登录状态无故退出并提示任务跳过

- **日期**：2026-12-09
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `1ea3422`
- **工作区状态**：未提交（待用户确认/提交）
- **记录人**：Gemini

## 1. 背景与问题

用户反馈软件存在一个 Bug：在做任务过程中，浏览器登录状态会无故退出，导致后续任务无法完成，并直接提示「任务跳过」。

## 2. 根因分析

排查调用链后定位到三类叠加原因：

1. **弹窗自动点击过于宽泛，可能误点登录/退出/离开/确认类弹窗**：
   - `PopupWatcher._click_known_buttons()` 和 `AnswerExecutor._dismiss_record_popup()` 会无条件匹配 `.ant-modal-confirm-btns .ant-btn-primary`，且未检查是否在 `sso.unipus.cn` / `uai.unipus.cn` 登录域、未校验按钮可见/可用、未排除退出/登录/提交/离开/重置/删除等高风险弹窗文案；同时对按钮存在重复派发点击的问题。
2. **认证状态同步可能被过期 Token 覆盖，且重启浏览器后丢失 Cookie 持久化回调**：
   - `UCampusBot._sync_auth_state()` 未校验 JWT 的 `exp` 过期时间，遇到过期 token 或旧的 `__token` 时可能覆盖更新的 `cookieJwt`，也未同步更新 `PORTAL_STATE_PERSISTENT` / 清理失效 `__token`。
   - `WorkbenchController._restart_browser()` 重建 `AISolver` 后，没有重新挂载 `solver.on_login_refreshed = self.bot._save_login_cookies`，导致浏览器重启后即使自动重登成功，也不会把新 Cookie 持久化回本地。
3. **SSO 跳转检测、自动重登与任务流程恢复不完整，掉线后被误判为「跳过」**：
   - 进入任务、等待目录/题页、切换标签、准备低分重做、读取分数、处理「我的作业」等关键路径中，页面一旦被重定向到 `sso.unipus.cn`（或 `ucloud.unipus.cn` / `ucontent.unipus.cn` 的认证中转页），代码未能识别为掉线，而是把登录页当成空题页直接返回 `skipped_no_answer`（界面表现为「任务跳过」），并继续把队列里剩余任务逐个跳过。
   - `_SSO_AUTOFILL_JS` 对实际 SSO 登录页的异步渲染、隐私协议勾选框与二次协议弹窗（`.usso-modal-agreement`）兼容性不足；且重登后若跳转落到 `ucloud.unipus.cn/home` 或课程目录，原流程没有重新打开目标任务。

## 3. 改动清单与核心符号

### `UnipusAI_Helper.py`
- **弹窗防误触**：
  - 加固 `PopupWatcher._click_known_buttons` 与 `AnswerExecutor._dismiss_record_popup`：跳过 `sso.unipus.cn` / `uai.unipus.cn`，校验按钮可见与可用状态，拦截包含退出/登录/离开/提交/重置/删除等敏感词的 `.ant-modal-confirm-btns .ant-btn-primary` 自动点击，去除重复点击派发。
- **认证与 Token 同步**：
  - 加固 `UCampusBot._sync_auth_state`：解析 JWT `exp`，忽略已过期 token，优先采用更新的 `cookieJwt`，同步维护 `PORTAL_STATE_PERSISTENT` 并清理过期 `__token`。
- **SSO 识别、自动重登与批量止损**：
  - 新增内部异常 `_SsoRedirectError`。
  - 增强 `AISolver` 的 SSO 辅助方法：`_is_sso_login_url`、`_is_auth_redirect_url`、`_is_currently_on_sso`（注意内部显式使用 `AISolver._is_sso_login_url` / `AISolver._is_auth_redirect_url`，避免单测中 `MagicMock(spec=AISolver)` 产生真值误判）、`_wait_auth_redirect_settle`、`_try_confirm_sso_agreement_modal`。
  - 升级 `_SSO_AUTOFILL_JS`：支持 `#username`、`#password`、`label.usso-agreements-checkbox .usso-checkbox`、`.usso-modal-agreement .usso-btn-primary`、`[id^="rc-tabs-"][id$="-panel-1"] form button`、「立即登录」按钮，以及最长 8 秒异步重试。
  - 在 `_wait_for_unit_container`、`_click_directory_task`、`_process_selected_tab`（重登后若落到首页/目录则重新打开任务）、`_wait_completed_task_redo_entry`、`_prepare_selected_low_score_redo`、`_process_current_tab_content`（SSO 页绝不归类为 `skipped_no_answer`）、`_publish_prepare_scope`、`read_task_page_score`、`solve_current_page` 接入 SSO 检测与自动重登恢复。
  - `process_selected_tabs` 遇到 `'auth_failed'` 时立即优雅中止批次，保留其余未执行任务的勾选状态，不再连锁报错跳过。

### `unipus_helper/workbench_controller.py`
- 在 `_restart_browser()` 中补齐 `solver.on_login_refreshed = self.bot._save_login_cookies`，确保重启浏览器后自动重登依然持久化 Cookie。

### `unipus_helper/homework.py`
- 新增 `is_sso_login_url`，为 `_wait_list_loaded`、`open_homework_list`、`_wait_questions_ready`、`open_homework` 增加可选 `recover_login=None` 回调支持；`answer_homework` 传入 `solver._recover_sso_login`。

### `tests/test_sso_relogin.py`
- 新增 14 条单元测试与无头 Chrome DOM 夹具测试，覆盖弹窗拦截、JWT 过期同步、SSO 自动填表/协议弹窗、掉线重登与任务重开、`auth_failed` 批量止损、浏览器重启回调保留以及「我的作业」SSO 恢复。

## 4. 验证与测试结果

- **定向测试（含无头 Chrome DOM 测试）**：
  - 命令：设置 `UNIPUS_TEST_CHROMEDRIVER=D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe` 后运行 `.venv\Scripts\python.exe -m unittest tests.test_sso_relogin -v`
  - 结果：**25/25 通过**（含 5 个 Chrome DOM 夹具测试）。
- **全量单元测试**：
  - 命令：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
  - 结果：**415 个测试通过，skipped=14**，耗时 20.540s，0 失败 / 0 错误。
- **Windows 可执行包构建与离线自检**：
  - 命令：设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 后运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（已提前备份并恢复 `dist\UnipusAI-Helper-Redo-FastStartup\config.json`），随后运行 `UnipusAI-Helper-Redo-FastStartup.exe --smoke-test`（`QT_QPA_PLATFORM=offscreen`）。
  - 结果：构建成功（耗时 5m50s），`--smoke-test` 退出码 `0`（`frozen=true`、`selenium_chrome=true`、`low_score_redo=true`、`startup_entry=true`、`qml_files=2`、`torch=2.15.0+cpu`、`whisper=20250625`）。
- **未运行项与原因**：
  - **真实线上 U 校园账号端到端复测**：未运行（当前环境无可用线上测试账号，需用户用新打包的 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe` 实测验证）。

## 5. 后续注意事项与待办

- 用户当前日常使用的是打包版 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`（并非源码直接启动），后续修改代码后如需交付测试，记得以 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重新打包并保留其中 `config.json`。
- 若用新版 EXE 实测中仍出现登录态掉线，优先查看 `dist\UnipusAI-Helper-Redo-FastStartup\logs\` 下最新日志，采集掉线前后的完整 URL 跳转序列与弹窗 DOM。
- `AISolver` 单元测试里常用 `MagicMock(spec=AISolver)`，在 `AISolver` 实例方法中调用静态方法（如 `_is_sso_login_url`）时应通过 `AISolver.<method>(...)` 调用，避免 mock 返回真值。
- 后续若确认联调通过，记得提交当前 4 个代码文件及交接文档。
