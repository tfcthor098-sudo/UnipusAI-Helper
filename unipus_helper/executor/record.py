"""AnswerExecutor 的 RecordMixin（整理方案 01 的 4.3 从 unipus_helper/answer_executor.py 原样搬来）：录音、朗读、词汇跟读、角色扮演：录音按钮与行状态、TTS 合成与播放、评分等待、录音弹窗。

方法仍挂在 AnswerExecutor 上，self.xxx 互相调用不变；对外仍从 unipus_helper.answer_executor 导入 AnswerExecutor。
测试要替换本模块用到的全局名（如 ActionChains、WebDriverWait），patch 要打在本模块上。
"""
import re
import time
import base64
import urllib.request
from typing import List, Optional, Dict, Any

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.app_runtime import logger
from unipus_helper.question_models import Question
from unipus_helper.text_rules import CJK_CHAR_PATTERN
from unipus_helper.page_scripts import (
    VOCAB_CARD_JS, VOCAB_NEXT_JS, record_button_selectors, find_record_buttons, RECORD_MIC_JS,
    RECORD_ROW_STATE_JS, ORAL_ALOUD_STATE_JS,
)
from unipus_helper.web_helper import WebDriverHelper
from unipus_helper.tts import TTSEngine


class RecordMixin:
    RECORD_LEAD_PAD = 0.8
    RECORD_RETRY_PAD = 1.3
    RECORD_MIN_SCORE = 60
    RECORD_MAX_SECONDS = 105.0
    RECORD_AUDIO_CACHE: Dict[str, bytes] = {}

    def _answer_record(self, q: Question, answer: str = "") -> bool:
        items = list(q.record_items or [])
        if not items:
            print("\t没有找到录音条目")
            return False
        if items[0].get('role_play'):
            return self._answer_role_play(q)
        if items[0].get('vocab'):
            return self._answer_vocabulary_read_aloud(q)

        self._dismiss_record_popup()
        probe = self.driver.execute_async_script(RECORD_MIC_JS, "", self.RECORD_LEAD_PAD, 0)
        if not probe or not probe.get("ok"):
            print(f"\t录音注入初始化失败: {probe}")
            return False

        texts = self._record_speech_texts(q, answer)
        if not any((item.get('url') or '').strip() for item in items):
            print("\t录音题没有原声，用 TTS 朗读页面原文")

        for idx in range(len(items)):
            try:
                self._record_one_item(q, idx, texts)
            except Exception as exc:
                print(f"\t第 {idx + 1} 条录音失败: {str(exc)[:80]}")
                logger.error("录音题执行失败", exc_info=True)

        missing = [i for i in range(len(items)) if not self._row_done(q, i)]
        if missing:
            print(f"\t有 {len(missing)} 条没有录制结果，补录: {[i + 1 for i in missing]}")
            for idx in missing:
                try:
                    self._record_one_item(q, idx, texts)
                except Exception:
                    logger.error("录音题补录失败", exc_info=True)

        done = sum(1 for i in range(len(items)) if self._row_done(q, i))
        print(f"\t录音题完成 {done}/{len(items)} 条")
        return done == len(items)

    ORAL_ALOUD_COUNTDOWN = 130
    ORAL_ALOUD_TIMEOUT = 420

    def _answer_oral_aloud(self, q: Question, answer: str = "") -> bool:
        if self.stop_requested.is_set():
            return False
        item = (q.record_items or [{}])[0]
        text = (item.get('text') or '').strip() or self._record_reading_text(q)
        if not text:
            print("\t朗读题没有读到原文，跳过")
            return False
        if not self._tts().enabled:
            print("\t朗读题需要 TTS，TTS 已关闭，跳过")
            return False
        state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
        if (state.get('score') or '').strip():
            print(f"\t朗读题已有得分 {state.get('score')}，跳过")
            return True
        data = self._speech_audio(text, self.RECORD_MAX_SECONDS)
        if not data:
            return False
        payload = base64.b64encode(data).decode('ascii')
        probe = self.driver.execute_async_script(
            RECORD_MIC_JS, payload, self.RECORD_LEAD_PAD, self.RECORD_MAX_SECONDS)
        if not probe or not probe.get('ok'):
            print(f"\t朗读音频注入失败: {probe}")
            return False
        self._oral_stop_after = float(probe.get('dur') or 0) + 1.0
        print("\t朗读题：开始强制流程（约 4 分钟）")
        if not self._oral_aloud_start(q):
            return False
        score = self._wait_oral_aloud(q)
        if score is None:
            print("\t朗读题等待超时，没有拿到分数")
            return False
        print(f"\t朗读题得分 {score}")
        return True

    def _oral_aloud_start(self, q: Question) -> bool:
        state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
        label = (state.get('btn') or '').strip()
        if state.get('recording') or (label and label != 'start'):
            return True
        try:
            button = q.element.find_element(By.CSS_SELECTOR, '.p-oral-aloud-button .button-start')
        except Exception:
            try:
                button = self.driver.find_element(
                    By.CSS_SELECTOR, '.p-oral-aloud-button .button-start')
            except Exception:
                print("\t找不到朗读题的 start 按钮")
                return False
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'})", button)
            time.sleep(0.3)
            button.click()
        except Exception as exc:
            print(f"\t点击 start 失败: {str(exc)[:60]}")
            return False
        return True

    def _wait_oral_aloud(self, q: Question) -> Optional[float]:
        start = time.time()
        active_start = None
        stopped = False
        while time.time() - start < self.ORAL_ALOUD_TIMEOUT:
            if self.stop_requested.is_set():
                return None
            try:
                state = self.driver.execute_script(ORAL_ALOUD_STATE_JS) or {}
            except Exception:
                state = {}
            raw = (state.get('score') or '').strip()
            if raw:
                try:
                    return float(raw)
                except ValueError:
                    return 0.0
            label = (state.get('timer') or state.get('btn') or '').strip()
            match = re.search(r'(\d{1,2}):(\d{2})', label)
            active = bool(match and (int(match.group(1)) > 0 or int(match.group(2)) > 0))
            if active:
                if active_start is None:
                    active_start = time.time()
                stop_after = getattr(self, '_oral_stop_after', 0.0)
                if not stopped and stop_after and time.time() - active_start >= stop_after:
                    stopped = True
                    try:
                        btn = q.element.find_element(By.CSS_SELECTOR, '.record-icon.button-record')
                        self.driver.execute_script('arguments[0].click()', btn)
                        print("\t朗读录音结束，点击停止")
                    except Exception:
                        try:
                            btn = self.driver.find_element(By.CSS_SELECTOR, '.record-icon.button-record')
                            self.driver.execute_script('arguments[0].click()', btn)
                            print("\t朗读录音结束，点击停止")
                        except Exception:
                            pass
            time.sleep(2)
        return None

    def _answer_vocabulary_read_aloud(self, q: Question) -> bool:
        if self.stop_requested.is_set():
            return False
        first = (q.record_items or [{}])[0]
        total = int(first.get('vocab_total') or 0) or 0
        if total <= 0:
            print("\t未读到词汇卡片总数，停止以免遗漏卡片")
            return False
        print(f"\t词汇跟读：共 {total} 张卡片，使用页面原声逐张跟读（不调用 AI）")

        self._dismiss_record_popup()
        probe = self.driver.execute_async_script(
            RECORD_MIC_JS, "", self.RECORD_LEAD_PAD, 0)
        if not probe or not probe.get("ok"):
            print(f"\t录音注入初始化失败: {probe}")
            return False

        try:
            current = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            if int(current.get('index') or 0) != 1:
                if not self.driver.execute_script(VOCAB_NEXT_JS, q.element, True):
                    print("\t无法返回第一张词汇卡片，停止")
                    return False
        except Exception:
            return False

        done = 0
        for index in range(1, total + 1):
            info = self._wait_vocab_card(q, index)
            if not info:
                print(f"\t第 {index} 张卡片尚未就绪，停止")
                break
            word = (info.get('word') or '').strip()
            ok = self._record_vocab_card(q, info)
            if not ok and not self.stop_requested.is_set():
                print(f"\t词汇跟读 [{index}/{total}] {word} 首次失败，重试一次...")
                if not self.stop_requested.wait(0.5):
                    retry_info = self._wait_vocab_card(q, index)
                    if retry_info and retry_info.get('recording'):
                        retry_info = self._stop_vocab_recording_if_active(q, retry_info)
                        if retry_info:
                            retry_info = self._wait_vocab_card(q, index)
                    if retry_info and not retry_info.get('recording'):
                        ok = self._record_vocab_card(q, retry_info)
                        info = retry_info
            print(f"\t词汇跟读 [{index}/{total}] {word} -> {'OK' if ok else '失败'}")
            if not ok or self.stop_requested.is_set():
                break
            done += 1
            if index == total:
                if int(info.get('slideCount') or 0) > total:
                    try:
                        self.driver.execute_script(VOCAB_NEXT_JS, q.element)
                        self.stop_requested.wait(1.5)
                    except Exception:
                        pass
                break

            try:
                moved = self.driver.execute_script(VOCAB_NEXT_JS, q.element)
            except Exception:
                moved = ''
            if not moved:
                print("\t找不到下一张卡片的切换方式，停止")
                break

        print(f"\t词汇跟读完成 {done}/{total} 张")
        return done == total and not self.stop_requested.is_set()

    def _stop_vocab_recording_if_active(self, q: Question, info: Optional[Dict] = None) -> Optional[Dict]:
        current = info
        if current is None:
            try:
                current = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            except Exception:
                return None
        if not current.get('recording'):
            return current
        buttons = self._vocab_record_buttons(q)
        if buttons:
            WebDriverHelper.safe_click(self.driver, buttons[0])
        for _ in range(12):
            if self.stop_requested.wait(0.25):
                return None
            try:
                latest = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
            except Exception:
                return None
            if latest and not latest.get('recording'):
                return latest
        return current

    def _wait_vocab_card(self, q: Question, index: int) -> Optional[Dict]:
        for _ in range(24):
            if self.stop_requested.is_set():
                return None
            try:
                info = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
                if (int(info.get('index') or 0) == index
                        and (info.get('word') or '').strip() and info.get('hasButton')
                        and self._vocab_record_buttons(q)):
                    return info
            except Exception:
                pass
            if self.stop_requested.wait(0.25):
                return None
        return None

    def _vocab_record_buttons(self, q: Question) -> List[Any]:
        try:
            slide = q.element.find_element(By.CSS_SELECTOR, '.swiper-slide-active')
            return find_record_buttons(self.driver, slide)
        except Exception:
            return []

    def _wait_vocab_upload(self, q: Question, baseline: Dict,
                           timeout: float = 30.0) -> bool:
        previous = set(baseline.get('recordings') or [])
        for _ in range(max(1, int(timeout * 4))):
            if self.stop_requested.is_set():
                return False
            try:
                info = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
                if info and (info.get('index') != baseline.get('index')
                             or info.get('word') != baseline.get('word')):
                    return False
                uploaded = any(src.startswith(('http://', 'https://')) and src not in previous
                               for src in info.get('recordings') or [])
                if uploaded and not info.get('recording'):
                    return True
            except Exception:
                pass
            if self.stop_requested.wait(0.25):
                return False
        return False

    def _record_vocab_card(self, q: Question, info: Dict) -> bool:
        if self.stop_requested.is_set():
            return False
        word = (info.get('word') or '').strip()
        raw = info.get('audio') or ''
        url = raw.split('#')[0].strip()
        duration = float(info.get('duration') or 0) or 1.2
        data = (self._download_record_audio(url) if url
                else self._speech_audio(word, 0))
        if not data:
            print(f"\t{word}: {'原声下载失败' if url else 'TTS 生成失败'}")
            return False

        payload = base64.b64encode(data).decode()
        state = self.driver.execute_async_script(
            RECORD_MIC_JS, payload, self.RECORD_LEAD_PAD, 0)
        if not state or not state.get('ok'):
            print(f"\t{word}: 音频注入失败 {state}")
            return False
        clip = float(state.get('dur') or 0) or (duration + self.RECORD_LEAD_PAD)

        try:
            baseline = self.driver.execute_script(VOCAB_CARD_JS, q.element) or {}
        except Exception:
            return False
        if baseline.get('index') != info.get('index') or baseline.get('word') != word:
            return False
        buttons = self._vocab_record_buttons(q)
        if not buttons:
            print(f"\t{word}: 没找到录音按钮")
            return False
        button = buttons[0]
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", button)
        except Exception:
            pass
        if self.stop_requested.wait(0.2):
            return False
        if not WebDriverHelper.safe_click(self.driver, button):
            print(f"\t{word}: 点击录音失败")
            return False
        interrupted = self.stop_requested.wait(clip + 0.8)
        buttons = self._vocab_record_buttons(q)
        if not buttons or not WebDriverHelper.safe_click(self.driver, buttons[0]):
            print(f"\t{word}: 点击停止失败")
            return False
        if interrupted or self.stop_requested.is_set():
            return False
        if not self._wait_vocab_upload(q, baseline):
            print(f"\t{word}: 未确认本次录音上传完成")
            return False
        return True

    def _record_row(self, item: Dict):
        row_index = (item or {}).get('row_index')
        if not isinstance(row_index, int) or row_index < 0:
            return None
        try:
            rows = self.driver.find_elements(By.CSS_SELECTOR, '.oral-study-sentence')
            if not rows:
                rows = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    '.question-video-dub-pc .question-common-abs-reply > .item')
        except Exception:
            return None
        if row_index >= len(rows):
            return None
        return rows[row_index]

    def _record_button(self, q: Question, idx: int = 0):
        items = q.record_items or []
        buttons = find_record_buttons(self.driver, q.element)
        if len(buttons) == len(items) and idx < len(buttons):
            return buttons[idx]
        row = self._record_row(items[idx] if idx < len(items) else {})
        if row is not None:
            row_buttons = find_record_buttons(self.driver, row)
            if row_buttons:
                return row_buttons[0]
        return buttons[idx] if idx < len(buttons) else None

    def _row_state(self, q: Question, idx: int) -> Optional[dict]:
        try:
            return self.driver.execute_script(
                RECORD_ROW_STATE_JS, q.element, idx, list(record_button_selectors()))
        except Exception:
            items = q.record_items or []
            row = self._record_row(items[idx]) if idx < len(items) else None
            if row is None:
                return None
            try:
                return self.driver.execute_script(
                    RECORD_ROW_STATE_JS, row, 0, list(record_button_selectors()))
            except Exception:
                return None

    @staticmethod
    def _row_recorded(state: dict, baseline: Optional[dict] = None) -> bool:
        if not state:
            return False
        if state.get('score') is not None:
            return True
        if state.get('recorded'):
            return True
        if baseline:
            return (state.get('blob') or 0) > (baseline.get('blob') or 0) or \
                   (state.get('uploaded') or 0) > (baseline.get('uploaded') or 0)
        return False

    def _row_done(self, q: Question, idx: int) -> bool:
        return self._row_recorded(self._row_state(q, idx) or {})

    def _record_reading_text(self, q: Question) -> str:
        parts = [(item.get('text') or '').strip() for item in (q.record_items or [])]
        joined = ' '.join(part for part in parts if part).strip()
        if joined:
            return joined[:600]
        lines = [(line or '').strip() for line in (q.text or '').splitlines()]
        english = [line for line in lines
                   if re.search(r'[A-Za-z]{3}', line)
                   and not CJK_CHAR_PATTERN.search(line)]
        return ' '.join(english)[:600]

    def _record_speech_texts(self, q: Question, answer: str) -> List[str]:
        count = len(q.record_items or [])
        if count <= 0:
            return []
        text = (answer or '').strip() or self._record_reading_text(q)
        texts = self._split_speech(text, count) if text and count > 1 else [text] * count
        return [(item.get('text') or '').strip() or texts[idx]
                for idx, item in enumerate(q.record_items)]

    @staticmethod
    def _split_speech(text: str, count: int) -> List[str]:
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', text or '') if s.strip()]
        if len(sentences) <= 1:
            return [text] + [''] * (count - 1)
        size = max(1, -(-len(sentences) // count))
        chunks = [' '.join(sentences[i:i + size]) for i in range(0, len(sentences), size)]
        chunks = [chunk for chunk in chunks if chunk]
        while len(chunks) < count:
            chunks.append('')
        return chunks[:count]

    def _tts(self) -> TTSEngine:
        if getattr(self, 'tts', None) is None:
            self.tts = TTSEngine()
        return self.tts

    def _speech_audio(self, text: str, idx: int) -> Optional[bytes]:
        text = (text or '').strip()
        if not text:
            print(f"\t第 {idx + 1} 条: 没有可朗读的稿件")
            return None
        engine = self._tts()
        fmt, data = engine.synthesize(text, self.RECORD_MAX_SECONDS)
        if not data:
            print(f"\t第 {idx + 1} 条: TTS 合成失败（{engine.last_error or '未知原因'}）")
            return None
        print(f"\t第 {idx + 1} 条: TTS 生成 {fmt} 音频 {len(data)} 字节")
        return data

    def _record_one_item(self, q: Question, idx: int, texts: Optional[List[str]] = None) -> bool:
        items = q.record_items or []
        if idx >= len(items):
            return False
        item = items[idx]
        url = (item.get('url') or '').strip()
        max_dur = 0.0
        if url:
            data = self._download_record_audio(url)
            if not data:
                print(f"\t第 {idx + 1} 条: 参考音频下载失败")
                return False
        else:
            text = texts[idx] if texts and idx < len(texts) else ''
            data = self._speech_audio(text, idx)
            if not data:
                return False
            max_dur = self.RECORD_MAX_SECONDS

        payload = base64.b64encode(data).decode()
        baseline = self._row_state(q, idx) or {}
        last_state = None
        pads = (self.RECORD_LEAD_PAD, self.RECORD_RETRY_PAD) if url else (self.RECORD_LEAD_PAD,)
        for pad in pads:
            state = self.driver.execute_async_script(RECORD_MIC_JS, payload, pad, max_dur)
            if not state or not state.get("ok"):
                print(f"\t第 {idx + 1} 条: 音频注入失败 {state}")
                return False
            clip = float(state.get("dur") or 0) or (float(item.get('duration') or 0) + pad)

            button = self._record_button(q, idx)
            if button is None:
                print(f"\t第 {idx + 1} 条: 录音按钮已消失")
                return False
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center'});", button)
            time.sleep(0.3)
            if not WebDriverHelper.safe_click(self.driver, button):
                print(f"\t第 {idx + 1} 条: 点击录音失败")
                return False
            time.sleep(clip + 1.0)
            stop_button = self._record_button(q, idx)
            if stop_button is None or not WebDriverHelper.safe_click(
                    self.driver, stop_button):
                print(f"\t第 {idx + 1} 条: 点击停止失败")

            timeout = max(30.0, min(120.0, clip * 1.2))
            last_state = self._wait_record_finish(q, idx, timeout=timeout, baseline=baseline)
            score = (last_state or {}).get('score')
            if score is None:
                if last_state and self._row_recorded(last_state, baseline):
                    print(f"\t第 {idx + 1} 条: 已录制（{clip:.1f}s，未返回分数）")
                    return True
                print(f"\t第 {idx + 1} 条: 未拿到录制结果（可能录音未被识别）")
            else:
                print(f"\t第 {idx + 1} 条: 得分 {score}")
                if int(score) >= self.RECORD_MIN_SCORE:
                    return True
            time.sleep(0.6)
            if last_state is None:
                break
        return bool(last_state) and self._row_recorded(last_state, baseline)

    def _wait_record_score(self, q: Question, idx: int, timeout: float = 20.0) -> Optional[int]:
        state = self._wait_record_finish(q, idx, timeout=timeout)
        return state.get('score') if state else None

    def _wait_record_finish(self, q: Question, idx: int, timeout: float = 25.0,
                            baseline: Optional[dict] = None) -> Optional[dict]:
        deadline = time.time() + timeout
        extra_stops = 0
        while time.time() < deadline:
            state = self._row_state(q, idx)
            if state and (state.get('score') is not None
                          or self._row_recorded(state, baseline)):
                return state
            if state and state.get('stop') and extra_stops < 2:
                extra_stops += 1
                try:
                    button = self._record_button(q, idx)
                    if button is not None:
                        WebDriverHelper.safe_click(self.driver, button)
                        print(f"\t第 {idx + 1} 条: 检测到仍在录音，补一次停止点击")
                except Exception:
                    pass
                time.sleep(1.5)
                continue
            time.sleep(0.5)
        return None

    def _answer_role_play(self, q: Question) -> bool:
        self._dismiss_record_popup()
        roles = [e for e in q.element.find_elements(By.CSS_SELECTOR, '.role-list label.label')
                 if e.is_displayed()]
        if roles and not WebDriverHelper.safe_click(self.driver, roles[0]):
            return False
        try:
            WebDriverWait(self.driver, 10).until(
                lambda d: any(e.is_displayed() for e in q.element.find_elements(
                    By.CSS_SELECTOR, '.role-reply .record-seat')))
            info = self.driver.execute_script("""
                const row = arguments[0].querySelector('.role-reply .list-item-review');
                if (!row) return null;
                let fiber = row[Object.keys(row).find(k => k.startsWith('__reactFiber'))];
                while (fiber && !(fiber.memoizedProps || {}).question) fiber = fiber.return;
                const question = fiber && fiber.memoizedProps.question;
                const selected = arguments[0].querySelector('.role-reply .score:not(.hide)');
                const role = selected && selected.closest('.list-item-review').querySelector('.role');
                if (!question || !role) return null;
                const children = question.children || [];
                return {lines: children.filter(x => x.role && x.role.name === role.textContent.trim())
                    .map(x => ({url: (x.contents || []).find(c => c.type === 1 && c.path)?.path || ''})),
                    seconds: children.reduce((s, x) => s + ((x.config || {}).recordTime || 0) / 1000, 0)};
            """, q.element)
            if not info or not info.get('lines'):
                print('\t无法读取角色台词')
                return False
            clips = []
            for line in info['lines']:
                data = self._download_record_audio((line.get('url') or '').split('#')[0])
                if not data:
                    print('\t角色台词缺少参考音频')
                    return False
                clips.append(base64.b64encode(data).decode())
            prepared = self.driver.execute_async_script("""
                const done = arguments[arguments.length - 1], api = window.__ucRec;
                if (!api) { done(false); return; }
                (async () => {
                    const queue = [];
                    for (const b64 of arguments[0]) {
                        const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
                        queue.push(await api.ctxOf().decodeAudioData(bytes.buffer));
                    }
                    api.rolePlayStream = api.stream;
                    api.rolePlayQueue = queue;
                    api.stream = function () {
                        api.buf = api.rolePlayQueue.shift() || null;
                        return api.rolePlayStream();
                    };
                    done(true);
                })().catch(() => done(false));
            """, clips)
            if not prepared:
                print('\t角色台词音频初始化失败')
                return False
            started = False
            try:
                seat = q.element.find_element(By.CSS_SELECTOR, '.role-reply .record-seat')
                if not WebDriverHelper.safe_click(self.driver, seat):
                    return False
                started = True
                deadline = time.time() + max(90, min(600, info.get('seconds', 0) * 2 + 60))
                while time.time() < deadline and not self.stop_requested.is_set():
                    state = self.driver.execute_script("""
                        const root = arguments[0], api = window.__ucRec;
                        const rows = [...root.querySelectorAll('.role-play-quiz .list-item-review')];
                        const scores = [...root.querySelectorAll('.role-play-quiz .score:not(.hide)')];
                        const audio = root.querySelector('.role-reply audio');
                        return {left: api.rolePlayQueue.length,
                            scores: scores.map(x => x.textContent.trim()),
                            finished: rows.length && rows[rows.length - 1].classList.contains('active') &&
                                (!audio || audio.paused || audio.ended)};
                    """, q.element)
                    if (state['left'] == 0 and len(state['scores']) == len(clips)
                            and all(state['scores']) and state['finished']):
                        print(f"\t角色扮演录音完成，得分: {', '.join(state['scores'])}")
                        started = False
                        return True
                    self.stop_requested.wait(0.5)
                print('\t角色扮演录音未完成')
                return False
            finally:
                if started:
                    buttons = q.element.find_elements(By.CSS_SELECTOR, '.role-reply .pre-page-btn')
                    if buttons:
                        WebDriverHelper.safe_click(self.driver, buttons[0])
                self.driver.execute_script("""
                    const api = window.__ucRec;
                    if (api && api.rolePlayStream) {
                        api.stream = api.rolePlayStream;
                        delete api.rolePlayStream;
                        delete api.rolePlayQueue;
                        api.buf = null;
                    }
                """)
        except Exception as exc:
            print(f'\t角色扮演处理失败: {str(exc)[:100]}')
            return False

    def _download_record_audio(self, url: str) -> Optional[bytes]:
        if not url:
            return None
        cached = self.RECORD_AUDIO_CACHE.get(url)
        if cached:
            return cached
        try:
            request = urllib.request.Request(url, headers={
                'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                               'AppleWebKit/537.36 (KHTML, like Gecko) '
                               'Chrome/120.0 Safari/537.36'),
                'Referer': 'https://ucontent.unipus.cn/',
            })
            with urllib.request.urlopen(request, timeout=20) as response:
                data = response.read()
            if data:
                if len(self.RECORD_AUDIO_CACHE) >= 64:
                    self.RECORD_AUDIO_CACHE.clear()
                self.RECORD_AUDIO_CACHE[url] = data
                return data
        except Exception as exc:
            print(f"\t参考音频下载失败: {str(exc)[:80]}")
        return None

    def _dismiss_record_popup(self):
        try:
            self.driver.execute_script(r"""
                const vis = el => {
                    if (!el || !el.getClientRects || !el.getClientRects().length) return false;
                    const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    return !st || (st.display !== 'none' && st.visibility !== 'hidden');
                };
                const blocked = /退出|登出|注销|重新登录|登录已|登录失效|登录过期|其他地方|其他设备|异地|提交|交卷|重置|删除|离开|取消作答/;
                const selectors = ['.system-info-cloud-ok-button',
                                   '.know-box .iKnow',
                                   '.ant-modal-close',
                                   '.ant-modal-confirm-btns .ant-btn-primary'];
                for (const sel of selectors) {
                    const btn = document.querySelector(sel);
                    if (!vis(btn)) continue;
                    if (sel === '.ant-modal-confirm-btns .ant-btn-primary') {
                        const modal = btn.closest('.ant-modal-confirm, .ant-modal-content, .ant-modal');
                        const text = ((modal && modal.innerText) || '').replace(/\s+/g, '');
                        if (blocked.test(text)) continue;
                    }
                    btn.click();
                }
            """)
            time.sleep(0.4)
        except Exception:
            pass
