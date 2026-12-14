"""AnswerExecutor 的 TextMixin（整理方案 01 的 4.3 从 unipus_helper/answer_executor.py 原样搬来）：文本题与 My voice：整段/分空写入与回读校验、写入不一致诊断、My voice 生成 PDF 并上传、答案截断提醒。

方法仍挂在 AnswerExecutor 上，self.xxx 互相调用不变；对外仍从 unipus_helper.answer_executor 导入 AnswerExecutor。
测试要替换本模块用到的全局名（如 ActionChains、WebDriverWait），patch 要打在本模块上。
"""
import os
import re
import tempfile
import time
from typing import List, Dict, Any

from selenium.webdriver.common.by import By

from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import trim_partial_translation_answer
from unipus_helper.web_helper import WebDriverHelper, raise_if_unrecoverable
from unipus_helper.writing_rules import strip_markdown


class TextMixin:
    def _fill_text(self, q: Question, answer: str) -> bool:
        if not q.inputs:
            return False

        expected_count = len(q.inputs)

        if expected_count == 1 and getattr(q, 'whole_text_answer', False):
            # 全页单题写作/简答：作文里自带的 1. 2. 分点也属于正文，不能当成题号截断。
            ans = self._clean_direct_text_answer(answer)
        elif expected_count == 1:
            ans = self._extract_answer_by_number(answer, q.number)
            if not ans and q.q_type == QuestionType.TEXT:
                direct = self._clean_direct_text_answer(answer)
                if len(direct) > len(ans):
                    ans = direct
            if not ans:
                answers = self._parse_banked_answer(answer, expected_count)
                ans = answers[0] if answers else ""
            self._warn_if_text_answer_truncated(q, answer, ans)
        else:
            answers = self._parse_banked_answer(answer, expected_count)
            success_count = 0
            for idx, (inp, ans) in enumerate(zip(q.inputs, answers), 1):
                if not ans:
                    print(f"\t题{idx}: (空)")
                    continue

                ans = strip_markdown(ans)
                print(f"\t题{idx}: {ans[:60]}...")
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                    inp
                )
                time.sleep(0.05)
                if self._fill_text_input_verified(inp, ans):
                    success_count += 1
                else:
                    print(f"\t题{idx}: 写入后校验失败")

            return len(answers) == expected_count and success_count == expected_count

        if ans:
            # 模型常把标题写成 **Notice**、# Title，原样提交会带着星号/井号；字数统计行也去掉。
            ans = strip_markdown(ans)
        if ans and q.q_type == QuestionType.MY_VOICE_TEXT:
            ans = self._limit_text_answer(ans, 500)
        if ans and q.q_type == QuestionType.TEXT and not getattr(self, '_exact_official_mode', False):
            trimmed = trim_partial_translation_answer(q.text, ans)
            if trimmed != ans:
                print(f"\t题{q.number}: 补全句子翻译只提交横线部分，已去掉题干原有英文")
                ans = trimmed

        print(f"\t题{q.number}（{len(ans)}字）: {ans[:60]}..." if ans else f"\t题{q.number}: (空)")

        if ans:
            inp = q.inputs[0]
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'});",
                inp
            )
            time.sleep(0.05)
            if not self._fill_text_input_verified(inp, ans):
                self.last_text_write_failed = True
                return False
            if q.q_type == QuestionType.MY_VOICE_TEXT:
                if not self._upload_my_voice_answer_file(q, ans):
                    return False
            return True

        return False

    def _fill_text_input_verified(self, inp, ans: str) -> bool:
        if self.typing_interval > 0:
            typed = WebDriverHelper.simulate_typing(
                self.driver, inp, ans, char_interval=self.typing_interval,
                stop_requested=self.stop_requested)
            if not typed:
                return False
        else:
            WebDriverHelper.simulate_typing(self.driver, inp, ans)
        time.sleep(0.15)
        if self._input_value_matches(inp, ans):
            return True

        if self.typing_interval > 0:
            # 逐字输入已经按学习节奏花完了时间；回读不一致时先留下诊断，再走下面的兜底同步完整答案，
            # 不能直接判失败——否则只会让上层重新请求 AI、再逐字打一遍，结果照旧。
            stop = getattr(self, 'stop_requested', None)
            if stop is not None and stop.is_set():
                return False
            print(f"\t逐字输入后回读不一致: {self._describe_text_mismatch(inp, ans)}")

        if len(ans) > WebDriverHelper.LONG_TEXT_JS_THRESHOLD:
            try:
                WebDriverHelper.ensure_focused(self.driver, inp, retries=2)
                WebDriverHelper.clear_input_verified(self.driver, inp)
                inp.send_keys(ans)
                self.driver.execute_script("""
                    arguments[0].dispatchEvent(new Event('input', {bubbles: true}));
                    arguments[0].dispatchEvent(new Event('change', {bubbles: true}));
                    arguments[0].dispatchEvent(new Event('blur', {bubbles: true}));
                """, inp)
                time.sleep(0.2)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)
            print("\t长文本输入未匹配，重试 JS 同步值")
            try:
                WebDriverHelper.set_value_via_js(self.driver, inp, ans, dispatch_blur=True)
                time.sleep(0.25)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)
        else:
            print("\t输入框为受控组件，使用 JS 同步值")
            try:
                WebDriverHelper.set_value_via_js(self.driver, inp, ans, dispatch_blur=True)
                time.sleep(0.25)
                if self._input_value_matches(inp, ans):
                    return True
            except Exception as exc:
                raise_if_unrecoverable(exc)

        print(f"\t文本写入校验失败: {self._describe_text_mismatch(inp, ans)}")
        return False

    def _describe_text_mismatch(self, inp, ans: str) -> str:
        """回读输入框，说明它和期望答案哪里不一样，便于从日志判断是截断、被改写还是没写进去。"""
        try:
            current = (inp.get_attribute('value') or '').replace('\r\n', '\n')
        except Exception as exc:
            raise_if_unrecoverable(exc)
            current = ''
        try:
            maxlength = inp.get_attribute('maxlength')
        except Exception as exc:
            raise_if_unrecoverable(exc)
            maxlength = None
        focused = WebDriverHelper._is_element_focused(self.driver, inp)
        # 页面整体有没有焦点：浏览器最小化或截图后 document.hasFocus() 为 False 时，send_keys 常被吞掉。
        try:
            page_focus = self.driver.execute_script("return document.hasFocus();")
        except Exception as exc:
            raise_if_unrecoverable(exc)
            page_focus = None
        page_focus = page_focus if isinstance(page_focus, bool) else '未知'
        expected = (ans or '').replace('\r\n', '\n')
        summary = (f"当前长度={len(current)}, 期望长度={len(expected)}, "
                   f"maxlength={maxlength or '无'}, 已聚焦={focused}, 页面有焦点={page_focus}")
        return f"{summary}; {self._text_difference(current.strip(), expected.strip())}"

    @staticmethod
    def _text_difference(current: str, expected: str, context: int = 20) -> str:
        if current == expected:
            return "内容一致"
        if not current:
            return "输入框为空"
        if re.sub(r'\s+', ' ', current) == re.sub(r'\s+', ' ', expected):
            return "只有空格/换行不同（页面改写了空白）"
        if expected.startswith(current):
            return f"页面只保留了前 {len(current)} 字（疑似被截断）"
        index = next((i for i, (a, b) in enumerate(zip(current, expected)) if a != b),
                     min(len(current), len(expected)))
        start = max(0, index - context)
        return (f"第 {index + 1} 字起不同: 页面{current[start:index + context]!r} "
                f"/ 答案{expected[start:index + context]!r}")

    @staticmethod
    def _input_value_matches(inp, ans: str, *, raise_on_read_error: bool = False) -> bool:
        try:
            current = (inp.get_attribute('value') or '').replace('\r\n', '\n')
            expected = (ans or '').replace('\r\n', '\n')
            return current.strip() == expected.strip()
        except Exception as exc:
            if raise_on_read_error:
                raise
            raise_if_unrecoverable(exc)
            return False

    def _upload_my_voice_answer_file(self, q: Question, answer: str) -> bool:
        try:
            if self._my_voice_has_uploaded_file(q):
                print("\tMy voice 已存在上传文件，跳过自动上传")
                return True

            file_input = q.element.find_element(By.CSS_SELECTOR, '.question-multi-file-upload input[type="file"]')
            file_path = self._create_my_voice_pdf(answer)
            self.driver.execute_script("""
                arguments[0].style.display = 'block';
                arguments[0].style.visibility = 'visible';
                arguments[0].style.opacity = 1;
                arguments[0].style.width = '1px';
                arguments[0].style.height = '1px';
            """, file_input)
            file_input.send_keys(file_path)
            print(f"\tMy voice 已上传附件: {os.path.basename(file_path)}")
            return self._wait_my_voice_upload_ready(q)
        except Exception as e:
            print(f"\tMy voice 附件上传失败: {str(e)[:80]}")
            return False

    def _my_voice_has_uploaded_file(self, q: Question) -> bool:
        try:
            media_list = q.element.find_element(By.CSS_SELECTOR, '.question-multi-file-upload .media-list')
            return bool(media_list.find_elements(By.XPATH, './*')) or bool(media_list.text.strip())
        except:
            return False

    def _my_voice_upload_status(self, q: Question) -> Dict[str, Any]:
        try:
            res = self.driver.execute_script("""
                const container = arguments[0];
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const vis = el => !!el && !!el.getClientRects().length;
                const root = (container && container.querySelector('.question-multi-file-upload')) || container;
                const mediaList = root && root.querySelector('.media-list');
                const items = mediaList ? [...mediaList.children].filter(el => vis(el) || clean(el.innerText)) : [];
                const mediaText = clean(mediaList && mediaList.innerText);
                const hasItem = items.length > 0 || !!mediaText;
                const doneItems = mediaList ? mediaList.querySelectorAll('.media-status-done').length : 0;
                const uploadingEls = mediaList ? [...mediaList.querySelectorAll(
                    '.media-status-uploading, .ant-progress, .ant-spin-spinning, [class*="progress"]'
                )].filter(vis) : [];
                const uploading = uploadingEls.length > 0 || (
                    doneItems === 0 && /上传中|uploading|\\b\\d{1,3}%/i.test(mediaText)
                );
                const toasts = [...document.querySelectorAll('.ant-message-notice')].filter(vis).map(el => clean(el.innerText)).join(' ');
                const modals = [...document.querySelectorAll('[role="dialog"], .ant-modal')].filter(vis).map(el => clean(el.innerText)).join(' ');
                const feedback = (toasts + ' ' + modals).trim();
                return {
                    has_item: hasItem,
                    uploading: uploading,
                    toast_success: /上传成功/.test(toasts) || (doneItems > 0 && !uploading),
                    toast_fail: /上传失败/.test(feedback),
                    fallback: false
                };
            """, q.element)
            if isinstance(res, dict):
                return res
        except Exception:
            pass
        return {
            'has_item': self._my_voice_has_uploaded_file(q),
            'uploading': False,
            'toast_success': False,
            'toast_fail': False,
            'fallback': True,
        }

    def _wait_my_voice_upload_ready(self, q: Question, timeout: int = 20) -> bool:
        start = time.monotonic()
        ready_since = None
        last_status: Dict[str, Any] = {}
        while time.monotonic() - start < timeout:
            status = self._my_voice_upload_status(q)
            last_status = status
            if status.get('toast_fail'):
                print("\tMy voice 附件上传失败")
                return False
            if status.get('has_item') and not status.get('uploading'):
                if status.get('toast_success') or status.get('fallback'):
                    time.sleep(0.4)
                    return True
                now = time.monotonic()
                if ready_since is None:
                    ready_since = now
                elif now - ready_since >= 1.5:
                    return True
            else:
                ready_since = None
            time.sleep(0.4)
        print(f"\tMy voice 附件上传超时（{timeout}s，has_item={last_status.get('has_item')}，"
              f"uploading={last_status.get('uploading')}），停止提交以避免漏传")
        return False

    def _create_my_voice_pdf(self, answer: str) -> str:
        filename = f"unipus_my_voice_{int(time.time())}.pdf"
        path = os.path.join(tempfile.gettempdir(), filename)
        lines = self._wrap_pdf_text(answer, 82)[:24]
        if not lines:
            lines = ["My voice answer"]

        text_ops = ["BT", "/F1 12 Tf", "72 760 Td", "16 TL"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            text_ops.append(f"({escaped}) Tj")
            text_ops.append("T*")
        text_ops.append("ET")
        stream = "\n".join(text_ops).encode("latin-1", errors="replace")

        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
        ]

        content = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for idx, obj in enumerate(objects, 1):
            offsets.append(len(content))
            content.extend(f"{idx} 0 obj\n".encode("ascii"))
            content.extend(obj)
            content.extend(b"\nendobj\n")

        xref_offset = len(content)
        content.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        content.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            content.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        content.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
        )

        with open(path, "wb") as f:
            f.write(content)
        return path

    @staticmethod
    def _wrap_pdf_text(text: str, width: int) -> List[str]:
        words = re.sub(r'\s+', ' ', text).strip().split(' ')
        lines = []
        current = ""
        for word in words:
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= width:
                current += " " + word
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines

    @classmethod
    def _warn_if_text_answer_truncated(cls, q: Question, answer: str, ans: str) -> bool:
        """单题回答被按题号提取后明显变短时提醒一行，便于第一时间发现误截断。

        回答里出现了其他行首题号（多题共用同一份回答）时属于正常拆分，不提醒。
        """
        if not ans or q.q_type not in (QuestionType.TEXT, QuestionType.MY_VOICE_TEXT):
            return False
        label = rf'(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?'
        numbers = {int(n) for n in re.findall(
            rf'(?:^|\n)[ \t]*{label}(?:空\s*|Blank\s*)?(\d{{1,3}})(?!\d)\s*{cls.NUMBER_SEPARATOR_PATTERN}',
            answer or '', re.I)}
        if numbers - {q.number}:
            return False
        original_len = len(cls._clean_direct_text_answer(answer))
        if original_len > 80 and len(ans) < original_len * 0.6:
            print(f"\t题{q.number}: 提醒：提取后只剩 {len(ans)} 字，明显短于 AI 原始回答 "
                  f"{original_len} 字，请确认答案是否被截断")
            return True
        return False

    @staticmethod
    def _limit_text_answer(answer: str, max_chars: int) -> str:
        answer = re.sub(r'\s+', ' ', answer).strip()
        if len(answer) <= max_chars:
            return answer

        clipped = answer[:max_chars].rstrip()
        sentence_end = max(clipped.rfind('.'), clipped.rfind('!'), clipped.rfind('?'))
        if sentence_end >= max_chars * 0.6:
            return clipped[:sentence_end + 1]
        return clipped
