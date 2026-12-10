"""AISolver 的 SubmitWaitMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：提交等待：等待提交完成、查找可见提交按钮、等待页面内容变化。"""
import re
import time
from typing import Optional, Any

from selenium.webdriver.common.by import By

from unipus_helper.app_runtime import logger
from unipus_helper.answer_executor import AnswerExecutor
from unipus_helper.page_waits import (
    _read_submit_network_state, _read_submit_progress_toast, _describe_submit_timeout_state,
)


class SubmitWaitMixin:
    def _wait_for_submit_complete(self, timeout: int = 18, grading_timeout: int = 60) -> bool:
        if self.stop_requested.wait(1.5):
            return False
        start = time.time()
        effective_timeout = timeout
        resubmit_count = 0
        last_click_elapsed = 0.0
        grading_notified = False
        grace_used = False

        while not self._should_stop():
            elapsed = time.time() - start
            if elapsed >= effective_timeout:
                if not grace_used and not self._should_stop():
                    try:
                        if self._handle_confirm_dialog():
                            dialog_kind = getattr(self, '_last_dialog_kind', None)
                            if dialog_kind == 'validation_error':
                                dialog_text = str(getattr(self, '_last_dialog_text', '') or '')[:80]
                                print(f"   提交被页面拦截（{dialog_text}），保留任务为未完成")
                                return False
                            grace_used = True
                            effective_timeout = elapsed + 8
                            if dialog_kind == 'info_overlay':
                                net_state = _read_submit_network_state(self.driver)
                                no_req = net_state is None or (
                                    net_state.get('reqCount', 0) == 0 and net_state.get('inFlight', 0) == 0
                                )
                                if no_req and resubmit_count < 2:
                                    print("   已关闭提示遮罩，重新点击提交")
                                    if self.executor.submit():
                                        resubmit_count += 1
                                        last_click_elapsed = elapsed
                            continue
                    except Exception:
                        pass
                break
            try:
                self._last_dialog_kind = None
                self._last_dialog_text = ''
                if self._handle_confirm_dialog():
                    dialog_kind = getattr(self, '_last_dialog_kind', None)
                    if dialog_kind == 'validation_error':
                        dialog_text = str(getattr(self, '_last_dialog_text', '') or '')[:80]
                        print(f"   提交被页面拦截（{dialog_text}），保留任务为未完成")
                        return False
                    if dialog_kind == 'info_overlay':
                        net_state = _read_submit_network_state(self.driver)
                        no_req = net_state is None or (
                            net_state.get('reqCount', 0) == 0 and net_state.get('inFlight', 0) == 0
                        )
                        if no_req and resubmit_count < 2:
                            print("   已关闭提示遮罩，重新点击提交")
                            if self.executor.submit():
                                resubmit_count += 1
                                last_click_elapsed = elapsed
                    continue
                submit_btn = self._find_visible_submit_button()
                if submit_btn is None:
                    print(f"   提交按钮已消失，提交完成")
                    return True

                body_text = (self.driver.find_element(By.TAG_NAME, 'body').text or '').lower()
                if re.search(r'(?<!未)(?:提交成功|保存成功|已提交)|'
                             r'\b(?:successfully\s+(?:submitted|saved)|'
                             r'(?:submitted|saved)\s+successfully)\b', body_text):
                    print(f"   检测到成功提示")
                    return True

                net_state = _read_submit_network_state(self.driver)
                toast_text = _read_submit_progress_toast(self.driver)
                grading_active = (
                    (isinstance(net_state, dict)
                     and (net_state.get('gradingPending') or net_state.get('inFlight', 0) > 0))
                    or any(kw in toast_text for kw in ('正在提交', '评测中', '评分中'))
                )
                if grading_active:
                    if effective_timeout < grading_timeout:
                        effective_timeout = max(timeout, grading_timeout)
                    if not grading_notified:
                        print(f"   检测到平台提交/智能评测进行中，延长等待上限至 {effective_timeout}s...")
                        grading_notified = True
                elif (isinstance(net_state, dict)
                      and net_state.get('reqCount', 0) == 0
                      and net_state.get('inFlight', 0) == 0
                      and not net_state.get('gradingPending')
                      and resubmit_count < 2
                      and (elapsed - last_click_elapsed) >= 4.0):
                    print(f"   尚未检测到提交请求，尝试重新点击提交按钮（第 {resubmit_count + 1}/2 次）")
                    if self.executor.submit():
                        resubmit_count += 1
                        last_click_elapsed = elapsed

            except Exception:
                pass

            if self.stop_requested.wait(0.5):
                return False

        print(f"   等待提交确认超时（{effective_timeout}s），保留任务为未完成")
        diag = _describe_submit_timeout_state(self.driver, _read_submit_network_state(self.driver))
        if diag:
            print(f"   超时现场诊断: {diag}")
        return False

    def _find_visible_submit_button(self) -> Optional[Any]:
        selectors = [
            '.submit-bar-pc--btn-1_Xvo',
            'button.submit-btn',
            'button[type="submit"]',
            '.question-common-course-page a.btn',
            '.question-common-course-page .btn',
            'a.btn',
            '.btn',
        ]

        for selector in selectors:
            try:
                elems = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for elem in elems:
                    if elem.is_displayed() and AnswerExecutor._is_submit_button(elem):
                        return elem
            except:
                continue

        return None

    def _wait_for_content_change(self, previous_signature: str, timeout: int = 10) -> bool:
        start_time = time.time()
        check_interval = 0.5

        while time.time() - start_time < timeout and not self._should_stop():
            try:
                questions, _ = self.parser.parse_all()
                current_signature = self._generate_questions_signature(questions)

                if current_signature != previous_signature and current_signature != "empty":
                    print(f"         内容已变化: {previous_signature[:8]}... -> {current_signature[:8]}...")
                    return True

            except Exception as e:
                logger.debug(f"等待内容变化时出错: {e}")

            if self.stop_requested.wait(check_interval):
                return False

        print(f"         等待内容变化超时")
        return False
