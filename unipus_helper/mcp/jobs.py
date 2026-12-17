"""长耗时操作的任务（job）模式：工具最多同步等待 wait_seconds，没做完就返回 job_id 让客户端继续等。

同一时刻只允许一个操作浏览器的 job（独占）；``stop`` 不经过浏览器锁，直接置位停止事件并调用登记的停止回调。
1c：``set_state`` 让 job 进入 ``awaiting_answer`` 等需要外部动作的状态（附 payload），``wait`` 遇到这类状态立即返回。
"""
import itertools
import threading
import time
import traceback
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional

from unipus_helper.mcp.results import McpToolError, error_result
from unipus_helper.mcp.stdio_guard import SINK, LogSink

FINAL_STATES = ('done', 'failed', 'stopped')
ACTION_STATES = ('awaiting_answer',)
DEFAULT_WAIT_SECONDS = 25.0
MAX_WAIT_SECONDS = 40.0


def clamp_wait(seconds) -> float:
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        value = DEFAULT_WAIT_SECONDS
    return max(0.0, min(MAX_WAIT_SECONDS, value))


class Job:
    def __init__(self, job_id: str, kind: str, label: str, log_mark: int):
        self.id = job_id
        self.kind = kind
        self.label = label
        self.state = 'running'
        self.progress = ''
        self.payload: Dict[str, Any] = {}
        self.result: Any = None
        self.error: Optional[Dict[str, Any]] = None
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self.log_mark = log_mark
        self.stop_event = threading.Event()
        self._stop_callbacks: List[Callable[[], Any]] = []

    @property
    def finished(self) -> bool:
        return self.state in FINAL_STATES

    def on_stop(self, callback: Callable[[], Any]) -> None:
        """登记停止回调（如置位 solver.stop_requested）；已经请求停止时立即调用。"""
        self._stop_callbacks.append(callback)
        if self.stop_event.is_set():
            _safe_call(callback)

    def request_stop(self) -> None:
        self.stop_event.set()
        for callback in list(self._stop_callbacks):
            _safe_call(callback)


def _safe_call(callback) -> None:
    try:
        callback()
    except Exception:
        pass


class JobRunner:
    def __init__(self, sink: LogSink = SINK, keep_finished: int = 20):
        self._sink = sink
        self._keep = keep_finished
        self._cond = threading.Condition()
        self._jobs: "OrderedDict[str, Job]" = OrderedDict()
        self._ids = itertools.count(1)
        self._active: Optional[Job] = None

    # ---- 启动与运行 ---------------------------------------------------------
    def start(self, kind: str, fn: Callable[[Job], Any], label: str = '') -> Job:
        with self._cond:
            active = self._active
            if active is not None and not active.finished:
                raise McpToolError('busy', f'已有任务在运行：{active.label or active.kind}（{active.id}）',
                                   hint='用 get_job_status 等它结束，或用 stop_job 停止后再试。', job_id=active.id)
            job = Job(f'j{next(self._ids):03d}', kind, label, self._sink.mark())
            self._jobs[job.id] = job
            self._active = job
            self._prune()
        threading.Thread(target=self._run, args=(job, fn), daemon=True, name=f'mcp-job-{job.id}').start()
        return job

    def _run(self, job: Job, fn: Callable[[Job], Any]) -> None:
        result, error = None, None
        try:
            result = fn(job)
        except McpToolError as exc:
            error = exc.to_dict()
        except Exception as exc:
            self._sink.emit(traceback.format_exc(), debug=True)
            error = error_result(exc)
        with self._cond:
            if job.stop_event.is_set():
                job.state = 'stopped'
            else:
                job.state = 'failed' if error else 'done'
            job.result, job.error = result, error
            job.finished_at = time.time()
            if self._active is job:
                self._active = None
            self._cond.notify_all()

    def run(self, kind: str, fn: Callable[[Job], Any], wait_seconds=DEFAULT_WAIT_SECONDS, label: str = '') -> Dict:
        job = self.start(kind, fn, label)
        return self.wait(job.id, wait_seconds)

    def update(self, job: Job, progress: str) -> None:
        with self._cond:
            job.progress = str(progress or '')[:200]

    def set_state(self, job: Job, state: str, **payload: Any) -> None:
        """运行中切换子状态（running ↔ awaiting_answer），唤醒等待者；job 已结束时不改。"""
        with self._cond:
            if job.finished:
                return
            job.state, job.payload = state, dict(payload)
            self._cond.notify_all()

    # ---- 查询、等待与停止 ---------------------------------------------------
    def get(self, job_id: str) -> Job:
        with self._cond:
            job = self._jobs.get(str(job_id or '').strip())
        if job is None:
            raise McpToolError('unknown_job', f'没有找到任务 {job_id}', hint='MCP 进程重启后旧任务不会保留。')
        return job

    def active(self) -> Optional[Job]:
        with self._cond:
            job = self._active
            return job if job is not None and not job.finished else None

    def wait(self, job_id: str, wait_seconds=DEFAULT_WAIT_SECONDS) -> Dict:
        job = self.get(job_id)
        deadline = time.monotonic() + clamp_wait(wait_seconds)
        with self._cond:
            initial = job.state
            while job.state == initial and not job.finished and initial not in ACTION_STATES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
        return self.snapshot(job)

    def stop(self, job_id: str, wait_seconds: float = 5.0) -> Dict:
        job = self.get(job_id)
        job.request_stop()
        deadline = time.monotonic() + max(0.0, wait_seconds)
        with self._cond:
            while not job.finished:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
        data = self.snapshot(job)
        data['stopped_in_time'] = job.finished
        if not job.finished:
            data['hint'] = '已请求停止，当前步骤结束后才会退出；稍后用 get_job_status 确认。'
        return data

    def stop_active(self, wait_seconds: float = 5.0) -> Optional[Dict]:
        job = self.active()
        return self.stop(job.id, wait_seconds) if job is not None else None

    def snapshot(self, job: Job) -> Dict:
        with self._cond:
            data: Dict[str, Any] = {
                'ok': job.state != 'failed', 'job_id': job.id, 'kind': job.kind, 'state': job.state,
                'elapsed_seconds': round((job.finished_at or time.time()) - job.started_at, 1),
            }
            if job.progress:
                data['progress'] = job.progress
            if job.payload and not job.finished:
                data.update(job.payload)
            if job.error:
                data.update({k: v for k, v in job.error.items() if k != 'ok'})
            if job.result is not None:
                data['result'] = job.result
        data['recent_logs'] = self._sink.tail(12, since=job.log_mark)
        if not job.finished:
            data.setdefault('hint', '任务仍在运行：用 get_job_status(job_id) 继续等待，stop_job(job_id) 可停止。')
        return data

    def _prune(self) -> None:
        finished = [key for key, job in self._jobs.items() if job.finished]
        for key in finished[:max(0, len(finished) - self._keep)]:
            del self._jobs[key]
