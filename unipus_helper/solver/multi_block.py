"""AISolver 的 MultiBlockMixin：多题组页面（「我的作业」整卷一页平铺多个大题块）的找块、逐块预解析、逐块隔离上下文作答。

2026-12-15 整理方案 05 第 4 项从 page_flow.py 原样搬来（方法体不变）。
"""
import re
from typing import List, Any

from unipus_helper.question_models import Question
from unipus_helper.solver.tab_run import _TabRun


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


class MultiBlockMixin:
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
        """作答一个大题块：只给 AI 本块的阅读材料（没有文字材料时保留外层音视频转写），对话历史与其他块隔离。
        隔离与恢复规则见 OpenAICompatibleClient.isolated_context。"""
        block_passage = self._extract_passage(root=block)
        if block_passage and not self._wait_for_reading_passage(block_passage):
            return False
        inject = not _passage_embedded(block_passage, block_run.questions)
        with self.ai_client.isolated_context(block_passage, inject=inject):
            for phase in (self._run_special_handlers, self._split_page_questions,
                          self._answer_record_questions, self._answer_normal_questions):
                step = phase(block_run)
                if step is not None:
                    return step
            return None
