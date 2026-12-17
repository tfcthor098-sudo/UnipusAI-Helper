# 2026-12-17 MCP Server 一期 1c：任务托管、外部作答桥、Prompts 与使用指南

- 方案：[docs/plans/2026-12-17_mcp-server-integration.md](../plans/2026-12-17_mcp-server-integration.md) §4 C 组、§5、§6.3、§6.4；实施说明：[2026-12-17_02_mcp-1b-1c-next-steps.md](2026-12-17_02_mcp-1b-1c-next-steps.md) 第 4 节。
- 范围：一期最后一步。新增 5 个工具（共 22 个）、2 个 Prompt、`docs/MCP_GUIDE.md`。一期到此全部实施，**真实账号上 1a/1b/1c 都还没跑过**。

## 1. 背景

1a/1b 让外部客户端能登录、扫课、看页面、按 ref 操作，但「作答」还只能靠客户端自己一题一题点。1c 让客户端直接托管一个任务：完整复用桌面端的作答、提交、低分重做流程，答案既可以来自本地 `config.json` 的模型，也可以由客户端里的模型给出（外部作答）。

## 2. 设计决策

- **外部作答 = 换掉 solver 的大模型客户端**（方案 §6.4）：`McpAnswerBridge` 提供 `.chat.completions.create(**kwargs)`，`start_task_job(answer_source="external")` 在 job 内把 `solver.ai_client.client` 换成它、`enabled=True`，`finally` 恢复。`ask()` 组装好的消息原样交给外部模型，返回值只给 `choices[0].message.content` / `finish_reason='stop'` / `model`。停止或超时（默认 10 分钟）抛异常，走 `ask()` 现有的失败处理（返回 `None`）。
- **预取并发**：读代码发现 `AnswerPrefetch` 会在后台线程里同时调 `ask()`，此时 solver 主线程还在操作页面。所以桥支持多个待回答请求（按先后展示第一个，附 `pending_requests`），并区分「job 主线程挂起」和「只有预取线程挂起」。
- **等待回答时允许截图/快照**：`session.browser_op(read_only=True)`（只有 `screenshot_page` / `snapshot_interactive` 用）在 job 主线程正挂在 `create()` 里时借用浏览器（`bridge.borrow_browser()`），只有预取线程在等时仍返回 `busy`；主线程拿到回答后要等借用结束才返回，保证不会两边同时操作 driver。`click_ref` / `fill_ref` 等仍是 `busy`。
- **借用后恢复 iframe**（读代码发现的坑）：solver 常在 iPublish iframe 里调 `ask()`，而截图/快照的 `frame_scope` 会调 `PublishPlayer.find_frame()` → `reset()` 把它切回顶层并把深度清零，solver 继续操作就会找不到元素。`session.preserve_frame()` 记下「是否在 iframe 里 + `_PUBLISH_IFRAME_DEPTHS` 深度」，借用结束后切回 iPublish iframe 并恢复深度。只认 iPublish 内容 iframe（旧版播放器 solver 不在 iframe 里作答）。
- **提交后立即离开等待状态**：`submit()` 同步把请求移出队列并切回 `running`，否则紧接着的 `get_job_status` 还会看到刚回答过的题（单测先暴露了这个竞态）。
- **`get_job_status` 遇到 `awaiting_answer` 立即返回**（`jobs.ACTION_STATES`），不空等 `wait_seconds`；`JobRunner.set_state(job, state, **payload)` 切子状态并唤醒等待者，job 结束后不再改。
- **上下文省 Token**：系统提示和 `context` 里的每条消息（阅读/音视频材料、对话历史）按内容哈希，同一 job 内只完整下发一次，之后 `content: null` + `hash`；`get_job_status(full_context=true)` 重发全文。没有按「材料/历史」拆开，是因为 `ask()` 只把它们按顺序拼进 `messages`，桥看不出边界，按消息去重更通用。题目截图解码成 PNG，`server._with_request_image()` 把它变成「JSON 文本 + 图片」两段内容。
- **视频弹题保持本地模型**（实施说明推荐的方案 ②）：外部模式只接管 `ai_client`；`VideoHandler.analyzer_client` 不动，没配本地模型时弹题走关键词兜底。写进了 `MCP_GUIDE.md`。
- **`use_official_api: bool | None = None`**：`None` 沿用 `config.json`；给定时 `dataclasses.replace(config, answer_api_enabled=…)` 交给 `solver.apply_config()`，结束还原，不写回文件。顺序是先改配置、再换入桥（`apply_config` 可能重建 `ai_client.client`）。
- **课程任务**按工作台的做法：`process_selected_tabs([task], on_task_done=…, on_task_skipped=…, on_task_skip_finished=…)`，`redo=True` 时只在调用期间设 `redo_requested`；返回 `False` → `browser_aborted`；结果读 `session_score` / `redo_unavailable` / `redo_unconfirmed` / `_retry_stop_reason` / `skip_reason` / `solver._last_tab_outcome`（参考 `WorkbenchController._task_done` / `_task_skipped` / `_task_skip_finished`）。`answer_source="local"` 且没配模型时先返回 `no_local_model`，不进浏览器。
- **作业任务**只走 `homework.answer_homework()`（自带 `hold_for_manual_submit`），已提交的作业和 `redo=True` 都直接拒绝；结果 `filled` 时把任务标为 `doing`。
- **`open_task`**：课程任务复用 `solver._open_task_for_page_score()`（回目录点开、处理 SSO），`redo=True` 时旧版播放器调 `_prepare_completed_task_redo()`（返回 `clicked` / `unavailable` / `not_found`），新版播放器返回 `publish_use_start_task_job`（它的重做要先确认题组范围，留给托管流程）；作业用 `homework.open_homework()`。
- **`extract_page_context`**：自动区分新版（iPublish iframe 内 `publish_parser.collect_groups / parse_group / collect_passages`）与旧版（`solver.parser.parse_all()`），返回题型、题干、选项、空数、说明、材料、音视频概况。解析新版题组可能展开页面，按方案 §10 **不标只读**。
- **`transcribe_page_media`**：先在 iPublish iframe、再在顶层找 `video/audio`；默认用 `PUBLISH_CAPTIONS_SCRIPT` 读官方英文字幕（textTracks，新旧播放器通用），没有或 `force=True` 时交给 `video_handler.transcriber.transcribe()`（本地 Whisper，在浏览器锁外执行），作为 job 运行。
- **Prompts**（`prompts.py`）：`unipus_solve_unit(unit_hint, answer_source)`、`unipus_rescue_current_page()`，把推荐调用顺序与「作业只提醒手动提交」写进去。
- **方案 §10「桌面端单实例提示文案」已核实**：MCP 持锁时打开桌面端，`startup_splash.main()` 与 `start_application()` 都直接退出、不弹任何窗口。本次没改桌面端，只写进 `MCP_GUIDE.md` 第 2 节；要不要加提示另议。
- `awaiting_captcha` 状态（方案表里有）本次**没有实现**：登录流程里没有可靠的验证码信号，现状是 `login_account` 返回 `login_failed` 并提示用户手动完成后重试。

## 3. 改动文件与核心符号

- 新增 `unipus_helper/mcp/answer_bridge.py`（206 行）：`McpAnswerBridge`（`create` / `submit` / `cancel` / `borrow_browser` / `describe` / `bind_owner`）、`attach_request()`、`split_content()`、`BridgeStopped`、`BridgeTimeout`。
- 新增 `unipus_helper/mcp/tools_task.py`（219 行）：`start_task_job()`、`submit_answer()`、`get_job_status()`、`open_task()`、`run_course_task()`、`run_homework_task()`、`official_api_override()`、`external_answers()`。
- 新增 `unipus_helper/mcp/tools_page.py`（157 行）：`extract_page_context()`、`transcribe_page_media()`、`MEDIA_JS`。
- 新增 `unipus_helper/mcp/prompts.py`：`register()`、`solve_unit_text()`。
- `jobs.py`：`ACTION_STATES`、`Job.payload`、`JobRunner.set_state()`；`wait()` 遇到等待外部动作的状态立即返回；`snapshot()` 运行中附 payload。
- `session.py`：`answer_bridge` 属性、`browser_op(read_only=False)`、`preserve_frame()`。
- `dom_snapshot.py`：截图与快照改用 `browser_op(read_only=True)`。
- `server.py`（298 行）：`_register_task_tools()`、`_with_request_image()`、`TOOL_NAMES_1C`、`PROMPT_NAMES`；`get_job_status` 加 `full_context` 参数并改用 `tools_task.get_job_status`；`INSTRUCTIONS` 补托管作答说明。
- 新增 `docs/MCP_GUIDE.md`；`docs/CODEBASE_GUIDE.md` 模块表补 1b/1c 模块；方案 §2 的 1c 行标「已实施」、§10 单实例提示一行标已核实。
- 测试：新增 `tests/test_mcp_answer_bridge.py`（7 项）、`tests/test_mcp_task_tools.py`（8 项）；`tests/test_mcp_dom_headless.py` 新增 `PageToolsBrowserTests`（3 项无头 Chrome）；`tests/test_mcp_server_protocol.py` 工具数 22、新增 Prompt 用例与 3 个结构化错误；`tests/test_mcp_session_and_jobs.py` 新增 `set_state` 用例。

## 4. 实际运行的验证

- 新增 20 项单测全部通过（含 3 项无头 Chrome）。真实 `OpenAICompatibleClient.ask()` + 桥：挂起 → `submit_answer` → `ask()` 返回该文本并记入对话历史；`stale_request`；停止唤醒后 `ask()` 返回 `None`；超时同理；job 结束恢复原客户端与 `enabled`；第二题的系统提示与材料只给哈希、新增的对话历史完整给出、`full_context` 重发；截图转成图片内容。假 solver：课程/作业分流、`redo` 标记只在调用期间存在、官方答案接口临时开启并还原、`browser_aborted`、`no_local_model`、已提交作业拒绝、外部作答经桥返回得分、等待回答时截图可借用而点击仍 `busy`、`open_task` 的旧版重做入口。
- 反证 4 项均按预期失败：
  1. `preserve_frame` 改成空操作：solver 被留在顶层（`window !== window.top` 为假）。
  2. `create()` 的等待循环不检查停止：`stop_job` 5 秒内停不下来。
  3. `submit()` 不立即移出队列：提交后 job 仍显示 `awaiting_answer`。
  4. 去掉「等借用结束」循环：主线程在借用期间就返回。（第一次跑这个反证时测试线程不是守护线程、断言失败后挂住进程，已改成守护线程 + `addCleanup` 唤醒。）
- 全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置 `UNIPUS_TEST_CHROMEDRIVER`）**1002 项通过**（原 982 + 新增 20，含 `test_code_size_budget.py`；`unipus_helper/mcp/` 最长文件 `dom_actions.py` 360 行，最长函数 `click_ref` 38 行）。冷启动导入检查通过（新模块顶层不导入 solver / selenium）。
- 进程内注册检查：22 个工具、2 个 Prompt；stdio 子进程冒烟（协议测试内）通过。
- 已重打 FastStartup exe 并通过自检（MCP 不进打包版，桌面端代码本次无改动）。

## 5. 未验证项与用户实测方法

**真实账号上未运行**（1a、1b 也没跑过，建议按顺序一起测）。安装与客户端配置见 [MCP_GUIDE.md](../MCP_GUIDE.md) 第 1~3 节，先关闭桌面端。

1. 外部作答（方案 1c 验收）：`scan_course_tasks` 后挑一个**旧版播放器**任务、一个**新版播放器**任务，分别 `start_task_job(task_id, answer_source="external")`，循环 `get_job_status` / `submit_answer` 到 `done`。看：
   - 得分与桌面端本地托管相当；
   - `awaiting_answer` 时 `request.prompt` 是否完整、带图的题是否随附图片（客户端不显示图片的话记下来，方案 §10 待核实项）；
   - 第二题起 `context` 里材料是否只给哈希；
   - 等待回答时 `screenshot_page` 能截到，且**回答后 solver 能继续在新版播放器 iframe 里作答**（`preserve_frame` 是本次最需要真机确认的点）。
2. 停止：托管中途 `stop_job`，应在 5 秒内返回 `stopped_in_time: true`。
3. 作业：`start_task_job(hw001)`（本地或外部作答均可）应作答到待提交、`result.outcome` 为 `filled`，浏览器作答页留着、**没有提交**。
4. `answer_source="local"`：与桌面端结果一致；`use_official_api=true` 后 `config.json` 里的开关不变。
5. `open_task(task_id, redo=true)` 在旧版播放器已完成任务上应返回 `redo: "clicked"`；之后 `extract_page_context` 看题目是否解析齐全。
6. `transcribe_page_media` 在带字幕的视频页应返回 `source: "subtitle"`；`force=true` 走 Whisper（较慢，会先返回 job_id）。
7. 有问题时把工具返回 JSON、`screenshot_page` 图和 `logs\mcp_*.log` 发回。
