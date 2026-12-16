"""AISolver 的 TaskFlowMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：任务流程：批量处理选中任务、读分、低分重做入口、点击目录任务、处理单个选中任务。"""
import re
import time
from typing import List, Optional, Dict, Callable
from urllib.parse import urlsplit

from selenium.common.exceptions import NoSuchWindowException, StaleElementReferenceException
from selenium.webdriver.common.by import By

from unipus_helper.course_catalog import select_course_unit
from unipus_helper.task_grading import confirm_task_score
from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType
from unipus_helper.web_helper import WebDriverHelper, raise_if_unrecoverable
from unipus_helper.text_rules import _COMPACT_REDO_LABELS, REDO_RESTRICTION_PHRASES
from unipus_helper.publish.frame import PublishFrameContext, PublishTaskScope
from unipus_helper.page_scripts import PAGE_SCORE_JS, PAGE_SCORE_DIAGNOSE_JS
from unipus_helper.page_waits import _format_webdriver_error, _SsoRedirectError, _wait_for_unit_container

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


def _is_explorationpc_root_route(url) -> bool:
    """旧版播放器停在课程根路由（#/course-v2:.../，还没进 /courseware/... 具体任务页）时返回 True。
    播放器的查询参数只到课程级，具体任务全靠 fragment 里的 /courseware/<id> 决定。"""
    if not isinstance(url, str) or '/_explorationpc_default/' not in url:
        return False
    fragment = urlsplit(url).fragment.strip('/')
    return fragment.startswith('course-v2:') and '/courseware/' not in f'/{fragment}/'


def _is_course_directory_url(url, course_home_url) -> bool:
    """当前页面仍是课程目录页（host 与 path 都和目录地址相同）时返回 True；非字符串（测试桩）一律 False。"""
    if not (isinstance(url, str) and url and isinstance(course_home_url, str) and course_home_url):
        return False
    cur, home = urlsplit(url), urlsplit(course_home_url)
    return (cur.netloc, cur.path.rstrip('/')) == (home.netloc, home.path.rstrip('/'))


def _current_url(driver) -> str:
    try:
        url = driver.current_url
    except Exception as exc:
        raise_if_unrecoverable(exc)
        return ''
    return url if isinstance(url, str) else ''


_PAGE_SCORE_OPEN_FAILURES = {'stopped': '已停止', 'auth_failed': '登录状态已失效，未能重新登录',
                             'error': '点击任务后页面仍停留在课程目录'}


def _format_page_score_diag(diag: Dict):
    """把 PAGE_SCORE_DIAGNOSE_JS 的结果整理成 (详细日志用的完整一行, GUI 日志用的精简一行)。"""
    parts = urlsplit(str(diag.get('url') or ''))
    url = f"{parts.scheme}://{parts.netloc}{parts.path}" + (f"#{parts.fragment}" if parts.fragment else '')  # 不记查询参数
    route = parts.fragment or parts.path
    route = route if len(route) <= 60 else '…' + route[-60:]
    corner = []
    for item in diag.get('bottomLeft') or []:
        if isinstance(item, dict):
            corner.append(f"{item.get('tag', '')}{'[忽略区]' if item.get('ignored') else ''}"
                          f"@{item.get('x')},{item.get('y')}%:\"{str(item.get('text', ''))[:80]}\"")
    tips = [str(t) for t in diag.get('tips') or []]
    frames = f"{diag.get('iframes', 0)}/{diag.get('readableIframes', 0)}"
    full = (f"url={url[:200]} | state={diag.get('readyState', '')} spin={diag.get('spinning')} | "
            f"iframe={frames} | bottomLeft={corner} | tips={tips} | "
            f"iframeScore={list(diag.get('iframeScoreSnippets') or [])} | tail=\"{diag.get('bodyTail', '')}\"")
    brief = f"route={route} | 左下角={corner[:4]} | tips={tips[:3]}"
    return full, brief[:260]


class TaskFlowMixin:
    def process_selected_tabs(self, selected_tabs: List[Dict], chapter_name: str = "",
                              on_task_done: Optional[Callable[[Dict], None]] = None,
                              on_task_skipped: Optional[Callable[[Dict], None]] = None,
                              on_task_skip_finished: Optional[Callable[[Dict], None]] = None) -> bool:
        """返回 False 表示批次因浏览器异常中断，普通任务未完成不影响后续任务。"""
        if not chapter_name:
            chapter_name = "selected_chapter"

        print(f"\n{'=' * 60}")
        print(f"开始处理 {len(selected_tabs)} 个选中任务")
        print(f"{'=' * 60}")

        self.ai_client.start_new_chapter(chapter_name)
        self.processed_hashes.clear()
        self._publish_processed_groups = set()

        course_home_url = selected_tabs[0].get('_directory_url') if selected_tabs else ''
        if not course_home_url:
            try:
                if self._ensure_active_window():
                    course_home_url = self.driver.current_url
            except Exception:
                course_home_url = ''

        done_count = 0
        redone_completed_count = 0
        already_completed_count = 0
        skipped_tasks: List[str] = []
        failed_tasks: List[str] = []
        aborted = False
        auth_failed = False
        consecutive_driver_timeouts = 0

        for task_idx, tab in enumerate(selected_tabs):
            if self._should_stop():
                print("  已请求停止，批量处理提前结束")
                break

            task_label = tab.get('display') or tab.get('l1_title', '')
            was_completed = tab.get('status') == 'done'
            print(f"\n  [{task_idx + 1}/{len(selected_tabs)}] {task_label}")

            if was_completed and not tab.get('redo_requested'):
                already_completed_count += 1
                tab['skip_reason'] = 'already_completed'
                print("  任务此前已完成，跳过重复处理")
                if on_task_skipped:
                    try:
                        on_task_skipped(tab)
                    except Exception as exc:
                        print(f"  跳过回调异常: {str(exc)[:60]}")
                continue
            try:
                status = AISolver._run_tracked_tab(
                    self, tab, task_idx, len(selected_tabs), chapter_name, course_home_url)
            except Exception as exc:
                if AISolver._is_window_closed_error(exc):
                    recovered = False
                    try:
                        recovered = self._ensure_active_window()
                    except Exception as recover_exc:
                        exc = recover_exc
                    if recovered:
                        print(f"  当前任务执行中标签页关闭，已切换到存活标签页，保留勾选并继续后续任务: {str(exc)[:120]}")
                        logger.warning(f"任务执行中途断窗已自愈: {exc}", exc_info=True)
                        status = 'error'
                    else:
                        logger.error(f"浏览器连接中断: {exc}", exc_info=True)
                        aborted = True
                        break
                elif AISolver._is_fatal_driver_error(exc):
                    print(f"  浏览器会话失效，不再重试当前任务: {type(exc).__name__}")
                    logger.error(f"浏览器连接中断: {exc}", exc_info=True)
                    aborted = True
                    break
                elif AISolver._is_driver_timeout_error(exc):
                    consecutive_driver_timeouts += 1
                    if consecutive_driver_timeouts >= 2:
                        print("  浏览器连续响应超时，已中断批量处理；剩余勾选保持原样（请检查页面或点击「重启浏览器」后继续）")
                        logger.error(f"浏览器连续响应超时中断: {exc}", exc_info=True)
                        aborted = True
                        break
                    print(f"  该任务处理异常，已保留勾选，继续处理剩余任务: {str(exc)[:120]}")
                    logger.error(f"任务处理异常: {exc}", exc_info=True)
                    status = 'error'
                else:
                    print(f"  该任务处理异常，已保留勾选，继续处理剩余任务: {str(exc)[:120]}")
                    logger.error(f"任务处理异常: {exc}", exc_info=True)
                    status = 'error'

            if status == 'done':
                consecutive_driver_timeouts = 0
                non_graded_types = {
                    QuestionType.VIDEO, QuestionType.AUDIO,
                    QuestionType.VOCABULARY_FLASHCARD, QuestionType.DISCUSSION_BOARD,
                    QuestionType.SELF_CHECK,
                }
                last_types = getattr(self, '_last_question_types', set())
                skip_score_check = (
                    tab.get('is_scored') is False
                    or (tab.get('is_scored') is not True
                        and bool(last_types)
                        and last_types <= non_graded_types)
                )
                score = None if skip_score_check else AISolver._read_current_attempt_score(self)
                if not skip_score_check and score is None and last_types & {
                        QuestionType.RECORD, QuestionType.ORAL_ALOUD,
                        QuestionType.MY_VOICE_TEXT}:
                    for _ in range(15):
                        if self.stop_requested.wait(2):
                            break
                        score = self._read_task_score()
                        if score is not None:
                            print(f"  朗读评分已返回: {score:g}")
                            break
                retries = int(was_completed)
                retry_status = status
                retry_failed = False
                retry_redo_stop = None
                while score is not None and self._score_is_abnormal(score) and retries < 3:
                    if self._should_stop():
                        break
                    retries += 1
                    print(f"  本次得分 {score:g} 偏低，检查平台重做入口（第 {retries}/3 次）")
                    logger.warning("分数异常重试 %s: %.1f", tab.get('display'), score)
                    self.processed_hashes.clear()
                    # 视频预处理缓存也要清：否则重做时视频不再播放，弹题不会重新出现和作答。
                    for cache_name in ('_publish_processed_groups', '_processed_video_tabs', '_skipped_video_tabs'):
                        if hasattr(self, cache_name):
                            getattr(self, cache_name).clear()
                    # 提交按钮刚消失就立刻重进目录，旧版播放器容易停在课程根路由；先留一点同步时间。
                    settle = self.LOW_SCORE_RETRY_SETTLE_SECONDS
                    if type(settle) in (int, float) and settle > 0 and self.stop_requested.wait(settle):
                        break
                    tab['_low_score_retry'] = True
                    tab['_low_score_retry_score'] = score
                    try:
                        retry_status = AISolver._run_tracked_tab(
                            self, tab, task_idx, len(selected_tabs), chapter_name, course_home_url)
                    except Exception as exc:
                        logger.error(f"重做任务异常: {exc}", exc_info=True)
                        if AISolver._is_window_closed_error(exc):
                            recovered = False
                            try:
                                recovered = self._ensure_active_window()
                            except Exception:
                                recovered = False
                            if not recovered:
                                aborted = True
                            retry_status = 'error'
                            break
                        if AISolver._is_fatal_driver_error(exc):
                            print(f"  重做过程中浏览器会话失效，不再重试当前任务: {type(exc).__name__}")
                            aborted = True
                            retry_status = 'error'
                            break
                        if AISolver._is_driver_timeout_error(exc):
                            consecutive_driver_timeouts += 1
                        retry_status = 'error'
                    finally:
                        tab.pop('_low_score_retry', None)
                        tab.pop('_low_score_retry_score', None)
                    if retry_status != 'done':
                        if retry_status == 'auth_failed':
                            status = retry_status
                        break
                    consecutive_driver_timeouts = 0
                    score = AISolver._read_current_attempt_score(self)

                if retry_status != 'done':
                    print(f"  重做未完成（{retry_status}）")
                    logger.warning("分数异常重做未完成 %s: status=%s",
                                   tab.get('display'), retry_status)
                    if aborted:
                        break
                    if retry_status == 'stopped':
                        break
                    if retry_status == 'auth_failed':
                        auth_failed = True
                        failed_tasks.append(task_label)
                        print("  登录状态已失效且自动重新登录未完成，已暂停批量处理；当前和剩余任务已保留勾选")
                        break
                    if retry_status in ('redo_unavailable', 'redo_unconfirmed'):
                        # 本轮前面那次作答已提交出分，后续自动重做受阻不能把成功改写成「已保留原成绩」。
                        retry_redo_stop = retry_status
                        print("  前一次作答已提交并出分，按已完成记录并保留最新成绩")
                    else:
                        retry_failed = True
                if status == 'done':
                    if was_completed:
                        redone_completed_count += 1
                    else:
                        done_count += 1
                    tab['status'] = 'done'
                    if retry_redo_stop:
                        stop_unavailable = retry_redo_stop == 'redo_unavailable'
                        tab['status_text'] = ('已完成（低分，平台限制再次重做）' if stop_unavailable
                                              else '已完成（低分，再次重做入口未确认）')
                        tab['redo_unavailable'] = stop_unavailable
                        tab['redo_unconfirmed'] = not stop_unavailable
                        tab['_retry_stop_reason'] = retry_redo_stop
                    else:
                        tab['status_text'] = '已完成（低分，重做未确认）' if retry_failed else '已完成'
                        for key in ('redo_unavailable', 'redo_unconfirmed', '_retry_stop_reason'):
                            tab.pop(key, None)
                    if score is not None or not was_completed:
                        tab['session_score'] = score
                    if score is not None:
                        confirm_task_score(tab, score, 'player')
                        print(f"  本次得分 {score:g}（播放器）")
                    elif was_completed and type(tab.get('score')) in (int, float):
                        print(f"  本次未刷新成绩，保留已确认的 {tab['score']:g} 分")
                    if score is not None and self._score_is_abnormal(score):
                        tab['score_abnormal'] = True
                        logger.error("任务分数仍异常 %s: %.1f（已重试 %d 次）",
                                     tab.get('display'), score, retries)
                        print(f"  分数仍异常，标记红色并跳到下一题")
                    elif score is not None or not was_completed:
                        tab['score_abnormal'] = False
                    if on_task_done:
                        try:
                            on_task_done(tab)
                        except Exception as exc:
                            print(f"  完成回调异常: {str(exc)[:60]}")
            if status == 'skipped_no_answer':
                tab['skip_reason'] = 'no_answer'
                skipped_tasks.append(task_label)
                print("  已跳过无需作答页面并取消勾选，继续处理剩余任务")
                if on_task_skipped:
                    try:
                        on_task_skipped(tab)
                    except Exception as exc:
                        print(f"  跳过回调异常: {str(exc)[:60]}")
            elif status in ('redo_unavailable', 'redo_unconfirmed'):
                tab['status'] = 'done'
                confirmed_unavailable = status == 'redo_unavailable'
                tab['status_text'] = ('已完成（低分，平台限制重做）' if confirmed_unavailable
                                      else '已完成（低分，重做入口未确认）')
                tab['score_abnormal'] = True
                tab['redo_unavailable'] = confirmed_unavailable
                tab['redo_unconfirmed'] = not confirmed_unavailable
                already_completed_count += 1
                print("  " + ("平台限制重新作答" if confirmed_unavailable else "未确认重新作答入口")
                      + "，已结束该任务并继续处理后续任务")
                finish = on_task_skip_finished or on_task_done
                if finish:
                    try:
                        finish(tab)
                    except Exception as exc:
                        print(f"  结束任务回调异常: {str(exc)[:60]}")
            elif status == 'already_completed':
                already_completed_count += 1
                tab['skip_reason'] = 'already_completed'
                if on_task_skipped:
                    try:
                        on_task_skipped(tab)
                    except Exception as exc:
                        print(f"  跳过回调异常: {str(exc)[:60]}")
            elif status == 'skipped_record':
                tab['skip_reason'] = 'record'
                skipped_tasks.append(task_label)
                print("  已跳过跟读/录音任务并取消本次勾选（保留未完成状态），继续处理剩余任务")
                if on_task_skipped:
                    try:
                        on_task_skipped(tab)
                    except Exception as exc:
                        print(f"  跳过回调异常: {str(exc)[:60]}")
            elif status == 'skipped_no_ai':
                tab['skip_reason'] = 'no_ai'
                skipped_tasks.append(task_label)
                print("  未配置 AI 接口，已跳过需 AI 作答的任务并取消本次勾选（保留未完成状态），继续处理剩余任务")
                if on_task_skipped:
                    try:
                        on_task_skipped(tab)
                    except Exception as exc:
                        print(f"  跳过回调异常: {str(exc)[:60]}")
            elif status == 'auth_failed':
                auth_failed = True
                failed_tasks.append(task_label)
                print("  登录状态已失效且自动重新登录未完成，已暂停批量处理；当前和剩余任务已保留勾选")
                break
            elif status == 'skipped':
                skipped_tasks.append(task_label)
                print("  已跳过当前任务，继续处理剩余任务")
            elif status == 'stopped':
                break
            elif status == 'error':
                failed_tasks.append(task_label)
                print("  该任务未确认完成，已保留勾选，继续处理剩余任务")

            if self.stop_requested.wait(0.5):
                break

        self._release_transcriber()

        print(f"\n{'=' * 60}")
        if aborted:
            print("浏览器连接异常，已中断批量处理；当前和剩余任务保留勾选。"
                  "请检查浏览器，必要时点击「重启浏览器」，核对当前任务页面的进度后再继续。")
        elif auth_failed:
            print("登录状态已失效且未能自动恢复，已暂停批量处理；当前和剩余任务保留勾选。"
                  "请在任务栏点开课程浏览器重新登录，或点击「重启浏览器」后再继续。")
        elif self._should_stop():
            print("批量处理已停止")
        else:
            print(f"全部 {len(selected_tabs)} 个任务处理完毕"
                  f"（本次新完成 {done_count} / 已完成任务重跑 {redone_completed_count} / "
                  f"此前已完成跳过 {already_completed_count} / 其他跳过 {len(skipped_tasks)} / "
                  f"未确认 {len(failed_tasks)}）")
        if skipped_tasks:
            print(f"  已跳过 {len(skipped_tasks)} 项: {'；'.join(skipped_tasks[:8])}"
                  f"{' …' if len(skipped_tasks) > 8 else ''}")
        if failed_tasks:
            print(f"  未确认完成 {len(failed_tasks)} 项（已保留勾选）: {'；'.join(failed_tasks[:8])}"
                  f"{' …' if len(failed_tasks) > 8 else ''}")
        print(f"{'=' * 60}")
        return not aborted

    def _score_is_abnormal(self, score: float) -> bool:
        types = getattr(self, '_last_question_types', set())
        record_types = {QuestionType.RECORD, QuestionType.ORAL_ALOUD,
                        QuestionType.MY_VOICE_TEXT}
        threshold = (self.config.record_score_threshold if types & record_types
                     else self.config.score_threshold)
        return score < threshold

    def _read_current_attempt_score(self) -> Optional[float]:
        result_score = getattr(self, '_quiz_result_score', None)
        if type(result_score) in (int, float) and 0 <= result_score <= 100:
            return round(float(result_score), 1)
        if self._is_publish_page() is True and isinstance(getattr(self, '_publish_scope', None), PublishTaskScope):
            # 新版播放器的分数在跨域 iframe 题组标题栏里，顶层 PAGE_SCORE_JS 读不到
            return AISolver._wait_publish_attempt_score(self)
        return self._read_task_score()

    PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS = 12.0
    _PUBLISH_SCORE_FINAL_DETAILS = ('任务范围内没有计分题组', '任务范围内没有题目组', '未能进入任务内容')

    def _wait_publish_attempt_score(self) -> Optional[float]:
        """新版播放器提交后在任务范围内轮询题组分数；AI 判题（翻译/写作）可能要几秒才出分。"""
        deadline = time.monotonic() + self.PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS
        while not self._should_stop():
            try:
                score, detail = self._read_publish_scope_score()
            except (ValueError, StaleElementReferenceException) as exc:
                score, detail = None, str(exc)[:80]
            except Exception as exc:
                raise_if_unrecoverable(exc)
                score, detail = None, f'{type(exc).__name__}'
            if type(score) in (int, float) and 0 <= score <= 100:
                return round(float(score), 1)
            if detail in self._PUBLISH_SCORE_FINAL_DETAILS:
                logger.info("新版播放器提交后读分：%s", detail)
                return None
            if time.monotonic() >= deadline or self.stop_requested.wait(0.5):
                break
        logger.info("新版播放器提交后 %.0f 秒内未读到分数：%s", self.PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS, detail)
        return None

    def _with_retry_answers(self, prompt: str) -> str:
        hint = getattr(self, '_retry_hint', '')
        if not hint or not prompt:
            return prompt
        return (prompt + "\n\n【本任务上次平台显示的答案】\n" + hint[:2000] +
                "\n只在题号及题干明确对应时参考这些答案；不要将其他题组的答案套用到本题。")

    def _read_answer_analysis(self) -> str:
        js = """
        const visible = node => node && (node.offsetParent !== null || node.getClientRects().length);
        const selectors = [
            '[class*="analysis"]', '[class*="answer-detail"]', '[class*="answerDetail"]',
            '[class*="correct-answer"]', '[class*="correctAnswer"]',
            '[class*="answer-content"]', '[class*="answerContent"]',
            '[class*="right-answer"]', '[class*="rightAnswer"]',
            '[class*="answerPreview"]', '[class*="result"] [class*="answer"]',
            '.answer-content'
        ];
        const all = Array.from(document.querySelectorAll(selectors.join(','))).filter(visible);
        // 只保留最外层节点，避免嵌套的多层 analysis 节点把同一段答案重复多遍、挤掉后面的题
        const nodes = all.filter(node => !all.some(other => other !== node && other.contains(node)));
        const text = nodes.map(node => node.innerText || node.textContent || '')
            .filter(value => value.trim()).join('\\n').slice(0, 5000);
        const match = text.match(/(?:正确答案|参考答案|标准答案|正确选项|答案解析|correct answer|answer key|(?<![一-龥])答案(?=\\s*[:：\\n]))[\\s\\S]{0,1800}/i);
        return match ? match[0].slice(0, 1800) : '';
        """
        try:
            value = self.driver.execute_script(js)
            return value.strip() if isinstance(value, str) else ''
        except Exception:
            return ''

    # 注意：这段 JS 写在原始字符串里，正则里的反斜杠只写一个（\s 而不是 \\s）。
    REDO_ENTRY_JS = r"""
        const visible = node => node && (node.offsetParent !== null || node.getClientRects().length);
        const compact = text => (text || '').replace(/\s+/g, '').toLowerCase();
        const labelOf = node => node.innerText || node.getAttribute('aria-label') || node.title || '';
        const answerSelectors = [
            '[class*="analysis"]', '[class*="answer-detail"]', '[class*="answerDetail"]',
            '[class*="correct-answer"]', '[class*="correctAnswer"]',
            '[class*="answer-content"]', '[class*="answerContent"]',
            '[class*="right-answer"]', '[class*="rightAnswer"]', '[class*="answerPreview"]'
        ];
        const scopes = arguments[0] && arguments[0].length ? arguments[0] : [document];
        const labels = new Set(arguments[1] || []);
        // 答案块常是多层类名都含 analysis 的嵌套节点，只保留最外层，否则同一题会重复多遍撑爆截断
        const outermost = nodes => nodes.filter(node => !nodes.some(other => other !== node && other.contains(node)));
        const textOf = node => (node.innerText || node.textContent || '')
            .replace(/[ \t\f\v\r]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim();
        // 新版播放器（iPublish）已提交页每题下方有标题为「答案」的卡片；折叠时 innerText 为空，退回 textContent
        const publishAnswer = block => {
            const bodies = outermost(Array.from(block.querySelectorAll(
                '[class*="answersViewContent"], [class*="answersView"], [class*="i-card-block-body"]')));
            const text = (bodies.length ? bodies.map(textOf) : [textOf(block)]).filter(Boolean).join('\n');
            return text.replace(/^答案\s*/, '').trim();
        };
        const publishHints = [];
        scopes.forEach(root => {
            const blocks = outermost(Array.from(root.querySelectorAll('[class*="answersBlockView"]')));
            if (!blocks.length) return;
            const questions = outermost(Array.from(root.querySelectorAll('[data-question-id]'))
                .filter(node => !node.hasAttribute('data-option-value')));
            const used = new Set();
            questions.forEach((question, index) => {
                const own = blocks.filter(block => question.contains(block));
                own.forEach(block => used.add(block));
                const text = own.map(publishAnswer).filter(Boolean).join('\n');
                if (text) publishHints.push(questions.length > 1 ? '第' + (index + 1) + '题答案: ' + text : text);
            });
            blocks.filter(block => !used.has(block)).map(publishAnswer).filter(Boolean)
                .forEach(text => publishHints.push(text));
        });
        const answers = outermost(scopes.flatMap(root => Array.from(root.querySelectorAll(answerSelectors.join(','))))
            .filter(visible)).map(textOf).filter(Boolean).join('\n').slice(0, 1800);
        const answerMatch = publishHints.length ? [publishHints.join('\n').slice(0, 1800)]
            : answers.match(/(?:正确答案|参考答案|标准答案|正确选项|答案解析|correct answer|answer key|(?<![一-龥])答案(?=\s*[:：\n]))[\s\S]{0,1500}/i);
        const excluded = /无法重做|不可重做|不能重做|not available|cannot retry/i;
        const controlSelector = 'button, [role="button"], a, [data-ipublish-event-type="question-submit"], '
            + '[class*="btn"], [class*="Btn"], [class*="button"], [class*="Button"]';
        const usable = node => visible(node) && !node.disabled && node.getAttribute('aria-disabled') !== 'true'
            && !node.closest('[aria-disabled="true"], fieldset[disabled], [disabled]');
        const controls = Array.from(new Set(scopes.flatMap(root => Array.from(root.querySelectorAll(controlSelector)))));
        // 同一个按钮常有外层 button 和内层 span 两个候选，只保留最内层，点击会冒泡到外层。
        const matched = controls.filter(node => usable(node) && !excluded.test(labelOf(node).trim())
            && labels.has(compact(labelOf(node))));
        const buttons = matched.filter(node => !matched.some(other => other !== node && node.contains(other)));
        const restrictionText = scopes.map(root => {
            const scope = root.nodeType === 9 ? root.body : root;
            return scope ? scope.innerText || scope.textContent || '' : '';
        }).join(' ');
        const button = buttons.length === 1 ? buttons[0] : null;
        let diag = null;
        if (!button) {
            const describe = node => {
                const cls = (node.className && node.className.baseVal !== undefined
                    ? node.className.baseVal : node.className || '').toString().trim().split(/\s+/).slice(0, 3).join('.');
                const text = labelOf(node).replace(/\s+/g, ' ').trim().slice(0, 24);
                return node.tagName.toLowerCase() + (cls ? '.' + cls.slice(0, 60) : '')
                    + (usable(node) ? '' : '[disabled]') + ':"' + text + '"';
            };
            const seen = new Set();
            const visibleControls = [];
            for (const node of controls) {
                if (!visible(node)) continue;
                const text = labelOf(node).replace(/\s+/g, ' ').trim();
                if (!text || text.length > 24) continue;
                const item = describe(node);
                if (seen.has(item)) continue;
                seen.add(item);
                visibleControls.push(item);
                if (visibleControls.length >= 40) break;
            }
            diag = {url: location.href, iframes: document.querySelectorAll('iframe').length,
                matched: buttons.length, controls: visibleControls,
                readyState: document.readyState || '',
                spinning: Array.from(document.querySelectorAll('.ant-spin-spinning, [aria-busy="true"]')).some(visible),
                bodyHead: (document.body ? (document.body.innerText || '') : '').replace(/\s+/g, ' ').trim().slice(0, 120)};
        }
        if (button) button.click();
        return {hint: answerMatch ? answerMatch[0].slice(0, publishHints.length ? 1800 : 1500) : '', clicked: !!button,
            restrictionText, diag};
    """

    def _prepare_completed_task_redo(self, roots=None) -> Optional[bool]:
        try:
            result = self.driver.execute_script(
                self.REDO_ENTRY_JS, roots or [], sorted(_COMPACT_REDO_LABELS))
        except Exception as exc:
            self._last_redo_entry_diag = {'error': f'{type(exc).__name__}: {str(exc)[:120]}'}
            return None
        if not isinstance(result, dict):
            self._last_redo_entry_diag = {'error': f'脚本返回 {type(result).__name__}'}
            return None
        hint = result.get('hint', '') or ''
        clicked = bool(result.get('clicked'))
        restriction_text = result.get('restrictionText', '') or ''
        self._last_redo_entry_diag = result.get('diag')
        if hint:
            self._retry_hint = hint
            preview = re.sub(r'\s+', ' ', hint).strip()
            print(f"  已扫描上次作答结果，识别到平台答案，将提供给 AI 参考：{preview[:160]}")
        if clicked:
            print("  已打开平台重新作答入口")
            self.stop_requested.wait(1.0)
            return True
        explicitly_restricted = any(phrase in restriction_text for phrase in REDO_RESTRICTION_PHRASES)
        explicitly_restricted = explicitly_restricted or bool(
            re.search(r'not available|cannot retry', restriction_text, re.IGNORECASE))
        return False if explicitly_restricted else None

    # 旧版播放器（_explorationpc_default / course-v2）重新打开已提交的任务时，常常直接是可作答状态：
    # 顶部「作答详情」、作答控件可用、底部「提 交」按钮可用，页面上根本没有「重做」按钮。
    # 这段脚本只读，绝不点击任何东西（「提交」绝不能当重做按钮点，否则会在填答前交卷）。
    # 注意：原始字符串里正则的反斜杠只写一个（\s 而不是 \\s）。
    DIRECT_REDO_READY_JS = r"""
        const compact = text => (text || '').replace(/\s+/g, '').toLowerCase();
        const labelOf = node => node.innerText || node.value || node.getAttribute('aria-label') || node.title || '';
        const visible = node => {
            if (!node || !(node.offsetParent !== null || node.getClientRects().length)) return false;
            const style = getComputedStyle(node);
            return style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
        };
        const disabledClass = /(^|\s)(disabled|is-disabled|btn-disabled)(\s|$)/i;
        const isDisabled = node => {
            if (node.disabled || node.getAttribute('aria-disabled') === 'true') return true;
            if (node.closest('fieldset[disabled], [disabled], [aria-disabled="true"], '
                + '.disabled, .is-disabled, .btn-disabled')) return true;
            const cls = node.className && node.className.baseVal !== undefined
                ? node.className.baseVal : (node.className || '').toString();
            if (disabledClass.test(cls)) return true;
            return getComputedStyle(node).pointerEvents === 'none';
        };
        const inPopup = node => !!node.closest('[role="dialog"], .ant-modal');
        const submitLabels = new Set(['提交', '确认提交', '交卷', 'submit']);
        const submitSelector = [
            '.course-page-buttons a.btn', '.course-page-buttons .btn', '.course-page-buttons button',
            '.question-common-course-page a.btn', '.question-common-course-page .btn',
            '.question-common-course-page button',
            '.submit-bar-pc--btn-1_Xvo', 'button.submit-btn', 'button[type="submit"]'
        ].join(',');
        const submitBtn = Array.from(document.querySelectorAll(submitSelector)).find(node =>
            !inPopup(node) && visible(node) && !isDisabled(node) && submitLabels.has(compact(labelOf(node))));
        const editableSelector = [
            '.scoop-select-wrapper', '.question-common-abs-dropdown', '.ant-select',
            '.question-inputbox textarea', '.question-inputbox input',
            '.comp-abs-input input', '.fe-scoop input', '.question-common-abs-scoop input',
            'textarea', 'input[type="text"]', 'input:not([type])', 'select', '[contenteditable="true"]',
            '.question-common-abs-choice .option', '.option-wrapper .option', '.option-wrap',
            'input[type="radio"]', 'input[type="checkbox"]',
            '.banked-options .option', '.question-common-abs-textmatch .input-wrapper',
            '.sequence-view', '.sortable-list-wrapper',
            '.record-icon.button-record', '.button-record', '.oral-record-btn'
        ].join(',');
        const inPage = node => visible(node) && !node.closest('[role="dialog"], .ant-modal, nav, header');
        const controls = Array.from(document.querySelectorAll(editableSelector)).filter(inPage);
        const editableCount = controls.filter(node => {
            if (isDisabled(node)) return false;
            if (node.readOnly || node.getAttribute('readonly') !== null) return false;
            if (node.matches('input[type="hidden"], [contenteditable="false"]')) return false;
            return true;
        }).length;
        // 计分视频弹题页（如 Critical thinking skill）：题目播放中才弹出，播放前页面上只有视频、没有任何作答控件。
        // 有只读/禁用的作答控件时不算（那是已交卷的结果页），弹窗里的视频也不算。
        const videoSelector = 'video, .video-js, .video-box, .question-video-player, .question-video-point-read';
        const videoCount = Array.from(document.querySelectorAll(videoSelector)).filter(inPage).length;
        const pureVideo = videoCount > 0 && controls.length === 0;
        const hasCourseButtons = !!(submitBtn && submitBtn.closest('.course-page-buttons'));
        const hasTipDetail = Array.from(document.querySelectorAll('.course-page-tip-detail')).some(visible);
        const hasQuestionShell = !!document.querySelector(
            '.question-common-course-page, .layoutBody-container, .layout-container, '
            + '.question-common-abs-question-container, .question-common-abs-reply');
        return {
            ready: !!(submitBtn && (editableCount > 0 || pureVideo)
                      && (hasCourseButtons || hasTipDetail || hasQuestionShell)),
            submitFound: !!submitBtn,
            submitText: submitBtn ? compact(labelOf(submitBtn)) : '',
            editableCount,
            videoCount,
            hasCourseButtons,
            hasTipDetail,
            hasQuestionShell,
        };
    """

    def _check_direct_editable_redo_page(self) -> Optional[Dict]:
        """旧版播放器页面已直接处于可重新作答状态时返回 ready=True 的诊断字典；脚本失败或结果异常返回 None。"""
        driver = getattr(self, 'driver', None)
        if driver is None:
            return None
        try:
            result = driver.execute_script(self.DIRECT_REDO_READY_JS)
        except Exception as exc:
            raise_if_unrecoverable(exc)
            return None
        if isinstance(result, dict) and isinstance(result.get('ready'), bool):
            return result
        return None

    def _report_redo_entry_unconfirmed(self) -> None:
        """未找到重做入口时，把最后一次扫描到的页面控件写进日志，便于判断是哪种页面。"""
        diag = getattr(self, '_last_redo_entry_diag', None)
        if not isinstance(diag, dict):
            logger.warning("重做入口未确认：没有页面诊断信息")
            return
        if diag.get('error'):
            logger.warning("重做入口未确认：扫描页面出错 %s", diag['error'])
            print(f"    重做入口诊断：扫描页面出错 {diag['error']}")
            return
        controls = diag.get('controls') or []
        matched = diag.get('matched') or 0
        reason = (f'找到 {matched} 个重做按钮，无法确定点哪个' if matched > 1
                  else '页面上没有可点击的重做按钮')
        direct = diag.get('direct')
        direct_text = ''
        if isinstance(direct, dict):
            # 旧版播放器「直接可作答」检测为什么没放行：提交按钮/可用作答控件数/题页外壳/作答详情
            direct_text = (f" direct=submit:{bool(direct.get('submitFound'))}"
                           f"/editable:{direct.get('editableCount', 0)}"
                           f"/video:{direct.get('videoCount', 0)}"
                           f"/shell:{bool(direct.get('hasQuestionShell'))}"
                           f"/tip:{bool(direct.get('hasTipDetail'))}")
        # 页面加载状态：还在转圈，还是已经渲染出一段没有按钮的提示
        if 'readyState' in diag or 'spinning' in diag:
            direct_text += f" state={diag.get('readyState') or '?'}/spin={bool(diag.get('spinning'))}"
        body_head = ' '.join(str(diag.get('bodyHead') or '').split())[:80]
        if body_head:
            direct_text += f' body="{body_head}"'
        logger.warning("重做入口未确认（%s）：url=%s iframe=%s 可见控件=%s%s",
                       reason, diag.get('url', ''), diag.get('iframes', 0), ' | '.join(controls), direct_text)
        preview = '、'.join(controls[:12]) or '无'
        print(f"    重做入口诊断：{reason}；可见控件 {len(controls)} 个：{preview}")

    REDO_ENTRY_WAIT_SECONDS = 8.0
    REDO_ENTRY_POLL_SECONDS = 0.5
    # 旧版播放器停在课程根路由或仍在转圈时，基础等待到期后再宽限一次（基础等待不足 1 秒的测试不触发）
    REDO_ROUTE_GRACE_SECONDS = 10.0
    LOW_SCORE_RETRY_SETTLE_SECONDS = 1.5

    def _wait_completed_task_redo_entry(self):
        """轮询查找重做入口：返回 True/False/None/'auth_failed'，'publish' 表示交给 iPublish 流程处理，
        'direct_editable' 表示旧版播放器页面本来就可以直接作答（不用点重做按钮）。"""
        deadline = time.monotonic() + self.REDO_ENTRY_WAIT_SECONDS
        stop_event = getattr(self, 'stop_requested', None)
        relogin_tried = False
        grace_used = False
        while True:
            if AISolver._is_currently_on_sso(self):
                if relogin_tried or not self._recover_sso_login():
                    return 'auth_failed'
                relogin_tried = True
                deadline = time.monotonic() + self.REDO_ENTRY_WAIT_SECONDS
                continue
            if self._is_publish_page():
                return 'publish'
            redo_ready = self._prepare_completed_task_redo()
            if redo_ready is not None:
                return redo_ready
            # 没有重做按钮时，再看旧版播放器是否本来就处于可作答状态；找到多个重做按钮（有歧义）时不放行。
            diag = getattr(self, '_last_redo_entry_diag', None)
            ambiguous = isinstance(diag, dict) and (diag.get('matched') or 0) > 1
            # 测试桩 MagicMock(spec=AISolver) 会返回 MagicMock，只认真正的 dict 且 ready 恰为 True。
            direct = None if ambiguous else self._check_direct_editable_redo_page()
            if isinstance(direct, dict):
                if isinstance(diag, dict):
                    diag['direct'] = direct
                if direct.get('ready') is True:
                    return 'direct_editable'
            remaining = deadline - time.monotonic()
            if remaining <= 0 and not grace_used:
                grace_used = True
                base, grace = self.REDO_ENTRY_WAIT_SECONDS, self.REDO_ROUTE_GRACE_SECONDS
                loading = isinstance(diag, dict) and (
                    _is_explorationpc_root_route(diag.get('url')) or diag.get('spinning') is True)
                if (loading and type(base) in (int, float) and base >= 1.0
                        and type(grace) in (int, float) and grace > 0):
                    print(f"    页面仍在加载课程路由/界面，延长等待 {grace:g} 秒…")
                    deadline = time.monotonic() + grace
                    remaining = grace
            if remaining <= 0:
                self._report_redo_entry_unconfirmed()
                return None
            interval = min(self.REDO_ENTRY_POLL_SECONDS, remaining)
            if stop_event is not None:
                if stop_event.wait(interval):
                    return None
            else:
                time.sleep(interval)

    def _prepare_selected_low_score_redo(self, tab_name: str = '') -> bool:
        if not getattr(self, '_redo_current_attempt', False):
            return True
        if getattr(self, '_redo_prepared_for_attempt', False):
            return True
        score = getattr(self, '_redo_original_score', None)
        if type(score) not in (int, float):
            score = self._read_task_score()
        if score is not None and not self._score_is_abnormal(score):
            self._last_tab_outcome = 'already_completed'
            return False
        print(f"    已确认低分任务“{tab_name or '已完成任务'}”，扫描结果并查找重做入口")
        redo_ready = self._wait_completed_task_redo_entry()
        if redo_ready == 'auth_failed':
            self._last_tab_outcome = 'auth_failed'
            return False
        if redo_ready == 'publish':
            # iPublish 题目在 iframe 内，交给 _process_publish_content 进入 iframe 后按题组查找重做入口
            print("    检测到新版 ipublish 播放器，进入作答框架后再查找重做入口")
            return True
        if redo_ready == 'direct_editable':
            print("    页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮")
            self._redo_prepared_for_attempt = True
            return True
        if redo_ready is not True:
            self._last_tab_outcome = 'redo_unavailable' if redo_ready is False else 'redo_unconfirmed'
            return False
        self._redo_prepared_for_attempt = True
        return True

    def _reopen_task_stuck_on_root_route(self, tab: Dict, tab_name: str, course_home_url: str) -> str:
        """重做入口未确认且旧版播放器停在课程根路由（没进 /courseware/...）时，回目录重新打开任务一次。

        当前 URL 不含任务路由，刷新没用，只能重新点目录。返回 'ready' 表示重新打开后入口已确认；
        '' 表示不适用或仍未确认（调用方按 _tab_failure_status 返回）；其他值是要直接返回的状态。"""
        diag = getattr(self, '_last_redo_entry_diag', None)
        if (getattr(self, '_last_tab_outcome', '') != 'redo_unconfirmed' or not course_home_url
                or not isinstance(diag, dict) or not _is_explorationpc_root_route(diag.get('url'))):
            return ''
        print("    播放器停留在课程根路由未进入具体任务页，返回目录重新打开一次…")
        self.driver.get(course_home_url)
        if self.stop_requested.wait(1.5):
            return 'stopped'
        opened = AISolver._click_directory_task(self, tab, tab_name, course_home_url)
        if opened == 'clicked':
            opened = AISolver._wait_task_page_entered(self, tab, tab_name, course_home_url)
        if opened != 'clicked':
            return opened
        AISolver._wait_auth_redirect_settle(self)
        # 登录跳转由 _wait_completed_task_redo_entry 自己识别并恢复
        self._last_tab_outcome = ''
        self._last_redo_entry_diag = None
        return 'ready' if self._prepare_selected_low_score_redo(tab_name) else ''

    def _read_task_score(self) -> Optional[float]:
        try:
            value = self.driver.execute_script(PAGE_SCORE_JS)
        except Exception:
            return None
        if type(value) in (int, float) and 0 <= value <= 100:
            return round(float(value), 1)
        return None

    @staticmethod
    def _parse_quiz_result_score(text: str) -> Optional[float]:
        match = re.search(r'最终得分\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)(?![\d.])', text)
        if match is None:
            return None
        suffix = text[match.end():].lstrip()
        if suffix[:1] in ('分', '%', '％'):
            suffix = suffix[1:].lstrip()
        if suffix.startswith(('/', '／')):
            return None
        value = float(match.group(1))
        return round(value, 1) if 0 <= value <= 100 else None

    TASK_PAGE_ENTER_WAIT_SECONDS = 6.0

    def _wait_task_page_entered(self, tab: Dict, tab_name: str, course_home_url: str) -> str:
        """点击目录任务后等页面离开课程目录，返回 'clicked' 表示已离开（或无法判断）。

        首击偶尔被目录页吞掉或跳转慢于 3 秒，这时把目录页当旧版播放器解析只会得到 0 题（12-16 实测 2 项）。
        仍停在目录就重新点击一次；还不行就返回 'error'（任务保留未完成），不去解析目录页。"""
        url = ''
        wait_seconds = self.TASK_PAGE_ENTER_WAIT_SECONDS
        wait_seconds = wait_seconds if type(wait_seconds) in (int, float) else 6.0
        for attempt in (1, 2):
            if self.stop_requested.wait(3):
                return 'stopped'
            deadline = time.monotonic() + wait_seconds
            while _is_course_directory_url(url := _current_url(self.driver), course_home_url):
                if time.monotonic() >= deadline:
                    break
                if self.stop_requested.wait(0.5):
                    return 'stopped'
            else:
                return 'clicked'
            if attempt == 2:
                break
            print("    点击任务后页面仍停留在课程目录，重新点击一次…")
            opened = AISolver._click_directory_task(self, tab, tab_name, course_home_url)
            if opened != 'clicked':
                return opened
        print("    点击任务后仍停留在课程目录，未能进入任务页，保留任务为未完成")
        logger.warning("点击目录任务后仍停留在课程目录（%s）：%s", tab_name, url.split('?', 1)[0][:160])
        return 'error'

    def _click_directory_task(self, tab: Dict, tab_name: str, course_home_url: str) -> str:
        """在课程目录页切换到任务所在单元并点击任务；返回 'clicked' / 'skipped' / 'stopped' / 'auth_failed'。"""
        relogin_tried = False
        while True:
            if self._should_stop():
                return 'stopped'
            if AISolver._is_currently_on_sso(self):
                if relogin_tried or not self._recover_sso_login():
                    return 'stopped' if self._should_stop() else 'auth_failed'
                relogin_tried = True
                if course_home_url:
                    self.driver.get(course_home_url)
                    if self.stop_requested.wait(1.0):
                        return 'stopped'
                continue

            if '_unit_idx' in tab:
                try:
                    unit_container = _wait_for_unit_container(
                        self.driver, course_home_url, self.stop_requested
                    )
                    unit_tabs = unit_container.find_elements(By.CSS_SELECTOR, ':scope > *')
                    if tab.get('_unit_id'):
                        unit_tabs = [unit for unit in unit_tabs
                                     if unit.get_attribute('id') == f"id-{tab['_unit_id']}-tab"]
                        unit_index = 0
                    else:
                        unit_index = tab['_unit_idx']
                    if unit_index < 0 or unit_index >= len(unit_tabs):
                        print("    目标Unit不存在，跳过")
                        return 'skipped'
                    if self._should_stop():
                        return 'stopped'
                    select_course_unit(self.driver, unit_tabs[unit_index], self.stop_requested, settle_timeout=0)
                except _SsoRedirectError:
                    if relogin_tried or not self._recover_sso_login():
                        return 'stopped' if self._should_stop() else 'auth_failed'
                    relogin_tried = True
                    if course_home_url:
                        self.driver.get(course_home_url)
                        if self.stop_requested.wait(1.0):
                            return 'stopped'
                    continue
                except Exception as e:
                    if (AISolver._is_window_closed_error(e)
                            or AISolver._is_fatal_driver_error(e)
                            or AISolver._is_driver_timeout_error(e)):
                        raise
                    if AISolver._is_currently_on_sso(self):
                        if relogin_tried or not self._recover_sso_login():
                            return 'stopped' if self._should_stop() else 'auth_failed'
                        relogin_tried = True
                        if course_home_url:
                            self.driver.get(course_home_url)
                            if self.stop_requested.wait(1.0):
                                return 'stopped'
                        continue
                    err_summary = _format_webdriver_error(e, self.driver)
                    print(f"    切换Unit失败: {err_summary}")
                    logger.warning(f"切换Unit失败 ({tab.get('display') or tab_name}): {err_summary}")
                    return 'skipped'

            chapter_clicked = False
            try:
                from unipus_helper.course_catalog import CourseCatalogMixin
                task_rows = self.driver.execute_script(CourseCatalogMixin.READ_TASKS_JS) or []
                expected_section = tab.get('_section_title', tab.get('section', ''))
                matching_indices = {row['index'] for row in task_rows
                                    if (row.get('name') or '').strip() == tab_name
                                    and (row.get('section') or '').strip() == expected_section}
                chapters = self.driver.find_elements(
                    By.CSS_SELECTOR, '[class*="taskItemInnerLayout"], [class*="nodeItemInnerLayout"]'
                )
                name_occurrence = 0
                for dom_index, ch in enumerate(chapters):
                    if self._should_stop():
                        return 'stopped'
                    try:
                        if not ch.is_displayed():
                            continue
                        name_elem = ch.find_element(
                            By.CSS_SELECTOR, '[class*="taskTypeName"], [class*="nodeTypeName"]')
                        if name_elem.text.strip() == tab_name:
                            if name_occurrence == tab.get('_name_occurrence', 0):
                                if dom_index not in matching_indices:
                                    print("    任务所在章节与扫描结果不一致，跳过")
                                    return 'skipped'
                                self.driver.execute_script("arguments[0].click();", name_elem)
                                chapter_clicked = True
                                break
                            name_occurrence += 1
                    except Exception:
                        continue
            except Exception as e:
                print(f"    重新定位章节失败: {_format_webdriver_error(e, self.driver)}")

            if self._should_stop():
                return 'stopped'
            if not chapter_clicked:
                if AISolver._is_currently_on_sso(self):
                    if relogin_tried or not self._recover_sso_login():
                        return 'stopped' if self._should_stop() else 'auth_failed'
                    relogin_tried = True
                    if course_home_url:
                        self.driver.get(course_home_url)
                        if self.stop_requested.wait(1.0):
                            return 'stopped'
                    continue
                print("  点击章节失败，跳过")
                return 'skipped'
            return 'clicked'

    # 新版播放器：每个题组标题栏里有「计分 / 得分：N 分」，只读取当前任务范围内的题组。
    PUBLISH_GROUP_SCORE_JS = r"""
        const clean = t => (t || '').replace(/\s+/g, ' ').trim();
        return arguments[0].map(group => {
            const head = group.querySelector('[class*="title-container"], [class*="titleContainer"], [class*="title-content"]');
            const headText = clean(head ? head.innerText : '');
            const wraps = [...group.querySelectorAll('[class*="scoreWrap"], [class*="scoreText"]')];
            const scoreText = wraps.map(w => clean(w.innerText)).join(' ') || headText;
            const hit = scoreText.match(/得分\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)/);
            return {score: hit ? parseFloat(hit[1]) : null,
                    scored: /(^|[^不])计分/.test(headText) || !!hit};
        });
    """
    PAGE_SCORE_WAIT_SECONDS = 15.0
    PAGE_SCORE_ROUTE_REOPEN_AFTER = 6.0

    def _read_publish_scope_score(self):
        """返回 (分数, 说明)；当前任务范围内有计分题组未显示分数时返回 None。"""
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return None, '未能进入任务内容'
            groups = self._publish_scoped_groups(self.publish_parser.collect_groups())
            if not groups:
                return None, '任务范围内没有题目组'
            items = self.driver.execute_script(self.PUBLISH_GROUP_SCORE_JS, [g['element'] for g in groups])
        items = [item for item in items or [] if isinstance(item, dict) and item.get('scored')]
        scores = [round(float(item['score']), 1) for item in items
                  if type(item.get('score')) in (int, float) and 0 <= item['score'] <= 100]
        if not items:
            return None, '任务范围内没有计分题组'
        if len(scores) != len(items):
            return None, f'{len(items)} 个计分题组中只有 {len(scores)} 个显示了分数'
        score = round(sum(scores) / len(scores), 1)
        detail = '' if len(scores) == 1 else '各题组 ' + ' / '.join(f'{v:g}' for v in scores) + '，取平均'
        return score, detail

    def _open_task_for_page_score(self, tab: Dict, tab_name: str, course_home_url: str) -> str:
        """只读查分：回课程目录点开任务。返回 '' 表示已打开，否则返回失败说明。"""
        self.driver.get(course_home_url)
        if self.stop_requested.wait(1.0):
            return '已停止'
        opened = AISolver._click_directory_task(self, tab, tab_name, course_home_url)
        if opened == 'clicked':
            opened = AISolver._wait_task_page_entered(self, tab, tab_name, course_home_url)
        if opened != 'clicked':
            return _PAGE_SCORE_OPEN_FAILURES.get(opened, '未能在课程目录中打开该任务')
        AISolver._wait_auth_redirect_settle(self)
        if AISolver._is_currently_on_sso(self):
            if not self._recover_sso_login():
                return '已停止' if self._should_stop() else '登录状态已失效，未能重新登录'
            if self.stop_requested.wait(2):
                return '已停止'
        return ''

    def _page_score_reader(self, tab_name: str):
        """按播放器类型返回读分函数；新版播放器确认不了任务范围时返回 None。"""
        if self._is_publish_page():
            if not self._publish_prepare_scope(tab_name, timeout=20.0, announce=False):
                return None
            return self._read_publish_scope_score
        return lambda: (self._read_task_score(), '')

    def _page_score_on_root_route(self) -> bool:
        try:
            return _is_explorationpc_root_route(self.driver.current_url)
        except Exception as exc:
            raise_if_unrecoverable(exc)
            return False

    def _report_page_score_missing(self, tab_name: str, detail: str = '') -> None:
        """查分超时仍未读到分数时只读采集一次现场（左下角短文本、成绩提示区、iframe、正文末尾）。"""
        if not getattr(self, 'driver', None):
            return
        try:
            diag = self.driver.execute_script(PAGE_SCORE_DIAGNOSE_JS)
        except Exception as exc:
            raise_if_unrecoverable(exc)
            logger.warning("页面读分未命中（%s | %s）：诊断脚本异常 %s", tab_name, detail,
                           str(exc).splitlines()[0][:120] if str(exc) else type(exc).__name__)
            return
        if not isinstance(diag, dict):
            logger.warning("页面读分未命中（%s | %s）：诊断脚本无结果", tab_name, detail)
            return
        full, brief = _format_page_score_diag(diag)
        logger.warning("页面读分未命中（%s | %s）：%s", tab_name, detail, full)
        print(f"    查分现场诊断：{brief}")

    def read_task_page_score(self, tab: Dict, course_home_url: str):
        """只读：从课程目录打开任务，读取任务页面上显示的分数，不作答也不提交。返回 (分数或 None, 说明)。"""
        tab_name = tab.get('l1_title', '')
        if tab.get('_element') is None or not course_home_url:
            return None, '该任务不是从课程目录扫描得到，无法打开任务页面'
        if not self._ensure_active_window():
            raise NoSuchWindowException('target window already closed: 没有可用的浏览器窗口，请点击「重启浏览器」后继续')
        self._publish_scope = None
        try:
            failure = self._open_task_for_page_score(tab, tab_name, course_home_url)
            if failure:
                return None, failure
            deadline = time.monotonic() + self.PAGE_SCORE_WAIT_SECONDS
            read = self._page_score_reader(tab_name)
            if read is None:
                return None, '无法确认任务范围'
            reopen_at = time.monotonic() + self.PAGE_SCORE_ROUTE_REOPEN_AFTER
            detail = '任务页面未显示分数'
            while not self._should_stop():
                try:
                    score, detail = read()
                except (ValueError, StaleElementReferenceException) as exc:
                    score, detail = None, str(exc)[:80] or '任务页面仍在加载'
                if score is not None:
                    return score, detail
                if reopen_at is not None and time.monotonic() >= reopen_at and self._page_score_on_root_route():
                    # 旧版播放器偶发停在 #/course-v2:.../ 根路由，白等没用，回目录重进一次
                    reopen_at = None
                    print("    查分页停留在课程根路由未进入具体任务页，返回目录重新打开一次…")
                    failure = self._open_task_for_page_score(tab, tab_name, course_home_url)
                    if failure:
                        return None, failure
                    deadline = time.monotonic() + self.PAGE_SCORE_WAIT_SECONDS
                    read = self._page_score_reader(tab_name)
                    if read is None:
                        return None, '无法确认任务范围'
                    continue
                if time.monotonic() >= deadline or self.stop_requested.wait(1.0):
                    break
            detail = detail or '任务页面未显示分数'
            if not self._should_stop():
                self._report_page_score_missing(tab_name, detail)
            return None, detail
        finally:
            self._publish_scope = None

    def _process_selected_tab(self, tab: Dict, task_idx: int, total: int,
                              chapter_name: str, course_home_url: str) -> str:
        tab_name = tab.get('l1_title', 'unknown')

        if self._should_stop():
            return 'stopped'

        self._last_question_types = set()
        self._inline_learning_tried = False
        self._reading_ctx_tried = False
        self._pending_reading_context = None
        self._publish_scope = None

        if not self._ensure_active_window():
            raise NoSuchWindowException('target window already closed: 没有可用的浏览器窗口，请点击「重启浏览器」后继续')

        if '_element' in tab and tab['_element'] is not None:
            if task_idx > 0 or self.driver.current_url != course_home_url:
                self.driver.get(course_home_url)
                if self.stop_requested.wait(1.0):
                    return 'stopped'
                self.ai_client.force_reset(f"{chapter_name}_{tab_name}")

        section_text = ' '.join([
            str(tab.get('section') or ''),
            str(tab.get('l2_title') or ''),
            str(tab.get('display') or ''),
        ]).lower()
        if 'collocation' in section_text and tab.get('_unit_idx') is not None:
            # 延后到官方答案未命中、确实需要 AI 作答时再读取隔壁原文/Learning 页
            self._pending_reading_context = {
                'mode': 'directory',
                'directory_url': course_home_url,
                'unit_idx': tab.get('_unit_idx'),
                'section_filter': str(tab.get('section') or tab.get('l2_title') or ''),
            }

        if '_element' in tab and tab['_element'] is not None:
            opened = AISolver._click_directory_task(self, tab, tab_name, course_home_url)
            if opened == 'clicked':
                opened = AISolver._wait_task_page_entered(self, tab, tab_name, course_home_url)
            if opened != 'clicked':
                return opened
            AISolver._wait_auth_redirect_settle(self)
            if AISolver._is_currently_on_sso(self):
                if not self._recover_sso_login():
                    return 'stopped' if self._should_stop() else 'auth_failed'
                if self.stop_requested.wait(2.0):
                    return 'stopped'
                AISolver._wait_auth_redirect_settle(self)
                if AISolver._is_currently_on_sso(self):
                    return 'auth_failed'
                # 若 SSO 重新登录后落到了首页或目录页，重新从目录打开当前任务
                try:
                    landed_url = getattr(self.driver, 'current_url', '')
                except Exception:
                    landed_url = ''
                if isinstance(landed_url, str) and landed_url.startswith('https://ucloud.unipus.cn/') and course_home_url:
                    if landed_url != course_home_url:
                        self.driver.get(course_home_url)
                        if self.stop_requested.wait(1.0):
                            return 'stopped'
                    reopened = AISolver._click_directory_task(self, tab, tab_name, course_home_url)
                    if reopened == 'clicked':
                        reopened = AISolver._wait_task_page_entered(self, tab, tab_name, course_home_url)
                    if reopened != 'clicked':
                        return reopened
                    AISolver._wait_auth_redirect_settle(self)
                    if AISolver._is_currently_on_sso(self):
                        return 'auth_failed'
            if not self._prepare_selected_low_score_redo(tab_name):
                reopened = AISolver._reopen_task_stuck_on_root_route(self, tab, tab_name, course_home_url)
                if reopened != 'ready':
                    return reopened or self._tab_failure_status()
            success = self._process_tab_with_accumulation(tab_name, task_idx, 0)
            if self._should_stop():
                return 'stopped'
            if success:
                return 'done'
            return self._tab_failure_status()

        l1_idx = tab.get('l1_idx', 0)
        l2_idx = tab.get('l2_idx', -1)

        level1_tabs = self._get_level1_tabs()
        if l1_idx >= len(level1_tabs):
            print(f"  一级Tab索引 {l1_idx} 越界，跳过")
            return 'skipped'

        l1_tab = level1_tabs[l1_idx]
        print(f"    一级Tab: {l1_tab['title']}")

        if self._should_stop():
            return 'stopped'
        if not WebDriverHelper.safe_click(self.driver, l1_tab['element']):
            print(f"  点击一级Tab失败，跳过")
            return 'skipped'
        if self.stop_requested.wait(1.5):
            return 'stopped'
        if l2_idx < 0:
            if not self._prepare_selected_low_score_redo(l1_tab['title']):
                return self._tab_failure_status()
            success = self._process_tab_with_accumulation(l1_tab['title'], l1_idx, 0)
            if self._should_stop():
                return 'stopped'
            if success:
                return 'done'
            return self._tab_failure_status()

        level2_tabs = self._get_level2_tabs()
        if l2_idx >= len(level2_tabs):
            print(f"  二级Tab索引 {l2_idx} 越界，跳过")
            return 'skipped'

        l2_tab = level2_tabs[l2_idx]
        print(f"    二级Tab: {l2_tab['title']}")

        if self._should_stop():
            return 'stopped'
        if not WebDriverHelper.safe_click(self.driver, l2_tab['element']):
            print(f"  点击二级Tab失败，跳过")
            return 'skipped'
        if self.stop_requested.wait(1.5):
            return 'stopped'
        combined_name = f"{l1_tab['title']}_{l2_tab['title']}"
        if not self._prepare_selected_low_score_redo(combined_name):
            return self._tab_failure_status()
        success = self._process_tab_with_accumulation(combined_name, l1_idx, l2_idx)
        if self._should_stop():
            return 'stopped'
        if success:
            return 'done'
        return self._tab_failure_status()
