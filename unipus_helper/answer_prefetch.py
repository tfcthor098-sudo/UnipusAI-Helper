"""AnswerPrefetch：在后台线程提前向模型请求答案。

拆分第 3 步（3C）从 UnipusAI_Helper.py 原样搬入。
"""
import threading
import time
from typing import Optional


class AnswerPrefetch:

    def __init__(self, client, prompt: str, screenshot: Optional[bytes],
                 stop_requested: threading.Event, require_image: bool = False):
        self.client = client
        self.materials = tuple((m['role'], m['content']) for m in client.material_messages)
        self.prompt = prompt
        self.screenshot = screenshot
        self.require_image = require_image
        self.stop_requested = stop_requested
        self.answer: Optional[str] = None
        self.error: Optional[Exception] = None
        self.started = time.monotonic()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self.answer = self.client.ask(
                self.prompt, stop_requested=self.stop_requested,
                screenshot=self.screenshot, remember=False,
                require_image=self.require_image)
        except Exception as exc:
            self.error = exc
        finally:
            self._done.set()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def wait(self, timeout: Optional[float] = None) -> Optional[str]:
        self._done.wait(timeout)
        return self.answer
