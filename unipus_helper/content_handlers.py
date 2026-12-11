"""非答题类内容处理器：讨论区、音频、自测、视频、单词卡（ContentHandler 及其子类）。

拆分第 3 步（3C）从 UnipusAI_Helper.py 原样搬入。
"""
import hashlib
import random
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any, Callable

from openai import OpenAI
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys

from unipus_helper.audio_recognizer import AudioTranscriber
from unipus_helper.app_runtime import Config, logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.web_helper import WebDriverHelper


class ContentHandler(ABC):

    @abstractmethod
    def can_handle(self, question: Question) -> bool:
        pass

    @abstractmethod
    def handle(self, question: Question) -> bool:
        pass


class DiscussionBoardHandler(ContentHandler):

    def __init__(self, driver, ai_client=None, stop_requested: Optional[threading.Event] = None):
        self.driver = driver
        self.ai_client = ai_client
        self.stop_requested = stop_requested or threading.Event()

    def can_handle(self, question: Question) -> bool:
        return question.q_type == QuestionType.DISCUSSION_BOARD

    def handle(self, question: Question) -> bool:
        textarea = self._find_textarea()
        if not textarea:
            print("     讨论板未找到输入框")
            return False

        topic = self._topic_text()
        print(f"     讨论板发帖：{topic[:60]}")

        body = self._compose(topic)
        if not body:
            print("     讨论板内容生成失败")
            return False

        before_count = self._comment_count()

        try:
            textarea.click()
            textarea.clear()
        except Exception:
            pass
        filled = False
        try:
            self.driver.execute_script("""
                const el = arguments[0], value = arguments[1];
                el.focus();
                const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value');
                if (desc && desc.set) { desc.set.call(el, value); } else { el.value = value; }
                el.dispatchEvent(new Event('input', {bubbles: true}));
                return el.value;
            """, textarea, body)
            filled = True
        except Exception as exc:
            print(f"     讨论板写入失败: {str(exc)[:50]}")
        if not filled:
            textarea.send_keys(body)

        try:
            textarea.send_keys(Keys.SPACE)
            textarea.send_keys(Keys.BACKSPACE)
        except Exception:
            pass

        if self.stop_requested.wait(0.6):
            return False

        submit = self._find_submit()
        if not submit:
            print("     讨论板未找到发布按钮")
            return False
        clicked = WebDriverHelper.safe_click(self.driver, submit)
        if not clicked:
            try:
                self.driver.execute_script("""
                    const btn = arguments[0];
                    btn.scrollIntoView({block: 'center'});
                    btn.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
                    btn.dispatchEvent(new MouseEvent('mouseup', {bubbles: true}));
                    btn.click();
                """, submit)
                clicked = True
            except Exception:
                clicked = False
        if not clicked:
            return False

        self.stop_requested.wait(2.5)
        if self._posted_successfully(before_count=before_count, textarea=textarea):
            print("     讨论板已发布")
            return True
        print("     讨论板发布后未检测到评论，可能被限流或需要人机验证")
        return False

    def _comment_count(self) -> Optional[int]:
        try:
            text = self.driver.execute_script("return (document.body && document.body.innerText) || '';") or ''
            match = re.search(r'全部评论[（(]\s*(\d+)\s*[）)]', text)
            return int(match.group(1)) if match else None
        except Exception:
            return None

    def _posted_successfully(self, before_count: Optional[int] = None, textarea=None) -> bool:
        try:
            after_count = self._comment_count()
            if before_count is not None and after_count is not None:
                if after_count > before_count:
                    return True
            if textarea is not None:
                try:
                    val = self.driver.execute_script("return (arguments[0].value || '').trim();", textarea)
                    if isinstance(val, str) and not val:
                        return True
                except Exception:
                    pass
            return bool(self.driver.execute_script("""
                const area = document.querySelector('.ds-discussion-bottom textarea, textarea[placeholder*="评论"]');
                if (area && (area.value || '').trim().length === 0) return true;
                return false;
            """))
        except Exception:
            return False

    def _find_textarea(self):
        for selector in ('.ds-discussion-bottom textarea',
                         'textarea[placeholder*="评论"]',
                         '.ds-discussion-reply textarea'):
            try:
                for area in self.driver.find_elements(By.CSS_SELECTOR, selector):
                    if area.is_displayed():
                        return area
            except Exception:
                continue
        return None

    def _find_submit(self):
        for selector in ('button.submit-btn',
                         '.btns-submit button',
                         '.ds-discussion-bottom-btns button',
                         '.ds-discussion-bottom button',
                         'button.ant-btn-default'):
            try:
                for btn in self.driver.find_elements(By.CSS_SELECTOR, selector):
                    text = re.sub(r'\s+', '', btn.text or '')
                    if btn.is_displayed() and ('发布' in text or 'submit' in text.lower()):
                        return btn
            except Exception:
                continue
        return None

    def _topic_text(self) -> str:
        parts = []
        try:
            parts = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const out = [];
                const dir = document.querySelector('.layout-direction-container');
                if (dir) out.push(clean(dir.innerText));

                for (const el of document.querySelectorAll('.component-htmlview, p, .question-common-abs-scoop')) {
                  if (el.closest('.ds-discussion-bottom, [class*="recordList"], [class*="comment"], .layout-sidebar')) continue;
                  const text = clean(el.innerText);
                  if (text.length < 15 || text.length > 400) continue;
                  if (text.includes('全部评论') || text.includes('我来评论')) continue;
                  if (out.includes(text)) continue;
                  out.push(text);
                  if (out.length >= 3) break;
                }
                return out;
            """) or []
        except Exception:
            parts = []
        text = "\n".join([p for p in parts if p])[:1200]
        if len(text) > 10:
            return text
        return ""

    def _compose(self, topic: str) -> str:
        if self.ai_client and topic:
            prompt = (f"【讨论题】{topic}\n\n"
                      "请用英文写一段 60-90 词、观点明确的讨论回复（3 个要点，可举例），"
                      "直接输出正文，不要标题、不要编号、不要解释。")
            try:
                answer = self.ai_client.ask(prompt, retry_count=2, stop_requested=self.stop_requested)
                if answer:
                    return re.sub(r'^[\s"“”]+|[\s"“”]+$', '', answer).strip()[:1200]
            except Exception as exc:
                print(f"     讨论板生成失败: {str(exc)[:50]}")
        return ""


class AudioHandler(ContentHandler):

    def __init__(self, driver, stop_requested: threading.Event):
        self.driver = driver
        self.stop_requested = stop_requested

    def can_handle(self, question: Question) -> bool:
        return question.q_type == QuestionType.AUDIO

    def handle(self, question: Question) -> bool:
        audios = question.element.find_elements(By.TAG_NAME, 'audio')
        if not audios:
            return False
        for index, audio in enumerate(audios, 1):
            if self.stop_requested.is_set():
                return False
            print(f"     播放第 {index}/{len(audios)} 段音频，等待完整播放...")
            try:
                self.driver.execute_script("""
                    const audio = arguments[0];
                    audio.loop = false;
                    audio.playbackRate = 1;
                    audio.currentTime = 0;
                    audio.__ucampusPlayError = '';
                    const playing = audio.play();
                    if (playing && playing.catch) playing.catch(error => {
                        audio.__ucampusPlayError = String(error);
                    });
                """, audio)
                last_time = 0.0
                progress_at = time.monotonic()
                while not self.stop_requested.is_set():
                    state = self.driver.execute_script("""
                        const audio = arguments[0];
                        return {time: audio.currentTime || 0, ended: audio.ended,
                                error: !!audio.error || !!audio.__ucampusPlayError};
                    """, audio) or {}
                    current = float(state.get('time') or 0)
                    if state.get('error'):
                        print("     音频播放失败，保留任务以便重试")
                        return False
                    if state.get('ended') and current > 0:
                        print(f"     第 {index} 段音频已完整播放（{current:.1f}s）")
                        break
                    if current > last_time:
                        last_time, progress_at = current, time.monotonic()
                    if time.monotonic() - progress_at > 30:
                        print("     音频加载或播放停滞，保留任务以便重试")
                        return False
                    if self.stop_requested.wait(0.25):
                        return False
                else:
                    return False
            except Exception as exc:
                print(f"     音频播放失败: {str(exc)[:80]}")
                return False
            finally:
                try:
                    self.driver.execute_script('arguments[0].pause();', audio)
                except Exception:
                    pass
        return not self.stop_requested.is_set()


class SelfCheckHandler(ContentHandler):

    def __init__(self, driver, stop_requested: threading.Event):
        self.driver = driver
        self.stop_requested = stop_requested

    def can_handle(self, question: Question) -> bool:
        return question.q_type == QuestionType.SELF_CHECK

    def handle(self, question: Question) -> bool:
        print("     处理 Self-check 词汇勾选表...")
        clicked = 0

        row_count = len(question.element.find_elements(By.CSS_SELECTOR, 'tbody tr.ant-table-row:not(.category-name)'))
        for row_index in range(row_count):
            if self.stop_requested.is_set():
                return False
            try:
                rows = question.element.find_elements(By.CSS_SELECTOR, 'tbody tr.ant-table-row:not(.category-name)')
                if row_index >= len(rows):
                    break
                row = rows[row_index]

                word = ""
                try:
                    word = row.find_element(By.CSS_SELECTOR, '.content-text').text.strip()
                except:
                    pass

                got_it_cell = row.find_element(By.CSS_SELECTOR, 'td:nth-child(2)')
                icon = got_it_cell.find_element(By.CSS_SELECTOR, '.anticon')
                icon_class = icon.get_attribute('class') or ''
                aria_label = (icon.get_attribute('aria-label') or '').lower()

                if 'anticon-border' not in icon_class and aria_label != 'border':
                    continue

                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", icon)
                if self.stop_requested.wait(0.1):
                    return False

                if WebDriverHelper.safe_click(self.driver, icon):
                    clicked += 1
                    print(f"      勾选: {word or clicked}")
                else:
                    self.driver.execute_script("arguments[0].click();", icon)
                    clicked += 1
                    print(f"      JS勾选: {word or clicked}")

                if self.stop_requested.wait(0.1):
                    return False
            except Exception as e:
                print(f"      勾选失败: {str(e)[:50]}")
                continue

        print(f"     Self-check 完成，共勾选 {clicked} 项")
        return True


class VideoHandler(ContentHandler):

    def __init__(self, driver, config: Config, stop_requested: threading.Event):
        self.driver = driver
        self.config = config
        self.stop_requested = stop_requested
        self.popup_monitor_thread = None
        self.stop_monitoring = threading.Event()

        self.transcriber = AudioTranscriber()

        ai_ready = bool(
            (getattr(config, 'api_key', '') or '').strip()
            and (getattr(config, 'base_url', '') or '').strip()
            and (getattr(config, 'model', '') or '').strip()
        )
        self.analyzer_client = OpenAI(
            api_key=config.api_key,
            base_url=config.base_url
        ) if ai_ready else None

        self.video_transcript = ""
        self.current_video_url = ""
        self.skip_transcription = False
        self._transcript_lock = threading.Lock()
        self._handling_popup = threading.Event()
        self._preprocessed_video_marker: Optional[Dict[str, Any]] = None
        self._active_tab_key: str = ""

    def apply_config(self, config: Config) -> None:
        """保存配置后原地热更新视频弹题分析用的 AI 客户端；转写缓存与监控线程保持不动。"""
        old = getattr(self, 'config', None)
        old_endpoint = (getattr(old, 'api_key', None), getattr(old, 'base_url', None))
        self.config = config
        ai_ready = bool(
            (getattr(config, 'api_key', '') or '').strip()
            and (getattr(config, 'base_url', '') or '').strip()
            and (getattr(config, 'model', '') or '').strip()
        )
        if not ai_ready:
            self.analyzer_client = None
        elif (getattr(self, 'analyzer_client', None) is None
              or old_endpoint != (config.api_key, config.base_url)):
            self.analyzer_client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    @staticmethod
    def _normalize_video_url(url: str) -> str:
        return (url or '').strip().split('#')[0]

    def set_active_tab(self, tab_key: str) -> None:
        self._active_tab_key = (tab_key or '').strip()

    def clear_preprocessed_played(self) -> None:
        self._preprocessed_video_marker = None

    def mark_preprocessed_played(
        self,
        video_key: str = "",
        video_url: str = "",
        tab_key: str = "",
        video_element=None,
    ) -> None:
        self._preprocessed_video_marker = {
            'video_key': (video_key or '').strip(),
            'video_url': self._normalize_video_url(video_url),
            'tab_key': (tab_key or '').strip(),
            'video_element': video_element,
        }

    def _consume_preprocessed_played(self) -> bool:
        marker = getattr(self, '_preprocessed_video_marker', None)
        if not marker:
            return False
        self._preprocessed_video_marker = None

        active_tab_key = (getattr(self, '_active_tab_key', '') or '').strip()
        marker_tab_key = (marker.get('tab_key') or '').strip()
        if active_tab_key and marker_tab_key and active_tab_key != marker_tab_key:
            return False

        try:
            info = self._get_video_info() or {}
        except Exception:
            info = {}

        current_url = self._normalize_video_url(info.get('url', ''))
        marker_url = (marker.get('video_url') or '').strip()
        if marker_url and current_url and marker_url == current_url:
            return True

        marker_el = marker.get('video_element')
        current_el = info.get('element')
        if marker_el is not None and current_el is not None and marker_el == current_el:
            return True

        if active_tab_key and marker_tab_key and active_tab_key == marker_tab_key:
            return True

        return False

    def _play_video_and_handle_popups(self, on_transcript: Optional[Callable[[str], None]] = None):
        if self.stop_requested.is_set():
            return False
        video_info = self._get_video_info()
        if not video_info:
            print("      未找到视频元素")
            return False

        video_url = video_info.get('url', '')
        duration = video_info.get('duration', 0)

        if video_url != self.current_video_url:
            self.current_video_url = video_url
            self.video_transcript = ""
        if self.video_transcript:
            print(f"      使用已缓存的视频转录（{len(self.video_transcript)}字符）")
        elif not self.skip_transcription:
            self.video_transcript = self._transcribe_video(video_url, duration)
        if self.stop_requested.is_set():
            return False
        if on_transcript:
            try:
                on_transcript(self.video_transcript)
            except Exception as exc:
                print(f"      预取答案启动失败: {str(exc)[:60]}")
        self.stop_monitoring.clear()
        handling_popup = getattr(self, '_handling_popup', None)
        if handling_popup is not None:
            handling_popup.clear()
        self.popup_monitor_thread = threading.Thread(
            target=self._monitor_popup_questions,
            daemon=True
        )
        self.popup_monitor_thread.start()

        try:
            completed = self._play_video(duration)
            if completed and not self.stop_requested.is_set():
                print("      视频播放完成")
                return True
            return False
        finally:
            self.stop_monitoring.set()
            if self.popup_monitor_thread.is_alive():
                self.popup_monitor_thread.join(timeout=1)

    def can_handle(self, question: Question) -> bool:
        return question.q_type == QuestionType.VIDEO

    def handle(self, question: Question) -> bool:
        if self._consume_preprocessed_played():
            print("     视频已在预处理阶段播放完成，跳过重复播放")
            return True

        if self._check_video_completed():
            print("     视频已标记为完成，跳过")
            return True

        print("     视频页面，开始处理...")
        return self._play_video_and_handle_popups()

    def _get_video_info(self) -> Optional[Dict]:
        try:
            video = self.driver.find_element(By.TAG_NAME, 'video')
            url = video.get_attribute('src') or ''

            if not url:
                sources = video.find_elements(By.TAG_NAME, 'source')
                for source in sources:
                    url = source.get_attribute('src')
                    if url:
                        break

            duration = self.driver.execute_script("return arguments[0].duration;", video)

            return {
                'url': url,
                'duration': duration or 0,
                'element': video
            }
        except:
            return None

    def _transcribe_video(self, video_url: str, duration: float) -> str:
        if not video_url:
            return ""

        print(f"     开始识别视频音频（时长: {int(duration)}秒）...")

        try:
            transcript = self.transcriber.transcribe(video_url, language="en")

            if transcript:
                preview = transcript[:200] + "..." if len(transcript) > 200 else transcript
                print(f"     识别成功: {preview}")
                return transcript
            else:
                print("     未能识别音频内容")
                return ""

        except Exception as e:
            print(f"     音频识别失败: {str(e)[:50]}")
            return ""

    def ensure_transcript(self, video_url: str = "") -> str:
        url = video_url or self.current_video_url
        if not url:
            info = self._get_video_info() or {}
            url = info.get('url', '')
        url = (url or '').split('#')[0]
        if not url:
            return ""
        with self._transcript_lock:
            if url != self.current_video_url.split('#')[0]:
                self.video_transcript = ""
            if self.video_transcript:
                return self.video_transcript
            self.current_video_url = url
            print("     补做视频转写...")
            self.video_transcript = self._transcribe_video(url, 0)
            return self.video_transcript

    def _play_video(self, duration: float):
        video = None
        try:
            video = self.driver.find_element(By.TAG_NAME, 'video')

            if duration > 0:
                print(f"      【播放】开始播放视频（{int(duration)} 秒，2 倍速）...")
                self.driver.execute_script("""
                    arguments[0].playbackRate = 2.0;
                    arguments[0].muted = true;
                    arguments[0].play();
                """, video)

                return self._wait_for_video_complete(video, duration)
            else:
                self.driver.execute_script("""
                    arguments[0].playbackRate = 2.0;
                    arguments[0].muted = true;
                    arguments[0].play();
                """, video)
                return self._wait_for_video_complete(video, duration)

        except Exception as e:
            print(f"       视频播放失败: {str(e)[:50]}")
            return False

        finally:
            if self.stop_requested.is_set() and video is not None:
                try:
                    self.driver.execute_script("arguments[0].pause();", video)
                except Exception:
                    pass

    def _monitor_popup_questions(self):
        print("      [监视器] 开始监视弹窗...")
        check_interval = 0.5
        processed_popups = set()

        while not self.stop_monitoring.is_set() and not self.stop_requested.is_set():
            try:
                popup = self._find_popup_question()

                if popup and popup.is_displayed():
                    popup_id = self._get_popup_id(popup)

                    if popup_id in processed_popups:
                        if self.stop_requested.wait(0.5):
                            break
                        continue

                    print("      [监视器]  检测到新弹窗题目！")
                    handling_popup = getattr(self, '_handling_popup', None)
                    if handling_popup is not None:
                        handling_popup.set()
                    try:
                        question_data = self._parse_popup_question(popup)

                        if not question_data:
                            print("      [监视器]  未能解析题目")
                            continue

                        if question_data['options'] and not self.video_transcript:
                            self.ensure_transcript()
                        if self.video_transcript and question_data['options']:
                            answer = self._intelligent_select_answer(question_data)
                        else:
                            answer = self._random_select(question_data)
                            print(f"      [监视器]  随机选择: {answer}")

                        if self.stop_requested.is_set() or self.stop_monitoring.is_set():
                            break
                        success = self._click_option(popup, answer)

                        if success:
                            print(f"      [监视器]  已选择: {answer}")
                            processed_popups.add(popup_id)
                            if self.stop_requested.wait(0.5) or self.stop_monitoring.is_set():
                                break
                            self._click_submit_if_exists(popup)
                            self.stop_requested.wait(1.0)
                            if not self.stop_requested.is_set() and not self.stop_monitoring.is_set():
                                remaining = self._find_popup_question()
                                if not (remaining and remaining.is_displayed()):
                                    if self._resume_video_if_paused():
                                        print("      [监视器]  弹窗处理后已恢复视频播放")
                        else:
                            print(f"      [监视器]  点击失败: {answer}")
                    finally:
                        if handling_popup is not None:
                            handling_popup.clear()

            except Exception as e:
                pass

            self.stop_monitoring.wait(check_interval)

        print("      [监视器] 已停止")

    def _find_popup_question(self) -> Optional[Any]:
        selectors = [
            '.video-box .popupBox .questionReplyBox',
            '.popupBox .question-common-abs-choice',
            '.questionReplyBox .question-common-abs-choice',
            '.video-popup .question-common-abs-choice',
            '.popupBox:has(.option)',
        ]

        for selector in selectors:
            try:
                elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for elem in elements:
                    if elem.is_displayed():
                        options = elem.find_elements(By.CSS_SELECTOR, '.option, .option-wrap .option')
                        if len(options) >= 2:
                            return elem
            except:
                continue
        return None

    def _get_popup_id(self, popup) -> str:
        try:
            text = popup.text
            return hashlib.md5(text[:200].encode()).hexdigest()[:16]
        except:
            return str(time.time())

    def _parse_popup_question(self, popup) -> Optional[Dict]:
        try:
            title_selectors = ['.ques-title', '.question-title', '.title', '.question-stem']
            title = ""
            for sel in title_selectors:
                try:
                    elem = popup.find_element(By.CSS_SELECTOR, sel)
                    title = elem.text.strip()
                    if title:
                        break
                except:
                    continue

            option_elems = popup.find_elements(By.CSS_SELECTOR,
                                               '.option.isNotReview, .option-wrap .option, .choice-option')

            options = []
            for i, opt_elem in enumerate(option_elems):
                try:
                    letter_selectors = ['.caption', '.index', '.option-label', '.choice-label']
                    letter = ""
                    for sel in letter_selectors:
                        try:
                            letter_elem = opt_elem.find_element(By.CSS_SELECTOR, sel)
                            letter = letter_elem.text.strip().replace('.', '').replace(')', '').upper()
                            if letter:
                                break
                        except:
                            continue

                    if not letter:
                        letter = chr(65 + i)

                    content_selectors = ['.content', '.option-content', '.text', '.choice-text']
                    content = ""
                    for sel in content_selectors:
                        try:
                            content_elem = opt_elem.find_element(By.CSS_SELECTOR, sel)
                            content = content_elem.text.strip()
                            if content:
                                break
                        except:
                            continue

                    if not content:
                        content = opt_elem.text.strip()

                    options.append({
                        'letter': letter,
                        'text': content,
                        'element': opt_elem
                    })

                except:
                    continue

            if not options:
                return None

            return {
                'question': title,
                'options': options
            }

        except Exception as e:
            print(f"      [监视器] 解析失败: {str(e)[:50]}")
            return None

    @staticmethod
    def _extract_popup_answer(answer_text: str, valid_letters: List[str]) -> Optional[str]:
        valid = [letter.upper() for letter in valid_letters if letter]
        if not valid:
            return None
        text = (answer_text or "").strip().upper()
        if not text:
            return None
        cleaned = re.sub(r'^[\s*`"\'()（）\[\]【】]+|[\s*`"\'()（）\[\]【】.。,:：!！]+$', '', text)
        if cleaned in valid:
            return cleaned
        for pattern in (
            r'(?:答案|选项|选择|CORRECT\s+ANSWER|FINAL\s+ANSWER|ANSWER)\s*(?:IS|为|是)?\s*[:：]?\s*[\(\[（【*]?\s*([A-H])\b',
            r'\b([A-H])\b',
        ):
            matches = [m for m in re.findall(pattern, text) if m in valid]
            if matches:
                return matches[-1]
        return None

    def _intelligent_select_answer(self, question_data: Dict) -> str:
        question = question_data['question']
        options = question_data['options']

        # 局部引用：保存配置热更新时可能替换 analyzer_client / config。
        analyzer_client = getattr(self, 'analyzer_client', None)
        config = getattr(self, 'config', None)
        if analyzer_client is None:
            print("      [监视器] 未配置 AI 接口，使用关键词匹配")
            return self._keyword_match(question, options)

        print(f"      [监视器]  分析问题: {question[:50]}...")
        prompt = self._build_analysis_prompt(question, options)

        configured_model = getattr(config, 'model', '') or 'kimi-k2-turbo-preview'
        configured_temp = getattr(config, 'temperature', 0.1)
        try:
            configured_max = int(getattr(config, 'max_tokens', 2048) or 2048)
        except (TypeError, ValueError):
            configured_max = 2048
        popup_max_tokens = min(max(configured_max, 512), 2048) if configured_max > 0 else 1024

        try:
            response = analyzer_client.chat.completions.create(
                model=configured_model,
                messages=[
                    {
                        "role": "system",
                        "content": "你是视频理解助手。根据视频内容选择最正确的答案，只返回选项字母，不要解释。"
                    },
                    {"role": "user", "content": prompt}
                ],
                temperature=configured_temp,
                max_tokens=popup_max_tokens
            )

            answer_text = (response.choices[0].message.content or "").strip().upper()

            valid_letters = [opt['letter'] for opt in options]
            letter = self._extract_popup_answer(answer_text, valid_letters)
            if letter:
                print(f"      [监视器]  AI选择: {letter}")
                return letter

            return self._keyword_match(question, options)

        except Exception as e:
            print(f"      [监视器]  AI分析失败: {str(e)[:50]}，使用关键词匹配")
            return self._keyword_match(question, options)

    def _build_analysis_prompt(self, question: str, options: List[Dict]) -> str:
        transcript = self.video_transcript[:2000] if len(self.video_transcript) > 2000 else self.video_transcript

        prompt = f"""【视频内容】
        {transcript}

        【问题】
        {question}

        【选项】
        """
        for opt in options:
            prompt += f"{opt['letter']}. {opt['text']}\n"

        prompt += """
        【任务】
        根据视频内容，选择最正确的答案。只返回选项字母（如：A 或 B），不要任何解释。

        答案："""

        return prompt

    def _keyword_match(self, question: str, options: List[Dict]) -> str:
        transcript_lower = self.video_transcript.lower()
        question_lower = question.lower()

        best_option = None
        best_score = -1

        for opt in options:
            opt_text = opt['text'].lower()
            score = 0
            score += transcript_lower.count(opt_text) * 2

            keywords = [w for w in opt_text.split() if len(w) > 3]
            for kw in keywords:
                if kw in transcript_lower:
                    score += 1

            if any(word in question_lower for word in opt_text.split()[:3]):
                score += 3

            if score > best_score:
                best_score = score
                best_option = opt

        if best_option:
            print(f"      [监视器]  关键词匹配: {best_option['letter']} (得分: {best_score})")
            return best_option['letter']

        return options[0]['letter'] if options else "A"

    def _random_select(self, question_data: Dict) -> str:
        options = question_data.get('options', [])
        if not options:
            return "C"
        choice = random.choice(options)
        return choice['letter']

    def _click_option(self, popup, answer: str) -> bool:
        try:
            option_elems = popup.find_elements(By.CSS_SELECTOR,
                                               '.option.isNotReview, .option-wrap .option')

            for opt_elem in option_elems:
                try:
                    letter_selectors = ['.caption', '.index', '.option-label']
                    letter = ""
                    for sel in letter_selectors:
                        try:
                            letter_elem = opt_elem.find_element(By.CSS_SELECTOR, sel)
                            letter = letter_elem.text.strip().replace('.', '').replace(')', '').upper()
                            if letter:
                                break
                        except:
                            continue

                    if letter == answer.upper():
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({block: 'center', behavior: 'smooth'});",
                            opt_elem
                        )
                        time.sleep(0.2)

                        try:
                            opt_elem.click()
                        except:
                            self.driver.execute_script("arguments[0].click();", opt_elem)

                        return True

                except:
                    continue

            try:
                idx = ord(answer.upper()) - ord('A')
                if 0 <= idx < len(option_elems):
                    opt_elem = option_elems[idx]
                    self.driver.execute_script(
                        "arguments[0].scrollIntoView({block: 'center', behavior: 'smooth'});",
                        opt_elem
                    )
                    time.sleep(0.2)
                    opt_elem.click()
                    return True
            except:
                pass

            return False

        except Exception as e:
            print(f"      [监视器] 点击失败: {str(e)[:50]}")
            return False

    def _click_submit_if_exists(self, popup):
        submit_selectors = [
            '.submit-btn', '.confirm-btn', '.ok-btn',
            'button[type="submit"]', '.popup-submit',
            '.questionReplyBox .submit'
        ]

        for selector in submit_selectors:
            try:
                btn = popup.find_element(By.CSS_SELECTOR, selector)
                if btn.is_displayed():
                    btn.click()
                    print("      [监视器]  已提交")
                    return True
            except:
                continue
        return False

    def _resume_video_if_paused(self, video=None) -> bool:
        try:
            target = video if video is not None else self.driver.find_element(By.TAG_NAME, 'video')
            resumed = self.driver.execute_script("""
                const v = arguments[0];
                if (!v || v.ended || !v.paused) return false;
                v.playbackRate = 2.0;
                v.muted = true;
                const p = v.play();
                if (p && typeof p.catch === 'function') p.catch(() => {});
                return true;
            """, target)
            return bool(resumed)
        except Exception:
            return False

    STALL_ABORT_SECONDS = 90.0

    def _wait_for_video_complete(self, video, duration: float):
        max_wait = (duration / 2 + 30) if duration and duration > 0 else 60
        start_time = time.time()
        last_progress = 0
        last_current = None
        stall_since = None
        hard_stall_since = start_time
        popup_paused_total = 0.0
        max_popup_wait = 300.0
        popup_pause_start = None
        handling_popup = getattr(self, '_handling_popup', None)

        while True:
            now = time.time()
            if handling_popup is not None and handling_popup.is_set():
                if popup_pause_start is None:
                    popup_pause_start = now
                if popup_paused_total + (now - popup_pause_start) < max_popup_wait:
                    if self.stop_requested.is_set() or self.stop_monitoring.is_set():
                        break
                    if self.stop_requested.wait(0.5):
                        break
                    continue
            elif popup_pause_start is not None:
                popup_paused_total += min(now - popup_pause_start, max(0.0, max_popup_wait - popup_paused_total))
                popup_pause_start = None
                stall_since = now
                hard_stall_since = now

            if now - start_time - popup_paused_total >= max_wait:
                break

            try:
                if self.stop_requested.is_set() or self.stop_monitoring.is_set():
                    break

                state = self.driver.execute_script(
                    "const v = arguments[0]; return {current: v.currentTime, ended: !!v.ended, duration: Number.isFinite(v.duration) ? v.duration : 0};",
                    video,
                )
                if not isinstance(state, dict):
                    break
                current = state.get('current')
                ended = bool(state.get('ended'))

                if ended:
                    print(f"       视频播放完成")
                    return True

                if not duration or duration <= 0:
                    detected = state.get('duration')
                    if isinstance(detected, (int, float)) and detected > 0:
                        duration = float(detected)
                        max_wait = duration / 2 + 30

                if last_current is None or current != last_current:
                    last_current = current
                    stall_since = now
                    hard_stall_since = now
                else:
                    if (handling_popup is None or not handling_popup.is_set()) and now - hard_stall_since >= self.STALL_ABORT_SECONDS:
                        print("      视频播放连续停滞超过 90 秒，提前结束当前任务（已保留勾选）")
                        return False
                    if stall_since is not None and now - stall_since >= 3:
                        if handling_popup is None or not handling_popup.is_set():
                            popup = None
                            try:
                                popup = self._find_popup_question()
                            except Exception:
                                popup = None
                            if not (popup and popup.is_displayed()):
                                if self._resume_video_if_paused(video):
                                    print("      检测到视频已暂停，已尝试恢复播放")
                        stall_since = now

                elapsed = int(time.time() - start_time - popup_paused_total)
                if elapsed - last_progress >= 5:
                    print(f"      播放进度: {int(current or 0)}/{int(duration)} 秒")
                    last_progress = elapsed

                if self.stop_requested.wait(0.5):
                    break

            except:
                break

        return False

    def _check_video_completed(self) -> bool:
        try:
            indicators = [
                '.video-completed', '.watched', '.finished',
                '[class*="completed"]', '[class*="finished"]'
            ]
            for indicator in indicators:
                if self.driver.find_elements(By.CSS_SELECTOR, indicator):
                    return True
            return False
        except:
            return False


class FlashcardHandler(ContentHandler):

    def __init__(self, driver, stop_requested: threading.Event):
        self.driver = driver
        self.stop_requested = stop_requested

    def can_handle(self, question: Question) -> bool:
        return question.q_type == QuestionType.VOCABULARY_FLASHCARD

    def handle(self, question: Question) -> bool:
        print("     处理单词闪卡...")
        max_cards = 100
        clicked = 0
        if self.stop_requested.wait(2):
            return False
        for i in range(max_cards):
            if self.stop_requested.is_set():
                return False
            try:
                next_btn = self._find_next_button()
                if not next_btn:
                    print(f"      未找到下一个按钮，可能已完成（已点击{clicked}个）")
                    break
                if not next_btn.is_displayed() or not next_btn.is_enabled():
                    print(f"      按钮不可用，完成")
                    break
                try:
                    disabled_next_button = self.driver.find_element(By.CSS_SELECTOR, '.action.next.disabled')
                    if disabled_next_button:
                        break
                except:
                    pass
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', behavior: 'smooth'});",
                    next_btn
                )
                if self.stop_requested.wait(0.5):
                    return False
                try:
                    next_btn.click()
                except:
                    self.driver.execute_script("arguments[0].click();", next_btn)
                clicked += 1
                if self.stop_requested.wait(0.5):
                    return False
                current_word = self.driver.find_element(By.XPATH,
                                                        '//*[@id="question-vocabulary-base-id"]/div/div[2]/div')
                print(f" 学习{current_word.text}")
            except Exception as e:
                error_msg = str(e)
                print(f"      处理闪卡失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                if self.stop_requested.wait(1):
                    return False
                continue

        print(f"     单词闪卡完成，共 {clicked} 个")
        return True

    def _find_next_button(self):
        selectors = [
            '.vocActions .next',
            '.action.next',
            '.next-btn',
            '.vocabulary-actions .next',
            'button.next',
            '.flashcard-next',
            '[class*="next"]:not([class*="disabled"])',
        ]

        for selector in selectors:
            try:
                elems = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for elem in elems:
                    if elem.is_displayed():
                        return elem
            except:
                continue
        return None
