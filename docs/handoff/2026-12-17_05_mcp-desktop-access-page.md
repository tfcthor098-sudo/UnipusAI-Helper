# 2026-12-17 05：桌面端「MCP 接入」页（Antigravity CLI 一键写入配置）

## 1. 背景

MCP Server 一期（1a/1b/1c）只能从源码运行，桌面端里没有任何入口，用户在软件里找不到 MCP 功能。用户要求加一个「MCP 接入」界面，可以选择接入哪个客户端，目前只支持 Antigravity CLI（`agy`）。

## 2. 关键事实（已在本机核实）

- Antigravity CLI 装在 `%LOCALAPPDATA%\agy\bin\agy.exe`，数据目录 `~/.gemini/antigravity-cli/`。
- 它自带的文档 `~/.gemini/antigravity-cli/builtin/skills/agy-customizations/docs/mcp_servers.md` 写明：全局 MCP 配置是 **`~/.gemini/config/mcp_config.json`**（`mcpServers` 映射；stdio 只有 `command` / `args` / `env`，**没有 `cwd`**；HTTP 用 `url`）。本机这个文件存在但是 0 字节。
- 没有 `cwd`，`python -m unipus_helper.mcp` 要靠 `env.PYTHONPATH=<项目根>` 才能找到包。实测：用生成的条目、以临时目录为工作目录启动，`initialize` + `tools/list` 返回 `unipus-helper`、22 个工具、正常退出。
- 打包版 exe 的 `config.json` 在 `dist\UnipusAI-Helper-Redo-FastStartup\`（当前有效配置），项目根的 `config.json` 是 12-02 的旧文件；MCP 默认读项目根的，所以从 exe 写入时追加 `--config <exe 目录>\config.json`。账号库在 `%LOCALAPPDATA%`，两边本来就共用。

## 3. 改动

| 文件 | 内容 |
| --- | --- |
| `unipus_helper/mcp_clients.py`（新，278 行） | 不依赖 Qt、不导入 `unipus_helper.mcp`。`CLIENTS`（`ClientSpec`：`config_path` / `detect` / `restart_hint`，目前只有 `antigravity-cli`）；`find_source_root`（源码模式=包上级；打包版从 exe 目录往上最多 4 级找 `unipus_helper/mcp/__main__.py`）、`find_python`（优先 `.venv\Scripts\python.exe`，源码模式退回当前解释器，`pythonw.exe` 换 `python.exe`）、`mcp_installed`（看 venv `site-packages/mcp`，不起子进程）、`desktop_config_path`、`build_entry`；`read_config`（不存在/空白当 `{}`，JSON 损坏、顶层非对象、`mcpServers` 非对象抛 `McpConfigError`，绝不覆盖）、`install_entry` / `remove_entry`（条目相同不重写；先备份 `*.bak-时间` 最多 5 份；`tmp` + `os.replace`、LF）；`inspect`（界面全部状态：`state` 为 `absent` / `ok` / `stale` / `error`）、`apply`（失败返回 `{'ok': False, 'message'}` 不抛） |
| `unipus_helper/mcp_panel.py`（新） | `McpPanelBridge(QObject)`：`clients` / `clientId` / `status`（首次读取时才检测）/ `message` / `messageOk`；槽 `refresh` / `chooseClient` / `install` / `remove` / `copyText` / `openConfigFolder` |
| `unipus_helper/native_ui.py` | `NativeBridge` 新增 `mcp_panel` 与 `mcp` 属性（+6 行，1161/1192）。挂在 `workbench.mcp` 上而不是新开 context property，现有 QML 测试无需改 |
| `unipus_helper/qml/McpPanel.qml`（新） | 客户端下拉、重新检测、状态徽章、客户端程序 / MCP 依赖 / Python / 项目源码 / 配置文件 / 软件配置、问题与 pip 安装命令（可复制）、写入/更新配置、移除接入、复制配置片段、打开配置文件夹、配置预览、使用说明（先完全退出桌面端、作业只作答不提交） |
| `unipus_helper/qml/Main.qml` | 导航新增「MCP 接入」（`currentPage === 4`，`objectName: mcpPage`），页标题与副标题 |
| `unipus_helper/qml/icons/plug.svg` / `plug-light.svg`（新） | 导航图标 |
| `docs/MCP_GUIDE.md`、`docs/CODEBASE_GUIDE.md` | 一键接入说明、无 `cwd` 客户端用 `PYTHONPATH`；模块索引 |

## 4. 测试

- `tests/test_mcp_clients.py`（新，15 项）：源码根/打包版向上查找、venv 解释器、依赖检测、条目不含 `cwd` 且带 `PYTHONPATH`/`--config`；空/空白文件、保留其他服务与顶层键并备份、相同条目不重写不备份、3 种损坏 JSON 原样不动、只删自己、备份上限；`inspect` 的 absent→ok→stale→absent、损坏时 `error` 且禁写、未知客户端/操作软失败。
- `tests/test_mcp_panel_qml.py`（新，3 项，离屏 QML）：点导航进入第 4 页，点「写入配置」「移除接入」真实改动临时配置文件且状态徽章随之变化、其他服务保留；复制配置片段到剪贴板；损坏配置显示错误并禁用写入、文件不变。
- 手工：用 Windows 平台渲染截图检查外观（`_debug/mcp_panel.png`，未提交）；按生成条目从临时目录启动 MCP 完成握手（见第 2 节）。
- 全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置 `UNIPUS_TEST_CHROMEDRIVER`）**1020 项通过**（原 1002 + 新增 18，含代码体量预算）。

## 5. 未验证 / 待用户实测

- **没有替用户点「写入配置」**：本机 `~/.gemini/config/mcp_config.json` 仍为空，等用户在界面里操作。
- `agy` 是否在启动时读取这个文件并连上 `unipus-helper`（本机 agy 日志里有「You are not logged into Antigravity」，需先 `agy login`）：重启 agy 后让它列出 unipus-helper 的工具，应看到 22 个。
- 打包版 exe 内的「MCP 接入」页：应显示项目源码 `D:\Taking courses\UnipusAI-Helper`、Python 为 `.venv\Scripts\python.exe`、软件配置为 `dist\…\config.json`；写入的 `args` 末尾应有 `--config`。
- 只支持 Antigravity CLI；Antigravity IDE、Gemini CLI、Claude Desktop 等以后在 `CLIENTS` 里加一项（注意各自是否支持 `cwd`）。
