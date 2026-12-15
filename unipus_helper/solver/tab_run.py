"""页面流程共用的状态：_TabRun（_process_current_tab_content 一次调用的状态）与阶段返回值 _LOOP_CONTINUE / _LOOP_BREAK。

2026-12-15 整理方案 05 第 4 项从 page_flow.py 原样搬来；page_flow 与 multi_block、accumulation 等模块都从这里导入，避免循环导入。
"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any

from unipus_helper.question_models import Question
from unipus_helper.answer_prefetch import AnswerPrefetch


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
