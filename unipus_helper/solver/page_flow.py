"""AISolver 的 PageFlowMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：当前页处理：累积作答、素材预取、处理当前任务页、单题作答、内容哈希、一二级 Tab、确认弹窗。"""
import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any

from selenium.webdriver.common.by import By

from unipus_helper.record_skip import should_skip_record_question
from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import is_expression_bank_question
from unipus_helper.web_helper import Selectors, WebDriverHelper
from unipus_helper.page_scripts import ANSWER_WIDGET_SELECTORS
from unipus_helper.answer_executor import mark_whole_text_answer, AnswerExecutor
from unipus_helper.answer_prefetch import AnswerPrefetch
from unipus_helper.page_waits import _dismiss_known_info_overlays, _install_submit_network_hook

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


@dataclass
class _TabRun:
    """_process_current_tab_content 一次调用的状态：任务级的计数跨页保留，页面级的字段每页重新赋值。"""
    solver: Any = field(repr=False)
    chapter_name: str
    tab_name: str
    l1_idx: int
    l2_idx: int
    prefetch: Optional[AnswerPrefetch] = None
    prefetch_signature: str = ""
    # 任务级
    content_hash: str = ""
    relogin_tried: bool = False
    page_num: int = 1
    total_answered: int = 0
    total_record_skipped: int = 0
    last_questions_signature: str = ""
    # 页面级：题目、进度登记键
    questions: List[Question] = field(default_factory=list)
    directions: str = ""
    location: str = ""
    current_signature: str = ""
    page_keys: Dict[int, Any] = field(default_factory=dict)
    filled_keys: set = field(default_factory=set)
    # 页面级：作答过程
    special_handled: bool = False
    self_check_handled: bool = False
    normal_questions: List[Question] = field(default_factory=list)
    skip_mode: str = 'off'
    active_records: List[Question] = field(default_factory=list)
    total_questions: int = 0
    all_self_submitting: bool = False
    record_answered: int = 0
    success_count: int = 0
    ai_response: Optional[str] = None
    # 多题组页面的大题块：材料已按块注入，不再补抓整页材料，也不能整页重新解析。
    scoped_material: bool = False

    def note(self, question, status, detail):
        """登记一道题的进度；已填写的题在提交确认前保持 filled，不被 pending 覆盖。"""
        key = self.page_keys.get(id(question))
        if key is not None:
            if status == 'filled':
                self.filled_keys.add(key)
            elif status != 'pending':
                self.filled_keys.discard(key)
            if status != 'pending' or key not in self.filled_keys:
                self.solver._track_question(key, status, detail)

    def update_submit_state(self, status, detail):
        """把本页已填写的题统一改成提交结果；确认提交后清空。"""
        for key in self.filled_keys:
            self.solver._track_question(key, status, detail)
        if status == 'done':
            self.filled_keys.clear()

    def refresh_page_keys(self):
        """重新解析页面后，按新的题目对象重新登记进度键，保留仍存在的已填写记录。"""
        self.page_keys.clear()
        self.page_keys.update(zip(map(id, self.questions),
                                  self.solver._track_questions(self.questions, self.location)))
        self.filled_keys.intersection_update(self.page_keys.values())


# _process_current_tab_content 各阶段方法的返回值：None 表示进入下一阶段，True/False 表示任务以它为结果结束，
# 下面两个值对应原来逐页循环里的 continue / break。
_LOOP_CONTINUE = 'loop_continue'
_LOOP_BREAK = 'loop_break'


def _block_directions(directions: str, label: str) -> str:
    """本块指示；题号标签是「21~25题」这种原卷范围时补一句说明，免得 AI 把本组 1~5 题和原卷题号对不上。"""
    directions = (directions or "").strip()
    match = re.match(r'^(\d+)\s*[~～\-–—]\s*(\d+)题$', label or "")
    if not match:
        return directions
    note = f"（本组是原卷第 {match.group(1)}~{match.group(2)} 题，下面的题号在本组内从 1 开始。）"
    return f"{directions}\n{note}" if directions else note


def _passage_embedded(passage: str, questions: List[Question]) -> bool:
    """本块每道题的题干都已内嵌这篇材料（段落匹配、选词填空）时，不再重复塞进材料上下文。"""
    head = re.sub(r'\s+', ' ', passage or '').strip()[:120]
    if not head or not questions:
        return False
    return all(head in re.sub(r'\s+', ' ', q.text or '') for q in questions)


class PageFlowMixin:
    def _is_skipped_record_only_page(self) -> bool:
        mode = self._skip_record_mode()
        if mode == 'off':
            return False
        try:
            questions, _ = self.parser.parse_all()
        except Exception:
            return False
        if not questions or self.parser.incomplete:
            return False
        return all(should_skip_record_question(q, mode) for q in questions)

    def _process_tab_with_accumulation(self, tab_name: str, l1_idx: int, l2_idx: int) -> bool:

        if self._should_stop():
            return False
        if not getattr(self, '_redo_current_attempt', False):
            self._retry_hint = ''
        tab_key = f"{tab_name}|{l1_idx}|{l2_idx}"
        video_handler = getattr(self, 'video_handler', None)
        if video_handler is not None:
            if hasattr(video_handler, 'clear_preprocessed_played'):
                video_handler.clear_preprocessed_played()
            if hasattr(video_handler, 'set_active_tab'):
                video_handler.set_active_tab(tab_key)
        if self._is_publish_page():
            print("    检测到新版 ipublish 播放器，跳过旧版音视频预处理")
            return self._process_current_tab_content(
                self.ai_client.current_chapter_id or "unknown", tab_name, l1_idx, l2_idx
            )
        if self._is_skipped_record_only_page():
            return self._process_current_tab_content(
                self.ai_client.current_chapter_id or "unknown", tab_name, l1_idx, l2_idx
            )

        # 客观题优先尝试官方答案接口：命中或未配置 AI 时跳过音频转写、视频转写与 AI 后台预取
        self._answer_api_reset_tab()
        official_covers = self._answer_api_covers_current_page()
        if official_covers or not self._ai_available():
            if official_covers and (self._has_video_on_page() or self._has_audio_on_page()):
                print("    本页客观题已命中官方答案，跳过音视频转写与 AI 预取")
            if self._has_video_on_page():
                if not self._preprocess_video_if_needed(
                        tab_name, l1_idx, l2_idx, skip_transcription=True):
                    return False
                if self._should_stop():
                    return False
            return self._process_current_tab_content(
                self.ai_client.current_chapter_id or "unknown", tab_name, l1_idx, l2_idx,
                api_prepared=True,
            )

        skip_asr = self._skip_transcription(tab_name)
        prefetch_holder = {}
        prefetch_signature = ""
        on_transcript = None
        prepared = self._prepare_media_prefetch(skip_asr)
        if prepared:
            all_questions, candidates, directions, prefetch_signature = prepared
        def on_transcript(transcript):
            nonlocal prepared, candidates, directions, prefetch_signature
            if not transcript or self._should_stop():
                return
            if not prepared:
                prepared = self._prepare_media_prefetch(False)
                if not prepared:
                    return
                _all, candidates, directions, prefetch_signature = prepared
            prefetch_holder['answer'] = self._start_answer_prefetch(candidates, directions)
        if not self._preprocess_video_if_needed(
                tab_name, l1_idx, l2_idx, skip_transcription=skip_asr,
                on_transcript=on_transcript):
            return False
        if self._should_stop():
            return False
        if not self._preprocess_audio_if_needed(tab_name, l1_idx, l2_idx,
                                               skip_transcription=skip_asr,
                                               on_transcript=on_transcript):
            return False
        if self._should_stop():
            return False

        # 多题组页面由逐块流程按大题块注入各自的材料，这里不再把整页材料一股脑塞进上下文。
        blocks = self._find_page_blocks()
        multi_block = isinstance(blocks, list) and len(blocks) >= 2
        current_passage = "" if multi_block else self._extract_passage()
        if self._should_stop():
            return False
        if current_passage:
            self.ai_client.add_passage_if_new(current_passage)

        return self._process_current_tab_content(
            self.ai_client.current_chapter_id or "unknown", tab_name, l1_idx, l2_idx,
            prefetch=prefetch_holder.get('answer'),
            prefetch_signature=prefetch_signature,
            api_prepared=True,
        )

    def _prepare_media_prefetch(self, skip_asr: bool = False):
        if not (self._has_video_on_page() or self._has_audio_on_page()):
            return None
        try:
            questions, directions = self.parser.parse_all()
            if self.parser.incomplete:
                return None
        except Exception as exc:
            print(f"    预取解析题目失败: {str(exc)[:60]}")
            return None
        excluded = {
            QuestionType.VIDEO, QuestionType.AUDIO,
            QuestionType.VOCABULARY_FLASHCARD, QuestionType.SELF_CHECK,
            QuestionType.DISCUSSION_BOARD, QuestionType.RECORD,
            QuestionType.ORAL_ALOUD, QuestionType.MY_VOICE_TEXT,
        }
        if any(q.q_type in (QuestionType.RECORD, QuestionType.ORAL_ALOUD,
                            QuestionType.MY_VOICE_TEXT) for q in questions):
            return None
        candidates = [q for q in questions if q.q_type not in excluded]
        if not candidates:
            return None
        large_fill = any(
            q.q_type in (QuestionType.FILL_IN, QuestionType.BANKED_CLOZE)
            and len(q.inputs) > 8 and not is_expression_bank_question(q)
            for q in candidates)
        if large_fill:
            return None
        signature = self._generate_questions_signature(questions)
        return questions, candidates, directions, signature

    def _start_answer_prefetch(self, questions, directions) -> Optional[AnswerPrefetch]:
        prompt = self.prompt_builder.build(questions, directions)
        if not prompt:
            return None
        shot = self._question_screenshot(questions)
        print(f"    后台预取答案（{len(questions)} 题，与视频播放并行）...")
        return AnswerPrefetch(self.ai_client, prompt, shot, self.stop_requested,
                              require_image=self._requires_image_context(questions))

    def _material_corpus(self) -> str:
        parts = []
        for msg in getattr(self.ai_client, 'material_messages', []) or []:
            text = msg.get('content', '') if isinstance(msg, dict) else ''
            if text:
                parts.append(text)
        return "\n".join(parts)

    @staticmethod
    def _normalize_for_match(text: str) -> str:
        value = (text or '').lower().replace('’', "'").replace('‘', "'")
        value = re.sub(r'[^a-z0-9%$.\s-]', ' ', value)
        return re.sub(r'\s+', ' ', value).strip()

    def _reorder_sorting_by_transcript(self, q: Question, order: List[str]) -> List[str]:
        if not order:
            return order
        corpus = self._normalize_for_match(self._material_corpus())
        if not corpus:
            return order
        positions = {}
        for letter in order:
            opt = next((o for o in q.options if o.letter == letter), None)
            text = self._normalize_for_match(opt.text if opt else '')
            if not text:
                return order
            pos = corpus.find(text)
            if pos < 0 and len(text.split()) > 8:
                pos = corpus.find(' '.join(text.split()[:8]))
            if pos >= 0:
                positions[letter] = pos
        if len(positions) != len(order):
            positions = self._keyword_positions(corpus, q, order)
        if len(positions) != len(order) or len(set(positions.values())) != len(positions):
            return order
        corrected = sorted(order, key=lambda letter: positions[letter])
        if corrected != order:
            print(f"    按原文顺序校正排序: {order} -> {corrected}")
        return corrected

    def _keyword_positions(self, corpus: str, q: Question, order: List[str]) -> Dict[str, int]:
        sentences = [s for s in re.split(r'(?<=[.!?])\s+', corpus) if s.strip()]
        if not sentences:
            return {}
        stop = {'the', 'and', 'that', 'with', 'from', 'this', 'have', 'were', 'their',
                'they', 'into', 'such', 'when', 'what', 'which', 'been', 'also', 'more',
                'some', 'many', 'other', 'after', 'before', 'over', 'than', 'them'}
        result = {}
        for letter in order:
            opt = next((o for o in q.options if o.letter == letter), None)
            words = {w for w in self._normalize_for_match(opt.text if opt else '').split()
                     if len(w) > 2 and w not in stop}
            if len(words) < 2:
                return {}
            best_idx, best_score = -1, 0.0
            for idx, sentence in enumerate(sentences):
                overlap = len(words & set(sentence.split()))
                score = overlap / len(words)
                if score > best_score:
                    best_idx, best_score = idx, score
            if best_idx < 0 or best_score < 0.34:
                return {}
            result[letter] = best_idx
        return result

    def _process_current_tab_content(self, chapter_name: str, tab_name: str, l1_idx: int, l2_idx: int,
                                     prefetch: Optional[AnswerPrefetch] = None,
                                     prefetch_signature: str = "",
                                     api_prepared: bool = False) -> bool:
        """一般播放器的当前任务：逐页 准备 → 解析 → 特殊内容 → 录音题 → 普通题 → 翻页或提交。

        各阶段方法返回 None 表示进入下一阶段；返回 True/False 表示任务就此结束并以它为结果；
        返回 _LOOP_CONTINUE 表示重新开始逐页循环，_LOOP_BREAK 表示结束逐页循环、按完成收尾。
        """
        run = _TabRun(self, chapter_name, tab_name, l1_idx, l2_idx, prefetch, prefetch_signature)
        result = self._enter_tab_content(run, api_prepared)
        if result is not None:
            return result
        while True:
            step = self._process_tab_page(run)
            if step == _LOOP_CONTINUE:
                continue
            if step == _LOOP_BREAK:
                break
            return step
        print(f"    总共回答 {run.total_answered} 题")
        self._answer_api_report()
        self.processed_hashes.add(run.content_hash)
        self._last_tab_outcome = 'done'
        return True

    def _enter_tab_content(self, run: _TabRun, api_prepared: bool):
        """进入任务前：停止、SSO、内容去重、Publish 分流、官方答案状态、低分重做。"""
        self._last_tab_outcome = ''
        if self._should_stop():
            return False
        if AISolver._is_currently_on_sso(self):
            if not self._recover_sso_login():
                self._last_tab_outcome = 'auth_failed'
                return False
            run.relogin_tried = True
            if self.stop_requested.wait(2.0):
                return False
            if AISolver._is_currently_on_sso(self):
                self._last_tab_outcome = 'auth_failed'
                return False
        direction_part = self._generate_content_hash_from_direction()
        if direction_part == "empty":
            direction_part = "no_direction"

        run.content_hash = f"{run.chapter_name}|{run.tab_name}|{run.l1_idx}|{run.l2_idx}|{direction_part}"

        print(f"    内容标识: {hashlib.md5(run.content_hash.encode()).hexdigest()[:16]}...")

        if run.content_hash in self.processed_hashes:
            print(f"   【跳过】已处理过，跳过")
            return False

        if self._is_publish_page():
            success = self._process_publish_content(run.tab_name)
            if success:
                self.processed_hashes.add(run.content_hash)
            return success

        # 老播放器：切到新任务后清空上一题的答案状态（若外层已预查则复用）
        if not api_prepared:
            self._answer_api_reset_tab()

        if not self._prepare_selected_low_score_redo(run.tab_name):
            return False
        return None

    def _process_tab_page(self, run: _TabRun):
        """处理当前这一页；返回值含义见 _process_current_tab_content。

        一页平铺多个独立大题块（「我的作业」整卷）时改走 _process_multi_block_page 逐块作答，其余页面走原来的阶段。
        """
        step = self._prepare_tab_page(run)
        if step is not None:
            return step
        blocks = self._find_page_blocks()
        if isinstance(blocks, list) and len(blocks) >= 2:
            step = self._process_multi_block_page(run, blocks)
            if step is not None:
                return step
            phases = (self._go_to_next_page,)
        else:
            phases = (self._parse_tab_page, self._run_special_handlers,
                      self._split_page_questions, self._answer_record_questions,
                      self._answer_normal_questions, self._submit_self_check_page, self._go_to_next_page)
        for phase in phases:
            step = phase(run)
            if step is not None:
                return step
        return self._submit_or_finish_tab(run)

    def _find_page_blocks(self) -> List[Any]:
        """本页有 2 个及以上独立大题块时返回它们，否则返回 []（单块页面、测试桩都走原路径）。"""
        finder = getattr(self.parser, 'find_question_blocks', None)
        if not callable(finder):
            return []
        try:
            blocks = finder()
        except Exception as exc:
            print(f"    查找大题块失败，按整页处理: {str(exc)[:60]}")
            return []
        if not isinstance(blocks, (list, tuple)) or len(blocks) < 2:
            return []
        return list(blocks)

    def _process_multi_block_page(self, run: _TabRun, blocks: List[Any]):
        """多题组页面：先把所有大题块解析完（任一块没认全就停止、不问 AI、不提交），
        再逐块隔离材料与对话、各问一次 AI 并填写；全部完成后返回 None，交给翻页/提交阶段。"""
        run.location = f"第{run.page_num}页"
        total = len(blocks)
        parsed = []
        all_questions: List[Question] = []
        for idx, block in enumerate(blocks, 1):
            if self._should_stop():
                return False
            label = self._block_label(block, idx)
            print(f"    解析第 {idx}/{total} 大题（{label}）...")
            failed = False
            try:
                block_questions, block_directions = self.parser.parse_block(block)
            except Exception as exc:
                print(f"    解析大题块出错: {str(exc)[:80]}")
                block_questions, block_directions, failed = [], "", True
            block_questions = list(block_questions or [])
            all_questions.extend(block_questions)
            if failed or self.parser.incomplete:
                self._track_questions(all_questions, run.location, coverage="本页有大题块未能识别，列表不完整。")
                print(f"    第 {idx}/{total} 大题（{label}）未能完整解析，停止当前任务（不提交）")
                return False
            parsed.append((idx, block, block_questions, block_directions or "", label))

        if self._should_stop():
            return False
        run.questions, run.directions = all_questions, ""
        run.current_signature = self._generate_questions_signature(all_questions)
        if run.current_signature == run.last_questions_signature and run.page_num > 1:
            self._track_question_coverage("未确认翻页，列表仅包含已读取的页面。")
            print(f"    题目内容与上次相同，无法确认翻页完成")
            return False
        run.last_questions_signature = run.current_signature
        self._harvest_vocabulary()
        self._last_question_types = set(getattr(self, '_last_question_types', None) or ()) | {q.q_type for q in all_questions}
        print(f"\n    处理第 {run.page_num} 页题目...")
        print(f"    检测到多题组页面（共 {total} 个大题块，合计 {len(all_questions)} 题），按大题块逐块作答...")

        run.page_keys = {}
        run.filled_keys = set()
        run.special_handled = False
        run.self_check_handled = False
        run.normal_questions = []
        run.active_records = []
        run.total_questions = 0
        run.record_answered = 0
        self_submitting = []
        for idx, block, block_questions, block_directions, label in parsed:
            if self._should_stop():
                return False
            if not block_questions:
                print(f"    第 {idx}/{total} 大题（{label}）没有需要作答的题目，跳过")
                continue
            print(f"\n    —— 第 {idx}/{total} 大题（{label}，{len(block_questions)} 题）——")
            block_run = _TabRun(self, run.chapter_name, run.tab_name, run.l1_idx, run.l2_idx)
            block_run.content_hash = run.content_hash
            block_run.relogin_tried = run.relogin_tried
            block_run.page_num = run.page_num
            block_run.current_signature = run.current_signature
            block_run.last_questions_signature = run.current_signature
            block_run.questions = block_questions
            block_run.directions = _block_directions(block_directions, label)
            block_run.location = f"第{run.page_num}页·{label}"
            block_run.scoped_material = True
            block_run.page_keys = dict(zip(map(id, block_questions),
                                           self._track_questions(block_questions, block_run.location)))
            block_run.filled_keys = set()

            step = self._answer_question_block(block_run, block)

            run.relogin_tried = run.relogin_tried or block_run.relogin_tried
            run.total_answered += block_run.total_answered
            run.total_questions += block_run.total_questions
            run.total_record_skipped += block_run.total_record_skipped
            run.page_keys.update(block_run.page_keys)
            run.filled_keys.update(block_run.filled_keys)
            run.special_handled = run.special_handled or block_run.special_handled
            run.self_check_handled = run.self_check_handled or block_run.self_check_handled
            run.normal_questions.extend(block_run.normal_questions)
            if block_run.total_questions:
                self_submitting.append(block_run.all_self_submitting)
            if step is not None:
                if step is False:
                    print(f"    第 {idx}/{total} 大题（{label}）未完成，停止当前任务（不提交）")
                return step

        run.all_self_submitting = bool(self_submitting) and all(self_submitting)
        print(f"    全部 {total} 个大题块已处理，本页合计填写 {run.total_answered} 题")
        return self._submit_self_check_page(run)

    def _block_label(self, block, index: int) -> str:
        try:
            label = self.parser.block_label(self.driver, block, index)
        except Exception:
            label = ""
        return label if isinstance(label, str) and label else f"第{index}大题"

    def _answer_question_block(self, block_run: _TabRun, block):
        """作答一个大题块：只给 AI 本块的阅读材料（没有文字材料时保留外层音视频转写），对话历史与其他块隔离。"""
        block_passage = self._extract_passage(root=block)
        if block_passage and not self._wait_for_reading_passage(block_passage):
            return False
        ai_client = self.ai_client
        materials = ai_client.material_messages
        base_materials = list(materials)
        base_passages = set(getattr(ai_client, 'accumulated_passages', None) or ())
        base_history = list(getattr(ai_client, 'conversation_history', None) or [])
        passage_hash = hashlib.md5(block_passage.encode()).hexdigest()[:16] if block_passage else ""
        start_len = len(materials)
        start_passages = set(base_passages)
        try:
            ai_client.conversation_history = []
            if block_passage:
                # 原地清空（不换列表对象），音频预处理按列表对象判断是否已转写过，换对象会重复转写。
                materials[:] = []
                ai_client.accumulated_passages = set()
                if not _passage_embedded(block_passage, block_run.questions):
                    ai_client.add_passage_if_new(block_passage)
                start_len = len(materials)
                start_passages = set(ai_client.accumulated_passages or ())
            for phase in (self._run_special_handlers, self._split_page_questions,
                          self._answer_record_questions, self._answer_normal_questions):
                step = phase(block_run)
                if step is not None:
                    return step
            return None
        finally:
            current = ai_client.material_messages
            added = list(current[start_len:]) if isinstance(current, list) else []
            kept = []
            for index in range(0, len(added), 2):
                message = added[index]
                content = message.get('content', '') if isinstance(message, dict) else ''
                if str(content).startswith('【阅读材料'):
                    continue
                kept.extend(added[index:index + 2])
            new_hashes = set(getattr(ai_client, 'accumulated_passages', None) or ()) - start_passages
            new_hashes.discard(passage_hash)
            if isinstance(current, list):
                current[:] = base_materials + kept
            ai_client.accumulated_passages = base_passages | new_hashes
            ai_client.conversation_history = base_history

    def _prepare_tab_page(self, run: _TabRun):
        """每页开始：停止、中途掉到 SSO 时重新登录（每个任务最多一次）、音视频预处理。"""
        if self._should_stop():
            print("    已请求停止，当前任务提前结束")
            return False
        if AISolver._is_currently_on_sso(self):
            if run.relogin_tried or not self._recover_sso_login():
                self._last_tab_outcome = 'auth_failed'
                return False
            run.relogin_tried = True
            if self.stop_requested.wait(2.0):
                return False
            if AISolver._is_currently_on_sso(self):
                self._last_tab_outcome = 'auth_failed'
                return False
            if self._is_publish_page():
                success = self._process_publish_content(run.tab_name)
                if success:
                    self.processed_hashes.add(run.content_hash)
                return success
            return _LOOP_CONTINUE

        if not self._is_skipped_record_only_page():
            official_covers = self._answer_api_covers_current_page()
            if official_covers or not self._ai_available():
                if self._has_video_on_page():
                    if not self._preprocess_video_if_needed(run.tab_name, run.l1_idx, run.l2_idx,
                                                           skip_transcription=True):
                        return False
                    if self._should_stop():
                        return False
            else:
                skip_asr = self._skip_transcription(run.tab_name)
                if not self._preprocess_video_if_needed(run.tab_name, run.l1_idx, run.l2_idx,
                                                       skip_transcription=skip_asr):
                    return False
                if self._should_stop():
                    return False
                if not self._preprocess_audio_if_needed(run.tab_name, run.l1_idx, run.l2_idx,
                                                       skip_transcription=skip_asr):
                    return False
                if self._should_stop():
                    return False
        return None

    def _parse_tab_page(self, run: _TabRun):
        """解析本页题目，确认翻页后内容确实变了，登记本页题目进度。"""
        run.questions, run.directions = self.parser.parse_all()
        run.location = f"第{run.page_num}页"
        if self.parser.incomplete:
            self._track_questions(run.questions, run.location, coverage="本页有题目未能识别，列表不完整。")
            print("    本页有交互题未能解析，停止当前任务")
            return False
        if self._should_stop():
            return False
        visible_passage = self._extract_passage()
        if visible_passage and not self._wait_for_reading_passage(visible_passage):
            return False
        self._harvest_vocabulary()
        self._last_question_types = set(getattr(self, '_last_question_types', None) or ()) | {q.q_type for q in run.questions}
        print(f"\n    处理第 {run.page_num} 页题目...")
        print(f"    找到 {len(run.questions)} 个可见题目")

        run.current_signature = self._generate_questions_signature(run.questions)

        if run.current_signature == run.last_questions_signature and run.page_num > 1:
            self._track_question_coverage("未确认翻页，列表仅包含已读取的页面。")
            print(f"    题目内容与上次相同，无法确认翻页完成")
            return False

        run.last_questions_signature = run.current_signature
        run.page_keys = dict(zip(map(id, run.questions), self._track_questions(run.questions, run.location)))
        run.filled_keys = set()
        return None

    def _run_special_handlers(self, run: _TabRun):
        """视频、音频、单词卡、自评、讨论区交给内容处理器；学习内容和讨论区处理完即完成整个任务。"""
        run.special_handled = False
        run.self_check_handled = False
        for q in run.questions:
            if self._should_stop():
                return False
            for handler in self.content_handlers:
                if self._should_stop():
                    return False
                if handler.can_handle(q):
                    if q.q_type == QuestionType.DISCUSSION_BOARD and not self._ai_available():
                        run.note(q, 'pending', '未配置 AI，未处理讨论题。')
                        print("    讨论区发帖需要 AI 作答，但未配置 AI 接口，跳过该任务")
                        self._last_tab_outcome = 'skipped_no_ai'
                        return False
                    if q.q_type == QuestionType.VIDEO and hasattr(handler, 'set_active_tab'):
                        handler.set_active_tab(f"{run.tab_name}|{run.l1_idx}|{run.l2_idx}")
                    print(f"     使用 {handler.__class__.__name__} 处理")
                    handled = handler.handle(q)
                    if not handled or self._should_stop():
                        run.note(q, 'unknown', '未确认这项内容处理完成。')
                        return False
                    if q.q_type == QuestionType.AUDIO:
                        run.note(q, 'done', '音频播放完成（不需要答题提交）。')
                        run.special_handled = True
                        break
                    if self._should_stop():
                        return False
                    run.special_handled = True
                    if q.q_type == QuestionType.SELF_CHECK:
                        run.self_check_handled = True
                        run.note(q, 'filled', '已执行勾选，等待提交确认。')
                    if q.q_type in [QuestionType.VOCABULARY_FLASHCARD, QuestionType.VIDEO]:
                        run.note(q, 'done', '学习内容处理完成（不需要答题提交）。')
                        print(f"    特殊内容处理完成")
                        self.processed_hashes.add(run.content_hash)
                        return True
                    if q.q_type == QuestionType.DISCUSSION_BOARD:
                        run.note(q, 'done', '已确认讨论发布。')
                        print(f"    讨论区已处理")
                        self.processed_hashes.add(run.content_hash)
                        return True
                    break
        return None

    def _split_page_questions(self, run: _TabRun):
        """分出需要作答的题、录音题和按设置跳过的录音题。"""
        run.normal_questions = [q for q in run.questions if q.q_type not in [
            QuestionType.VOCABULARY_FLASHCARD,
            QuestionType.VIDEO,
            QuestionType.AUDIO,
            QuestionType.SELF_CHECK,
            QuestionType.DISCUSSION_BOARD
        ]]

        run.skip_mode = self._skip_record_mode()
        record_questions = [q for q in run.normal_questions
                            if q.q_type in (QuestionType.RECORD, QuestionType.ORAL_ALOUD)]
        skipped_records = [q for q in record_questions
                           if should_skip_record_question(q, run.skip_mode)]
        run.active_records = [q for q in record_questions if q not in skipped_records]
        if skipped_records:
            run.total_record_skipped += len(skipped_records)
            print(f"    本页 {len(skipped_records)} 道跟读/录音题，已按配置（{run.skip_mode}）自动跳过")
            for question in skipped_records:
                run.note(question, 'pending', '按设置跳过录音。')
            run.normal_questions = [q for q in run.normal_questions if q not in skipped_records]

        run.total_questions = len(run.normal_questions)

        run.all_self_submitting = (
            bool(run.active_records)
            and len(run.active_records) == run.total_questions
            and all(q.is_self_submitting_record for q in run.active_records)
        )
        run.record_answered = 0
        return None

    def _answer_record_questions(self, run: _TabRun):
        """逐条录音；需要时先切到词汇页补词汇表。有录音没完成就停止本页。"""
        if not run.active_records:
            return None
        if run.page_num == 1 and not len(self._vocab()) and self._needs_vocabulary(run.active_records):
            switched = self._harvest_from_vocabulary_tab()
            if switched is None:
                return False
            if switched and run.scoped_material:
                print("    多题组页面切换过词汇页，无法按大题块重新定位题目，停止当前任务（不提交）")
                return False
            if switched:
                run.questions, run.directions = self.parser.parse_all()
                if self.parser.incomplete or self._should_stop():
                    if self.parser.incomplete:
                        self._track_question_coverage("重新读取时有题目未能识别，列表不完整。")
                    return False
                run.refresh_page_keys()
                run.normal_questions = [q for q in run.questions if q.q_type not in [
                    QuestionType.VOCABULARY_FLASHCARD,
                    QuestionType.VIDEO,
                    QuestionType.AUDIO,
                    QuestionType.SELF_CHECK,
                    QuestionType.DISCUSSION_BOARD
                ]]
                record_questions = [q for q in run.normal_questions
                                    if q.q_type in (QuestionType.RECORD, QuestionType.ORAL_ALOUD)]
                skipped_records = [q for q in record_questions
                                   if should_skip_record_question(q, run.skip_mode)]
                run.active_records = [q for q in record_questions if q not in skipped_records]
                run.normal_questions = [q for q in run.normal_questions if q not in skipped_records]
                run.total_questions = len(run.normal_questions)
                run.prefetch = None
        print(f"    本页 {len(run.active_records)} 道录音题，开始逐条录音...")
        for q in run.active_records:
            if self._should_stop():
                return False
            needs_tts = q.needs_speech_script or q.q_type == QuestionType.ORAL_ALOUD
            if needs_tts and not self._tts().enabled:
                run.note(q, 'pending', '录音题缺少原声，且语音合成已关闭。')
                print("    录音题没有原声，TTS 已关闭，跳过该题")
                continue
            script = ""
            if q.q_type == QuestionType.RECORD and q.needs_speech_script:
                if not self._ai_available():
                    run.note(q, 'pending', '未配置 AI，未生成口语稿。')
                    print("    主观口语题需要 AI 写稿，但未配置 AI 接口，跳过该任务")
                    self._last_tab_outcome = 'skipped_no_ai'
                    return False
                script = self._speaking_script_for(q, run.directions)
                if not script:
                    run.note(q, 'pending', '没有获得口语稿。')
                    continue
            if self.executor.execute(q, script):
                run.record_answered += 1
                if q.is_self_submitting_record:
                    run.note(q, 'done', '已确认录音上传或评分。')
                else:
                    run.note(q, 'filled', '已录制，等待提交确认。')
            else:
                run.note(q, 'unknown', '未确认录音完成。')
        print(f"    录音题完成 {run.record_answered}/{len(run.active_records)}")
        if run.record_answered < len(run.active_records):
            print("    录音题未完成，停止当前页")
            return False
        run.normal_questions = [q for q in run.normal_questions
                            if q.q_type not in (QuestionType.RECORD,
                                                QuestionType.ORAL_ALOUD)]
        if not run.normal_questions:
            run.total_answered += run.record_answered
            print(f"    本页成功填写 {run.record_answered}/{run.total_questions} 题")
        return None

    def _answer_normal_questions(self, run: _TabRun):
        """普通题：官方答案 → 补材料 → 大块填空 → 预取或问 AI → 写入与失败修正。"""
        if not run.normal_questions:
            return None
        print(f"    共 {run.total_questions} 道题目需要回答")
        run.success_count = run.record_answered
        mark_whole_text_answer(run.normal_questions)
        for phase in (self._answer_from_official_api, self._prepare_ai_context,
                      self._answer_large_fills, self._get_ai_response, self._write_answers):
            result = phase(run)
            if result is not None:
                return result
        return None

    def _answer_from_official_api(self, run: _TabRun):
        """官方答案接口命中时直接填写；全部写入就清空普通题，跳过后面的 AI 流程。"""
        official_answers = None
        api_provider = getattr(self, 'answer_api', None)
        if api_provider is not None and getattr(api_provider, 'enabled', False) \
                and not getattr(api_provider, 'abandoned', False):
            official_answers = self._answer_api_page_answers(run.normal_questions)
        if official_answers is not None:
            filled_official = 0
            self.executor._exact_official_mode = True
            try:
                for question, answer in zip(run.normal_questions, official_answers):
                    if self._should_stop():
                        return False
                    if answer and self.executor.execute(question, answer):
                        filled_official += 1
                        run.note(question, 'filled', '已填写，等待提交确认。')
                    elif answer:
                        run.note(question, 'unknown', '未确认写入成功。')
            finally:
                self.executor._exact_official_mode = False
            if filled_official == len(run.normal_questions):
                print(f"    本页 {filled_official} 题已使用官方答案填写，跳过 AI")
                run.success_count += filled_official
                run.normal_questions = []
                run.prefetch = None
            else:
                print(f"    官方答案仅写入 {filled_official}/{len(run.normal_questions)} 题，"
                      f"本页改回 AI 流程")
        return None

    def _prepare_ai_context(self, run: _TabRun):
        """仅在未命中官方答案、确实要走 AI 流程时，才补抓隔壁原文 / 词汇表 / 音视频转写；页面切换过就重新解析。"""
        if not run.normal_questions:
            return None
        if not self._ai_available():
            for question in run.normal_questions:
                run.note(question, 'pending', '未配置 AI，未继续作答。')
            print("    本页需要 AI 作答，但未配置 AI 接口，跳过该任务")
            self._last_tab_outcome = 'skipped_no_ai'
            return False
        dom_refreshed = False
        if self._ensure_reading_context_for_ai():
            dom_refreshed = True
        if self._should_stop():
            return False
        if run.page_num == 1 and not len(self._vocab()) and self._needs_vocabulary(run.normal_questions):
            switched = self._harvest_from_vocabulary_tab()
            if switched is None:
                return False
            if switched:
                dom_refreshed = True
        if dom_refreshed and run.scoped_material:
            print("    多题组页面切换过上下文页面，无法按大题块重新定位题目，停止当前任务（不提交）")
            return False
        if dom_refreshed:
            run.questions, run.directions = self.parser.parse_all()
            if self.parser.incomplete:
                self._track_question_coverage("重新读取时有题目未能识别，列表不完整。")
                print("    本页有交互题未能解析，停止当前任务")
                return False
            if self._should_stop():
                return False
            run.refresh_page_keys()
            run.normal_questions = [q for q in run.questions if q.q_type not in [
                QuestionType.VOCABULARY_FLASHCARD,
                QuestionType.VIDEO,
                QuestionType.AUDIO,
                QuestionType.SELF_CHECK,
                QuestionType.DISCUSSION_BOARD,
                QuestionType.RECORD,
                QuestionType.ORAL_ALOUD,
            ]]
            if run.prefetch is not None:
                print("    上下文页面切换后，放弃预取答案")
                run.prefetch = None
        if self._has_video_on_page():
            if not self._preprocess_video_if_needed(run.tab_name, run.l1_idx, run.l2_idx,
                                                   skip_transcription=False):
                return False
            if self._should_stop():
                return False
        if self._has_audio_on_page():
            if not self._preprocess_audio_if_needed(run.tab_name, run.l1_idx, run.l2_idx,
                                                   skip_transcription=False):
                return False
            if self._should_stop():
                return False
        if run.scoped_material:
            # 本大题块的材料已由逐块流程注入，再抓整页材料会把别的大题的文章塞进来。
            return None
        fallback_passage = self._extract_passage()
        if fallback_passage:
            self.ai_client.add_passage_if_new(fallback_passage)
        return None

    def _answer_large_fills(self, run: _TabRun):
        """超过 8 个空的填空题分块问 AI、逐块填写，然后从普通题里移走。"""
        large_fills = [q for q in run.normal_questions
                       if q.q_type in (QuestionType.FILL_IN, QuestionType.BANKED_CLOZE)
                       and len(q.inputs) > 8
                       and not is_expression_bank_question(q)]
        for q in large_fills:
            if self._should_stop():
                return False
            def track_blank_progress(filled, total, question=q):
                run.note(question, 'filled' if filled == total else 'partial', f'已校验 {filled}/{total} 空。')

            if self._answer_chunked_fill(q, run.directions, on_progress=track_blank_progress):
                run.success_count += 1
                run.note(q, 'filled', '所有空已填写，等待提交确认。')
        run.normal_questions = [q for q in run.normal_questions if q not in large_fills]
        return None

    def _get_ai_response(self, run: _TabRun):
        """本页的 AI 回答存进 run.ai_response：第 1 页且题目和材料都没变时用预取结果，否则同步问 AI。"""
        run.ai_response = None
        used_prefetch = (run.prefetch is not None and run.page_num == 1
                         and run.current_signature == run.prefetch_signature
                         and not self._retry_hint
                         and run.prefetch.materials == tuple(
                             (m['role'], m['content']) for m in self.ai_client.material_messages))
        if used_prefetch:
            print(f"    等待播放期间的 AI 预取答案（已运行 {run.prefetch.elapsed:.1f}s）...")
            run.ai_response = run.prefetch.wait(timeout=180)
            if run.ai_response:
                print(f"    预取答案已就绪（总耗时 {run.prefetch.elapsed:.1f}s）")
            else:
                print("    预取未返回，改为同步请求")
        if not run.ai_response:
            prompt = self.prompt_builder.build(run.normal_questions, run.directions) if run.normal_questions else ""
            if prompt and self._retry_hint:
                prompt = AISolver._with_retry_answers(self, prompt)
            if self._should_stop():
                return False
            shot = self._question_screenshot(run.normal_questions)
            run.ai_response = self.ai_client.ask(
                prompt, stop_requested=self.stop_requested, screenshot=shot,
                require_image=self._requires_image_context(run.normal_questions),
                **({'remember': False} if self._retry_hint else {})
            ) if run.normal_questions else None
        if self._should_stop():
            return False
        return None

    def _write_answers(self, run: _TabRun):
        """按 AI 回答逐题准备答案并写入，写不进的交给二次修正；本页没答全或 AI 没回答就停止任务。"""
        ai_response = run.ai_response
        if ai_response:
            failed_questions = []
            prepared_items = []
            mark_whole_text_answer(run.normal_questions)

            for q in run.normal_questions:
                if self._should_stop():
                    return False
                prepared_items.append((q, self._prepare_answer(run, q, ai_response) or ""))

            for q, ans in prepared_items:
                if self._should_stop():
                    return False
                if ans:
                    if self.executor.execute(q, ans):
                        run.success_count += 1
                        run.note(q, 'filled', '已填写，等待提交确认。')
                    elif getattr(self.executor, 'last_text_write_failed', False) is True:
                        # 答案本身已有，只是写进输入框后回读不一致（执行器已打诊断并试过兜底），
                        # 重新请求 AI 换一份答案也写不进去，反而白等一轮逐字输入。
                        run.note(q, 'unknown', '答案写入输入框后校验不一致。')
                        print(f"    题目 {q.number} 答案写入后校验不一致，不再重新请求 AI")
                    elif getattr(self.executor, 'last_dropdown_open_failed', False) is True:
                        # 下拉菜单打不开是页面交互问题，换一份答案也选不上；本页不提交、任务保留未完成。
                        run.note(q, 'unknown', '下拉菜单打不开，未能选上答案。')
                        print(f"    题目 {q.number} 下拉菜单打不开，不再重新请求 AI")
                    else:
                        run.note(q, 'unknown', '未确认写入成功。')
                        failed_questions.append(q)
                else:
                    run.note(q, 'pending', '未获取到这道题的答案。')
                    print(f"    题目 {q.number} 无答案")
                    failed_questions.append(q)

            if failed_questions:
                repaired = self._repair_questions(failed_questions, run.directions, on_repaired=(
                    lambda question: run.note(question, 'filled', '重试填写成功，等待提交确认。')
                ))
                run.success_count += repaired
                print(f"    二次修正成功 {repaired}/{len(failed_questions)} 题")

            run.total_answered += run.success_count
            print(f"    本页成功填写 {run.success_count}/{run.total_questions} 题")
            if run.success_count != run.total_questions:
                print("    本页未完整填写，停止当前任务，请检查答案和选项状态")
                return False
        elif run.normal_questions:
            for question in run.normal_questions:
                run.note(question, 'pending', 'AI 未返回答案。')
            print("    AI 未返回答案，停止当前任务")
            return False
        else:
            run.total_answered += run.success_count
            print(f"    本页成功填写 {run.success_count}/{run.total_questions} 题")
            if run.success_count != run.total_questions:
                print("    本页未完整填写，停止当前任务，请检查答案和选项状态")
                return False
        return None

    def _prepare_answer(self, run: _TabRun, q: Question, ai_response: str) -> str:
        """从整页 AI 回答里取这道题的答案：选择题按题号截取，排序题按原文顺序校正，写作题字数不够就扩写。"""
        if q.q_type in [QuestionType.SINGLE_CHOICE, QuestionType.LISTENING_CHOICE,
                        QuestionType.VIDEO_CHOICE, QuestionType.MULTIPLE_CHOICE,
                        QuestionType.VOCABULARY_TEST]:
            ans = self._extract_single_answer(ai_response, q.number)
        elif q.q_type in [QuestionType.BANKED_CLOZE, QuestionType.FILL_IN,
                          QuestionType.DROPDOWN_SELECT]:
            ans = ai_response
        elif q.q_type == QuestionType.SORTING and len(run.normal_questions) > 1:
            ans = self._extract_single_answer(ai_response, q.number)
        else:
            ans = ai_response

        if ans and q.q_type == QuestionType.SORTING:
            letters = [opt.letter for opt in q.options]
            order = self.executor._parse_sorting_order(ans, letters)
            corrected = self._reorder_sorting_by_transcript(q, order)
            if corrected and corrected != order:
                ans = ' '.join(corrected)
        if ans and q.q_type == QuestionType.TEXT and q.whole_text_answer:
            ans = AISolver._ensure_writing_length(self, q, ans, run.directions)
        return ans

    def _submit_self_check_page(self, run: _TabRun):
        """只有自评勾选、没有其他要答的题时，直接提交本页。"""
        if self._should_stop():
            return False
        if run.self_check_handled and not run.normal_questions:
            _dismiss_known_info_overlays(self.driver)
            _install_submit_network_hook(self.driver)
            if not self.executor.submit() or not self._wait_for_submit_complete():
                run.update_submit_state('filled', '已填写，未确认提交。')
                return False
            run.update_submit_state('done', '已确认本页提交。')
            if self._should_stop():
                return False
        return None

    def _go_to_next_page(self, run: _TabRun):
        """有「下一题」按钮就翻页并重新开始逐页循环；没有就交给提交阶段。"""
        next_btn = self._find_next_question_button()
        if next_btn:
            self._track_question_coverage("只显示已读取的页面；翻页不代表已确认提交。")
            run.update_submit_state('filled', '已填写；翻页前未确认本页提交。')
            print(f"    点击下一题...")
            pre_click_signature = run.current_signature

            if self._should_stop():
                return False
            if not WebDriverHelper.safe_click(self.driver, next_btn):
                print(f"    点击下一题失败")
                return False

            if not self._wait_for_content_change(pre_click_signature, timeout=30):
                if self._should_stop():
                    return False
                print(f"    内容未变化，未确认翻页完成")
                return False

            run.page_num += 1

            if run.page_num > 50:
                print(f"    达到最大页数限制，停止")
                return False
            return _LOOP_CONTINUE
        return None

    def _submit_or_finish_tab(self, run: _TabRun):
        """最后一页：提交（或交给「我的作业」专用提交）；没有可答内容时判定跳过、出错或重新登录。"""
        if self._should_stop():
            return False
        submit_override = getattr(self, '_page_submit_override', None)
        custom_submit = bool(run.total_questions) and callable(submit_override)
        if run.total_questions and not custom_submit:
            _dismiss_known_info_overlays(self.driver)
            _install_submit_network_hook(self.driver)
        if custom_submit:
            # 「我的作业」只能提交一次：交给专用提交流程按平台弹窗确认，不重复点击提交。
            if not submit_override():
                run.update_submit_state('filled', '已填写，未确认提交。')
                self._last_tab_outcome = 'error'
                return False
            run.update_submit_state('done', '已确认提交。')
            print(f"    已提交")
        elif run.total_questions and self.executor.submit():
            if not self._wait_for_submit_complete():
                run.update_submit_state('filled', '已填写，未确认提交。')
                self._last_tab_outcome = 'error'
                return False
            run.update_submit_state('done', '已确认本页提交。')
            if self._should_stop():
                return False
            print(f"    已自动提交")
        elif run.total_questions and run.all_self_submitting:
            print(f"    本页录音已逐条上传/评分，无需点击页面提交按钮")
        elif run.total_questions:
            run.update_submit_state('filled', '已填写，未找到可用的提交按钮。')
            print(f"    没找到可点击的提交按钮，请手动提交")
            self._last_tab_outcome = 'error'
            return False
        elif not run.special_handled:
            if run.total_record_skipped > 0 and run.total_answered == 0:
                print("    本任务为跟读/录音任务，已按配置自动跳过")
                self._last_tab_outcome = 'skipped_record'
                return False
            if run.total_record_skipped > 0 and run.total_answered > 0:
                print("    本页跟读/录音题已按配置跳过，其余页面已完成")
                return _LOOP_BREAK
            if AISolver._is_currently_on_sso(self):
                if not run.relogin_tried and self._recover_sso_login():
                    run.relogin_tried = True
                    if not self.stop_requested.wait(2.0) and not AISolver._is_currently_on_sso(self):
                        return _LOOP_CONTINUE
                self._last_tab_outcome = 'auth_failed'
                return False
            non_answer = getattr(self.parser, 'non_answer_containers', 0)
            if (isinstance(non_answer, int) and non_answer > 0
                    and not self.parser.incomplete and not self._page_needs_answer()):
                print("    该页无需作答（未检测到作答控件），跳过并继续")
                self._last_tab_outcome = 'skipped'
                return False
            print("    未确认有可处理内容，保留任务为未完成")
            self._last_tab_outcome = 'error'
            return False
        print(f"    没有更多题目了")
        self._track_question_coverage(
            "已读取到最后一页；之前页面的提交状态以各题记录为准。" if run.page_num > 1
            else "明细显示本次在页面中识别到的题目。"
        )
        return _LOOP_BREAK

    def _extract_single_answer(self, ai_response: str, question_number: int) -> str:
        answer = AnswerExecutor._extract_answer_by_number(ai_response, question_number)
        if answer:
            return answer
        if re.search(AnswerExecutor.NUMBER_PREFIX_PATTERN, ai_response, re.IGNORECASE):
            return ""
        lines = [l.strip() for l in ai_response.split('\n') if l.strip()]
        if 1 <= question_number <= len(lines):
            return lines[question_number - 1]
        return ""

    def _generate_questions_signature(self, questions: List[Question]) -> str:
        if not questions:
            return "empty"

        parts = []
        for q in questions:
            q_type = q.q_type.name if q.q_type else "UNKNOWN"
            text_preview = re.sub(r'\s+', ' ', q.text or '').strip()
            if q.q_type in (QuestionType.RECORD, QuestionType.ORAL_ALOUD):
                stable = [(item.get('prompt') or item.get('text') or '').strip()
                          for item in (q.record_items or [])]
                stable = [value for value in stable if value]
                text_preview = '|'.join(stable)
            option_preview = "|".join(opt.text[:30] for opt in q.options[:4])
            page_progress = ""
            if q.q_type == QuestionType.RECORD:
                try:
                    page_progress = self.driver.execute_script("""
                        const progress = document.querySelector('.comp-question-progress .percent');
                        return progress ? progress.style.width : '';
                    """) or ""
                except Exception:
                    pass
            parts.append(f"{q.number}:{q_type}:{text_preview}:{option_preview}:{page_progress}")

        return hashlib.md5("|".join(parts).encode()).hexdigest()[:16]

    def solve_current_page(self, chapter_name: str = "unknown") -> bool:
        print("\n" + "=" * 60)
        print(" 开始处理当前停留的页面")
        print("=" * 60)

        self._publish_processed_groups = set()
        self._inline_learning_tried = False
        self._reading_ctx_tried = False
        self._pending_reading_context = None

        if AISolver._is_currently_on_sso(self):
            if not self._recover_sso_login():
                print("\n" + "=" * 60)
                print(" 登录状态已失效且未完成重新登录，当前页面未处理完成")
                print("=" * 60)
                return False
            if self.stop_requested.wait(2.0):
                return False

        quick_tab_name = f"quick_current_page_{int(time.time())}"
        self.ai_client.force_reset(f"{chapter_name}_{quick_tab_name}")

        state_key = self._generate_content_hash()

        if not state_key or state_key == "empty":
            state_key = f"{chapter_name}_{int(time.time())}"

        print(f"    内容标识: {state_key[:50]}...")

        if state_key in self.processed_hashes:
            print(f"   【继续】该页面的哈希已被记录，正在执行作答...")

        self.processed_hashes.add(state_key)

        try:
            page_text = (self.driver.find_element(By.TAG_NAME, 'body').text or "").lower()
        except Exception:
            page_text = ""
        if 'collocation' in page_text or 'from the texts' in page_text:
            self._pending_reading_context = {'mode': 'current_page'}

        success = self._process_current_tab_content(
            chapter_name,
            quick_tab_name,
            0,
            0
        )

        print(f"\n{'=' * 60}")
        print(" 当前页面处理已停止" if self._should_stop() else
              (" 当前页面处理完毕" if success else " 当前页面未处理完成"))
        print(f"{'=' * 60}")
        return success

    def _find_next_question_button(self) -> Optional[Any]:
        selectors = [
            '.next-question-btn:not(.disabled)',
            '.btn-next:not([disabled])',
            'button.next:not(.disabled)',
            '.pagination-next:not(.disabled)',
            '.question-next:not(.disabled)',
            '.action.next:not(.disabled)',
            '.submit-bar-pc--btn-next:not(.disabled)',
        '.next-btn:not(.disabled)',
            '[class*="next"]:not(.disabled)',
            '.question-common-course-page a.btn',
            '.question-common-course-page .btn',
            'a.btn',
            'a[class*="btn"]',
        ]

        for selector in selectors:
            try:
                btns = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for btn in btns:
                    if btn.is_displayed() and btn.is_enabled():
                        text = btn.text.lower()
                        aria_label = (btn.get_attribute('aria-label') or '').lower()
                        if any(k in text or k in aria_label for k in ['下一题', 'next', '下一页', 'next question']):
                            return btn
            except Exception as e:
                error_msg = str(e)
                print(f"操作失败: {error_msg[:50]}")
                logger.error(f"详细错误: {error_msg}", exc_info=True)
                continue

        try:
            all_btns = self.driver.find_elements(By.CSS_SELECTOR, 'button, a')
            for btn in all_btns:
                if not btn.is_displayed():
                    continue
                text = btn.text.lower()
                if any(k in text for k in ['下一题', 'next question', '下一页', 'next']):
                    if 'submit' not in text and '提交' not in text:
                        return btn
        except:
            pass

        return None

    def _generate_content_hash_from_direction(self) -> str:
        if self._is_publish_page():
            return hashlib.md5(self._publish_current_url().encode()).hexdigest()[:16]
        try:
            direction_elem = WebDriverHelper.safe_find_element(
                self.driver,
                ['.abs-direction', '.layout-direction-container', '.direction-container']
            )
            if direction_elem:
                text = direction_elem.text.strip()
                if text:
                    return hashlib.md5(text.encode()).hexdigest()[:16]
        except:
            pass
        return "empty"

    def _generate_content_hash(self) -> str:
        if self._is_publish_page():
            return hashlib.md5(self._publish_current_url().encode()).hexdigest()[:16]
        try:
            direction_elem = WebDriverHelper.safe_find_element(
                self.driver,
                ['.abs-direction', '.layout-direction-container', '.discussion-title']
            )
            if direction_elem:
                text = direction_elem.text.strip()
                if text:
                    return hashlib.md5(text.encode()).hexdigest()[:16]

            questions, _ = self.parser.parse_all()
            if questions:
                content = "|".join([f"{q.number}:{q.text[:30]}" for q in questions[:3]])
                return hashlib.md5(content.encode()).hexdigest()[:16]

            body = self.driver.find_element(By.TAG_NAME, 'body').text[:300]
            return hashlib.md5(body.encode()).hexdigest()[:16]

        except Exception as e:
            error_msg = str(e)
            print(f"    生成哈希失败:{error_msg[:50]} ")
            logger.error(f"详细错误: {error_msg}", exc_info=True)
            return "empty"

    def _get_level1_tabs(self) -> List[Dict]:
        tabs = []
        elements = WebDriverHelper.safe_find_elements(self.driver, Selectors.LEVEL1_TABS)
        seen = set()
        for elem in elements:
            try:
                title = elem.get_attribute('title') or elem.text.strip().split('\n')[0]
                if title and title not in seen and len(title) < 50:
                    seen.add(title)
                    tabs.append({
                        'element': elem,
                        'title': title,
                        'is_active': 'activity' in (elem.get_attribute('class') or '').lower()
                    })
            except:
                continue
        return tabs

    def _get_level2_tabs(self) -> List[Dict]:
        tabs = []
        container = WebDriverHelper.safe_find_element(
            self.driver,
            ['.pc-header-tasks-container', '.pc-header-tasks-layout']
        )
        if not container:
            return tabs
        elements = WebDriverHelper.safe_find_elements(
            self.driver,
            Selectors.LEVEL2_TABS,
            parent=container
        )
        seen = set()
        for elem in elements:
            try:
                title = elem.text.strip().split('\n')[0]
                if title and title not in seen and len(title) < 50:
                    seen.add(title)
                    tabs.append({
                        'element': elem,
                        'title': title,
                        'is_active': 'activity' in (elem.get_attribute('class') or '').lower()
                    })
            except:
                continue
        return tabs

    def _extract_passage(self, root=None) -> str:
        """读取阅读材料。root 为大题块时只读块内材料；整页读取时收集全部不重复的材料，
        只有一篇时与旧版逐字一致，多篇时用分隔线合并（不再只取第一篇）。"""
        selectors = [
            '.question-common-abs-material',
            '.text-material-wrapper',
            '.reading-passage',
            '.passage-content',
        ]
        scope = root if root is not None else self.driver
        min_len = 80 if root is not None else 200
        parts: List[str] = []

        for selector in selectors:
            try:
                elems = scope.find_elements(By.CSS_SELECTOR, selector)
                for elem in elems:
                    if elem.find_elements(By.TAG_NAME, 'video'):
                        continue
                    if root is not None and elem.find_elements(By.CSS_SELECTOR, '.audio-material-wrapper') \
                            and not elem.find_elements(By.CSS_SELECTOR, '.text-material-wrapper'):
                        continue
                    text = elem.text.strip()
                    if len(text) <= min_len:
                        continue
                    if any(text in part for part in parts):
                        continue
                    covered = [part for part in parts if part in text]
                    if covered:
                        position = parts.index(covered[0])
                        parts = [part for part in parts if part not in covered]
                        parts.insert(position, text)
                    else:
                        parts.append(text)
            except:
                continue

        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        return "\n\n---\n\n".join(parts)

    def _handle_confirm_dialog(self):
        self._last_dialog_kind = None
        self._last_dialog_text = ''
        if self._should_stop():
            return False
        try:
            res = self.driver.execute_script("""
                const clean = t => (t || '').replace(/\\s+/g, ' ').trim();
                const styleVisible = el => {
                    if (!el) return false;
                    const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    return !style || (style.display !== 'none' && style.visibility !== 'hidden'
                        && style.opacity !== '0');
                };
                // 正在播放退场动画的弹窗（浏览器最小化时动画走不完，会一直留在页面上）视为已关闭。
                const LEAVING = /(^|\\s)[\\w-]*(?:zoom|fade|move-up|slide-up)-leave(?:-start|-active)?(\\s|$)/;
                const leaving = el => {
                    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
                        const c = typeof n.className === 'string' ? n.className : (n.getAttribute('class') || '');
                        if (LEAVING.test(c)) return true;
                        if (n.classList && n.classList.contains('ant-modal-wrap')) break;
                    }
                    return false;
                };
                const wrapOf = el => typeof el.closest === 'function' ? el.closest('.ant-modal-wrap') : null;
                const vis = el => {
                    if (!el || leaving(el)) return false;
                    const wrap = wrapOf(el);
                    if (wrap && (!styleVisible(wrap) || leaving(wrap))) return false;
                    if (el.getClientRects && el.getClientRects().length) return styleVisible(el);
                    return !!(wrap && styleVisible(el));
                };
                const containers = [...document.querySelectorAll(
                    '[role="dialog"], .ant-modal, .ant-modal-confirm, [class*="modal"], [class*="dialog"]'
                )].filter(el => vis(el) && !el.classList.contains('ant-modal-mask'));
                if (!containers.length) return null;

                // 同一个「确定提交吗？」按钮 3 秒内不再连点：弹窗只是关得慢时，连点会重复发提交请求。
                const COOLDOWN_MS = 3000;
                const now = Date.now();
                for (let i = containers.length - 1; i >= 0; i--) {
                    const modal = containers[i];
                    const modalText = clean(modal.innerText);
                    if (!modalText) continue;

                    const isValidationError = /还有.*没有作答|请完成后提交|请先作答|字数不足|不能少于|请先上传/.test(modalText);
                    const isInfoOverlay = /本单元学习时间|学习截止时间已过|是否必修/.test(modalText) ||
                        !!modal.querySelector('.system-info-cloud-ok-button');
                    // 成功提示按整个弹窗的文字判断（内层页脚只有「我知道了」，单看它认不出来）。
                    const root = modal.closest('.ant-modal, [role="dialog"]') || modal;
                    const rootText = clean(root.innerText);
                    const isSuccess = !isValidationError && !/确定提交吗|取消|取 消/.test(rootText) &&
                        (/(?<!未)(?:提交成功|保存成功|已提交)/.test(rootText) || /^成功$/.test(rootText));

                    const btns = [...modal.querySelectorAll('button, a.btn, .btn, a')].filter(vis);
                    let target = null;
                    if (isSuccess) {
                        const okBtns = [...root.querySelectorAll('button, a.btn, .btn')].filter(vis);
                        target = okBtns.find(b => /我知道了|确定|确认|ok/i.test(clean(b.innerText))) || okBtns[0];
                        if (target) target.click();
                        return {kind: 'success_dialog', text: rootText.slice(0, 120)};
                    }
                    if (isValidationError || isInfoOverlay) {
                        target = btns.find(b => b.classList && b.classList.contains('system-info-cloud-ok-button')) ||
                            btns.find(b => /我知道了|确定|确认|ok/i.test(clean(b.innerText))) ||
                            btns[0];
                        if (target) {
                            target.click();
                            return {
                                kind: isValidationError ? 'validation_error' : 'info_overlay',
                                text: modalText.slice(0, 120)
                            };
                        }
                    } else {
                        for (const b of btns) {
                            const txt = clean(b.innerText).replace(/\\s+/g, '');
                            if (!txt || /取消|cancel|关闭|close|返回/i.test(txt)) continue;
                            if (/确认提交|确认|确定|提交|我知道了|继续|ok|submit/i.test(txt)) {
                                target = b;
                                break;
                            }
                        }
                        if (target) {
                            const clickedAt = Number(target.__unipusConfirmClickedAt || 0);
                            if (clickedAt && now - clickedAt < COOLDOWN_MS) {
                                return {kind: 'confirm_pending', text: modalText.slice(0, 120)};
                            }
                            target.__unipusConfirmClickedAt = now;
                            target.click();
                            return {kind: 'confirm', text: modalText.slice(0, 120)};
                        }
                    }
                }
                return null;
            """)
            if isinstance(res, dict) and res.get('kind'):
                self._last_dialog_kind = res['kind']
                self._last_dialog_text = res.get('text', '')
                # 冷却中的确认弹窗这次没有点击，不必等它关闭，交给调用方继续检查提交是否已完成。
                if res['kind'] != 'confirm_pending' and self.stop_requested.wait(1):
                    return False
                return True
        except Exception:
            pass
        return False

    def _page_needs_answer(self) -> bool:
        driver = getattr(self, 'driver', None)
        if driver is None:
            return True
        for selector in ANSWER_WIDGET_SELECTORS:
            try:
                elements = driver.find_elements(By.CSS_SELECTOR, selector)
            except Exception:
                continue
            if not isinstance(elements, (list, tuple)):
                continue
            for element in elements:
                try:
                    if element.is_displayed():
                        return True
                except Exception:
                    continue
        return False
