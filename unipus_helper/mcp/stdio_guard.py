"""MCP stdio 守卫：stdin/stdout 只留给 JSON-RPC，业务输出全部改走 stderr 与内存日志。

必须在 ``python -m unipus_helper.mcp`` 入口第一行、导入任何业务模块之前调用 :func:`install`：
- 复制出真正的 fd 0 / fd 1 交给 MCP 传输独占；
- fd 0 改指空设备（业务代码或子进程读 stdin 立即得到 EOF，不会吃掉协议帧），fd 1 改指 stderr
  （压住 chromedriver、ffmpeg 等子进程直接写 fd 1 的输出），Windows 下同步改进程标准句柄；
- ``sys.stdout`` 换成按行写入 :class:`LogSink` 的对象：每行脱敏后写 stderr、环形缓冲和日志文件。
"""
import collections
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import List, NamedTuple, Optional

_REDACTIONS = (
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+'), 'Bearer ***'),
    (re.compile(r'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}'), '<jwt>'),
    (re.compile(r'\bsk-[A-Za-z0-9_-]{12,}'), 'sk-***'),
    (re.compile(r'(?i)\b(password|passwd|pwd|api[_-]?key|authorization|token_full|access[_-]?token|token|jwt)'
                r'(["\']?\s*[:=]\s*["\']?)([^\s"\',;}&]+)'), r'\1\2***'),
)


def redact(text) -> str:
    """去掉日志或返回值里的密码、API Key、JWT、Authorization 等敏感值。"""
    value = str(text if text is not None else '')
    for pattern, replacement in _REDACTIONS:
        value = pattern.sub(replacement, value)
    return value


class LogSink:
    """进程内唯一的日志去向：stderr（给人看）、环形缓冲（给工具返回）、日志文件（事后排查）。"""

    def __init__(self, maxlen: int = 600):
        self._lock = threading.Lock()
        self._lines = collections.deque(maxlen=maxlen)
        self._seq = 0
        self.stream = None
        self.file = None

    def emit(self, text, debug: bool = False) -> None:
        for raw in str(text).splitlines():
            line = raw.rstrip()
            if not line.strip():
                continue
            line = redact(line)
            with self._lock:
                if not debug:
                    self._seq += 1
                    self._lines.append((self._seq, line))
                handle = self.file
            if handle is not None:
                try:
                    handle.write(f"[{time.strftime('%H:%M:%S')}] {line}\n")
                    handle.flush()
                except (OSError, ValueError):
                    pass
            if not debug and self.stream is not None:
                try:
                    self.stream.write(line + '\n')
                    self.stream.flush()
                except (OSError, ValueError):
                    pass

    def mark(self) -> int:
        with self._lock:
            return self._seq

    def tail(self, limit: int = 20, since: int = 0) -> List[str]:
        with self._lock:
            lines = [line for seq, line in self._lines if seq > since]
        return lines[-limit:] if limit > 0 else lines


SINK = LogSink()


class _LineWriter:
    """替代 ``sys.stdout`` 的文本流：凑满一行交给 LogSink。"""

    encoding = 'utf-8'
    errors = 'replace'

    def __init__(self, sink: LogSink):
        self._sink = sink
        self._partial = ''
        self._lock = threading.Lock()

    def write(self, text) -> int:
        text = text if isinstance(text, str) else str(text)
        with self._lock:
            *lines, self._partial = (self._partial + text).split('\n')
        for line in lines:
            self._sink.emit(line)
        return len(text)

    def flush(self) -> None:
        with self._lock:
            pending, self._partial = self._partial, ''
        if pending:
            self._sink.emit(pending)

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def fileno(self) -> int:
        return 2


class WireStreams(NamedTuple):
    stdin_fd: int
    stdout_fd: int


_installed: Optional[WireStreams] = None


def _reconfigure_stderr() -> None:
    try:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError, OSError):
        pass


def _rebind_std_handles() -> None:
    """Windows 子进程继承的是进程标准句柄而不是 CRT fd，dup2 之后要同步改句柄。"""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        import msvcrt
        set_std_handle = ctypes.windll.kernel32.SetStdHandle
        set_std_handle.argtypes = (ctypes.c_uint32, ctypes.c_void_p)
        for fd, which in ((0, -10), (1, -11)):
            set_std_handle(which & 0xFFFFFFFF, msvcrt.get_osfhandle(fd))
    except Exception:
        pass


def install(sink: LogSink = SINK) -> WireStreams:
    """stdio 传输用：接管 fd 0/1，返回留给 MCP 的私有描述符。重复调用返回第一次的结果。"""
    global _installed
    if _installed is not None:
        return _installed
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):
            pass
    _reconfigure_stderr()
    try:
        wire_in, wire_out = os.dup(0), os.dup(1)
    except OSError as exc:
        raise RuntimeError('没有可用的标准输入输出：stdio 模式必须由 MCP 客户端以子进程方式启动。') from exc
    null = os.open(os.devnull, os.O_RDWR)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    _rebind_std_handles()
    redirect_stdout_only(sink)
    _installed = WireStreams(wire_in, wire_out)
    return _installed


def redirect_stdout_only(sink: LogSink = SINK) -> None:
    """HTTP 传输用：不动 fd，只把 print 改到 stderr 与内存日志，并让 input() 立即读到 EOF。"""
    _reconfigure_stderr()
    sink.stream = sys.stderr
    sys.stdin = open(os.devnull, 'r', encoding='utf-8')
    sys.stdout = _LineWriter(sink)


class SinkLogHandler(logging.Handler):
    def __init__(self, sink: LogSink = SINK):
        super().__init__(logging.DEBUG)
        self._sink = sink
        self.setFormatter(logging.Formatter('%(message)s'))

    def emit(self, record):
        try:
            self._sink.emit(self.format(record), debug=record.levelno < logging.INFO)
        except Exception:
            self.handleError(record)


def configure_logging(log_dir, sink: LogSink = SINK, keep: int = 5) -> Optional[Path]:
    """给 ``UCampusBot`` logger 接上 LogSink，并在 log_dir 写 mcp_*.log（只保留最近 keep 个）。

    不调用 app_runtime.setup_logging()：它会清空桌面端的 ucampus_*.log，还会再包一层 stdout。
    """
    logger = logging.getLogger('UCampusBot')
    if not any(isinstance(h, SinkLogHandler) for h in logger.handlers):
        logger.setLevel(logging.DEBUG)
        logger.addHandler(SinkLogHandler(sink))
        logger.propagate = False
    if sink.file is not None:
        return Path(sink.file.name)
    try:
        folder = Path(log_dir)
        folder.mkdir(parents=True, exist_ok=True)
        old = sorted(folder.glob('mcp_*.log'))
        for stale in old[:max(0, len(old) - (keep - 1))]:
            try:
                stale.unlink()
            except OSError:
                pass
        path = folder / f"mcp_{time.strftime('%Y-%m-%d_%H-%M-%S')}.log"
        sink.file = open(path, 'a', encoding='utf-8')
        return path
    except OSError:
        return None


_drain_started = set()


def start_queue_drain(queue, sink: LogSink = SINK) -> None:
    """MCP 下没有 GUI 读取 gui_log_queue，起守护线程持续取出写入 LogSink，避免队列无限增长。"""
    if id(queue) in _drain_started:
        return
    _drain_started.add(id(queue))

    def drain():
        while True:
            try:
                sink.emit(str(queue.get()))
            except Exception:
                time.sleep(0.2)

    threading.Thread(target=drain, daemon=True, name='mcp-log-drain').start()
