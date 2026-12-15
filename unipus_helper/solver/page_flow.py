"""AISolver 的 PageFlowMixin：一般播放器当前页的处理（_process_current_tab_content 及各阶段方法）、单题答案整理、题目签名、本页阅读材料提取。

拆分第 4 步从 UnipusAI_Helper.AISolver 搬来；2026-12-15 整理方案 05 第 4 项再把状态（tab_run）、多题组（multi_block）、累积作答与预取（accumulation）、杂项（page_nav）搬到同目录的独立模块。
"""
import hashlib
import re
from typing import List, Optional

from selenium.webdriver.common.by import By

from unipus_helper.record_skip import should_skip_record_question
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.text_rules import is_expression_bank_question
from unipus_helper.web_helper import WebDriverHelper
from unipus_helper.answer_executor import mark_whole_text_answer, AnswerExecutor
from unipus_helper.answer_prefetch import AnswerPrefetch
from unipus_helper.page_waits import _dismiss_known_info_overlays, _install_submit_network_hook
from unipus_helper.homework import MANUAL_SUBMIT
from unipus_helper.solver.tab_run import _TabRun, _LOOP_CONTINUE, _LOOP_BREAK

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class PageFlowMixin:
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
                    # 测试桩 MagicMock(spec=AISolver) 会返回 MagicMock，只认恰为 True。
                    if q.q_type == QuestionType.VIDEO and self._has_video_page_submit_button() is True:
                        return self._submit_scored_video_page(run, q)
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

    def _has_video_page_submit_button(self) -> bool:
        """视频页底部有可用的页面「提 交」按钮（旧版播放器的计分视频弹题页）时返回 True；只读，不点击。

        和低分重做的「直接可作答」检测共用同一段脚本，提交按钮的认定（选择器、文案、禁用态、弹窗内不算）完全一致；
        没有浏览器或脚本出错时返回 False，超时/断连照常上抛。
        """
        direct = self._check_direct_editable_redo_page()
        return isinstance(direct, dict) and direct.get('submitFound') is True

    def _submit_scored_video_page(self, run: _TabRun, q: Question):
        """计分视频弹题页：视频播完、弹题答完后还要点页面「提 交」，平台才记录本次作答和成绩。"""
        submit_override = getattr(self, '_page_submit_override', None)
        if callable(submit_override):
            # 「我的作业」只能提交一次：交给专用钩子（目前只检查题卡、留给用户手动提交）。
            result = submit_override()
            if result == MANUAL_SUBMIT:
                run.note(q, 'filled', '视频已播完，等待手动提交。')
                self._last_tab_outcome = MANUAL_SUBMIT
                return False
            submitted = bool(result)
        else:
            _dismiss_known_info_overlays(self.driver)
            _install_submit_network_hook(self.driver)
            submitted = bool(self.executor.submit()) and bool(self._wait_for_submit_complete())
        if not submitted:
            run.note(q, 'filled', '视频已播完，未确认提交。')
            self._last_tab_outcome = 'error'
            return False
        run.note(q, 'done', '视频播放并提交完成。')
        print("    视频页面已提交完成")
        self.processed_hashes.add(run.content_hash)
        return True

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
            if callable(getattr(self, '_page_submit_override', None)):
                return None  # 「我的作业」不在这里直接提交，交给提交阶段的专用钩子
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
        custom_submit = bool(run.total_questions or run.self_check_handled) and callable(submit_override)
        if run.total_questions and not custom_submit:
            _dismiss_known_info_overlays(self.driver)
            _install_submit_network_hook(self.driver)
        if custom_submit:
            # 「我的作业」只能提交一次：交给专用钩子处理（目前只检查题卡、留给用户手动提交）。
            result = submit_override()
            if result == MANUAL_SUBMIT:
                run.update_submit_state('filled', '已填写，等待手动提交。')
                self._last_tab_outcome = MANUAL_SUBMIT
                return False
            if not result:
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


