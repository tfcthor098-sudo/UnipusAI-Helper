"""MCP 工具层的硬安全护栏（纯函数，不依赖浏览器，便于离线单测）。

1a：域名白名单、页面类型识别、「我的作业」作答页判定、返回值脱敏。
1b 再补：点击/按键/确认弹窗拦截（作业页禁止提交）。
"""
from typing import Any
from urllib.parse import urlsplit

from unipus_helper.mcp.stdio_guard import redact

ALLOWED_SCHEMES = ('http', 'https')
ALLOWED_ROOT = 'unipus.cn'
HOMEWORK_ANSWER_PATH = '/app/homework/my-homework/do/'

SENSITIVE_KEYS = frozenset({
    'password', 'passwd', 'pwd', 'api_key', 'apikey', 'authorization', 'token', 'token_full',
    'access_token', 'jwt', 'cookie', 'cookies',
})


def _hostname(url) -> str:
    try:
        return (urlsplit(str(url or '').strip()).hostname or '').lower()
    except ValueError:
        return ''


def is_allowed_unipus_url(url) -> bool:
    """只允许 http(s) 且主机是 unipus.cn 或其子域；拒绝 javascript:、file:、仿冒域名。"""
    try:
        parts = urlsplit(str(url or '').strip())
    except ValueError:
        return False
    if parts.scheme.lower() not in ALLOWED_SCHEMES or parts.username or parts.password:
        return False
    host = (parts.hostname or '').lower()
    return host == ALLOWED_ROOT or host.endswith('.' + ALLOWED_ROOT)


def is_homework_answer_page(url) -> bool:
    """「我的作业」作答页：这里的任何提交都必须由用户手动完成。"""
    try:
        parts = urlsplit(str(url or ''))
    except ValueError:
        return False
    return (parts.hostname or '').lower() == 'ucloud.unipus.cn' and parts.path.startswith(HOMEWORK_ANSWER_PATH)


def classify_page(url) -> str:
    """按 URL 粗分页面类型：home / course_list / directory / explorationpc / ipublish / homework / homework_list / sso / other。"""
    text = str(url or '')
    host = _hostname(text)
    try:
        path = urlsplit(text).path
    except ValueError:
        path = ''
    if not host:
        return 'blank'
    if not (host == ALLOWED_ROOT or host.endswith('.' + ALLOWED_ROOT)):
        return 'other'
    if host.startswith('sso.') or '/sso/' in path:
        return 'sso'
    if is_homework_answer_page(text):
        return 'homework'
    if path.startswith('/app/homework'):
        return 'homework_list'
    if host == 'ucloud.unipus.cn' and path.rstrip('/') in ('/home', ''):
        return 'home'
    if path.startswith('/app/cmgt/resource-detail/'):
        return 'directory'
    if path.startswith('/app/cmgt/my-course'):
        return 'course_list'
    if 'publishpc_default' in text:
        return 'ipublish'
    if '/_explorationpc_default/' in text:
        return 'explorationpc'
    return 'other'


def redact_value(value: Any) -> Any:
    """递归脱敏：敏感键整项打码，字符串走 stdio_guard.redact。"""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in SENSITIVE_KEYS:
                cleaned[key] = '***' if item else item
            else:
                cleaned[key] = redact_value(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact(value)
    return value
