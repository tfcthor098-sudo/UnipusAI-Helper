"""AISolver 的 AccumulationMixin：累积作答（_process_tab_with_accumulation）、音视频与答案预取、排序题按转写对齐。

2026-12-15 整理方案 05 第 4 项从 page_flow.py 原样搬来（方法体不变）。
"""
import re
from typing import List, Optional, Dict

from unipus_helper.record_skip import should_skip_record_question
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import is_expression_bank_question
from unipus_helper.answer_prefetch import AnswerPrefetch


class AccumulationMixin:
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
