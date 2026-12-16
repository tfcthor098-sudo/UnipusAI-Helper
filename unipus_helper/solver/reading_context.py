"""AISolver 的 ReadingContextMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：阅读材料与上下文：分段填空、阅读材料加载、词汇收集、口语稿、题目修复。"""
import re
import time
from typing import List, Optional, Dict, Callable
from urllib.parse import parse_qs, urlsplit

from selenium.webdriver.common.by import By

from unipus_helper import window_guard
from unipus_helper.course_catalog import select_course_unit
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import blank_cjk_hints, is_expression_bank_question
from unipus_helper.vocabulary import VocabularyStore
from unipus_helper.web_helper import WebDriverHelper, is_driver_unrecoverable_error, pause_popup_watcher
from unipus_helper.page_scripts import VOCAB_PAIRS_JS
from unipus_helper.tts import TTSEngine
from unipus_helper.page_waits import _wait_for_unit_container
from unipus_helper.writing_rules import count_english_words, question_writing_requirement, strip_markdown


class ReadingContextMixin:
    def _answer_chunked_fill(self, q: Question, directions: str = "", chunk_size: int = 8,
                             *, on_progress: Optional[Callable[[int, int], None]] = None) -> bool:
        total = len(q.inputs)
        if not total:
            return False
        filled = 0
        used_answers: List[str] = []
        print(f"    空位较多（{total} 个），拆成每 {chunk_size} 空一批作答")

        pending = [(start, min(start + chunk_size, total)) for start in range(0, total, chunk_size)]
        corpus = q.text or ""
        try:
            corpus += " " + " ".join(m.get('content', '') for m in self.ai_client.material_messages)
        except Exception:
            pass
        corpus_words = re.findall(r"[A-Za-z][A-Za-z'-]{2,}", corpus)
        word_bank = q.q_type == QuestionType.BANKED_CLOZE and bool(q.banked_options)
        while pending:
            if self._should_stop():
                return False
            start, end = pending.pop(0)
            sub_blanks = [dict(b) for b in q.banked_blanks[start:end]]
            for item in sub_blanks:
                hint = (item.get('hint') or '').strip()
                if not hint:
                    continue
                seen = []
                for word in corpus_words:
                    if word.lower().startswith(hint.lower()) and len(word) > len(hint):
                        if word.lower() not in [w.lower() for w in seen]:
                            seen.append(word)
                    if len(seen) >= 8:
                        break
                item['candidates'] = seen
            sub = Question(
                number=q.number,
                text=q.text,
                q_type=q.q_type,
                element=q.element,
                inputs=q.inputs[start:end],
                banked_blanks=sub_blanks,
                banked_options=q.banked_options,
                directions=q.directions,
            )
            prompt = self.prompt_builder.build([sub], directions)
            if not prompt:
                continue
            prompt += (f"\n本批只包含第 {start + 1}-{end} 空，请按这些空号作答，"
                       f"格式：{start + 1}.答案 {start + 2}.答案 ...")
            # 选词填空词库默认每词只用一次；作业页常常没有指示（directions 为空），也要告诉后面批次用过哪些。
            if used_answers and (word_bank or re.search(r'\b(?:only\s+once|once\s+only)\b',
                                                        q.directions or '', re.I)):
                prompt += ("\n【已用答案】前面批次已填入：" + "；".join(used_answers) +
                           "。词库里的每个表达只能用一次，本批不得重复使用，"
                           "请优先选取尚未使用的表达。")
            response = self.ai_client.ask(prompt, stop_requested=self.stop_requested,
                                          screenshot=self._question_screenshot([q]))
            if not response:
                if end - start > 2:
                    mid = (start + end) // 2
                    print(f"    第 {start + 1}-{end} 空无答案，拆成两批重试")
                    pending[0:0] = [(start, mid), (mid, end)]
                else:
                    retry_prompt = (f"【填空】请只回答第 {start + 1}-{end} 空，"
                                    f"每空一个答案（可以是多词短语），格式：{start + 1}.答案\n"
                                    f"{q.text[:1200]}")
                    for item in sub_blanks:
                        retry_prompt += f"\n空{item['index'] + 1}: 提示 {item.get('hint', '') or '无'}；前文 {item.get('context', '')[-80:]}"
                    response = self.ai_client.ask(retry_prompt, retry_count=1,
                                                  stop_requested=self.stop_requested)
                if not response:
                    print(f"    第 {start + 1}-{end} 空未拿到答案，跳过")
                    continue

            mapping = self._parse_numbered_map(response)
            chunk_answers = []
            chunk_hints = []
            for offset in range(len(sub.inputs)):
                global_no = start + offset + 1
                ans = mapping.get(global_no) or mapping.get(offset + 1) or ""
                hint = sub_blanks[offset].get('hint', '') if offset < len(sub_blanks) else ''
                chunk_answers.append(ans)
                chunk_hints.append(hint)
            for offset, inp in enumerate(sub.inputs):
                global_no = start + offset + 1
                ans = chunk_answers[offset]
                if not ans:
                    continue
                hint = chunk_hints[offset]
                ans = self.executor._strip_given_prefix(hint, ans)
                if word_bank and not getattr(self.executor, '_exact_official_mode', False):
                    # 和 AnswerExecutor._fill_banked_cloze 一致：写入词库里的原词。
                    matched = self.executor._match_to_option(
                        ans.strip().rstrip('.,;:'), q.banked_options, q.is_phrase_mode,
                        allow_rewrite=not is_expression_bank_question(q))
                    if isinstance(matched, str) and matched:
                        ans = matched
                try:
                    if self.executor._fill_text_input_verified(inp, ans):
                        filled += 1
                        used_answers.append(ans)
                        if on_progress is not None:
                            on_progress(filled, total)
                except Exception as exc:
                    print(f"    空{global_no} 写入失败: {str(exc)[:50]}")
            print(f"    第 {start + 1}-{end} 空已处理（累计 {filled}/{total}）")

        return filled == total

    @staticmethod
    def _parse_numbered_map(text: str) -> Dict[int, str]:
        result: Dict[int, str] = {}
        if not (text or '').strip():
            return result
        marker = re.compile(r'(?:^|[\s,;，；])(?:空\s*)?(\d{1,2})\s*[.、:：)）]')
        matches = list(marker.finditer(text))
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            value = text[match.end():end].strip().strip(' .,;，。；')
            if value:
                result.setdefault(int(match.group(1)), value)
        if not result:
            for line in (text or '').splitlines():
                cleaned = re.sub(r'^\s*(?:空\s*)?\d{1,2}\s*[.、:：)）]\s*', '', line)
                cleaned = cleaned.strip().strip(' .,;，。；')
                if cleaned:
                    result[len(result) + 1] = cleaned
        return result

    def _load_reading_context_for_current_page(self) -> bool:
        if getattr(self, '_reading_ctx_tried', False):
            return False
        self._reading_ctx_tried = True

        if self._load_learning_inline():
            return True

        url = self.driver.current_url or ""
        resource_id = ""
        try:
            query = parse_qs(urlsplit(url).query)
            resource_id = (query.get('courseResourceId') or [""])[0]
        except Exception:
            resource_id = ""
        if not resource_id:
            print("    搭配学习页：当前页没有 courseResourceId，跳过")
            return False

        unit_label = self._unit_label_from_page()
        if not unit_label:
            print("    搭配学习页：认不出当前单元，跳过")
            return False

        directory_url = f"https://ucloud.unipus.cn/app/cmgt/resource-detail/{resource_id}"
        print(f"    搭配学习页：当前单元 {unit_label}，准备读取同单元 Learning 页")
        try:
            self._context_reference_text = self.driver.find_element(By.TAG_NAME, 'body').text or ""
        except Exception:
            self._context_reference_text = ""
        return self._load_reading_context(directory_url, unit_label=unit_label)

    def _unit_label_from_page(self) -> str:
        try:
            body = self.driver.find_element(By.TAG_NAME, 'body').text or ""
        except Exception:
            return ""
        first_line = next((line.strip() for line in body.splitlines() if line.strip()), "")
        head = body[:800] if body else ""
        breadcrumb = [part.strip() for part in head.split('>') if part.strip()]
        if not first_line or len(breadcrumb) < 2:
            breadcrumb = [part.strip() for part in first_line.split('>') if part.strip()]
        unit_title = breadcrumb[1] if len(breadcrumb) >= 2 else ""

        items = []
        try:
            items = self.driver.execute_script("""
                const out = [];
                for (const el of document.querySelectorAll('div, span, li, a')) {
                  const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                  if (text.length > 80) continue;
                  if (!/^Unit\\s*\\d+\\b/i.test(text)) continue;
                  if (out.includes(text)) continue;
                  out.push(text);
                }
                return out;
            """) or []
        except Exception:
            items = []

        if unit_title:
            probe = re.sub(r'\W+', '', unit_title).lower()
            for item in items:
                match = re.match(r'(Unit\s*\d+)\s*(.*)', item, re.I)
                if not match:
                    continue
                title_part = re.sub(r'\W+', '', match.group(2) or '').lower()
                if probe and title_part and (title_part.startswith(probe[:10])
                                             or probe.startswith(title_part[:10])):
                    return match.group(1)
        if items:
            print(f"    搭配学习页：侧栏单元标题没对上（{unit_title or '无面包屑'}），候选: {items[:6]}")
        return ""

    def _ensure_reading_context_for_ai(self) -> bool:
        """按需加载隔壁 Reading / Learning 上下文；仅在未命中官方答案、准备走 AI 时触发。

        返回 True 表示在当前页内切换过 Learning/Practicing 标签，调用方需重新解析题目元素。
        """
        pending = getattr(self, '_pending_reading_context', None)
        if not pending:
            return False
        self._pending_reading_context = None
        self._inline_learning_switched = False
        mode = pending.get('mode')
        if mode == 'current_page':
            self._load_reading_context_for_current_page()
        elif mode == 'directory':
            try:
                self._context_reference_text = self.driver.find_element(By.TAG_NAME, 'body').text or ""
            except Exception:
                self._context_reference_text = ""
            self._load_reading_context(
                pending.get('directory_url') or '',
                pending.get('unit_idx'),
                section_filter=pending.get('section_filter') or '',
            )
        return bool(getattr(self, '_inline_learning_switched', False))

    def _load_learning_inline(self) -> bool:
        if getattr(self, '_inline_learning_tried', False):
            return False
        self._inline_learning_tried = True
        try:
            tabs = [t for t in self.driver.find_elements(By.CSS_SELECTOR, '[class*="pc-header-tab"]')
                    if t.is_displayed()]
        except Exception:
            return False

        learning = next((t for t in tabs if (t.text or '').strip().lower() == 'learning'), None)
        practicing = next((t for t in tabs if (t.text or '').strip().lower() == 'practicing'), None)
        if learning is None:
            return False

        try:
            learning.click()
        except Exception:
            return False
        self._inline_learning_switched = True
        time.sleep(5)

        text = ""
        try:
            text = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                let text = clean(document.body.innerText);
                const cut = text.indexOf('目录笔记');
                if (cut > 200) text = text.slice(0, cut);
                return text.slice(0, 7000);
            """) or ""
        except Exception:
            text = ""

        if practicing is not None:
            try:
                practicing.click()
            except Exception:
                pass
            time.sleep(4)

        if len(text) < 120:
            print("    搭配学习页：Learning 页没抓到内容，跳过")
            return False

        self._inline_learning_chars = len(text)
        self.ai_client.add_passage_if_new(text)
        print(f"    搭配学习页：当前页切到 Learning 抓到 {len(text)} 字符，已加入上下文")
        return True

    def _load_reading_context(self, directory_url: str, unit_idx: Optional[int] = None,
                              unit_label: str = "", section_filter: str = "") -> bool:
        if self._load_learning_inline():
            if getattr(self, '_inline_learning_chars', 0) >= 400:
                return True
            print("    搭配学习页：Learning 内容太短，改用同单元 Reading the text 兜底")
        if not directory_url or (unit_idx is None and not unit_label):
            return False
        if (getattr(self, '_loaded_reading_units', None) is None
                or getattr(self, '_loaded_reading_context', None) is not self.ai_client.material_messages):
            self._loaded_reading_units = set()
            self._loaded_reading_context = self.ai_client.material_messages
        cache_key = (directory_url, unit_idx, (unit_label or '').lower(), section_filter.lower())
        if cache_key in self._loaded_reading_units:
            return True

        try:
            original = self.driver.current_window_handle
        except Exception:
            original = None

        try:
            window_guard.new_tab(self.driver)

            def open_unit():
                self.driver.get(directory_url)
                _wait_for_unit_container(
                    self.driver, directory_url, self.stop_requested,
                    max_attempts=2, per_attempt_timeout=18
                )
                time.sleep(1.0)
                tabs = self.driver.find_elements(By.CSS_SELECTOR, '[class*="unitTabScrollContainer"] > *')
                target = None
                if unit_label:
                    wanted = re.sub(r'\s+', '', unit_label).lower()
                    for tab in tabs:
                        if wanted and wanted in re.sub(r'\s+', '', (tab.text or '')).lower():
                            target = tab
                            break
                elif unit_idx is not None and unit_idx < len(tabs):
                    target = tabs[unit_idx]
                if target is None:
                    return False
                select_course_unit(self.driver, target, self.stop_requested, settle_timeout=0)
                return True

            if not open_unit():
                print(f"    搭配学习页：目录里找不到 {unit_label or unit_idx}，跳过")
                return False

            candidates = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const all = [...document.querySelectorAll('[class*="taskItemInnerLayout"]')];
                const out = [];
                all.forEach((el, index) => {
                  if (!el.getClientRects().length) return;
                  const nameEl = el.querySelector('[class*="taskTypeName"]');
                  const name = clean(nameEl && nameEl.innerText).toLowerCase();
                  if (!name.includes('learning')) return;
                  const path = [];
                  let p = el;
                  while ((p = p.parentElement)) {
                    const head = p.querySelector(':scope > .ant-collapse-header');
                    if (head) path.unshift(clean(head.innerText));
                  }
                  if (!path.join(' / ').toLowerCase().includes('collocation')) return;
                  out.push({index, path: path.join(' / '), name});
                });
                return out;
            """) or []

            if section_filter:
                wanted = re.sub(r'\s+', '', section_filter).lower()
                filtered = [c for c in candidates
                            if wanted and wanted in re.sub(r'\s+', '', c.get('path', '')).lower()]
                if filtered:
                    candidates = filtered
                else:
                    print(f"    搭配学习页：没有 section 为「{section_filter}」的 Learning，改用全部候选")

            if not candidates:
                print("    搭配学习页：本单元没有 Collocation / Learning，跳过")
                return False
            print(f"    搭配学习页：本单元有 {len(candidates)} 个候选 Learning，按内容匹配挑一个")

            reference = self._context_reference_tokens()
            best_text, best_score, best_path = "", -1.0, ""
            for order, cand in enumerate(candidates[:3]):
                if order > 0 and not open_unit():
                    break
                clicked = self.driver.execute_script("""
                    const index = arguments[0];
                    const all = [...document.querySelectorAll('[class*="taskItemInnerLayout"]')];
                    const el = all[index];
                    if (!el) return false;
                    const nameEl = el.querySelector('[class*="taskTypeName"]');
                    let target = nameEl || el;
                    for (let i = 0; i < 3 && target; i++) { target.click(); target = target.parentElement; }
                    return true;
                """, cand['index'])
                if not clicked:
                    continue
                time.sleep(11)
                text = self.driver.execute_script("""
                    const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                    let text = clean(document.body.innerText);
                    const cut = text.indexOf('目录笔记');
                    if (cut > 200) text = text.slice(0, cut);
                    return text.slice(0, 7000);
                """) or ""
                if len(text) < 120:
                    continue
                score = self._text_overlap(reference, text)
                print(f"      候选 {cand['path']} → 重合度 {score:.2f}（{len(text)} 字符）")
                if score > best_score:
                    best_text, best_score, best_path = text, score, cand['path']
                if score >= 0.35:
                    break

            if not best_text:
                print("    搭配学习页：没抓到有效正文，跳过")
                return False

            self.ai_client.add_passage_if_new(best_text)
            print(f"    搭配学习页：采用 {best_path}（重合度 {best_score:.2f}，{len(best_text)} 字符）")
            self._loaded_reading_units.add(cache_key)
            return True
        except Exception as exc:
            print(f"    搭配学习页读取失败（不影响作答）: {str(exc)[:80]}")
            return False
        finally:
            try:
                if original:
                    self.driver.close()
                    window_guard.switch_to_window(self.driver, original)
            except Exception:
                pass

    def _context_reference_tokens(self) -> set:
        text = getattr(self, '_context_reference_text', "") or ""
        if not text:
            try:
                text = self.driver.find_element(By.TAG_NAME, 'body').text or ""
            except Exception:
                text = ""
        return {w for w in re.findall(r"[A-Za-z]{5,}", text.lower())}

    @staticmethod
    def _text_overlap(reference: set, text: str) -> float:
        if not reference:
            return 0.0
        tokens = {w for w in re.findall(r"[A-Za-z]{5,}", (text or '').lower())}
        if not tokens:
            return 0.0
        return len(reference & tokens) / max(1, len(reference))

    def _vocab(self) -> VocabularyStore:
        store = getattr(self, 'vocab_store', None)
        if store is None:
            store = VocabularyStore()
            self.vocab_store = store
        return store

    def _tts(self) -> TTSEngine:
        engine = getattr(self, 'tts_engine', None)
        if engine is None:
            engine = TTSEngine()
            self.tts_engine = engine
        return engine

    def _needs_vocabulary(self, questions: List[Question]) -> bool:
        for q in questions or []:
            if getattr(q, 'needs_speech_script', False):
                return True
            if getattr(q, 'q_type', None) in (QuestionType.FILL_IN, QuestionType.BANKED_CLOZE,
                                              QuestionType.TEXT) and blank_cjk_hints(q):
                return True
        return False

    def _harvest_from_vocabulary_tab(self) -> Optional[bool]:
        if self._should_stop():
            return False
        try:
            tabs = self._get_level2_tabs()
        except Exception:
            return False
        if len(tabs) < 2:
            return False

        def title_of(tab: Dict) -> str:
            return str(tab.get('title') or '').strip().lower()

        vocab_tab = next((tab for tab in tabs if title_of(tab) == 'vocabulary'), None)
        if vocab_tab is None:
            return False
        current = next((tab for tab in tabs if tab.get('is_active')), None)
        if current is None or title_of(current) == 'vocabulary':
            return False

        print("    缓存里没有 Vocabulary 对照表，先切过去抓一遍...")
        if not WebDriverHelper.safe_click(self.driver, vocab_tab['element']):
            print("    切换 Vocabulary 失败，继续用模型作答")
            return False
        if self.stop_requested.wait(2.5):
            return None
        self._harvest_vocabulary()
        if not WebDriverHelper.safe_click(self.driver, current['element']):
            print("    切回原标签失败，请留意页面是否停在 Vocabulary")
            return None
        if self.stop_requested.wait(2.0):
            return None
        return True

    def _harvest_vocabulary(self) -> int:
        if self._should_stop():
            return 0
        try:
            rows = self.driver.execute_script(VOCAB_PAIRS_JS) or []
        except Exception as exc:
            logger.debug(f"读取词汇对照失败: {str(exc)[:80]}")
            return 0
        if not isinstance(rows, (list, tuple)):
            return 0
        added = self._vocab().add_rows(rows)
        if added:
            print(f"    词汇表更新 {added} 条（累计 {len(self._vocab())} 条）")
        return added

    def _speaking_script_for(self, q: Question, directions: str = "") -> str:
        if self._should_stop():
            return ""
        images = q.element.find_elements(
            By.XPATH,
            "ancestor::div[contains(@class,'p-oral-personal-state')][1]"
            "//div[contains(@class,'oral-personal-state-sentence-container')]//img")
        screenshot = None
        if images:
            if not self.config.screenshot:
                print("    口语题需要识别图片，请在配置中启用截图并使用支持图片的模型")
                return ""
            try:
                with pause_popup_watcher(self.driver), window_guard.allow_capture(self.driver):
                    screenshot = images[0].screenshot_as_png
            except Exception as exc:
                if is_driver_unrecoverable_error(exc):
                    print(f"    口语题图片截图超时/浏览器无响应，中止本次作答: {type(exc).__name__}: {str(exc)[:100]}")
                    raise
                print("    口语题图片截图失败，停止作答")
                return ""
            if not screenshot:
                print("    口语题图片截图为空，停止作答")
                return ""
        prompt = self.prompt_builder.build_speaking_script(
            q, directions, target_seconds=self.executor.RECORD_MAX_SECONDS * 0.85)
        response = self.ai_client.ask(prompt, stop_requested=self.stop_requested,
                                      screenshot=screenshot, require_image=bool(images))
        if not response or self._should_stop():
            print(f"    题目 {q.number}: 没有拿到口语稿")
            return ""
        script = self._clean_speech_script(response)
        if not script:
            print(f"    题目 {q.number}: 口语稿清洗后为空")
        else:
            print(f"    题目 {q.number}: 口语稿 {len(script.split())} 词")
        return script

    @staticmethod
    def _clean_speech_script(text: str) -> str:
        value = (text or '').strip()
        value = re.sub(r'^```[a-zA-Z]*\s*|\s*```$', '', value).strip()
        value = re.sub(r'^(口语稿|参考答案|Answer|Script)\s*[:：]\s*', '', value, flags=re.I)
        value = re.sub(r'[*_`#>]+', ' ', value)
        return re.sub(r'\s+', ' ', value).strip()

    def _repair_questions(self, questions: List[Question], directions: str = "",
                          *, on_repaired: Optional[Callable[[Question], None]] = None) -> int:
        if not questions or self._should_stop():
            return 0
        prompt = self.prompt_builder.build(questions, directions)
        prompt += ("\n\n【修正要求】上一轮这些题没有填好：答案格式不符合题型或没有写进输入框。"
                   "请严格按题型作答——选项/匹配题只输出字母（如 1.B），填空题每空一个答案，"
                   "文本题给完整段落，不要解释、不要重复题号之外的文字。")
        response = self.ai_client.ask(
            prompt, stop_requested=self.stop_requested,
            screenshot=self._question_screenshot(questions),
            require_image=self._requires_image_context(questions))
        if not response or self._should_stop():
            return 0

        repaired = 0
        for q in questions:
            if self._should_stop():
                break
            if q.q_type in [QuestionType.SINGLE_CHOICE, QuestionType.LISTENING_CHOICE,
                            QuestionType.VIDEO_CHOICE, QuestionType.MULTIPLE_CHOICE,
                            QuestionType.MATCHING, QuestionType.VOCABULARY_TEST]:
                ans = self._extract_single_answer(response, q.number)
                if not ans:
                    ans = response
            elif q.q_type == QuestionType.SORTING and len(questions) > 1:
                ans = self._extract_single_answer(response, q.number)
            else:
                ans = response
            try:
                if ans and self.executor.execute(q, ans):
                    repaired += 1
                    if on_repaired is not None:
                        on_repaired(q)
            except Exception as exc:
                print(f"    修正题目 {q.number} 失败: {str(exc)[:60]}")
        return repaired

    WRITING_EXPAND_ATTEMPTS = 2

    def _ensure_writing_length(self, question: Question, answer: str, directions: str = "") -> str:
        """写作题写入前核对英文词数：不足题目要求时请 AI 在原稿上扩写，最多两次，取词数最多的一版。

        逐字输入一篇作文要好几分钟，字数不够提交后又会被扣分，所以在写入前就补足。
        只处理全页单题整段写入的写作题，其他题原样返回。
        """
        if not answer or not getattr(question, 'whole_text_answer', False):
            return answer
        requirement = question_writing_requirement(question, directions)
        if requirement is None:
            return answer
        body = strip_markdown(AnswerExecutor._clean_direct_text_answer(answer))
        words = count_english_words(body)
        if words >= requirement.min_words:
            print(f"    写作题字数 {words} 词（要求不少于 {requirement.min_words} 词）")
            return answer
        best = answer
        attempts = getattr(self, 'WRITING_EXPAND_ATTEMPTS', 2)
        if not isinstance(attempts, int) or attempts < 1:  # 测试里的 MagicMock 桩取到的不是整数
            attempts = 2
        for attempt in range(1, attempts + 1):
            if self._should_stop():
                return best
            print(f"    写作题只有 {words} 词，少于要求的 {requirement.min_words} 词，"
                  f"请 AI 扩写（第 {attempt}/{attempts} 次）")
            prompt = (
                f"{self.prompt_builder.build([question], directions)}\n\n"
                f"【扩写要求】下面这版正文只有 {words} 个英文单词，少于要求的 {requirement.min_words} 词。"
                f"请保留原有信息、语气和格式，扩写到 {requirement.min_words}-{requirement.max_words} 词："
                "重点扩充背景原因、具体影响、核心安排或后续配合等实质细节（不要靠重复客套话凑字数），"
                "严禁编造材料里没有的人名、公司名、邮箱、网址或电话号码；"
                "扩写时要整篇自然重写衔接，不要生硬拼接句子，适当提升高阶商务/学术词汇与多样化复合句比例，"
                "避免高频词反复重复，保证语法准确、拼写无误、时态一致、读起来自然地道，避免套话堆砌；"
                "只输出扩写后的完整正文纯文本，不要题号、说明、Markdown 或字数统计。\n"
                f"【上一版正文】\n{body}"
            )
            response = self.ai_client.ask(prompt, stop_requested=self.stop_requested, remember=False)
            if self._should_stop():
                return best
            if not response:
                break
            new_body = strip_markdown(AnswerExecutor._clean_direct_text_answer(response))
            new_words = count_english_words(new_body)
            if new_words > words:
                best, body, words = response, new_body, new_words
            if words >= requirement.min_words:
                print(f"    扩写后 {words} 词，达到要求")
                return best
        print(f"    扩写后仍只有 {words} 词（要求不少于 {requirement.min_words} 词），按词数最多的一版写入")
        return best
