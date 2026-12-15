"""AISolver 的 MediaMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：音视频与截图：转写器释放、看图题截图、音频/视频预处理与检测。"""
import time
import base64
import contextlib
from typing import List, Optional, Callable

from selenium.webdriver.common.by import By

from unipus_helper import window_guard
from unipus_helper.app_runtime import logger
from unipus_helper.web_helper import is_driver_unrecoverable_error, pause_popup_watcher
from unipus_helper.question_models import QuestionType
from unipus_helper.page_scripts import SKIP_ASR_TITLE_KEYWORDS, find_record_buttons
from unipus_helper.page_waits import _dismiss_known_info_overlays
from unipus_helper.parser_strategies import AudioStrategy


# 截图命令单次最多等这么久；正常截图 1 秒内返回，卡住时不用等满默认的 120 秒。
SCREENSHOT_COMMAND_TIMEOUT = 30


@contextlib.contextmanager
def _command_timeout(driver, seconds):
    """临时收紧 chromedriver HTTP 读超时；拿不到数值型超时（如单测里的 mock driver）时不改。"""
    config = getattr(getattr(driver, 'command_executor', None), '_client_config', None)
    original = getattr(config, 'timeout', None)
    if isinstance(original, bool) or not isinstance(original, (int, float)) or original <= seconds:
        yield
        return
    config.timeout = seconds
    try:
        yield
    finally:
        config.timeout = original


class MediaMixin:
    def _release_transcriber(self):
        handler = getattr(self, 'video_handler', None)
        transcriber = getattr(handler, 'transcriber', None)
        if transcriber is None:
            return
        try:
            transcriber.release_local_model()
        except Exception as exc:
            print(f"   释放 Whisper 模型失败: {str(exc)[:60]}")

    def _skip_transcription(self, tab_name: str = "") -> bool:
        title = (tab_name or "").lower()
        retry = 0.6 if any(word in title for word in SKIP_ASR_TITLE_KEYWORDS) else 0.0
        for attempt in range(3):
            if self._page_needs_answer():
                return False
            if not retry or attempt == 2:
                break
            time.sleep(retry)
        return True

    def _requires_image_context(self, questions) -> bool:
        choice_types = {
            QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE,
            QuestionType.LISTENING_CHOICE, QuestionType.VIDEO_CHOICE,
        }
        for question in questions:
            visual_context = getattr(question, 'visual_context', None)
            if visual_context is not None:
                try:
                    if visual_context.find_elements(
                            By.CSS_SELECTOR,
                            'img[src], img[data-src], canvas, svg, .react-flow__node, '
                            '[class*="mind-map"], [class*="mindMap"], [class*="mind_map"]'):
                        return True
                except Exception:
                    pass
            if question.q_type not in choice_types:
                continue
            elements = [getattr(question, 'element', None)]
            elements.extend(option.element for option in question.options)
            for element in elements:
                if element is None:
                    continue
                try:
                    if element.find_elements(By.CSS_SELECTOR, 'img[src], img[data-src]'):
                        return True
                except Exception:
                    continue
        return False

    def _question_screenshot(self, questions) -> Optional[bytes]:
        if (not getattr(self.config, 'screenshot', False)
                and not self._requires_image_context(questions)):
            return None
        elements = []
        for question in questions:
            visual_context = getattr(question, 'visual_context', None)
            if visual_context is not None:
                elements.append(visual_context)
            else:
                element = getattr(question, 'element', None)
                if element is not None:
                    elements.append(element)
            elements.extend(option.element for option in question.options
                            if getattr(option, 'element', None) is not None)
        elements = [element for element in elements if element is not None]
        if not elements:
            return None
        try:
            # 浏览器最小化时不出新帧，直接截图会卡死 chromedriver；截图期间暂停弹窗监控，避免后台线程并发发命令。
            with pause_popup_watcher(self.driver), window_guard.allow_capture(self.driver):
                return self._capture_question_area(elements)
        except Exception as exc:
            if is_driver_unrecoverable_error(exc):
                print(f"    题目截图超时/浏览器无响应，中止本次作答: {type(exc).__name__}: {str(exc)[:100]}")
                raise
            print(f"    题目截图失败: {str(exc)[:60]}")
            return None

    def _capture_question_area(self, elements) -> Optional[bytes]:
        size = self.driver.execute_script("return [window.innerWidth, window.innerHeight];")
        self.driver.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {
            'width': max(1400, int(size[0])), 'height': max(1200, int(size[1])),
            'deviceScaleFactor': 1, 'mobile': False})
        failed = False
        clear_override = True
        try:
            time.sleep(0.5)
            self.driver.execute_script("""
                const btn = [...document.querySelectorAll('button, span, div')].find(e => {
                    if (e.children.length || !e.getClientRects().length) return false;
                    const t = (e.innerText || '').trim();
                    return /^(我知道了|知道了)$/.test(t);
                });
                if (!btn) return false;
                const opts = {bubbles: true, cancelable: true, view: window};
                ['mouseover', 'mousedown', 'mouseup', 'click'].forEach(ev =>
                    btn.dispatchEvent(new MouseEvent(ev, opts)));
                return true;
            """)
            time.sleep(0.6)
            rect = self.driver.execute_script("""
                const els = arguments[0];
                if (!els.length) return null;
                els[0].scrollIntoView({block: 'start'});
                const sx = window.scrollX, sy = window.scrollY;
                let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
                for (const el of els) {
                    for (const target of [el, ...el.querySelectorAll('table')]) {
                        const r = target.getBoundingClientRect();
                        if (!r.width || !r.height) continue;
                        left = Math.min(left, r.left + sx);
                        top = Math.min(top, r.top + sy);
                        right = Math.max(right, r.right + sx);
                        bottom = Math.max(bottom, r.bottom + sy);
                    }
                }
                if (!isFinite(left) || !isFinite(top)) return null;
                return {x: Math.max(0, left), y: Math.max(0, top),
                        w: right - left, h: Math.min(bottom - top, 6000)};
            """, elements)
            if not rect:
                return None
            width, height = int(rect.get('w') or 0), int(rect.get('h') or 0)
            if width < 40 or height < 20:
                return None
            scale = 1.5 if width <= 900 else 1.0
            with _command_timeout(self.driver, SCREENSHOT_COMMAND_TIMEOUT):
                shot = self.driver.execute_cdp_cmd('Page.captureScreenshot', {
                    'format': 'png',
                    'captureBeyondViewport': True,
                    'clip': {'x': rect['x'], 'y': rect['y'], 'width': width,
                             'height': height, 'scale': scale},
                })
            return base64.b64decode(shot.get('data') or '')
        except Exception as exc:
            failed = True
            # chromedriver 已卡死或断开时再发 clearDeviceMetricsOverride 只会再卡一次。
            clear_override = not is_driver_unrecoverable_error(exc)
            raise
        finally:
            if clear_override:
                try:
                    self.driver.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride', {})
                    time.sleep(0.3)
                except Exception as clear_exc:
                    if not failed and is_driver_unrecoverable_error(clear_exc):
                        raise
                    logger.debug(f"恢复截图视口失败: {str(clear_exc)[:120]}")

    def _preprocess_audio_if_needed(self, tab_name: str, l1_idx: int, l2_idx: int,
                                    skip_transcription: Optional[bool] = None,
                                    on_transcript: Optional[Callable[[str], None]] = None):
        if self._should_stop():
            return False
        if self._has_video_on_page():
            return True

        if skip_transcription is None:
            skip_transcription = self._skip_transcription(tab_name)
        if skip_transcription:
            print("   该页不需要作答，跳过音频转写")
            return True

        if find_record_buttons(self.driver) or AudioStrategy.is_audio_only_page(self.driver):
            return True

        if not self._has_audio_on_page():
            return True

        try:
            audio_urls = self._extract_audio_urls_from_page()
            if not audio_urls:
                print("   未找到有效音频URL，停止当前任务")
                return False

            if self._processed_audio_context is not self.ai_client.material_messages:
                self._processed_audio_tabs.clear()
                self._processed_audio_context = self.ai_client.material_messages
            pending = [url for url in audio_urls
                       if url.split('#')[0] not in self._processed_audio_tabs]
            if not pending:
                return True

            for index, audio_url in enumerate(pending, 1):
                if self._should_stop():
                    return False
                audio_key = audio_url.split('#')[0]
                print(f"   音频转写 {index}/{len(pending)}...")
                transcript = self.video_handler.transcriber.transcribe(
                    audio_url, language="en")

                if self._should_stop():
                    return False
                if transcript and transcript.strip():
                    self.ai_client.add_audio_transcript_if_new(transcript)
                    print(f"   音频转写完成（{len(transcript)}字符）")
                else:
                    print("   音频转写为空")
                    return False

                self._processed_audio_tabs.add(audio_key)

            if on_transcript:
                try:
                    on_transcript("audio")
                except Exception as exc:
                    print(f"   预取答案启动失败: {str(exc)[:60]}")
            return True

        except Exception as e:
            print(f"   预处理失败: {str(e)[:80]}")
            logger.error(f"音频预处理异常: {e}", exc_info=True)
            return False

    def _has_audio_on_page(self) -> bool:
        try:
            audios = self.driver.find_elements(By.TAG_NAME, 'audio')
            if any(a.is_displayed() or a.get_attribute('src') for a in audios):
                return True

            audio_containers = self.driver.find_elements(By.CSS_SELECTOR, '.audio-material-wrapper, .question-audio')
            if audio_containers:
                return True

            try:
                direction = self.driver.find_element(By.CSS_SELECTOR, '.layout-direction-container, .abs-direction')
                text = direction.text.lower()
                if any(kw in text for kw in ['listen', 'audio', 'hear', 'talk', 'conversation']):
                    if self._extract_audio_url_from_page():
                        return True
            except:
                pass

            return False
        except:
            return False

    def _extract_audio_urls_from_page(self) -> List[str]:
        urls: List[str] = []
        try:
            elems = self.driver.find_elements(By.CSS_SELECTOR, 'audio, audio source')
        except Exception:
            return urls
        for elem in elems:
            try:
                src = (elem.get_attribute('src') or '').strip()
            except Exception:
                continue
            if not src:
                continue
            key = src.split('#')[0]
            if key and key not in urls:
                urls.append(key)
        return urls

    def _extract_audio_url_from_page(self) -> Optional[str]:
        urls = self._extract_audio_urls_from_page()
        return urls[0] if urls else None

    def _preprocess_video_if_needed(self, tab_name: str, l1_idx: int, l2_idx: int,
                                    skip_transcription: Optional[bool] = None,
                                    on_transcript: Optional[Callable[[str], None]] = None):
        if self._should_stop():
            return False
        if not self._has_video_on_page():
            return True

        if skip_transcription is None:
            skip_transcription = self._skip_transcription(tab_name)
        skip_transcription = bool(skip_transcription)
        self.video_handler.skip_transcription = skip_transcription

        try:
            video_info = self.video_handler._get_video_info()
            if not video_info:
                print("   未找到可播放的视频，停止当前任务")
                return False
            tab_key = f"{tab_name}|{l1_idx}|{l2_idx}"
            video_url = (video_info or {}).get('url', '')
            video_key = video_url.split('#')[0] if video_url else tab_key
            if video_key in self._processed_video_tabs:
                transcript = self._video_transcripts[video_key]
                self.ai_client.add_video_transcript_if_new(transcript)
                if on_transcript:
                    on_transcript(transcript)
                return True

            if video_key in self._skipped_video_tabs:
                if skip_transcription:
                    return True
                print("   补做视频转写...")
                self.video_handler.skip_transcription = False
                transcript = self.video_handler.ensure_transcript(video_url)
                if transcript and transcript.strip():
                    self.ai_client.add_video_transcript_if_new(transcript)
                    print(f"   视频转写完成（{len(transcript)}字符）")
                    if on_transcript:
                        on_transcript(transcript)
                    self._processed_video_tabs.add(video_key)
                    self._video_transcripts[video_key] = transcript
                    self._skipped_video_tabs.discard(video_key)
                    return True
                else:
                    print("   视频转写失败")
                    return False

            if skip_transcription:
                print("   只播放，不转写")
            else:
                print("   播放并转写视频...")
            injected = {'done': False}

            def _inject_transcript_then_notify(transcript):
                if transcript and transcript.strip():
                    self.ai_client.add_video_transcript_if_new(transcript)
                    injected['done'] = True
                if injected['done'] and on_transcript:
                    on_transcript(transcript)

            # 先关掉「我知道了」系统提示弹窗（只点固定的两种按钮，不碰视频弹题），以免挡住播放器。
            _dismiss_known_info_overlays(self.driver)
            completed = self.video_handler._play_video_and_handle_popups(
                on_transcript=_inject_transcript_then_notify)

            if self._should_stop() or not completed:
                return False
            transcript = self.video_handler.video_transcript
            if transcript and transcript.strip():
                if not injected['done']:
                    self.ai_client.add_video_transcript_if_new(transcript)
                print(f"   视频转写完成（{len(transcript)}字符）")
                self._processed_video_tabs.add(video_key)
                self._video_transcripts[video_key] = transcript
                if hasattr(self.video_handler, 'mark_preprocessed_played'):
                    self.video_handler.mark_preprocessed_played(
                        video_key=video_key,
                        video_url=video_url,
                        tab_key=tab_key,
                        video_element=video_info.get('element'),
                    )
                return True
            elif skip_transcription:
                self._skipped_video_tabs.add(video_key)
                if hasattr(self.video_handler, 'mark_preprocessed_played'):
                    self.video_handler.mark_preprocessed_played(
                        video_key=video_key,
                        video_url=video_url,
                        tab_key=tab_key,
                        video_element=video_info.get('element'),
                    )
                return True
            else:
                print("   视频转写失败")
                self._skipped_video_tabs.add(video_key)
                return False

        except Exception as e:
            print(f"   预处理失败: {str(e)[:80]}")
            logger.error(f"视频预处理异常: {e}", exc_info=True)
            return False

    def _has_video_on_page(self) -> bool:
        try:
            videos = self.driver.find_elements(By.TAG_NAME, 'video')
            if not videos:
                videos = self.driver.find_elements(
                    By.CSS_SELECTOR, '.video-js, .video-box, .question-video-player')
            return any(v.is_displayed() for v in videos)
        except Exception:
            return False
