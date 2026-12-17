"""桌面端「MCP 接入」页的逻辑：定位源码与解释器、生成配置、写入/移除外部 AI 客户端的 mcpServers。

不依赖 Qt，也不导入 unipus_helper.mcp（MCP 不进打包版 exe，这里只负责写配置）。
目前只支持 Antigravity CLI（agy）；新增客户端时在 CLIENTS 里加一项即可。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from unipus_helper.paths import IS_FROZEN, PACKAGE_ROOT, PROJECT_ROOT

SERVER_NAME = 'unipus-helper'
MODULE_ARGS = ['-m', 'unipus_helper.mcp', '--transport', 'stdio']
SOURCE_MARKER = Path('unipus_helper') / 'mcp' / '__main__.py'
VENV_PYTHON = Path('.venv') / 'Scripts' / 'python.exe'
SEARCH_DEPTH = 4
BACKUP_KEEP = 5


class McpConfigError(Exception):
    """配置文件无法安全读写（JSON 损坏、结构不对、写入失败）。"""


@dataclass(frozen=True)
class ClientSpec:
    id: str
    label: str
    config_path: Callable[[], Path]
    detect: Callable[[], Optional[str]]
    restart_hint: str


def _home() -> Path:
    return Path(os.environ.get('USERPROFILE') or Path.home())


def _antigravity_cli_path() -> Path:
    return _home() / '.gemini' / 'config' / 'mcp_config.json'


def _detect_antigravity_cli() -> Optional[str]:
    found = shutil.which('agy')
    if found:
        return found
    local = os.environ.get('LOCALAPPDATA')
    if local:
        candidate = Path(local) / 'agy' / 'bin' / 'agy.exe'
        if candidate.is_file():
            return str(candidate)
    return None


CLIENTS: Dict[str, ClientSpec] = {
    'antigravity-cli': ClientSpec(
        id='antigravity-cli',
        label='Antigravity CLI（agy）',
        config_path=_antigravity_cli_path,
        detect=_detect_antigravity_cli,
        restart_hint='已打开的 agy 需要退出后重新启动，再让它「列出 unipus-helper 的工具」确认已连接。',
    ),
}


def client_options() -> List[Dict[str, str]]:
    return [{'value': spec.id, 'label': spec.label} for spec in CLIENTS.values()]


def get_client(client_id: str) -> ClientSpec:
    spec = CLIENTS.get(str(client_id or ''))
    if spec is None:
        raise McpConfigError(f'不支持的客户端：{client_id}')
    return spec


# ---- 源码与解释器 ----

def find_source_root(start: Optional[Path] = None) -> Optional[Path]:
    """源码模式就是包的上一级；打包版从 exe 所在目录往上找含 unipus_helper/mcp 的项目目录。"""
    if start is None and not IS_FROZEN:
        return PACKAGE_ROOT.parent
    current = Path(start or PROJECT_ROOT).resolve()
    for _ in range(SEARCH_DEPTH + 1):
        if (current / SOURCE_MARKER).is_file():
            return current
        if current.parent == current:
            break
        current = current.parent
    return None


def find_python(root: Optional[Path], frozen: bool = IS_FROZEN) -> Optional[Path]:
    """优先项目 .venv；源码模式退回当前解释器（pythonw.exe 换成同目录的 python.exe）。"""
    if root is not None and (root / VENV_PYTHON).is_file():
        return root / VENV_PYTHON
    if frozen:
        return None
    current = Path(sys.executable)
    if current.name.lower() == 'pythonw.exe' and (current.parent / 'python.exe').is_file():
        return current.parent / 'python.exe'
    return current


def mcp_installed(python: Optional[Path], frozen: bool = IS_FROZEN) -> bool:
    """不启动子进程：venv 看 site-packages；源码模式下当前解释器直接查 find_spec。"""
    if python is None:
        return False
    site = python.parent.parent / 'Lib' / 'site-packages' / 'mcp' / '__init__.py'
    if site.is_file():
        return True
    if not frozen and Path(sys.executable).parent == python.parent:
        return importlib.util.find_spec('mcp') is not None
    return False


def desktop_config_path(frozen: bool = IS_FROZEN) -> Optional[Path]:
    """打包版的 config.json 在 exe 目录，源码模式的 MCP 默认读项目根目录的，需要显式传 --config。"""
    if not frozen:
        return None
    path = PROJECT_ROOT / 'config.json'
    return path if path.is_file() else None


def build_entry(python: Path, root: Path, config: Optional[Path] = None) -> Dict[str, object]:
    args = list(MODULE_ARGS)
    if config is not None:
        args += ['--config', str(config)]
    return {
        'command': str(python),
        'args': args,
        'env': {'PYTHONPATH': str(root), 'PYTHONIOENCODING': 'utf-8'},
    }


# ---- 读写配置文件 ----

def read_config(path: Path) -> Dict[str, object]:
    """不存在或为空当作 {}；JSON 损坏或结构不对抛 McpConfigError，绝不覆盖。"""
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding='utf-8-sig')
    except OSError as exc:
        raise McpConfigError(f'读取 {path} 失败：{exc}') from exc
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise McpConfigError(f'{path} 不是有效的 JSON（{exc}），为避免覆盖已有内容，请先手动修复。') from exc
    if not isinstance(data, dict):
        raise McpConfigError(f'{path} 顶层不是对象，请先手动修复。')
    servers = data.get('mcpServers')
    if servers is not None and not isinstance(servers, dict):
        raise McpConfigError(f'{path} 里的 mcpServers 不是对象，请先手动修复。')
    return data


def _backup(path: Path) -> Optional[Path]:
    if not path.is_file() or not path.read_bytes().strip():
        return None
    target = path.with_name(f'{path.name}.bak-{time.strftime("%Y%m%d-%H%M%S")}')
    shutil.copy2(path, target)
    olds = sorted(path.parent.glob(f'{path.name}.bak-*'))
    for old in olds[:-BACKUP_KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def _write(path: Path, data: Dict[str, object]) -> Optional[Path]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = _backup(path)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        os.replace(tmp, path)
    except OSError as exc:
        raise McpConfigError(f'写入 {path} 失败：{exc}') from exc
    return backup


def install_entry(path: Path, entry: Dict[str, object]) -> Dict[str, object]:
    data = read_config(path)
    servers = dict(data.get('mcpServers') or {})
    if servers.get(SERVER_NAME) == entry:
        return {'changed': False, 'backup': ''}
    servers[SERVER_NAME] = entry
    data['mcpServers'] = servers
    backup = _write(path, data)
    return {'changed': True, 'backup': str(backup) if backup else ''}


def remove_entry(path: Path) -> Dict[str, object]:
    data = read_config(path)
    servers = dict(data.get('mcpServers') or {})
    if SERVER_NAME not in servers:
        return {'changed': False, 'backup': ''}
    del servers[SERVER_NAME]
    data['mcpServers'] = servers
    backup = _write(path, data)
    return {'changed': True, 'backup': str(backup) if backup else ''}


def snippet(entry: Dict[str, object]) -> str:
    return json.dumps({'mcpServers': {SERVER_NAME: entry}}, ensure_ascii=False, indent=2)


# ---- 汇总给界面 ----

def inspect(client_id: str) -> Dict[str, object]:
    """界面需要的全部状态；只读，不写任何文件。"""
    spec = get_client(client_id)
    path = spec.config_path()
    root = find_source_root()
    python = find_python(root)
    installed = mcp_installed(python)
    entry = build_entry(python, root, desktop_config_path()) if (root and python) else None
    current, config_error, others = None, '', 0
    try:
        servers = read_config(path).get('mcpServers') or {}
        current = servers.get(SERVER_NAME)
        others = len([name for name in servers if name != SERVER_NAME])
    except McpConfigError as exc:
        config_error = str(exc)
    state = 'error' if config_error else 'absent' if current is None else 'ok' if current == entry else 'stale'
    problems = []
    if root is None:
        problems.append('没有找到项目源码（需要 unipus_helper/mcp），MCP 只能从源码目录运行。')
    elif python is None:
        problems.append(f'没有找到 {root / VENV_PYTHON}，请先在项目目录创建虚拟环境。')
    elif not installed:
        problems.append('MCP 依赖未安装。')
    return {
        'clientId': spec.id, 'clientLabel': spec.label,
        'clientPath': spec.detect() or '', 'restartHint': spec.restart_hint,
        'configPath': str(path), 'configExists': path.is_file(), 'configError': config_error,
        'otherServers': others, 'state': state,
        'sourceRoot': str(root or ''), 'python': str(python or ''), 'mcpInstalled': installed,
        'installCommand': f'"{python}" -m pip install -r "{root / "requirements-mcp.txt"}"' if (root and python) else '',
        'desktopConfig': str(desktop_config_path() or ''),
        'canInstall': entry is not None and not config_error,
        'snippet': snippet(entry) if entry else '',
        'problems': problems,
    }


def apply(client_id: str, action: str) -> Dict[str, object]:
    """action 为 install / remove；返回 {'ok', 'message'}，失败不抛异常。"""
    try:
        spec = get_client(client_id)
        path = spec.config_path()
        if action == 'remove':
            result = remove_entry(path)
            message = '已从配置中移除 unipus-helper。' if result['changed'] else '配置里本来就没有 unipus-helper。'
        elif action == 'install':
            root = find_source_root()
            python = find_python(root)
            if root is None or python is None:
                raise McpConfigError('没有找到项目源码或虚拟环境，无法生成配置。')
            result = install_entry(path, build_entry(python, root, desktop_config_path()))
            message = (f'已写入 {path}。' if result['changed'] else '配置已是最新，无需改动。') + spec.restart_hint
        else:
            raise McpConfigError(f'未知操作：{action}')
    except McpConfigError as exc:
        return {'ok': False, 'message': str(exc)}
    if result.get('backup'):
        message += f'（原文件已备份为 {Path(result["backup"]).name}）'
    return {'ok': True, 'message': message}
