"""MCP 工具统一的错误类型与返回格式：错误一律返回结构化 JSON，不把裸堆栈交给外部模型。"""
from typing import Any, Dict


class McpToolError(Exception):
    """工具层可预期的失败：带稳定的 error_code，外部模型据此决定下一步。"""

    def __init__(self, code: str, message: str, hint: str = '', **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.extra = extra

    def to_dict(self) -> Dict[str, Any]:
        result = {'ok': False, 'error_code': self.code, 'message': self.message}
        if self.hint:
            result['hint'] = self.hint
        result.update(self.extra)
        return result


def error_result(exc: BaseException) -> Dict[str, Any]:
    if isinstance(exc, McpToolError):
        return exc.to_dict()
    from unipus_helper.mcp.stdio_guard import redact
    return {'ok': False, 'error_code': 'internal_error',
            'message': redact(f'{type(exc).__name__}: {exc}')[:400],
            'hint': '可调用 get_session_status 查看最近日志；浏览器异常时可 close_browser 后重新 login_account。'}
