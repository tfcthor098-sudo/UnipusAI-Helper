# 2026-12-17 MCP Server 下一步交接：1b（视觉交互与作业护栏）→ 1c（任务托管与外部作答）

> 给新开对话的实施说明。上一步 1a 已完成并推送（`57e81df`），本文件只描述**还没做的**部分、要改哪里、有哪些坑、怎么验收。
> 1b 与 1c **各自单独提交**，1b 验证通过再开始 1c。

## 0. 新对话开场先读

1. `AGENTS.md`（交付、体量、LF、交接规则）。
2. 方案：[docs/plans/2026-12-17_mcp-server-integration.md](../plans/2026-12-17_mcp-server-integration.md)，重点看 §1.2（工程约束）、§4 C/D 组工具表、§6.3（job）、§6.4（外部作答桥）、§6.7（作业护栏）、§10（待核实）。方案开头的修订记录 v2.1 是 1a 实施时的调整，以它为准。
3. 1a 工作记录：[2026-12-17_01_mcp-server-1a.md](2026-12-17_01_mcp-server-1a.md)（设计决策、改动符号、验证方法）。
4. 跑 `git status`：下列未跟踪文件是用户或另一位助手的，**不要改、不要提交**：`_debug/`、`_selftest.py`、`headless_*.py`、`submit_probe.py`、`启动U校园助手.bat`，以及 `docs/plans/2026-12-17_02_ipublish-quiz-progress-and-iframe-screenshot-fix.md`（另一位助手写的方案，与 MCP 无关）。

## 1. 当前状态

- 已有 14 个工具：A 组 5（账号、登录、状态、导航、关闭）、B 组 5（首页课程、进入课程、扫课、扫作业、只读查分）、`get_job_status`、`stop_job`、`screenshot_page`、`snapshot_interactive`。
- 全量 964 项单测通过（含无头 Chrome）；exe 已重打。
- **真实账号上 1a 一项都还没跑**，尤其 `open_home_course` 的卡片点击方式未验证。1b 用本地夹具开发不依赖真实账号，可以先做；但如果用户反馈 1a 实测有问题，先修 1a。

## 2. 1a 代码地图（1b/1c 的扩展点）

| 文件 | 关键符号 | 1b/1c 要用的地方 |
| --- | --- | --- |
| `unipus_helper/mcp/session.py` | `McpSessionManager.browser_op()`（短操作；有 job 在跑就抛 `busy`）、`browser_job(job)`（job 内持浏览器锁、清 solver 停止标记、`job.on_stop(stop.set)`）、`get_task()`、`snapshot_epoch` / `next_snapshot_epoch()` | 1b 的交互工具走 `browser_op()`；1c 的托管走 `browser_job()` |
| `unipus_helper/mcp/jobs.py` | `JobRunner.start/run/wait/stop/update/snapshot`；`wait()` **只在 state 变化或结束时提前返回**（progress 变化不唤醒） | 1c 要加 `set_state(job, state, **payload)`（改 state 并 `notify_all`），`awaiting_answer` 就是靠它唤醒 `get_job_status` |
| `unipus_helper/mcp/dom_snapshot.py` | `frame_scope(driver, frame)`、`take_snapshot()`、`REF_ATTR = 'data-unipus-mcp-ref'`、ref 格式 `e{epoch}_{idx}` | 1b 在同一 `frame_scope` 里按 `[data-unipus-mcp-ref="..."]` 找元素 |
| `unipus_helper/mcp/guards.py` | `is_homework_answer_page()`、`classify_page()`、`redact_value()` | 1b 在这里加点击/按键/弹窗拦截 |
| `unipus_helper/mcp/server.py` | `create_server()`（**已 92 行**）、`TOOL_NAMES_1A`、`_safe()`、`READ_ONLY/OPERATES/DESTRUCTIVE` | 加工具前**先把注册拆成按组的小函数**（如 `_register_session_tools(server, session)`、`_register_vision_tools(...)`），否则会超过自定的单函数 100 行；`TOOL_NAMES_1A` 改成按阶段累加的总表 |
| `unipus_helper/mcp/tools_session.py` | A/B 组与 job 工具 | 1c 的 C 组新建 `tools_task.py`，不要往这里堆（已 226 行） |
| `tests/test_mcp_server_protocol.py` | `READ_ONLY_TOOLS` 集合、`TOOL_NAMES_1A` 断言 | 新工具要同步更新只读集合与工具总表 |

## 3. 任务 1b：视觉交互与作业护栏

### 3.1 新增 `unipus_helper/mcp/dom_actions.py`（~200 行）

三个工具实现（纯 Python，签名见方案 §4 D 组表）：

- `click_ref(session, ref, frame='auto', expect_change=False)`
  1. 解析 ref：`^e(\d+)_(\d+)$`，epoch 不等于 `session.snapshot_epoch` → `McpToolError('stale_ref', ..., hint='重新调用 snapshot_interactive')`。
  2. `with session.browser_op() as driver, command_timeout(driver, 30), frame_scope(driver, frame):` 用 `[data-unipus-mcp-ref="<ref>"]` 找元素；找不到 → `stale_ref`（页面已重渲染）。
  3. 先用 JS 收集护栏需要的信息：元素归一化文本（**去掉全部空白**）、`aria-label`、`title`、`className`、`id`、是否在可见弹窗内及弹窗文本、当前 URL → 交给 `guards.check_click_allowed(info)`，被拒抛 `blocked_by_homework_guard` / `blocked_dangerous_action`。
  4. 在 `window_guard.allow_interaction(driver)` + `pause_popup_watcher(driver)` 内点击：`scrollIntoView` → `element.click()`，失败再 JS 派发 `mouseover/mousedown/mouseup/click`（写法参考 `tools_session.OPEN_COURSE_JS`）。
  5. 回读：元素 `checked/selected/aria-checked`、URL 是否变化、是否新出现可见弹窗（弹窗文本前 120 字）、新窗口句柄；`expect_change=True` 且什么都没变时 `ok` 仍为 true 但加 `warning`。
- `fill_ref(session, ref, text, clear=True, frame='auto')`：只接受 `input`（非 radio/checkbox/password）、`textarea`、`contenteditable`。React 原生 setter 写法：`Object.getOwnPropertyDescriptor(HTMLInputElement.prototype 或 HTMLTextAreaElement.prototype, 'value').set.call(el, v)` 后派发 `input` 与 `change`（`bubbles: true`）；`contenteditable` 用 `innerText` + `input` 事件；回读 `actual_value` 与 `matched`，不一致时回退 `clear()` + `send_keys(text)`（**不发送 Enter**）。仓库里已有同类写法可参考：`grep -n "getOwnPropertyDescriptor" -r unipus_helper`（`content_handlers.py`、`sso_scripts.py`、`ucampus_bot.py`）。
- `scroll_and_key(session, action, amount=500, key='', frame='auto')`：`scroll_down/up/top/bottom` 用 `window.scrollBy/scrollTo`；`press_key` 先过 `guards.check_key_allowed(url, key)`，用 `ActionChains(driver).send_keys(Keys.X)`；返回 `scrollY / scrollHeight / innerHeight` 百分比。

### 3.2 `guards.py` 新增（全部纯函数，方便离线单测）

- `check_click_allowed(info) -> None`（抛 `McpToolError`）：
  - **全局**：文本或 `aria-label` 命中「退出登录 / 注销 / 删除账号 / 解绑 / 退出」→ `blocked_dangerous_action`。
  - **仅作业作答页**（`is_homework_answer_page(url)`）：
    - 去空白后的文本/`aria-label`/`title` 命中 `^(提交|交卷|确认提交|确定提交|提交作业|继续提交)$` → 拒绝。**注意平台按钮文字带空格**：真实日志里是「提 交」，弹窗按钮是「确 定」「取 消」（`div.ok` / `div.cancel`，不是 `<button>`），所以必须先去掉全部空白再比较。
    - 元素在可见弹窗内（弹窗根选择器同 `homework._VISIBLE_DIALOG_JS`：`[class*="modal-wrap"], [role="dialog"], [class*="modal-confirm"]`），且 `homework.classify_dialog(弹窗文本) == 'confirm'`，且元素是确定类按钮（`div.ok`、文本「确定/确认/确认提交/提交/继续提交」）→ 拒绝。「取消 / 返回作答」放行。
    - class/id 含 `submit` 的按钮 → 拒绝（兜底图标按钮）。
- `check_key_allowed(url, key) -> None`：作业作答页只放行 `Escape`、`Tab`、方向键；其他页面放行常见键（`Enter`、`Escape`、`Tab`、`Space`、方向键、`PageUp/PageDown`、`Home/End`），未知键名拒绝 `bad_key`。
- `homework.py` 只读引用 `classify_dialog`，不要改它。

### 3.3 注册与测试

- `server.py` 先拆分注册函数，再加 3 个工具（标注 `OPERATES`），工具总数 17。
- 扩充 `tests/test_mcp_guards_and_stdio.py`（离线）：作业页拒绝「提 交」「交卷」、`aria-label="提交"` 的图标按钮、confirm 弹窗里的 `div.ok`「确 定」、Enter/Space；放行「取 消」、课程页的「提交」、作业页的 Escape；全局拒绝「退出登录」。
- 扩充 `tests/test_mcp_dom_headless.py`（无头 Chrome，`data:` 夹具）：点 label 后回读 `checked=True`；`fill_ref` 写 React 风格受控输入（夹具里用 `Object.defineProperty` 拦截 value setter 模拟）回读 `matched`；epoch 过期返回 `stale_ref`；iPublish iframe 内点击；夹具 URL 无法伪造成作业页，所以护栏的浏览器级测试改为直接调用 `check_click_allowed`（用 JS 从夹具采集 info 后传入）。
- 反证：去掉「去空白」时「提 交」会被放行，测试必须失败。

### 3.4 1b 验收

新增单测 + 全量通过；交接记录 `docs/handoff/2026-12-17_03_mcp-1b-...md`（编号顺延）；方案 §2 的 1b 行标「已实施」；README 快照与索引更新；重打 exe；单独提交并 `git push fork feat/fast-startup-and-study-features`（**不开 PR**）。真机验收给用户：在一个非计分练习页用 `click_ref` / `fill_ref` 作答；在作业作答页确认提交按钮、确认弹窗、Enter 都被拦截。

## 4. 任务 1c：任务托管与外部作答

### 4.1 外部作答桥 `unipus_helper/mcp/answer_bridge.py`（~160 行）

- solver 的模型调用出口：`OpenAICompatibleClient.ask()`（`ai_client.py:182`）组装好 `messages` 后调用 `client.chat.completions.create(model=, messages=, temperature=, max_tokens=)`（`ai_client.py:247`），只读取返回值的 `choices[0].message.content`、`choices[0].finish_reason`、`model`。
- `McpAnswerBridge` 提供 `.chat.completions.create(**kwargs)`：生成 `request_id`，把 job 置为 `awaiting_answer`（`JobRunner.set_state`，payload 放 `request_id` 和题目消息），阻塞等 `submit_answer`；收到后返回带上述三个字段的简单对象（`finish_reason='stop'`）。超时（默认 10 分钟）或停止时抛异常，交给 `ask()` 现有的重试/失败处理。
- **第二条模型调用路径**：视频弹题用的是 `VideoHandler.analyzer_client`（`content_handlers.py:353`，独立的 `OpenAI` 客户端，`solver.video_handler`）。外部模式下二选一，在方案里写明：① 也换成 bridge（同一个 `create` 接口），但视频在播放，外部模型回答慢可能错过弹题；② **推荐**：弹题保持本地模型（需要 `config.json` 配了模型），外部模式只接管 `ai_client`。没配本地模型时弹题会走 `_keyword_match` 兜底。
- 换入时机：job 开始时 `solver.ai_client.client = bridge`、`solver.ai_client.enabled = True`，`finally` 恢复原值。`ai_client.apply_config()`（`ai_client.py:62`）会重建 `client`，job 运行期间不要触发配置热更新。
- 下发内容：`system`（`OpenAICompatibleClient.SYSTEM_PROMPT`）与 `materials`（`material_messages`）只在 job 内首次出现或哈希变化时下发，其余只给哈希；`history` 与 `prompt` 每次给；有截图（`user_message.content` 是列表、含 `image_url`）时解码成 `ImageContent` 附在 `get_job_status` 返回里。

### 4.2 `unipus_helper/mcp/tools_task.py`（~260 行）与 C 组工具

- `start_task_job(task_id, redo=False, answer_source='local'|'external', use_official_api=None, wait_seconds=25)`：
  - 课程任务：`solver.process_selected_tabs([task], on_task_done=..., on_task_skipped=..., on_task_skip_finished=...)`（`task_flow.py:77`，返回 `False` 表示浏览器异常中断）。`redo=True` 时给任务设 `redo_requested=True`（工作台的做法，见 `workbench_controller.py` 约 782 行附近与 `task_flow.py:119`）。结束后读 `task` 上的 `status / score / redo_unavailable / redo_unconfirmed / _retry_stop_reason` 与 `solver._last_tab_outcome` 组成结果。参考 `WorkbenchController._task_done` 怎么解读这些字段，别自己发明。
  - 作业任务：只能 `homework.answer_homework(solver, task, log=session.sink.emit)`（自带 `hold_for_manual_submit`，返回 `filled / skipped_no_ai / error`），已提交的作业（`homework.is_submitted_homework`）直接拒绝。
  - `use_official_api` 对应配置字段 `Config.answer_api_enabled`（`app_runtime.py:241`，**默认 False**）。方案表里写的默认 `True` 与配置默认相反：参数改为 `use_official_api: bool | None = None`，`None` 表示沿用 `config.json`；需要临时改时用 `dataclasses.replace` 生成新 config 交给 `solver.apply_config()`，`finally` 还原，不要写回 `config.json`（注意 `apply_config` 会重建 `ai_client.client`，所以要先改配置、再换入 bridge）。
- `submit_answer(job_id, request_id, text)`：`request_id` 不匹配 → `stale_request`。
- `open_task(task_id, redo=False)`、`extract_page_context(...)`、`transcribe_page_media(...)`：按方案 §4 C 组表实现；`extract_page_context` 在确认新版播放器解析不点击页面之前**不要**标只读（§10）。
- `awaiting_answer` 期间允许截图/快照辅助作答：solver 线程停在 `create()` 里不碰浏览器，但它**持有浏览器锁**。需要给 `browser_op` 加一个只读模式：当前 job 处于 `awaiting_answer` 时跳过 `busy` 检查与加锁（只对 `screenshot_page` / `snapshot_interactive` 开放）；`click_ref` / `fill_ref` 仍返回 `busy`。
- `stop_job` 要能唤醒挂起的 bridge 等待（`job.on_stop(bridge.cancel)`）。

### 4.3 Prompts 与文档

- `server.py` 注册 `unipus_solve_unit`、`unipus_rescue_current_page`（方案 §5），SDK 用 `@server.prompt()`。
- 新建 `docs/MCP_GUIDE.md`：安装、关闭桌面端、stdio/HTTP 配置（HTTP 的 token 在应用数据目录 `mcp_token.txt` 或 `UNIPUS_MCP_TOKEN`）、推荐调用顺序、常见错误码、隐私说明（截图与题目会发给外部模型服务商）。

### 4.4 1c 测试与验收

- `tests/test_mcp_answer_bridge.py`：真实 `OpenAICompatibleClient` + bridge：`ask()` 挂起 → `submit_answer` → `ask()` 返回该文本；`stale_request`；停止唤醒后 `ask()` 返回 `None`；job 结束后恢复原 `client`；哈希未变不重复下发 `system/materials`；带截图时 `get_job_status` 返回图片。
- 用假 solver 测 `start_task_job` 的课程/作业分流、已提交作业拒绝、`redo` 标记、`process_selected_tabs` 返回 `False` 时报浏览器异常。
- 协议测试：工具总数、只读集合、`list_prompts` 返回 2 个。
- 真机验收（用户）：外部客户端 `start_task_job(answer_source="external")` 跑完一个旧版播放器任务和一个新版播放器任务，得分与本地托管相当；中途 `stop_job` 5 秒内停下；作业任务只作答到待提交。

## 5. 已踩过的坑与约定

- **SDK 是 mcp 2.3.0**：`from mcp.server.mcpserver import MCPServer`（没有 `FastMCP`）；工具用 `server.tool(annotations=..., structured_output=False)`；同步工具函数在线程池里执行；返回 dict 自动转 JSON 文本，返回 `[json字符串, Image(data=..., format='jpeg')]` 得到文字 + 图片；进程内测试用 `from mcp import Client; async with Client(server)`；标注类型 `from mcp_types import ToolAnnotations`。
- **stdio**：业务代码随便 print 都没事（`stdio_guard` 已接管），但**不要在 `unipus_helper/mcp/` 顶层导入** PySide6 / `ucampus_bot` / solver / `UnipusAI_Helper`，`tests/test_mcp_session_and_jobs.py` 的冷启动检查会失败。`tools_task.py` 里需要 solver 相关模块时在函数内导入。
- **不要调用 `app_runtime.setup_logging()`**（会删桌面端日志）。日志看 `logs/mcp_*.log`。
- **体量**：新文件 ≤ 400 行、函数 ≤ 100 行（自我约束；硬上限 1000/150 由 `tests/test_code_size_budget.py` 检查）。不往 `ucampus_bot.py`、`workbench_controller.py`、`solver/task_flow.py`、`solver/publish_flow.py` 等已登记超标文件加代码。
- **LF**：脚本写文件用 `Path.write_text(..., encoding='utf-8', newline='\n')`。
- **测试命令**：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`；无头 Chrome 需要环境变量 `UNIPUS_TEST_CHROMEDRIVER=D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe`。全量约 3~4 分钟，建议后台跑并把输出写到 `_debug/full_tests_*.out`。
- **HTTP 冒烟**：`UNIPUS_MCP_TOKEN=xxx` 后 `python -m unipus_helper.mcp --transport streamable-http --port 8799`，用 curl 测 401 / 421 / 带 token 的 initialize；测完按端口找到**自己启动的**进程结束掉。
- **交付惯例**（用户长期要求）：验证通过后直接 commit 并 `git push fork feat/fast-startup-and-study-features`，**永远不开 PR**；每次改代码后重打 exe：先确认 `UnipusAI-Helper-Redo-FastStartup.exe` 没在运行、把 `dist\UnipusAI-Helper-Redo-FastStartup\logs\` 备份到 `logs\dist-backup\`，再 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`；每步写交接记录并更新 `docs/handoff/README.md` 的快照与索引；始终用中文回复。
