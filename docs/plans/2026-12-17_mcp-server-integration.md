# 2026-12-17 引入 MCP Server（PC 浏览器双轨能力）架构与实施方案

- **日期**：2026-12-17
- **撰写人**：Gemini（初稿）；Claude（同日对照代码评审后修订，见下方「修订记录」）
- **目标版本基线**：`feat/fast-startup-and-study-features`（`d10d781`，926 项全量单测通过）
- **用户已确认的需求方向**：
  1. **角色定位**：将本项目作为 **MCP Server** 对外暴露能力，供 Gemini CLI / Antigravity / Claude Desktop / Cursor 等外部 AI 客户端直接连接驱动。
  2. **运行端与会话复用**：操作 **PC 网页版 U 校园**，复用现有 Selenium/Chrome（或 Edge）会话、持久 Profile、Cookie/SSO 恢复、Whisper 听力转写与虚拟麦克风 TTS 录音。
  3. **双轨工具粒度**：同时提供 **高层业务工具**（扫课、任务托管、由外部模型作答、听力转写）和 **底层视觉兜底工具**（Set-of-Mark 编号截图、精简可交互 DOM 快照、按编号点击/输入/滚动），并保留「我的作业禁止自动提交」等硬安全护栏。

## 修订记录

| 版本 | 修订人 | 要点 |
| --- | --- | --- |
| v1 | Gemini | 初稿：20 个工具、4 组、一期一次交付 |
| v2.1 | Claude | 1a 实施时的调整：① 实际安装的官方 SDK 是 **mcp 2.3.0**，`FastMCP` 已改名 `MCPServer`，`stdio_server(stdin, stdout)` 传入显式流即跳过 SDK 自己接管 fd，`requirements-mcp.txt` 锁定 `mcp>=2.3,<3`；② `get_job_status` / `stop_job` 提前到 1a（1a 的登录、扫描、查分已是 job）；③ 真实首页课程卡片（`.course-card-stu`）没有链接只能点击，新增 `open_home_course`，工具总数 22；④ 登录时的「如果遇到验证码…」提示每次提交表单都会打印，无法据此判断真遇到验证码，1a 不单列 `awaiting_captcha` 状态，改在 progress 与 hint 里提示；⑤ `McpCatalogAdapter` 依赖改用 AST 扫描 `course_catalog.py` 的 `self.xxx` 核对；⑥ 不调用 `app_runtime.setup_logging()`（它会清空桌面端日志），MCP 自写 `logs/mcp_*.log` |
| v2 | Claude | ① 新增与桌面端/其他 MCP 进程的**浏览器互斥**（原方案会让两个进程互相结束浏览器）；② `UCampusBot(skip_check=True)`，`stdio_guard` 同时接管 stdin（原方案下环境检查会 `input()` 吃掉 JSON-RPC 帧）；③ 长耗时操作改为**任务（job）模式**，`stop_job` 不经过串行锁；④ 外部模型作答不再自写 `fill_parsed_answers` 编排，改为在 `ai_client` 的底层请求处**换入桥接客户端**，完整复用现有 solver 流程（含近期低分修复）；⑤ 修正函数名（`scan_homework` / `open_homework`）与 `McpCatalogAdapter` 注入属性；⑥ 补作业护栏绕过路径（Enter/Space、图标按钮、确认弹窗）、Streamable HTTP 鉴权、`readOnlyHint` 收紧、隐私说明；⑦ 一期拆为 1a/1b/1c 三步，每步可独立验证；⑧ 工具数与测试文件划分前后统一 |

---

## 1. 设计目标与核心取舍

### 1.1 为什么采用「双轨 MCP Server」而不是纯截图 MCP？

| 维度 | 纯截图 GUI MCP | 本方案（双轨 MCP Server） |
| --- | --- | --- |
| 常规读写/单选/填空 | 每点一题都要截屏+多模态推理（30~60 轮/页，慢且费 Token） | `start_task_job` 复用现有 solver 解析整页、批量写入、回读校验；外部模型只回答 solver 发出的题目提示（`answer_source="external"`），或干脆用本地 `config.json` 模型托管（`"local"`） |
| 听力/视频题 | 看不见声音，无字幕时直接抓瞎 | solver 现有流程自动取官方字幕 / 本地 Whisper 转写并放进上下文；另有 `transcribe_page_media` 单独取原文 |
| 录音/跟读/口语题 | 无法向网页注入语音 | 任务托管时由现有 `RecordMixin`（`RECORD_MIC_JS` + `TTSEngine`）完成 |
| 长尾怪题/DOM 改版/下拉框卡住 | 天然能看图随机应变 | `screenshot_page(annotate=True)` + `snapshot_interactive` + `click_ref/fill_ref` 随时接管救场 |
| 安全边界 | 纯 Prompt 约束，可能误点交卷或乱跳转 | 工具层代码硬锁：「我的作业」拦截提交（点击、按键、确认弹窗多点拦截）、URL 限 `*.unipus.cn`、账号凭据零泄露 |

### 1.2 必须前置解决的工程约束

1. **`stdio` 传输防 `stdout` 污染，且 stdin 不能被业务代码读取**：
   - MCP `stdio` 协议独占 stdin/stdout 传 JSON-RPC 2.0 帧；本项目大量 `print(...)`，`UCampusBot._ensure_environment()` 在环境不全时还会 `input()` 并 `sys.exit`（`ucampus_bot.py:60-120`）。
   - **解法**：`unipus_helper/mcp/__main__.py` 最顶部（任何业务模块 `import` 之前）调用 `stdio_guard.install()`：复制出真正的 fd 0 / fd 1 交给 MCP 独占，再把 fd 0 指向空设备、fd 1 指向 stderr（Python 层与 C 层都改，见 §6.1）。业务侧一律 `UCampusBot(skip_check=True)`，环境检查改为 MCP 自己调 `EnvironmentChecker.check_all()` 并返回 `error_code="environment_incomplete"`。
2. **冷启动 1 秒内完成 MCP `initialize` 握手**：
   - `unipus_helper/mcp/*` 顶层严禁导入 `UnipusAI_Helper`、`PySide6`、`whisper`、`torch`，也不在顶层导入 `ucampus_bot`（它在顶层导入整套 `AISolver`）。浏览器在 `login_account` 时懒启动，Whisper 仅在转写时按需加载。
3. **同一浏览器配置目录只能有一个进程在用**（v2 新增）：
   - `UCampusBot._release_stale_profile()`（`ucampus_bot.py:188`）假定配置目录只归本程序一个进程，发现被占用会结束占用的浏览器。桌面端与 MCP 同时运行、或两个客户端各拉起一个 MCP 进程时，会互相结束对方的课程浏览器。
   - **解法**：启动浏览器前先抢占桌面端同一把单实例互斥锁（`single_instance.MUTEX_NAME`），抢不到返回 `error_code="desktop_running"`，见 §6.2。真正的「桌面端与外部 AI 共用一个浏览器」放到二期（桌面端内置 Streamable HTTP）。
4. **长耗时操作与客户端工具超时**（v2 新增）：
   - 任务托管（开启学习时长模式时每段原文最多等 300 秒）、首次加载 Whisper 再转写、登录遇人机验证码，都可能远超单次工具调用超时（各客户端超时值不同，实施时实测，见 §10）。
   - **解法**：凡可能超过约 40 秒的工具都由 `jobs.py` 承载：调用时最多同步等待 `wait_seconds`（默认 25 秒），未完成就返回 `job_id` 与当前状态，客户端再用 `get_job_status` 继续等。`stop_job` 不经过浏览器串行锁，直接置位停止事件，见 §6.3。
5. **Selenium 串行锁与最小化截图防死锁**：
   - WebDriver 不是线程安全的；`McpSessionManager` 持有一把浏览器操作锁。任务进行中再调用交互类工具时，不排队等待，立即返回 `error_code="busy"` 与正在运行的 `job_id`。
   - 后台的 `PopupWatcher` 也在用同一个 driver：所有截图与交互工具必须复用 `pause_popup_watcher(driver)` + `window_guard.allow_capture(driver)` / `window_guard.allow_interaction(driver)`（两者都是上下文管理器类）+ 命令超时，避免最小化 Chrome 截图卡死 `chromedriver`（详见 [CODEBASE_GUIDE.md](../CODEBASE_GUIDE.md) 常见坑）。
   - 命令超时目前是 `solver/media.py` 里的私有函数 `_command_timeout`：1a 中把它挪到 `web_helper.py` 改名为公开的 `command_timeout`，`media.py` 保留旧名别名，行为不变。
6. **外部模型作答必须复用现有 solver 编排**（v2 新增）：
   - 执行器接口是 `execute(question: Question, answer: str)`，且新版播放器的 `reveal_group`、按题组提交与 `wait_graded`、多题组、重做、答题卡已答数校验都在 `solver/task_flow.py`、`publish_flow.py` 里，近期低分修复（`0a8865d`、`d10d781`）也集中在这一层。另写一套「提取 → 外部作答 → 批量写入」等于重做这些坑。
   - **解法**：solver 取答案的唯一出口是 `OpenAICompatibleClient.ask()` 里的 `client.chat.completions.create(...)`（`ai_client.py:247`）。MCP 在任务开始前把 `solver.ai_client.client` 换成同接口的桥接对象 `McpAnswerBridge`：它把完整 `messages` 挂起为一条「待回答请求」，等外部模型调用 `submit_answer` 后再返回。solver 与 `ai_client` 的代码**零修改**，见 §6.4。
7. **Windows `console=False` 打包兼容**：
   - 现有 `UnipusAI-Helper.spec` 是 `console=False`，主 exe 没有标准输入输出句柄。一期只支持 `.venv\Scripts\python.exe -m unipus_helper.mcp`；二期再加控制台入口 `UnipusAI-Helper-MCP.exe`。

---

## 2. 分期交付

一期拆成三步，每步单独提交、单独验证，前一步真机跑通再做下一步。

| 阶段 | 内容 | 验收标准 |
| --- | --- | --- |
| **1a 骨架与只读**（已实施，见 handoff 2026-12-17_01） | `stdio_guard`、`guards`、`session`（含浏览器互斥）、`jobs`、`server`；A 组、B 组全部工具；C 组的 `get_job_status`、`stop_job`；D 组的 `snapshot_interactive`、`screenshot_page`；`command_timeout` 挪到 `web_helper` | stdio 冒烟 2 秒内完成握手且 stdout 无杂音；桌面端开着时 `login_account` 返回 `desktop_running`；真机能登录、扫课、扫作业、截图 |
| **1b 视觉交互与作业护栏**（已实施，见 handoff 2026-12-17_03） | D 组 `click_ref`、`fill_ref`、`scroll_and_key`；作业护栏全部拦截点及反证单测 | 无头夹具上点选/输入回读正确；作业页 Enter/Space、提交按钮、确认弹窗均被拦截 |
| **1c 任务托管与外部作答**（已实施，见 handoff 2026-12-17_04） | C 组全部工具、`McpAnswerBridge`、2 个内置 Prompt、`docs/MCP_GUIDE.md` | 外部客户端用 `answer_source="external"` 跑完一个旧版和一个新版播放器任务，得分与本地托管相当；`stop_job` 能在 5 秒内停下 |
| 二期 | 打包版 MCP exe、桌面端共享会话、单独的录音救场工具、CDP 层提交请求拦截 | 按实测反馈推进 |

---

## 3. 模块规划与体量预算

遵守 `AGENTS.md` 体量红线（单文件 ≤ 1000 行、单函数 ≤ 150 行），新文件自我约束在 ≤ 400 行、单函数 ≤ 100 行；**不向已登记超标的存量文件（`ucampus_bot.py`、`workbench_controller.py`、`native_ui.py`、`solver/task_flow.py`、`solver/publish_flow.py` 等）加代码**。新能力集中在独立子包 `unipus_helper/mcp/`：

| 文件 | 阶段 | 预估行数 | 职责 |
| --- | --- | --- | --- |
| `mcp/__init__.py` | 1a | ~20 | 导出公共符号（不触发重依赖导入） |
| `mcp/__main__.py` | 1a | ~70 | CLI：`python -m unipus_helper.mcp [--transport stdio\|streamable-http] [--host 127.0.0.1] [--port 8765] [--config path]`；第一行调用 `stdio_guard.install()` |
| `mcp/stdio_guard.py` | 1a | ~130 | 接管 fd 0/1、把 `print` / `logging` / `gui_log_queue` 导流到 stderr 与环形日志缓冲（脱敏） |
| `mcp/guards.py` | 1a/1b | ~170 | URL 白名单、作业页判定、点击/按键/弹窗拦截、危险按钮黑名单、输出脱敏 |
| `mcp/session.py` | 1a | ~260 | `McpSessionManager`：懒创建 `UCampusBot(skip_check=True)`、浏览器互斥锁、浏览器操作锁、任务短 ID（`t001` / `hw001`）、元素快照 epoch、SSO 过期检查与清理 |
| `mcp/catalog_adapter.py` | 1a | ~60 | `McpCatalogAdapter(CourseCatalogMixin)`，注入属性见 §6.5 |
| `mcp/jobs.py` | 1a | ~200 | `JobRunner`：后台线程、状态机、`wait_seconds` 等待、停止事件、结果与最近日志 |
| `mcp/dom_snapshot.py` | 1a | ~220 | 可见可交互元素提取与 `e{epoch}_{idx}` 编号、SoM 角标绘制与清理、截图缩放 |
| `mcp/dom_actions.py` | 1b | ~200 | `click_ref` / `fill_ref` / `scroll_and_key` 及操作后状态回读 |
| `mcp/answer_bridge.py` | 1c | ~160 | `McpAnswerBridge`：模拟 `client.chat.completions.create` 的最小接口，挂起待回答请求并等待 `submit_answer` |
| `mcp/tools_session.py` | 1a | ~250 | A、B 组工具实现（纯 Python、不依赖 `mcp` SDK） |
| `mcp/tools_task.py` | 1c | ~260 | C 组工具实现（纯 Python、不依赖 `mcp` SDK） |
| `mcp/server.py` | 1a 起逐步扩充 | ~230 | 薄协议适配层：基于官方 `mcp` SDK 的 `FastMCP` 注册工具、返回 `TextContent`/`ImageContent`、标注 `ToolAnnotations`，1c 注册 2 个 Prompt |
| `requirements-mcp.txt` | 1a | ~5 | 声明官方 MCP Python SDK（版本下限实施时按 §10 核实；当前 `.venv` 为 Python 3.13.9，尚未安装 `mcp`） |
| `docs/MCP_GUIDE.md` | 1c | ~140 | 客户端配置、推荐提示词、常见排查、隐私说明 |

**对现有代码的改动（只有 1 处，纯搬家）**：
- 1a：`solver/media.py` 的 `_command_timeout` 挪到 `web_helper.py` 并改名为公开的 `command_timeout`，`media.py` 保留 `_command_timeout = command_timeout` 别名。挪动前用 `python scripts/size_report.py` 确认两个文件都不超预算。
- `unipus_helper/mcp/*` 不导入 `PySide6`、`native_ui`、`workbench_controller`、`UnipusAI_Helper`；solver、`ai_client`、执行器、解析器一律不改。

---

## 4. MCP 工具清单（共 22 个，分 4 组；1a 已实现 14 个：A 组 5、B 组 5、`get_job_status`、`stop_job`、`screenshot_page`、`snapshot_interactive`）

所有工具返回结构化 JSON（截图类返回 `[TextContent(metadata), ImageContent(jpeg/png)]`），错误统一为 `{"ok": false, "error_code": "...", "message": "...", "hint": "..."}`，不返回裸堆栈。

**标注原则**：`readOnlyHint=True` 只给确实不点击、不跳转、不下载的工具（部分客户端看到只读标注会免确认调用）。表中「标注」列未写的即不标只读。

**长耗时工具**（标 ⏱）：调用时最多同步等待 `wait_seconds`（默认 25，上限 40），完成则直接返回结果，否则返回 `{"ok": true, "job_id": "...", "state": "running"}`，之后用 `get_job_status` 继续等。

### A 组：会话、账号与导航（5 个，1a）

| 工具名 | 参数 | 标注 | 职责与底层复用 |
| --- | --- | --- | --- |
| `list_accounts` | 无 | `readOnlyHint=True` | 读取 `AccountStore(default_accounts_path())`，返回 `[{id, label, masked_username, last_login}]` 与当前活跃账号 ID。**严禁返回 `password`** |
| `login_account` ⏱ | `account_id: str = ""`, `headless: bool = False`, `wait_seconds: int = 25` | — | 先抢浏览器互斥锁（抢不到返回 `desktop_running`）；未传 `account_id` 且仅 1 个账号时自动选用。按 `WorkbenchController` 的做法调用 `bot.activate_account(username, password)` 再 `bot._login()`（含 Cookie/SSO 恢复）。遇人机验证码时状态为 `awaiting_captcha`，提示用户到任务栏浏览器手动验证，客户端用 `get_job_status` 等待 |
| `get_session_status` | 无 | `readOnlyHint=True` | 浏览器是否存活、当前 URL/标题、页面类型（`home`/`directory`/`explorationpc`/`ipublish`/`homework`/`sso`/`other`）、脱敏账号、已缓存任务数、正在运行的 job、最近 20 条日志摘要 |
| `navigate_url` | `url: str` | — | 仅允许 `guards.is_allowed_unipus_url(url)`；常用于回首页 `https://ucloud.unipus.cn/home` 或「我的作业」列表 |
| `close_browser` | 无 | `destructiveHint=True` | 先停止正在运行的 job，再停止 `PopupWatcher`、退出 WebDriver，最后释放浏览器互斥锁 |

### B 组：课程目录、作业与查分（5 个，1a）

| 工具名 | 参数 | 标注 | 职责与底层复用 |
| --- | --- | --- | --- |
| `list_home_courses` | 无 | — | 读取首页「在学教程」课程卡片（`.course-card-stu`，排除轮播克隆；不在首页则先跳回首页），返回课程名、序号与学习进度 |
| `open_home_course` | `name: str = ""`, `course_index: int = -1` | — | v2.1 新增：卡片没有链接，按课程名（可部分匹配须唯一）或序号点击 `.link-to-course`，等待跳转或新标签页，返回落地页类型 |
| `scan_course_tasks` ⏱ | `current_unit_only: bool = False`, `wait_seconds: int = 25` | — | 经 `McpCatalogAdapter` 复用 `CourseCatalogMixin.scan_tasks()`（会切换单元标签），结果缓存并赋予短 ID（`t001`...），返回 `[{task_id, unit_label, section, title, status, is_compulsory, is_scored, score, score_reason}]` |
| `scan_homework_tasks` ⏱ | `include_submitted: bool = False`, `wait_seconds: int = 25` | — | 复用 `homework.scan_homework(driver, stop_event, log)` 扫描「我的作业」（默认只返回待作答），赋予短 ID（`hw001`...）。工具名保留，底层函数名以代码为准 |
| `read_task_score` | `task_id: str = ""` | — | 空参数读当前页得分（复用 `PAGE_SCORE_JS` / `_read_publish_scope_score`）；传 `task_id` 时复用 `AISolver.read_task_page_score()`（会打开任务页，所以不标只读） |

### C 组：任务托管与外部作答（7 个，1c）

| 工具名 | 参数 | 标注 | 职责与底层复用 |
| --- | --- | --- | --- |
| `open_task` | `task_id: str`, `redo: bool = False` | — | 课程任务复用 `_click_directory_task` + `_wait_task_page_entered`（`redo=True` 走 `_prepare_completed_task_redo`）；作业任务复用 `homework.open_homework()`。返回页面类型与题组概览，供视觉救场前定位 |
| `extract_page_context` | `include_passage: bool = True`, `include_media_info: bool = True` | — | 只读取信息不作答：区分旧版（`QuestionParser`）与新版 iPublish（`PublishFrameContext` + `PublishQuestionParser`），输出 `page_kind`、`player_type`、`directions`、`passages`、`questions`、`media_summary`、`incomplete`。新版播放器解析可能需要展开题组，故不标只读 |
| `start_task_job` ⏱ | `task_id: str`, `redo: bool = False`, `answer_source: "local"\|"external" = "local"`, `use_official_api: bool = True`, `wait_seconds: int = 25` | — | 后台运行现有 `AISolver.process_selected_tabs([tab])`；作业任务走 `homework.answer_homework()`（自带 `hold_for_manual_submit`）。`"local"` 用本地 `config.json` 模型；`"external"` 先换入 `McpAnswerBridge`，solver 每次要答案时 job 进入 `awaiting_answer` |
| `get_job_status` ⏱ | `job_id: str`, `wait_seconds: int = 25` | `readOnlyHint=True` | 返回 `state`（`running`/`awaiting_answer`/`awaiting_captcha`/`done`/`failed`/`stopped`）、进度、最近日志；`awaiting_answer` 时附带 `request_id` 与题目消息（见 §6.4）；`done` 时附 `outcome`、`score`、`skipped_reason` 与未确认诊断 |
| `submit_answer` | `job_id: str`, `request_id: str`, `text: str` | — | 把外部模型的回答交给挂起的请求，job 继续运行；`request_id` 不匹配返回 `stale_request` |
| `stop_job` | `job_id: str` | — | 不经过浏览器串行锁，直接置位 job 与 solver 的停止事件，并唤醒挂起的待回答请求；返回停止是否已生效 |
| `transcribe_page_media` ⏱ | `force: bool = False`, `max_chars: int = 12000`, `wait_seconds: int = 25` | — | 取当前页官方字幕；没有时用 `AudioTranscriber`（本地 Whisper）下载并转写，返回 `source`（`subtitle`/`whisper`）与文本 |

> 原方案的 `fill_parsed_answers` 与 `record_with_tts` 不再单列：常规作答与录音由 `start_task_job` 复用现有流程完成（理由见 §1.2 第 6 条）；单独的录音救场工具放到二期。

### D 组：底层视觉与交互兜底（5 个；截图与快照 1a，其余 1b）

| 工具名 | 参数 | 标注 | 职责与实现要点 |
| --- | --- | --- | --- |
| `screenshot_page` | `frame: str = "auto"`, `annotate: bool = True`, `full_page: bool = False`, `quality: int = 80` | `readOnlyHint=True` | 包在 `pause_popup_watcher` + `window_guard.allow_capture` + `command_timeout(30)` 中。`annotate=True` 时先做一次快照，在页面临时绘制 `[e3_1]` 等角标，截 JPEG（宽度缩放到 ≤ 1440px），`finally` 里清除角标；返回 `ImageContent` + 精简图例 |
| `snapshot_interactive` | `frame: str = "auto"`, `max_elements: int = 120` | `readOnlyHint=True` | 扫描可见可交互元素（按钮、单/复选框、选项、输入框、`textarea`、`select`/自定义下拉、Tab、播放键、翻页键），分配本轮 epoch 编号并打临时属性 `data-unipus-mcp-ref`，返回 `[{ref, role, tag, text, aria_label, value, checked, selected, disabled, placeholder, rect}]` 与页面顶/底部文本摘录 |
| `click_ref` | `ref: str`, `frame: str = "auto"`, `expect_change: bool = False` | — | 先过 `guards.check_click_allowed(...)`；在 `window_guard.allow_interaction` 中点击（普通 click → JS 鼠标事件兜底）；回读选中态、URL 变化与是否出现弹窗 |
| `fill_ref` | `ref: str`, `text: str`, `clear: bool = True`, `frame: str = "auto"` | — | 对 `input` / `textarea` / `contenteditable` 写入（React 原生 value setter + `input`/`change` 事件，失败回退键盘输入，**不发送 Enter**），回读 `actual_value` 与 `matched` |
| `scroll_and_key` | `action: str`, `amount: int = 500`, `key: str = ""`, `frame: str = "auto"` | — | `scroll_down` / `scroll_up` / `scroll_top` / `scroll_bottom` / `press_key`；`press_key` 先过 `guards.check_key_allowed(...)`（作业页只放行 `Escape`、`Tab`、方向键）；返回滚动百分比 |

任务进行中（job 处于 `running`）调用 D 组交互工具返回 `busy`；job 处于 `awaiting_answer` 时 solver 线程停在等待回答处、不操作浏览器，此时允许调用截图与快照辅助作答（`click_ref` / `fill_ref` 仍返回 `busy`，避免改乱 solver 正在处理的页面）。

---

## 5. 内置 MCP Prompts（1c）

1. **`unipus_solve_unit`**（参数：`unit_hint: str = ""`, `answer_source: str = "external"`）：
   1. 先调 `get_session_status`；未登录则 `list_accounts` → `login_account`。
   2. `scan_course_tasks`，筛选目标单元未完成/低分的计分任务。
   3. 对每个任务调用 `start_task_job`，然后循环 `get_job_status`：
      - `awaiting_answer`：按消息里的格式要求作答，用 `submit_answer` 提交；需要看图时可先 `screenshot_page`。
      - `awaiting_captcha`：提醒用户到浏览器手动验证，继续等待。
      - `done` 且低分或有未确认诊断：`open_task(redo=True)` 后用 `screenshot_page(annotate=True)` + `click_ref` / `fill_ref` 视觉救场。
   4. 全部结束后汇报得分汇总表。作业任务只会作答到待提交状态，提醒用户手动提交。
2. **`unipus_rescue_current_page`**（无参数）：用户停在某个卡壳页面时，`extract_page_context` + `screenshot_page(annotate=True)` 接管当前页并完成作答。

---

## 6. 关键技术细节与边界处理

### 6.1 `stdio_guard.py`

```python
# install() 必须在 mcp/__main__.py 第一行、导入任何业务模块之前调用
# 1. sys.stdout.flush()；mcp_in_fd = os.dup(0)；mcp_out_fd = os.dup(1)
# 2. os.dup2(os.open(os.devnull, os.O_RDONLY), 0)   # 业务代码与子进程再读 stdin 只会读到 EOF
# 3. os.dup2(2, 1)                                  # C 层 fd 1 也指向 stderr，压住 torch / ffmpeg / chromedriver 子进程输出
# 4. sys.stdin = open(os.devnull)；sys.stdout = _TeeToStderrAndRing(sys.stderr, ring_buffer)
# 5. 返回 (mcp_in_fd, mcp_out_fd)，由 server 包装成 anyio 异步文件交给 stdio_server(stdin=..., stdout=...)
```

- `FastMCP.run("stdio")` 默认读写 `sys.stdin` / `sys.stdout` 的 buffer，被替换后不可用。改为直接使用 `mcp.server.stdio.stdio_server(stdin, stdout)` 拿到读写流，再交给底层 server 的 `run(read, write, init_options)`。底层 server 对象在 `FastMCP` 上是私有属性，实施时按安装的 SDK 版本核实写法（见 §10）。
- **日志**：`app_runtime.setup_logging()` 只在 GUI 入口调用，会给 `UCampusBot` logger 加 `StreamHandler(sys.stdout)`。MCP 在 `install()` 之后再调用它：handler 创建时绑定的已是替换后的 `sys.stdout`，最终写到 stderr，同时保留文件日志与缺分核查日志。
- **`gui_log_queue` 消费**：MCP 下没有 GUI 读取这个队列，会无限增长。`stdio_guard` 起一个守护线程持续取出，写入环形缓冲（供 `get_session_status` / `get_job_status` 返回最近日志）。
- **单测**（`tests/test_mcp_guards_and_stdio.py`）：在子进程中安装守卫后执行 `print("噪声")`、`sys.stdout.write(...)`、`logger.info(...)`、`os.write(1, b"x")`、`input()`（应立即 EOF，不阻塞），断言 MCP 专用输出流 **0 字节**。

### 6.2 浏览器互斥（v2 新增）

- `login_account` 启动浏览器前调用 `single_instance.acquire_single_instance()`（`Local\UnipusAI-Helper-Desktop`）。返回 `None` 表示桌面端或另一个 MCP 进程正在使用，直接返回 `error_code="desktop_running"`，提示用户先关闭桌面端或另一个客户端里的 MCP。
- 持有到 `close_browser` 或进程退出时用 `release_single_instance()` 释放（`atexit` 与信号处理都要覆盖）。
- 持有期间这个前提重新成立：「配置目录只归本程序使用，占用者只能是本程序之前留下的浏览器」，`_release_stale_profile` 的现有逻辑不用改。
- 副作用：MCP 持锁期间用户再打开桌面端，会走桌面端现有的单实例提示。实施时确认提示文案是否适用，不适用在 `MCP_GUIDE.md` 中说明。

### 6.3 任务（job）模式与停止（v2 新增）

- `JobRunner` 同一时刻只运行一个持有浏览器操作锁的 job；新 job 遇到已有 job 返回 `busy` 与现有 `job_id`。
- 每个 job 有独立的 `threading.Event` 停止事件，`start_task_job` 把它接到 solver 的 `stop_requested`（目录扫描经 `_scan_stop_event` 读取 `_stop_requested`）。
- `stop_job` 不获取浏览器操作锁：置位停止事件、唤醒 `McpAnswerBridge` 的等待，然后最多等 5 秒报告 job 是否已退出。
- `get_job_status` 的 `wait_seconds` 用条件变量等待状态变化，不轮询浏览器。
- 状态保存在内存中，MCP 进程退出即丢失；`done` 状态的 job 保留最近 20 个供查询。

### 6.4 外部作答桥接 `McpAnswerBridge`（v2 新增）

- `OpenAICompatibleClient.ask()`（`ai_client.py:182`）会自己组装 `messages`（系统提示 + 阅读/音视频材料 + 对话历史 + 本题提示，必要时附截图），然后调用 `client.chat.completions.create(model=..., messages=..., temperature=..., max_tokens=...)`，只读取返回值的 `choices[0].message.content`、`choices[0].finish_reason`、`model`。
- `McpAnswerBridge` 只实现这一个调用路径：`create(...)` 生成 `request_id`，把 job 置为 `awaiting_answer`，阻塞等待 `submit_answer`；收到回答后返回一个具备上述三个字段的简单对象（`finish_reason="stop"`）。等待超时（默认 10 分钟）或收到停止时抛异常，交给 `ask()` 现有的重试与失败处理。
- 换入时机：job 线程开始时设置 `solver.ai_client.client = bridge` 并确保 `enabled=True`，结束时恢复原值。`apply_config()` 会重建 `client`，所以 job 运行期间 MCP 不触发配置热更新。
- 交给外部模型的内容：`get_job_status` 返回 `{"request_id", "system", "materials", "history", "prompt", "image"}`。为省 Token，`system` 与 `materials` 只在 job 内首次出现或内容哈希变化时下发，其余时候只给哈希；截图作为 `ImageContent` 附带。
- 这样 solver 的解析、写入、回读、提交、重做、低分重试、作业不自动提交等逻辑全部原样复用，外部模型只是「换了一个大模型」。

### 6.5 `McpCatalogAdapter` 复用 `CourseCatalogMixin`

按 `WorkbenchController.__init__`（`workbench_controller.py:76-82`）实际提供的属性注入：
- `driver`、`solver`
- `logger`（`app_runtime.logger`）、`gui_log_queue`（`app_runtime.gui_log_queue`，由 §6.1 的线程消费）
- `By`、`EC`、`WebDriverWait`、`NoSuchElementException`、`WebDriverHelper`
- `_stop_requested`（当前 job 的停止事件）

单测用 AST 收集 `course_catalog.py` 里读取的全部 `self.xxx`，逐个核对适配器实例都有：以后 `course_catalog.py` 新增依赖时，这条单测会先失败（v2.1：比搭一套 mock driver 跑 `scan_tasks()` 更稳）。

### 6.6 跨 iframe（iPublish）与 SoM 标注

- `frame="auto"` 时先用 `PublishPlayer.find_frame(driver)` 检测 iPublish iframe；存在则在 `with PublishFrameContext(driver):` 内做快照/标注/点击/填充，退出时自动恢复 `default_content()` 与 `_PUBLISH_IFRAME_DEPTHS`。
- 角标画在 iframe 内部会随 iframe 一起出现在 CDP 截图中，无需换算顶层坐标；`finally` 中必须在同一个 `PublishFrameContext` 里移除角标，页面零残留。
- 每次快照生成递增 `epoch`，`ref` 格式为 `e{epoch}_{idx}`；`click_ref` / `fill_ref` 校验 epoch 与 `data-unipus-mcp-ref`，过期返回 `stale_ref`。

### 6.7 安全护栏（`guards.py`）

1. **「我的作业」强制不自动提交**（作业页判定：`homework.is_homework_answer_url(current_url)` 或路径匹配 `/app/homework/my-homework/do/`）：
   - 拦截点 1：`start_task_job` 对作业任务只走 `homework.answer_homework()`（自带 `hold_for_manual_submit`），不走普通课程流程。
   - 拦截点 2：`click_ref` 目标元素的文本、`aria-label`、`title` 归一化后命中 `^(?:提交|交卷|确认提交|确定提交|提交作业)$`，或 class/id 含 `submit` 且位于作答区底部，拒绝并返回 `blocked_by_homework_guard`。
   - 拦截点 3：页面上存在作业提交确认弹窗（复用 `homework.classify_dialog()` 判定）时，拒绝点击弹窗内的「确定 / 确认」类按钮。
   - 拦截点 4：`scroll_and_key` 在作业页只放行 `Escape`、`Tab`、方向键，拒绝 `Enter`、`Space`；`fill_ref` 不发送回车。
   - 二期可选：确认作业提交接口后，用 CDP `Fetch` 在网络层拦截作业页的提交请求，作为最后一道防线。
2. **危险操作拦截**：`click_ref` 拒绝「退出登录 / 注销 / 删除账号 / 解绑」语义的按钮（作业页与课程页都生效）。
3. **域名白名单**：`navigate_url` 仅允许 `scheme in ('http', 'https')` 且 `hostname == 'unipus.cn' or hostname.endswith('.unipus.cn')`。
4. **敏感信息脱敏**：工具返回与日志摘要中不出现明文 `password`、`api_key`、`Authorization`、JWT、完整 token。
5. **课程页（非作业）提交行为不变**：与桌面端现有行为一致，solver 按原流程提交。

### 6.8 Streamable HTTP 安全（v2 新增）

- 只允许绑定 `127.0.0.1`；`--host` 传其他地址时拒绝启动，除非额外传 `--allow-remote`。
- 启动时生成随机 token，写到应用数据目录的 `mcp_token.txt` 并打印到 stderr；所有请求必须带 `Authorization: Bearer <token>`，否则返回 401。
- 开启 SDK 的 DNS rebinding 防护（Host / Origin 白名单，只放行 `127.0.0.1:<port>`、`localhost:<port>`），防止本机网页借浏览器调用 `login_account`。

### 6.9 隐私说明（写入 `MCP_GUIDE.md`）

截图、页面原文和题目消息会发送到外部客户端背后的模型服务商（Gemini、Claude 等），其中可能包含姓名、学号、班级。账号密码与 API Key 不会发出。

### 6.10 客户端接入配置示例（写入 `docs/MCP_GUIDE.md`）

`stdio` 模式（Antigravity / Gemini CLI / Claude Desktop 的标准 `mcpServers` 配置）：

```json
{
  "mcpServers": {
    "unipus-helper": {
      "command": "D:\\Taking courses\\UnipusAI-Helper\\.venv\\Scripts\\python.exe",
      "args": ["-m", "unipus_helper.mcp", "--transport", "stdio"],
      "cwd": "D:\\Taking courses\\UnipusAI-Helper"
    }
  }
}
```

Streamable HTTP 常驻模式（调试用；客户端需配置 `Authorization` 头）：

```powershell
.venv\Scripts\python.exe -m unipus_helper.mcp --transport streamable-http --host 127.0.0.1 --port 8765
```

同一时间只能有一个 MCP 进程或桌面端在使用浏览器（§6.2）。多个客户端都想用时，改用 Streamable HTTP 常驻模式共享同一个进程。

---

## 7. 现有单测避坑清单

1. **`tests/test_code_size_budget.py`**：新文件 ≤ 400 行、单函数 ≤ 100 行；不向 `scripts/size_budget.json` 已登记的超标文件加代码。
2. **`tests/test_solver_wiring.py` / `tests/test_executor_mixins.py` / `tests/test_parser_strategies_package.py`**：本方案不改 `AISolver`、`AnswerExecutor`、`parser_strategies` 的结构与导出，应保持全绿。
3. **禁止反向导入**：`unipus_helper/mcp/` 内不允许 `import UnipusAI_Helper`；加一条单测扫描该目录源码。
4. **冷启动导入检查**：单测在子进程中 `import unipus_helper.mcp.server`，断言 `sys.modules` 里没有 `PySide6`、`whisper`、`torch`、`unipus_helper.ucampus_bot`。
5. **不安装 `mcp` SDK 也能测核心逻辑**：`guards`、`stdio_guard`、`session`、`jobs`、`answer_bridge`、`dom_*`、`tools_*` 都是纯 Python 模块；协议测试检测 `importlib.util.find_spec("mcp")`，未安装时 `skipTest` 并在交付说明中注明。
6. **LF 换行**：所有新增 `.py` / `.md` / `.txt` 文件为 LF（遵循 `AGENTS.md`）。

---

## 8. 新增测试与验证清单

### 8.1 单元测试（按阶段新增，共 5 个文件）

| 文件 | 阶段 | 覆盖内容 |
| --- | --- | --- |
| `tests/test_mcp_guards_and_stdio.py` | 1a（护栏部分 1b 补全） | §6.1 的 stdout 0 字节与 stdin EOF；脱敏；`is_allowed_unipus_url` 放行 `ucloud` / `ucontent` / `sso.unipus.cn`，拒绝 `evil.com` / `unipus.cn.evil.com` / `javascript:` / `file://`；作业页拦截提交文字、`aria-label` 提交图标按钮、确认弹窗「确定」、Enter/Space，课程页放行；全局拦截「退出登录 / 注销」 |
| `tests/test_mcp_session_and_jobs.py` | 1a | `list_accounts` 响应中不含原始密码；互斥锁被占用时 `login_account` 返回 `desktop_running`（用测试专用互斥名）；`McpCatalogAdapter` 用 mock driver 跑通 `scan_tasks()` 并分配 `t001`、`t002`；`JobRunner` 的 `wait_seconds` 超时返回 `job_id`、`busy` 判定、`stop_job` 在持锁 job 运行时 1 秒内生效；冷启动导入检查（§7 第 4 条） |
| `tests/test_mcp_dom_headless.py` | 1a（交互部分 1b） | 用 `UNIPUS_TEST_CHROMEDRIVER` 触发的无头 Chrome，`data:text/html` 夹具含单选、文本框、下拉、隐藏节点与同源 iframe：快照只采集可见可交互元素；`screenshot_page(annotate=True)` 返回有效 JPEG 且页面无残留角标（反证：去掉清理逻辑则失败）；`click_ref` / `fill_ref` 回读正确；epoch 过期返回 `stale_ref` |
| `tests/test_mcp_answer_bridge.py` | 1c | 用真实 `OpenAICompatibleClient` + `McpAnswerBridge`：`ask()` 挂起 → `submit_answer` → `ask()` 返回该文本；`stale_request`；停止事件唤醒后 `ask()` 返回 `None`；job 结束后恢复原 `client`；`system` / `materials` 哈希未变时不重复下发 |
| `tests/test_mcp_server_protocol.py` | 1a 起逐步扩充 | 安装了 `mcp` 时：`list_tools` 含当前阶段全部预期工具且无重名，每个工具有非空 description 与合法 JSON Schema，只读标注与 §4 一致；1c 起 `list_prompts` 返回 2 个 Prompt；子进程 stdio 握手冒烟 |

### 8.2 每阶段交付验证

1. 安装依赖：`.venv\Scripts\pip.exe install -r requirements-mcp.txt`。
2. 运行本阶段新增的 `test_mcp_*`（设置 `UNIPUS_TEST_CHROMEDRIVER`）。
3. 运行全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（原 926 项 + 新增全部通过，含体量预算）。
4. stdio 握手冒烟：子进程启动 `python -m unipus_helper.mcp --transport stdio`，发送 `initialize` → `tools/list` → `tools/call(list_accounts)`，2 秒内返回合规响应，stdout 无非协议字节。
5. 真机联调（用户执行）：
   - 1a：桌面端开着时登录被拒；关闭后 `login_account` → `scan_course_tasks` → `scan_homework_tasks` → `screenshot_page`。
   - 1b：在一个非计分练习页用 `click_ref` / `fill_ref` 作答；在作业页确认提交相关操作全部被拦截。
   - 1c：`start_task_job(answer_source="external")` 跑完一个旧版和一个新版播放器任务，对比本地托管得分；中途 `stop_job`。
6. 更新 `docs/handoff/` 工作记录与 `docs/handoff/README.md` 状态快照，交付说明报告提交号与推送结果。

---

## 9. 二期演进（本次不实施）

1. **打包版 MCP 控制台入口**：`UnipusAI-Helper.spec` 新增 `console=True` 的 `UnipusAI-Helper-MCP.exe`，与 GUI exe 共用 `_internal`。
2. **桌面端共享会话**：在 `Main.qml` / `ConfigEditor.qml` 加「启用本机 MCP 服务（Streamable HTTP）」开关，由桌面进程内启动 MCP，共用浏览器与登录态，这是解决「桌面端与外部 AI 同时使用」的正式方案。
3. **录音救场工具**：单独的 `record_with_tts`，用于视觉救场时处理录音题。
4. **CDP 层作业提交拦截**（§6.7 第 1 条）。

---

## 10. 实施时需要先核实的事项

| 事项 | 影响 | 核实方式 |
| --- | --- | --- |
| ~~`mcp` SDK 版本下限~~（1a 已核实） | §6.1、§6.8 写法与 `requirements-mcp.txt` | mcp 2.3.0：`MCPServer._lowlevel_server.run(read, write, init_options)`、`stdio_server(stdin, stdout)`、`TransportSecuritySettings(enable_dns_rebinding_protection, allowed_hosts, allowed_origins)`；锁定 `mcp>=2.3,<3` |
| 各目标客户端的单次工具调用超时 | `wait_seconds` 默认值与上限 | 在 Gemini CLI / Antigravity / Claude Desktop 中用一个故意 sleep 的工具实测 |
| 客户端是否显示 `ImageContent` | 截图与看图作答是否可用 | 1a 真机联调时确认；不支持时改为返回图片文件路径 |
| ~~桌面端遇到单实例互斥已被占用时的提示文案~~（1c 已核实：两个入口都直接退出、不弹任何窗口，已写进 `MCP_GUIDE.md` 第 2 节；是否加提示另议） | §6.2 副作用 | 读 `UnipusAI_Helper.py` / `startup_splash.py` 中 `acquire_single_instance()` 返回 `None` 的分支 |
| 新版播放器 `PublishQuestionParser` 解析时是否点击页面 | `extract_page_context` 是否可标只读 | 读解析流程；确认不点击后再加 `readOnlyHint` |
