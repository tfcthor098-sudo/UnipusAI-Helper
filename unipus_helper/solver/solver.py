"""AISolver：任务流程总控（拆分第 4 步从 UnipusAI_Helper 搬来）。

本体只保留初始化、停止、窗口检查和进度跟踪；其余方法按职责放在同目录的 mixin 模块里，
方法仍然都挂在 AISolver 上，self.xxx() 互相调用不受影响。
"""
import hashlib
import re
import threading
from typing import List, Optional, Dict

from selenium.common.exceptions import (
    InvalidSessionIdException, NoSuchWindowException, TimeoutException, WebDriverException,
)

from unipus_helper.question_progress import QuestionProgress
from unipus_helper import window_guard
from unipus_helper.web_helper import is_driver_timeout_error
from unipus_helper.answer_api import OfficialAnswerProvider
from unipus_helper.record_skip import normalize_skip_record_mode
from unipus_helper.study_pacing import estimate_reading_seconds
from unipus_helper.app_runtime import Config
from unipus_helper.vocabulary import VocabularyStore
from unipus_helper.ai_client import OpenAICompatibleClient
from unipus_helper.question_parser import QuestionParser
from unipus_helper.tts import TTSEngine
from unipus_helper.prompt_builder import PromptBuilder
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.publish.frame import PublishTaskScope
from unipus_helper.publish.parser import PublishQuestionParser
from unipus_helper.publish.executor import PublishAnswerExecutor
from unipus_helper.content_handlers import (
    ContentHandler, DiscussionBoardHandler, AudioHandler, SelfCheckHandler, VideoHandler, FlashcardHandler,
)
from unipus_helper.solver.task_flow import TaskFlowMixin
from unipus_helper.solver.page_flow import PageFlowMixin
from unipus_helper.solver.multi_block import MultiBlockMixin
from unipus_helper.solver.accumulation import AccumulationMixin
from unipus_helper.solver.page_nav import PageNavMixin
from unipus_helper.solver.reading_context import ReadingContextMixin
from unipus_helper.solver.answer_api_mixin import AnswerApiMixin
from unipus_helper.solver.publish_flow import PublishFlowMixin
from unipus_helper.solver.publish_quiz import PublishQuizMixin
from unipus_helper.solver.sso_recovery import SsoRecoveryMixin
from unipus_helper.solver.media import MediaMixin
from unipus_helper.solver.submit_wait import SubmitWaitMixin


class AISolver(TaskFlowMixin, PageFlowMixin, MultiBlockMixin, AccumulationMixin, PageNavMixin,
               ReadingContextMixin, AnswerApiMixin, PublishFlowMixin,
               PublishQuizMixin, SsoRecoveryMixin, MediaMixin, SubmitWaitMixin):
    def __init__(self, driver, config: Config):
        self.driver = driver
        self.config = config
        self.stop_requested = threading.Event()
        self.ai_client = OpenAICompatibleClient(self.config)
        self.parser = QuestionParser(driver)
        self.vocab_store = VocabularyStore()
        self.tts_engine = TTSEngine(
            getattr(config, 'tts_engine', 'auto') or 'auto',
            getattr(config, 'tts_voice', '') or '',
            getattr(config, 'tts_proxy', '') or '',
        )
        self.prompt_builder = PromptBuilder(self.ai_client, vocab_store=self.vocab_store)
        self.executor = AnswerExecutor(driver, tts=self.tts_engine,
                                       stop_requested=self.stop_requested, config=config)
        self.publish_parser = PublishQuestionParser(driver)
        self.publish_executor = PublishAnswerExecutor(
            driver, tts=self.tts_engine, stop_requested=self.stop_requested, config=config)
        self.video_handler = VideoHandler(driver, self.config, self.stop_requested)
        self.content_handlers: List[ContentHandler] = [
            AudioHandler(driver, self.stop_requested),
            self.video_handler,
            FlashcardHandler(driver, self.stop_requested),
            SelfCheckHandler(driver, self.stop_requested),
            DiscussionBoardHandler(driver, self.ai_client, self.stop_requested),
        ]
        self.processed_hashes: set = set()
        self._processed_video_tabs: set = set()
        self._video_transcripts: Dict[str, str] = {}
        self._skipped_video_tabs: set = set()
        self._processed_audio_tabs: set = set()
        self._processed_audio_context = self.ai_client.material_messages
        self._publish_processed_groups: set = set()
        self._publish_scope: Optional[PublishTaskScope] = None
        self._publish_scope_url: str = ''
        self._paced_passages: set = set()
        self._retry_hint: str = ''
        self._last_question_types: set = set()
        self._last_tab_outcome: str = ''
        # 官方答案接口：命中则客观题直接用平台真值，未命中/失败一律回落 AI。
        self.answer_api = OfficialAnswerProvider(config, log=print)
        if getattr(config, 'study_pacing_enabled', False):
            self.ai_client.reading_pause = self._wait_for_reading_passage

    def apply_config(self, config: Config) -> None:
        """保存配置后原地热更新：向 AI 客户端、TTS、两个执行器、视频弹题和官方答案接口逐个下发。

        只换配置，不重建组件：AI 对话/材料上下文、已处理记录和进行中的请求都不受影响，
        下一题或下一个操作自然按新配置执行。各子组件都做存在性检查，兼容测试里的轻量替身。"""
        self.config = config
        ai_client = getattr(self, 'ai_client', None)
        if ai_client is not None:
            if hasattr(ai_client, 'apply_config'):
                ai_client.apply_config(config)
            ai_client.reading_pause = (self._wait_for_reading_passage
                                       if getattr(config, 'study_pacing_enabled', False) else None)
        tts_engine = getattr(self, 'tts_engine', None)
        if tts_engine is not None and hasattr(tts_engine, 'apply_config'):
            tts_engine.apply_config(getattr(config, 'tts_engine', 'auto') or 'auto',
                                    getattr(config, 'tts_voice', '') or '',
                                    getattr(config, 'tts_proxy', '') or '')
        for name in ('executor', 'publish_executor', 'video_handler', 'answer_api'):
            component = getattr(self, name, None)
            if component is not None and hasattr(component, 'apply_config'):
                component.apply_config(config)

    def _wait_for_reading_passage(self, passage: str) -> bool:
        passage_hash = hashlib.md5((passage or '').encode()).hexdigest()
        if passage_hash in self._paced_passages:
            return not self._should_stop()
        speed = getattr(self.config, 'reading_speed_wpm', 220)
        duration = min(300.0, estimate_reading_seconds(passage, speed))
        if duration <= 0:
            return not self._should_stop()
        units = len(re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*|[\u3400-\u4dbf\u4e00-\u9fff]", passage or ""))
        print(f"    阅读节奏测试：{units} 个词/字，按 {speed} 词/分钟等待 {duration:.1f} 秒")
        stopped = self.stop_requested.wait(duration)
        if stopped:
            print("    阅读等待已因停止请求中断")
        else:
            self._paced_passages.add(passage_hash)
        return not stopped

    def _skip_record_mode(self) -> str:
        config = getattr(self, 'config', None)
        try:
            return normalize_skip_record_mode(getattr(config, 'skip_record_mode', 'off'))
        except ValueError:
            return 'off'

    def _ai_available(self) -> bool:
        ai_client = getattr(self, 'ai_client', None)
        if ai_client is not None and hasattr(ai_client, 'enabled'):
            return bool(ai_client.enabled)
        config = getattr(self, 'config', None)
        if config is None:
            return True
        return bool(
            (getattr(config, 'api_key', '') or '').strip()
            and (getattr(config, 'base_url', '') or '').strip()
            and (getattr(config, 'model', '') or '').strip()
        )

    def _tab_failure_status(self) -> str:
        outcome = getattr(self, '_last_tab_outcome', '')
        if outcome in ('redo_unavailable', 'redo_unconfirmed', 'already_completed', 'auth_failed'):
            return outcome
        if outcome == 'skipped_record':
            return 'skipped_record'
        if outcome == 'skipped_no_ai':
            return 'skipped_no_ai'
        if outcome == 'skipped':
            return 'skipped_no_answer'
        return 'error'

    def request_stop(self):
        self.stop_requested.set()

    def clear_stop(self):
        self.stop_requested.clear()

    def _should_stop(self) -> bool:
        return self.stop_requested.is_set()

    @staticmethod
    def _is_fatal_driver_error(exc: Exception) -> bool:
        if isinstance(exc, (InvalidSessionIdException, ConnectionRefusedError, ConnectionResetError)):
            return True
        if isinstance(exc, WebDriverException):
            msg = str(exc).lower()
            return any(token in msg for token in (
                'invalid session id', 'no such window', 'target window already closed',
                'disconnected', 'not connected to devtools', 'chrome not reachable',
                'unable to connect', 'connection refused', 'session deleted',
            ))
        return False

    @staticmethod
    def _is_window_closed_error(exc: Exception) -> bool:
        if isinstance(exc, NoSuchWindowException):
            return True
        if isinstance(exc, WebDriverException):
            msg = str(exc).lower()
            return any(token in msg for token in (
                'no such window', 'target window already closed', 'web view not found',
            ))
        return False

    @staticmethod
    def _is_driver_timeout_error(exc: Exception) -> bool:
        return is_driver_timeout_error(exc)

    def _ensure_active_window(self) -> bool:
        try:
            _ = self.driver.current_window_handle
            _ = self.driver.current_url
            return True
        except Exception as exc:
            if not self._is_window_closed_error(exc):
                raise
        try:
            handles = list(self.driver.window_handles or [])
        except Exception:
            return False
        for handle in reversed(handles):
            try:
                window_guard.switch_to_window(self.driver, handle)
                _ = self.driver.current_url
                # 拆分第 4 步：ucampus_bot 在模块顶层 import AISolver，这里延迟导入避免循环导入。
                from unipus_helper.ucampus_bot import UCampusBot
                UCampusBot._apply_background_keepalive(self.driver)
                print("  检测到当前标签页已关闭，已自动切换到存活标签页继续")
                return True
            except Exception:
                continue
        return False

    def _run_tracked_tab(self, tab, task_idx, total, chapter_name, course_home_url):
        self._quiz_result_score = None
        self._retry_hint = ''
        self._redo_current_attempt = bool(tab.get('redo_requested') or tab.get('_low_score_retry'))
        self._redo_prepared_for_attempt = False
        self._redo_original_score = (
            tab.get('_low_score_retry_score', tab.get('score')) if self._redo_current_attempt else None
        )
        self._last_tab_outcome = ''
        self._question_progress = QuestionProgress(tab)
        try:
            return self._process_selected_tab(tab, task_idx, total, chapter_name, course_home_url)
        finally:
            self._question_progress = None
            self._retry_hint = ''
            self._redo_current_attempt = False
            self._redo_prepared_for_attempt = False
            self._redo_original_score = None
            self._retry_hint = ''
            self._redo_current_attempt = False

    def _track_questions(self, questions, location, *, coverage=None):
        progress = getattr(self, '_question_progress', None)
        return progress.register(questions, location, coverage) if progress is not None else [None] * len(questions)

    def _track_question(self, key, status, detail=''):
        progress = getattr(self, '_question_progress', None)
        if progress is not None and key is not None:
            progress.set_status(key, status, detail)

    def _track_question_coverage(self, detail):
        progress = getattr(self, '_question_progress', None)
        if progress is not None:
            progress.add_note(detail)

    def _track_pending_questions(self, keys, detail):
        progress = getattr(self, '_question_progress', None)
        if progress is not None:
            progress.set_pending_reason(keys, detail)

    def _execute_publish_question(self, question, answer, progress_key):
        if progress_key is None:
            return self.publish_executor.execute(question, answer)
        self.publish_executor._verified_input_count = 0
        try:
            filled = self.publish_executor.execute(question, answer)
        except Exception as exc:
            if self._is_fatal_driver_error(exc) or self._is_window_closed_error(exc):
                self._record_unconfirmed_publish_question(question, progress_key, '浏览器连接中断')
            else:
                self._record_unconfirmed_publish_question(question, progress_key, '填写时发生异常')
            raise
        if filled:
            self._track_question(progress_key, 'filled', '已填写，尚未确认提交')
        else:
            self._record_unconfirmed_publish_question(question, progress_key, '填写未通过校验')
        return filled

    def _record_unconfirmed_publish_question(self, question, key, reason):
        count = self.publish_executor._verified_input_count
        total = question.answer_count
        if isinstance(count, int) and 0 < count < total:
            self._track_question(key, 'partial', f'{reason}；当时已验证 {count}/{total} 个空，下一个未确认的是第 {count + 1} 空')
        else:
            self._track_question(key, 'unknown', reason)


# 让 mixin 模块和第 3 步搬出的模块里写死的 AISolver.xxx 查到这个类（它们不能 import 本模块，会循环导入）。
from unipus_helper import page_waits as _page_waits
from unipus_helper.publish import executor as _publish_executor, frame as _publish_frame
from unipus_helper.solver import (page_flow as _page_flow, page_nav as _page_nav,
                                  publish_flow as _publish_flow, publish_quiz as _publish_quiz,
                                  sso_recovery as _sso_recovery, task_flow as _task_flow)

for _module in (_task_flow, _page_flow, _page_nav, _publish_flow, _publish_quiz, _sso_recovery,
                _publish_frame, _publish_executor, _page_waits):
    _module.AISolver = AISolver
