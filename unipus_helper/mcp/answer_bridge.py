"""外部作答桥：把 solver 的大模型调用换成「挂起 job、等外部 MCP 客户端回答」（1c）。

solver 只通过 ``OpenAICompatibleClient.ask()`` 里的 ``client.chat.completions.create(model=, messages=, ...)`` 要答案，
并且只读返回值的 ``choices[0].message.content`` / ``choices[0].finish_reason`` / ``model``。``McpAnswerBridge`` 提供同样的
``.chat.completions.create``：登记请求 → job 进入 ``awaiting_answer`` → 阻塞到 ``submit_answer`` / 停止 / 超时。
解析、写入、回读、提交、重做、低分重试、作业不自动提交等逻辑全部原样复用，外部模型只是「换了一个大模型」。

- 预取（``AnswerPrefetch``）会在后台线程里同时发请求，所以可以有多个待回答请求，按先后顺序展示；
- 只有 job 主线程（持有浏览器锁、真正操作页面的线程）挂在这里时，才允许截图/快照借用浏览器（``borrow_browser``）；
  主线程拿到回答后要等借用结束才返回，保证不会和借用者同时操作浏览器；
- 系统提示与上下文消息（阅读/音视频材料、对话历史）在同一 job 内只完整下发一次，之后只给哈希，可用 full_context 重发。
"""
import base64
import contextlib
import hashlib
import itertools
import threading
import time
from collections import OrderedDict
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from unipus_helper.mcp.jobs import Job, JobRunner
from unipus_helper.mcp.results import McpToolError

DEFAULT_TIMEOUT = 600.0
ANSWER_FORMAT = ('按 prompt 里的格式要求作答，只输出答案本身（与本地模型相同的输出格式）；'
                 '用 submit_answer(job_id, request_id, text) 提交。需要看页面时可先 screenshot_page。')


class BridgeStopped(RuntimeError):
    """job 被停止或已结束：让 ask() 走现有的失败处理（返回 None）。"""


class BridgeTimeout(TimeoutError):
    """外部客户端超时未回答。"""


def _digest(role: str, text: str) -> str:
    return hashlib.sha1(f'{role}\n{text}'.encode('utf-8', 'replace')).hexdigest()[:12]


def split_content(content: Any) -> Tuple[str, Optional[bytes]]:
    """消息内容可能是字符串，或 [{type:text}, {type:image_url}] 列表（ask() 附截图时）。"""
    if not isinstance(content, list):
        return str(content or ''), None
    texts, image = [], None
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'text':
            texts.append(str(part.get('text') or ''))
        elif part.get('type') == 'image_url' and image is None:
            url = str((part.get('image_url') or {}).get('url') or '')
            if url.startswith('data:') and ',' in url:
                try:
                    image = base64.b64decode(url.split(',', 1)[1])
                except (ValueError, TypeError):
                    image = None
    return '\n'.join(texts), image


def _response(text: str, model: str):
    message = SimpleNamespace(role='assistant', content=text)
    choice = SimpleNamespace(index=0, message=message, finish_reason='stop')
    return SimpleNamespace(choices=[choice], model=model or 'external-mcp-client', usage=None)


class _Request:
    def __init__(self, request_id: str, messages: List[Dict[str, Any]], model: str):
        self.id = request_id
        self.messages = list(messages or [])
        self.model = model
        self.thread = threading.get_ident()
        self.created = time.time()
        self.answer: Optional[str] = None


class McpAnswerBridge:
    def __init__(self, jobs: JobRunner, job: Job, timeout: float = DEFAULT_TIMEOUT):
        self.jobs = jobs
        self.job = job
        self.timeout = float(timeout)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self._cond = threading.Condition()
        self._pending: "OrderedDict[str, _Request]" = OrderedDict()
        self._ids = itertools.count(1)
        self._owner: Optional[int] = None
        self._borrowers = 0
        self._cancelled = False
        self._seen: set = set()
        self.answered = 0

    # ---- solver 侧 -----------------------------------------------------------
    def bind_owner(self) -> None:
        """在 job 主线程里调用：只有它挂起时才允许借用浏览器。"""
        self._owner = threading.get_ident()

    def create(self, model: str = '', messages=None, **_kwargs):
        request = _Request(f'q{next(self._ids)}', messages or [], model)
        deadline = time.monotonic() + self.timeout
        with self._cond:
            if self._cancelled or self.job.stop_event.is_set():
                raise BridgeStopped('外部作答已停止')
            self._pending[request.id] = request
            self._publish_state()
            while request.answer is None and not self._cancelled and not self.job.stop_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(min(remaining, 1.0))
            self._pending.pop(request.id, None)
            while self._borrowers and request.thread == self._owner:
                self._cond.wait(1.0)  # 回答到了，但截图/快照还在借用浏览器：等它还回来
            self._publish_state()
        if request.answer is not None:
            self.answered += 1
            return _response(request.answer, model)
        if self._cancelled or self.job.stop_event.is_set():
            raise BridgeStopped('外部作答已停止')
        raise BridgeTimeout(f'外部客户端 {int(self.timeout)} 秒内没有回答 {request.id}')

    def _publish_state(self) -> None:
        if self._pending:
            first = next(iter(self._pending))
            self.jobs.set_state(self.job, 'awaiting_answer', request_id=first, pending_requests=len(self._pending))
        else:
            self.jobs.set_state(self.job, 'running')

    # ---- MCP 侧 --------------------------------------------------------------
    def submit(self, request_id: str, text: str) -> Dict[str, Any]:
        with self._cond:
            request = self._pending.get(str(request_id or '').strip())
            if request is None or request.answer is not None:
                raise McpToolError('stale_request', f'请求 {request_id} 不在等待回答（可能已回答、超时或任务已停止）。',
                                   hint='调用 get_job_status 获取当前的 request_id。',
                                   pending=list(self._pending))
            request.answer = str(text if text is not None else '')
            self._pending.pop(request.id, None)  # 立即离开等待队列：紧接着的 get_job_status 不会再看到这道题
            self._publish_state()
            self._cond.notify_all()
        return {'ok': True, 'job_id': self.job.id, 'accepted': request.id,
                'hint': 'solver 会继续作答；用 get_job_status 等待下一题或结果。'}

    def cancel(self) -> None:
        with self._cond:
            self._cancelled = True
            self._cond.notify_all()

    @contextlib.contextmanager
    def borrow_browser(self):
        with self._cond:
            owner_waiting = any(r.thread == self._owner and r.answer is None for r in self._pending.values())
            if not owner_waiting:
                raise McpToolError('busy', f'任务 {self.job.id} 正在操作浏览器（不是在等待回答）。',
                                   hint='等 get_job_status 显示 awaiting_answer 时再截图或快照。', job_id=self.job.id)
            self._borrowers += 1
        try:
            yield
        finally:
            with self._cond:
                self._borrowers -= 1
                self._cond.notify_all()

    def describe(self, full_context: bool = False) -> Optional[Dict[str, Any]]:
        """最早的待回答请求：系统提示与上下文消息只在首次（或 full_context=True）完整给出。"""
        with self._cond:
            request = next(iter(self._pending.values()), None)
            if request is None:
                return None
            messages = list(request.messages)
            pending = list(self._pending)
        system = ''
        if messages and messages[0].get('role') == 'system':
            system = split_content(messages.pop(0).get('content'))[0]
        last = messages.pop() if messages else {'content': ''}
        prompt, image = split_content(last.get('content'))
        data: Dict[str, Any] = {'request_id': request.id, 'pending_requests': pending,
                                'system': self._once('system', system, full_context),
                                'context': [self._once(m.get('role') or 'user', split_content(m.get('content'))[0],
                                                       full_context) for m in messages],
                                'prompt': prompt, 'answer_format': ANSWER_FORMAT,
                                'waited_seconds': round(time.time() - request.created, 1)}
        if image:
            data['image'] = image
        return data

    def _once(self, role: str, text: str, full: bool) -> Dict[str, Any]:
        key = _digest(role, text)
        if full or key not in self._seen:
            self._seen.add(key)
            return {'role': role, 'hash': key, 'content': text}
        return {'role': role, 'hash': key, 'content': None, 'note': '同一任务内已下发过，内容未变'}


def attach_request(session, data: Dict[str, Any], full_context: bool = False) -> Dict[str, Any]:
    """get_job_status / start_task_job 的返回：job 在等待回答时附上题目消息（图片放在 request.image，server 层转成图片内容）。"""
    bridge = getattr(session, 'answer_bridge', None)
    if data.get('state') != 'awaiting_answer' or bridge is None or bridge.job.id != data.get('job_id'):
        return data
    request = bridge.describe(full_context)
    if request is not None:
        data['request'] = request
        data['hint'] = ('job 在等待外部回答：按 request.prompt 作答后调用 submit_answer；context 中 content 为 null 的消息'
                        '此前已下发，需要重看时 get_job_status(full_context=true)。')
    return data
