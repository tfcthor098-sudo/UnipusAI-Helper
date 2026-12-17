"""MCP 工具层的硬安全护栏（纯函数，不依赖浏览器，便于离线单测）。

1a：域名白名单、页面类型识别、「我的作业」作答页判定、返回值脱敏。
1b：点击/按键拦截——全局禁止退出登录类按钮；作业作答页禁止提交按钮、确认提交弹窗的「确定」和 Enter/Space。
平台按钮文字常带空格（「提 交」「确 定」），所有文字比较前先去掉全部空白。
"""
import re
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlsplit

from unipus_helper.mcp.results import McpToolError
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


# ---- 1b：点击 / 按键护栏 ---------------------------------------------------------
_SPACES = re.compile(r'\s+')
DANGEROUS_SUBSTRINGS = ('退出登录', '注销', '删除账号', '解绑', '登出')
DANGEROUS_EXACT = frozenset({'退出', '退出账号'})
DANGEROUS_CLASS = re.compile(r'log-?out|sign-?out', re.IGNORECASE)
HOMEWORK_SUBMIT = re.compile(r'^(?:提交|交卷|确认提交|确定提交|提交作业|继续提交|提交答案|我要交卷)$')
DIALOG_CONFIRM_TEXTS = frozenset({'确定', '确认', '确认提交', '确定提交', '提交', '继续提交'})
SUBMIT_CLASS = re.compile(r'submit', re.IGNORECASE)


def squash(text) -> str:
    """去掉全部空白：「提 交」→「提交」。"""
    return _SPACES.sub('', str(text or ''))


def _labels(info: Dict[str, Any]) -> Iterable[str]:
    for key in ('texts', 'aria_labels', 'titles'):
        for value in info.get(key) or ():
            value = squash(value)
            if value:
                yield value


def _attr_values(info: Dict[str, Any]) -> Iterable[str]:
    for key in ('classes', 'ids'):
        for value in info.get(key) or ():
            if value:
                yield str(value)


def _dialog_wants_submit(dialog_text: str) -> bool:
    """确认弹窗里的「确定」是否会触发提交：confirm / 未答完仍提交，或正文提到提交、交卷（成功/被拒提示除外）。"""
    from unipus_helper.homework import classify_dialog
    kind = classify_dialog(dialog_text)
    if kind in ('confirm', 'unanswered'):
        return True
    return kind not in ('success', 'blocked') and bool(re.search('提交|交卷', squash(dialog_text)))


def check_click_allowed(info: Dict[str, Any]) -> None:
    """点击前护栏。info 由浏览器采集：url（顶层地址）、texts/aria_labels/titles/classes/ids（元素及其按钮祖先）、
    in_dialog、dialog_text、is_ok_button。被拒时抛 McpToolError。"""
    labels = list(_labels(info))
    attrs = list(_attr_values(info))
    for label in labels:
        if label in DANGEROUS_EXACT or any(word in label for word in DANGEROUS_SUBSTRINGS):
            raise McpToolError('blocked_dangerous_action', f'拒绝点击「{label[:30]}」：可能退出登录或改动账号。',
                               hint='这类操作请用户手动完成。')
    if any(DANGEROUS_CLASS.search(value) for value in attrs):
        raise McpToolError('blocked_dangerous_action', '拒绝点击疑似退出登录的按钮。', hint='这类操作请用户手动完成。')
    if not is_homework_answer_page(info.get('url')):
        return
    hint = '「我的作业」只能由用户手动提交；可以继续作答，或点「取消/返回作答」。'
    for label in labels:
        if HOMEWORK_SUBMIT.match(label):
            raise McpToolError('blocked_by_homework_guard', f'作业作答页禁止点击「{label}」。', hint=hint)
    if info.get('in_dialog') and _dialog_wants_submit(info.get('dialog_text') or ''):
        if info.get('is_ok_button') or any(label in DIALOG_CONFIRM_TEXTS for label in labels):
            raise McpToolError('blocked_by_homework_guard', '作业作答页禁止确认提交弹窗。', hint=hint)
    if any(SUBMIT_CLASS.search(value) for value in attrs):
        raise McpToolError('blocked_by_homework_guard', '作业作答页禁止点击提交类按钮（class/id 含 submit）。', hint=hint)


KEY_ALIASES = {
    'enter': 'Enter', 'return': 'Enter', 'escape': 'Escape', 'esc': 'Escape', 'tab': 'Tab',
    'space': 'Space', ' ': 'Space', 'spacebar': 'Space',
    'arrowup': 'ArrowUp', 'up': 'ArrowUp', 'arrowdown': 'ArrowDown', 'down': 'ArrowDown',
    'arrowleft': 'ArrowLeft', 'left': 'ArrowLeft', 'arrowright': 'ArrowRight', 'right': 'ArrowRight',
    'pageup': 'PageUp', 'pagedown': 'PageDown', 'home': 'Home', 'end': 'End',
}
HOMEWORK_KEYS = frozenset({'Escape', 'Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'})


def normalize_key(key) -> Optional[str]:
    raw = str(key or '')
    return KEY_ALIASES.get(raw if raw == ' ' else raw.strip().lower().replace('_', '').replace('-', ''))


def check_key_allowed(url, key) -> str:
    """按键护栏，返回规范键名。作业作答页只放行 Escape、Tab、方向键（Enter/Space 可能触发已聚焦的提交按钮）。"""
    name = normalize_key(key)
    if name is None:
        raise McpToolError('bad_key', f'不支持的按键：{str(key)[:20]!r}。',
                           hint='可用：' + '、'.join(sorted(set(KEY_ALIASES.values()))))
    if is_homework_answer_page(url) and name not in HOMEWORK_KEYS:
        raise McpToolError('blocked_by_homework_guard', f'作业作答页禁止按 {name}。',
                           hint='作业页只放行 Escape、Tab 和方向键；提交请用户手动完成。')
    return name
