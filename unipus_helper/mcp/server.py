"""薄协议适配层：用官方 MCP Python SDK（2.x 的 MCPServer）注册工具，负责 stdio / Streamable HTTP 运行。

工具实现都在 tools_session.py / dom_snapshot.py / dom_actions.py（纯 Python）；这里只做参数声明、标注、错误兜底与内容转换。
"""
import hmac
import io
import json
import os
import secrets
from typing import Any, Callable, Dict, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.utilities.types import Image
from mcp_types import ToolAnnotations

from unipus_helper.mcp import dom_actions, dom_snapshot, tools_session
from unipus_helper.mcp.results import error_result
from unipus_helper.mcp.session import McpSessionManager

SERVER_NAME = 'unipus-helper'
INSTRUCTIONS = """UnipusAI-Helper：操作 PC 网页版 U 校园的课程浏览器。
推荐顺序：get_session_status →（未登录）list_accounts → login_account → list_home_courses → open_home_course
→ scan_course_tasks / scan_homework_tasks → read_task_score；看不懂页面时用 screenshot_page(annotate=True) 与 snapshot_interactive，
再用 click_ref / fill_ref / scroll_and_key 按 ref 操作（ref 只在最近一次快照有效）。
带 wait_seconds 的工具最多同步等待这么久，没做完会返回 job_id，用 get_job_status 继续等、stop_job 停止。
同一时间只能有一个进程使用课程浏览器：桌面端开着时 login_account 会返回 desktop_running。
「我的作业」的提交只能由用户手动完成：作业作答页的提交按钮、确认提交弹窗和 Enter 都会被拦截。"""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
OPERATES = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

TOOL_NAMES_1A = (
    'list_accounts', 'login_account', 'get_session_status', 'navigate_url', 'close_browser',
    'list_home_courses', 'open_home_course', 'scan_course_tasks', 'scan_homework_tasks', 'read_task_score',
    'get_job_status', 'stop_job', 'screenshot_page', 'snapshot_interactive',
)
TOOL_NAMES_1B = ('click_ref', 'fill_ref', 'scroll_and_key')
TOOL_NAMES = TOOL_NAMES_1A + TOOL_NAMES_1B


def _safe(fn: Callable[..., Dict[str, Any]], *args, **kwargs) -> Dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        return error_result(exc)


def create_server(session: Optional[McpSessionManager] = None) -> MCPServer:
    session = session or McpSessionManager()
    server = MCPServer(SERVER_NAME, instructions=INSTRUCTIONS)
    server.unipus_session = session
    tool = _tool_factory(server)
    for register in (_register_session_tools, _register_catalog_tools, _register_job_tools,
                     _register_vision_tools, _register_action_tools):
        register(tool, session)
    return server


def _tool_factory(server: MCPServer):
    def tool(annotations: ToolAnnotations):
        return server.tool(annotations=annotations, structured_output=False)
    return tool


def _register_session_tools(tool, session: McpSessionManager) -> None:
    """A 组：会话、账号与导航。"""
    @tool(READ_ONLY)
    def list_accounts() -> dict:
        """列出软件里保存的 U校园 账号（只含 ID、备注、打码账号和上次登录时间，不含密码）。"""
        return _safe(tools_session.list_accounts, session)

    @tool(ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True))
    def login_account(account_id: str = '', headless: bool = False, wait_seconds: float = 25) -> dict:
        """启动课程浏览器并登录指定账号（只保存了一个账号时可不传 account_id）。优先复用保存的登录会话。
        桌面端正在运行时返回 desktop_running。遇到人机验证码时需要用户在任务栏点开浏览器手动完成。"""
        return _safe(tools_session.login_account, session, account_id, headless, wait_seconds)

    @tool(READ_ONLY)
    def get_session_status() -> dict:
        """查看登录状态、当前页面 URL 与类型（home/directory/explorationpc/ipublish/homework/sso…）、正在运行的任务和最近日志。"""
        return _safe(tools_session.get_session_status, session)

    @tool(OPERATES)
    def navigate_url(url: str) -> dict:
        """在课程浏览器中打开地址；只允许 unipus.cn 及其子域。例如首页 https://ucloud.unipus.cn/home。"""
        return _safe(tools_session.navigate_url, session, url)

    @tool(DESTRUCTIVE)
    def close_browser() -> dict:
        """停止正在运行的任务、关闭课程浏览器并释放浏览器互斥锁（之后桌面端才能使用浏览器）。"""
        return _safe(tools_session.close_browser, session)



def _register_catalog_tools(tool, session: McpSessionManager) -> None:
    """B 组：课程目录、作业与查分。"""
    @tool(OPERATES)
    def list_home_courses() -> dict:
        """读取首页「在学教程」课程卡片（不在首页会先跳回首页），返回课程名、序号与学习进度。"""
        return _safe(tools_session.list_home_courses, session)

    @tool(OPERATES)
    def open_home_course(name: str = '', course_index: int = -1) -> dict:
        """点击首页课程卡片进入课程目录；按课程名（可部分匹配，须唯一）或 list_home_courses 返回的序号指定。"""
        return _safe(tools_session.open_home_course, session, name, course_index)

    @tool(OPERATES)
    def scan_course_tasks(current_unit_only: bool = False, unit_filter: str = '', only_unfinished: bool = False,
                          wait_seconds: float = 25) -> dict:
        """扫描当前课程目录的任务（会切换单元标签），每个任务分配短 ID（t001…）。
        unit_filter / only_unfinished 只过滤返回列表，全部任务仍会缓存。需要先进入课程目录或播放器页。"""
        return _safe(tools_session.scan_course_tasks, session, current_unit_only, unit_filter, only_unfinished,
                     wait_seconds)

    @tool(OPERATES)
    def scan_homework_tasks(include_submitted: bool = False, wait_seconds: float = 25) -> dict:
        """扫描「我的作业」，默认只返回待作答的作业，分配短 ID（hw001…）。作业只能由用户手动提交。"""
        return _safe(tools_session.scan_homework_tasks, session, include_submitted, wait_seconds)

    @tool(OPERATES)
    def read_task_score(task_id: str = '', wait_seconds: float = 25) -> dict:
        """只读查分，不作答也不提交。不传 task_id 读当前页面分数；传课程任务 ID 会打开该任务页读取分数。"""
        return _safe(tools_session.read_task_score, session, task_id, wait_seconds)



def _register_job_tools(tool, session: McpSessionManager) -> None:
    """长耗时任务（job）。"""
    @tool(READ_ONLY)
    def get_job_status(job_id: str, wait_seconds: float = 25) -> dict:
        """等待并查看长耗时任务（最多等 wait_seconds 秒，上限 40）：state 为 running/done/failed/stopped，完成时带 result。"""
        return _safe(tools_session.get_job_status, session, job_id, wait_seconds)

    @tool(OPERATES)
    def stop_job(job_id: str) -> dict:
        """请求停止长耗时任务（不排队，立即置位停止标记），最多等 5 秒报告是否已停下。"""
        return _safe(tools_session.stop_job, session, job_id)



def _register_vision_tools(tool, session: McpSessionManager) -> None:
    """D 组：视觉兜底（只读部分）。"""
    @tool(READ_ONLY)
    def screenshot_page(frame: str = 'auto', annotate: bool = True, full_page: bool = False, quality: int = 80):
        """截取课程浏览器当前页面（JPEG，宽度 ≤ 1440px）。annotate=True 时在可交互元素上画编号角标
        （与 snapshot_interactive 的 ref 一致），截完立即清除。frame：auto/top/publish（新版播放器 iframe）。"""
        result = _safe(dom_snapshot.screenshot_page, session, frame, annotate, full_page, quality)
        if 'image' not in result:
            return result
        return [json.dumps(result['meta'], ensure_ascii=False), Image(data=result['image'], format='jpeg')]

    @tool(READ_ONLY)
    def snapshot_interactive(frame: str = 'auto', max_elements: int = 120) -> dict:
        """列出当前页面可见的可交互元素（按钮、选项、输入框、下拉、标签页、播放键…），编号 e{epoch}_{n}，
        附页面开头/结尾文字摘录。ref 只在本次快照有效。"""
        return _safe(dom_snapshot.snapshot_interactive, session, frame, max_elements)


def _register_action_tools(tool, session: McpSessionManager) -> None:
    """D 组：按快照 ref 交互（1b）。作业作答页的提交、确认弹窗与 Enter/Space 由 guards 拦截。"""
    @tool(OPERATES)
    def click_ref(ref: str, frame: str = 'auto', expect_change: bool = False) -> dict:
        """点击 snapshot_interactive / screenshot_page(annotate=True) 给出的元素 ref（如 e3_12）。
        返回点击后的选中态、地址/弹窗/新窗口变化（changed 列表）。expect_change=True 时没观察到变化会附 warning。
        作业作答页的提交按钮与确认提交弹窗、任何页面的退出登录按钮会被拒绝（blocked_*）。ref 过期返回 stale_ref。"""
        return _safe(dom_actions.click_ref, session, ref, frame, expect_change)

    @tool(OPERATES)
    def fill_ref(ref: str, text: str, clear: bool = True, frame: str = 'auto') -> dict:
        """向文本框 / 多行文本框 / contenteditable 写入文字（兼容 React 受控输入），回读 actual_value 与 matched。
        clear=False 时追加到原内容后。不会发送 Enter；单选/复选请用 click_ref，密码框不允许填写。"""
        return _safe(dom_actions.fill_ref, session, ref, text, clear, frame)

    @tool(OPERATES)
    def scroll_and_key(action: str, amount: int = 500, key: str = '', frame: str = 'auto') -> dict:
        """滚动或按键。action：scroll_down / scroll_up（amount 像素）/ scroll_top / scroll_bottom / press_key。
        press_key 的 key 可用 Enter、Escape、Tab、Space、方向键、PageUp/PageDown、Home/End；作业作答页只放行
        Escape、Tab 和方向键。返回滚动位置与百分比（窗口滚不动时自动找页面里的滚动容器）。"""
        return _safe(dom_actions.scroll_and_key, session, action, amount, key, frame)




# ---- 运行 ---------------------------------------------------------------------
def run_stdio(server: MCPServer, wire) -> None:
    import anyio
    from mcp.server.stdio import stdio_server

    async def serve():
        stdin = anyio.wrap_file(io.TextIOWrapper(os.fdopen(wire.stdin_fd, 'rb', closefd=False),
                                                 encoding='utf-8', errors='replace'))
        stdout = anyio.wrap_file(io.TextIOWrapper(os.fdopen(wire.stdout_fd, 'wb', closefd=False),
                                                  encoding='utf-8', newline='\n'))
        lowlevel = server._lowlevel_server
        async with stdio_server(stdin, stdout) as (read_stream, write_stream):
            await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())

    anyio.run(serve)


class BearerAuthApp:
    """Streamable HTTP 只接受带正确 Bearer token 的请求；lifespan 等非 HTTP 事件原样放行。"""

    def __init__(self, app, token: str):
        self.app = app
        self.expected = f'Bearer {token}'.encode('latin-1')

    async def __call__(self, scope, receive, send):
        if scope.get('type') == 'http':
            headers = dict(scope.get('headers') or [])
            if not hmac.compare_digest(headers.get(b'authorization', b''), self.expected):
                await send({'type': 'http.response.start', 'status': 401,
                            'headers': [(b'content-type', b'application/json'), (b'www-authenticate', b'Bearer')]})
                await send({'type': 'http.response.body', 'body': b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)


def http_token() -> str:
    """优先用环境变量 UNIPUS_MCP_TOKEN；否则每次启动生成新 token 并写到应用数据目录的 mcp_token.txt。"""
    token = os.environ.get('UNIPUS_MCP_TOKEN', '').strip()
    if token:
        return token
    from unipus_helper.paths import app_data_dir
    token = secrets.token_urlsafe(24)
    path = app_data_dir('mcp_token.txt')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + '\n', encoding='utf-8', newline='\n')
    return token


def build_http_app(server: MCPServer, host: str, port: int, token: str):
    from mcp.server.transport_security import TransportSecuritySettings
    hosts = [f'127.0.0.1:{port}', f'localhost:{port}', f'{host}:{port}']
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=sorted(set(hosts)),
        allowed_origins=sorted({f'http://{item}' for item in hosts}))
    return BearerAuthApp(server.streamable_http_app(transport_security=security, host=host), token)


def run_http(server: MCPServer, host: str, port: int, token: str) -> None:
    import uvicorn
    uvicorn.run(build_http_app(server, host, port, token), host=host, port=port, log_level='warning')
