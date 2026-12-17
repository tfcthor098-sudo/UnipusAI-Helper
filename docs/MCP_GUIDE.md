# UnipusAI-Helper MCP Server 使用指南

把本项目作为 MCP Server 交给外部 AI 客户端（Gemini CLI、Antigravity、Claude Desktop 等）使用：客户端里的模型可以登录 U 校园、扫课、托管作答（用本地 `config.json` 的模型，或者由客户端里的模型自己作答）、截图看页面并按编号点击/填写。

设计与实施记录：方案 [plans/2026-12-17_mcp-server-integration.md](plans/2026-12-17_mcp-server-integration.md)；交接 [handoff/2026-12-17_01](handoff/2026-12-17_01_mcp-server-1a.md)（1a）、[03](handoff/2026-12-17_03_mcp-1b-click-fill-and-homework-guard.md)（1b）、[04](handoff/2026-12-17_04_mcp-1c-task-hosting-and-answer-bridge.md)（1c）。

## 1. 安装

MCP 只在源码环境里运行（不进打包版 exe）。在项目根目录执行一次：

```powershell
.venv\Scripts\pip.exe install -r requirements-mcp.txt
```

前提：桌面端至少运行过一次（生成 `config.json`、装好浏览器），并在桌面端保存过 U 校园账号（MCP 从同一个账号库读取，不会把密码交给客户端）。

## 2. 同一时间只能有一方使用课程浏览器

MCP 与桌面端共用一把单实例锁（同一个浏览器配置目录不能被两个进程同时使用）：

- **先关闭桌面端**，再让客户端调用 `login_account`；桌面端开着时会返回 `desktop_running`。
- MCP 登录后一直持有这把锁，直到 `close_browser` 或 MCP 进程退出。这期间双击桌面端**不会弹出任何窗口**（启动器发现已有实例就直接退出），这是预期行为：先在客户端里调用 `close_browser`，或关掉客户端，再打开桌面端。
- 多个客户端都想用时，不要各开一个 stdio MCP，改用下面的 HTTP 常驻模式共享一个进程。

## 3. 客户端配置

### 桌面端一键接入（Antigravity CLI）

桌面端左侧导航「MCP 接入」页：选择客户端（目前只有 Antigravity CLI / `agy`），点「写入配置」即可把 `unipus-helper` 写进 `%USERPROFILE%\.gemini\config\mcp_config.json` 的 `mcpServers`（其他 MCP 服务原样保留，原文件先备份为 `mcp_config.json.bak-时间`，最多留 5 份；JSON 损坏时拒绝写入）。页面同时显示是否检测到 `agy`、MCP 依赖是否已装、用哪个 Python、接入状态（未接入 / 已接入 / 路径不一致需更新），并可复制配置片段。写入后要退出并重新启动 `agy`。

Antigravity 的配置不支持 `cwd`，所以写入的配置用 `env.PYTHONPATH` 指向项目根目录；从打包版 exe 写入时会额外加 `--config <exe 目录>\config.json`，让 MCP 使用桌面端正在用的模型与 API 设置（源码模式默认读项目根目录的 `config.json`）。

### stdio（推荐）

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

可选参数：`--config <config.json 路径>`。不支持 `cwd` 的客户端（如 Antigravity）去掉 `cwd`，改加 `"env": {"PYTHONPATH": "D:\\Taking courses\\UnipusAI-Helper"}`。

### Streamable HTTP（常驻 / 调试）

```powershell
.venv\Scripts\python.exe -m unipus_helper.mcp --transport streamable-http --host 127.0.0.1 --port 8765
```

- 只允许绑定本机地址（`--allow-remote` 才放行其他地址，不建议）。
- 每个请求都要带 `Authorization: Bearer <token>`。token 优先取环境变量 `UNIPUS_MCP_TOKEN`；没设置时每次启动生成新 token，写到应用数据目录的 `mcp_token.txt`（启动日志里有路径）。
- 开启了 Host / Origin 白名单（防止本机网页借浏览器调用），客户端地址写 `http://127.0.0.1:8765/mcp` 或 `http://localhost:8765/mcp`。

日志：`logs\mcp_YYYY-MM-DD_HH-MM-SS.log`（只保留最近 5 个）。MCP 不会删除桌面端的日志。

## 4. 工具一览（22 个）

| 组 | 工具 | 说明 |
| --- | --- | --- |
| 会话 | `list_accounts` `login_account` `get_session_status` `navigate_url` `close_browser` | 账号只返回打码信息；`navigate_url` 只允许 `*.unipus.cn` |
| 课程 | `list_home_courses` `open_home_course` `scan_course_tasks` `scan_homework_tasks` `read_task_score` | 扫描后每个任务有短 ID：课程 `t001…`、作业 `hw001…` |
| 托管 | `start_task_job` `get_job_status` `submit_answer` `stop_job` `open_task` | 见第 5 节 |
| 页面 | `extract_page_context` `transcribe_page_media` | 读题（旧版/新版播放器自动区分）；取音视频原文（官方字幕优先，否则本地 Whisper） |
| 视觉 | `screenshot_page` `snapshot_interactive` `click_ref` `fill_ref` `scroll_and_key` | 截图上的红色编号 = 快照里的 ref（如 `e3_12`），只在最近一次快照有效 |

内置 Prompts：`unipus_solve_unit`（托管一个单元，参数 `unit_hint`、`answer_source`）、`unipus_rescue_current_page`（接管当前卡住的页面）。

## 5. 推荐调用顺序

1. `get_session_status` → 未登录则 `list_accounts` → `login_account`（遇到人机验证码：请用户在任务栏点开课程浏览器手动完成，再调一次 `login_account`）。
2. `list_home_courses` → `open_home_course` → `scan_course_tasks`（或 `scan_homework_tasks`）。
3. 托管作答：`start_task_job(task_id, answer_source="external")`，然后循环 `get_job_status(job_id)`：
   - `running`：继续等（每次最多等 `wait_seconds` 秒，上限 40）。
   - `awaiting_answer`：立即返回，`request` 里有 `request_id`、`system`、`context`、`prompt`，题目需要看图时随附截图。按 `prompt` 里的格式要求只输出答案，调用 `submit_answer(job_id, request_id, text)`。同一任务里已经给过的上下文只给 `hash`（`content` 为 null），需要重看时 `get_job_status(job_id, full_context=true)`。这期间可以 `screenshot_page` / `snapshot_interactive` 看页面，但 `click_ref` / `fill_ref` 会返回 `busy`。
   - `done`：`result` 里有 `outcome`（done / skipped / skip_finished / not_completed / stopped，作业是 filled / skipped_no_ai / error）、`score`、`redo_unavailable` / `redo_unconfirmed` 等。
   - `stop_job(job_id)` 随时停止，等待回答的请求会立即被唤醒。
4. 低分或流程卡住时视觉救场：`open_task(task_id, redo=true)` → `extract_page_context` / `screenshot_page(annotate=true)` → `click_ref` / `fill_ref` / `scroll_and_key`。

`answer_source="local"` 用 `config.json` 里配置的模型，跟桌面端一样；没配置时返回 `no_local_model`。外部作答模式下，**视频播放中的弹题仍由本地模型回答**（外部模型往返太慢会错过弹题）；没配本地模型时弹题按关键词兜底。`use_official_api` 不传就沿用配置里的「官方答案接口」开关，传了只对这个任务临时生效，不写回 `config.json`。

## 6. 「我的作业」与安全护栏

- 作业只作答到**待提交**状态，提交必须由用户在浏览器作答页手动完成；已提交的作业返回 `homework_submitted`。
- 作业作答页上：「提 交」类按钮、图标提交按钮、确认提交弹窗里的「确 定」、点外层容器但中心压在提交按钮上，都会返回 `blocked_by_homework_guard`；按键只放行 Escape、Tab、方向键。
- 任何页面上的退出登录、注销、解绑类按钮返回 `blocked_dangerous_action`。
- 返回值里的密码、API Key、token、Cookie 都会打码。

## 7. 常见错误码

| error_code | 含义与处理 |
| --- | --- |
| `desktop_running` | 桌面端（或另一个 MCP）占着浏览器：先关掉它 |
| `not_logged_in` / `browser_unavailable` | 先 `login_account`；浏览器异常时 `close_browser` 后重新登录 |
| `busy` | 有任务在跑：`get_job_status` 等它，或 `stop_job` |
| `unknown_task` / `unknown_job` | 先扫描任务；MCP 重启后旧任务和 job 不保留 |
| `stale_ref` / `bad_ref` | 页面变了或快照过期：重新 `snapshot_interactive` |
| `stale_request` | 这个 `request_id` 已回答/已超时/任务已停：重新 `get_job_status` |
| `no_local_model` | `config.json` 没配模型：用 `answer_source="external"` |
| `homework_submitted` | 作业已提交，不能再作答 |
| `blocked_by_homework_guard` / `blocked_dangerous_action` | 护栏拦截，请用户手动操作 |
| `browser_aborted` | 托管途中浏览器连接异常：看 `get_session_status`，必要时重新登录 |
| `no_media` / `no_media_url` / `transcribe_failed` | 当前页没有音视频、地址还没加载（先播放一下）或本地转写失败 |
| `internal_error` | 未预期的异常：看 `recent_logs` 和 `logs\mcp_*.log` |

## 8. 隐私说明

外部作答、截图和读题时，**页面截图、页面原文和题目消息会发送到你的 AI 客户端背后的模型服务商**（Gemini、Claude 等），其中可能包含姓名、学号、班级等信息。账号密码与 API Key 不会发出。介意的话请用 `answer_source="local"`，并少用截图类工具。
