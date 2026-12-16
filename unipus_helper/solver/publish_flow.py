"""AISolver 的 PublishFlowMixin（拆分第 4 步从 UnipusAI_Helper.AISolver 原样搬来）：新版课程（Publish）流程：任务范围、题组遍历与作答、媒体与字幕、AI 题目准备、翻页。"""
import hashlib
import re
import time
from typing import List, Optional, Dict, Tuple
from urllib.parse import unquote, urlsplit

from selenium.common.exceptions import JavascriptException, TimeoutException, StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.record_skip import should_skip_publish_group_fast, should_skip_record_question
from unipus_helper.transcript_fill import build_evidence_prompt, requires_media, verify_evidence_response
from unipus_helper.text_rules import blank_starts_sentence
from unipus_helper.app_runtime import logger
from unipus_helper.question_models import QuestionType, Question
from unipus_helper.web_helper import WebDriverHelper
from unipus_helper.answer_executor import AnswerExecutor, mark_whole_text_answer
from unipus_helper.publish.frame import PublishPlayer, PublishFrameContext, PublishTaskScope

# 方法体里写死的 AISolver.xxx 在运行时按本模块的全局名查找（测试会传 MagicMock(spec=AISolver) 作 self
# 直接调用这些方法，所以不能改成 type(self).xxx）。本模块不能 import solver.py（循环导入），
# 由 unipus_helper.solver.solver 在定义 AISolver 后设置。
AISolver = None


class PublishFlowMixin:
    def _is_publish_page(self) -> bool:
        driver = getattr(self, 'driver', None)
        if driver is None:
            return False
        try:
            return PublishPlayer.is_publish_page(driver)
        except Exception:
            return False

    def _process_publish_content(self, task_name: str = '') -> bool:
        print("    检测到新版 ipublish 播放器（course-v3），启用专用适配流程")
        self._publish_media_durations = {}
        self._publish_redo_group_key = None
        self.publish_executor.dismiss_rules_popup()
        if not self._publish_prepare_scope(task_name):
            return False
        # 新版播放器：优先请求官方答案接口；仅当本任务需要且已配置 AI 时才读取隔壁原文
        api_ready = self._answer_api_prepare(task_name)
        if getattr(self, '_pending_reading_context', None):
            if not self._ai_available():
                self._pending_reading_context = None
            else:
                from unipus_helper.answer_api import child_answers, is_objective_answers
                provider = self._answer_api_provider() if api_ready else None
                all_objective = bool(
                    provider and provider.items
                    and all(is_objective_answers(child_answers(it)) for it in provider.items)
                )
                if not all_objective:
                    self._ensure_reading_context_for_ai()
                    if self._should_stop():
                        return False
                else:
                    self._pending_reading_context = None

        quiz_result = self._publish_process_quiz()
        if quiz_result is not None:
            return quiz_result
        if getattr(self, '_redo_current_attempt', False) is True:
            with PublishFrameContext(self.driver) as context:
                if not context.entered:
                    return False
                scoped_groups = self._publish_scoped_groups(self.publish_parser.collect_groups())
                submitted = [state['element'] for state in scoped_groups
                             if state['kind'] != 'skip' and self.publish_parser.group_submitted(state['element'])]
                if len(submitted) > 1:
                    print('    当前任务含多个已提交题组，无法安全确定重做范围')
                    self._last_tab_outcome = 'redo_unconfirmed'
                    return False
                if submitted:
                    target = submitted[0]
                    target_key = self.publish_parser.group_key(target)
                    redo_ready = self._prepare_completed_task_redo(roots=[target])
                    if redo_ready is not True:
                        self._last_tab_outcome = 'redo_unavailable' if redo_ready is False else 'redo_unconfirmed'
                        return False

                    def reopened_group(_driver):
                        if self._should_stop():
                            return True
                        group = self._publish_find_group_by_key(target_key)
                        return (group is not None and not self.publish_parser.group_submitted(group)
                                and self.publish_parser.submit_button(group) is not None)

                    try:
                        WebDriverWait(self.driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(
                            reopened_group)
                    except TimeoutException:
                        self._last_tab_outcome = 'redo_unconfirmed'
                        return False
                    if self._should_stop():
                        return False
                    self._publish_redo_group_key = target_key
                elif not any(state['kind'] != 'skip'
                             and (button := self.publish_parser.submit_button(state['element'])) is not None
                             and button.is_displayed() and button.is_enabled()
                             and not self.publish_parser.group_submitted(state['element'])
                             for state in scoped_groups):
                    self._last_tab_outcome = 'redo_unconfirmed'
                    return False
        videos = self._publish_play_task_media()
        if videos is None:
            return False
        if videos:
            self._last_question_types = set(getattr(self, '_last_question_types', None) or ()) | {QuestionType.VIDEO}
        reading = self._publish_read_task()
        if reading is None:
            return False

        handled = 0
        skipped = 0
        record_skipped = 0
        ai_skipped = 0
        rejected = 0
        idle_reveals = 0
        while not self._should_stop():
            result = self._publish_process_next_group()
            if result == 'error':
                return False
            if result == 'answered':
                handled += 1
                idle_reveals = 0
                if handled >= 80:
                    print("    已处理 80 个题目组，停止当前任务")
                    break
                continue
            if result == 'skipped_record':
                record_skipped += 1
                idle_reveals = 0
                continue
            if result == 'skipped_no_ai':
                ai_skipped += 1
                idle_reveals = 0
                continue
            if result == 'skipped':
                skipped += 1
                idle_reveals = 0
                continue
            if result == 'rejected':
                rejected += 1
                idle_reveals = 0
                continue

            self.publish_executor.dismiss_rules_popup()
            if idle_reveals < 25 and self._publish_reveal_more_groups():
                idle_reveals += 1
                continue
            break

        if handled:
            print(f"    新版播放器共提交 {handled} 个题目组")
        if record_skipped:
            print(f"    另有 {record_skipped} 个跟读/录音题目组已按配置自动跳过")
        if ai_skipped:
            print(f"    另有 {ai_skipped} 个题目组需 AI 作答但未配置 AI 接口，已跳过")
        if rejected:
            print(f"    另有 {rejected} 个题目组因正确率不足 60% 被平台拒绝提交")
        if skipped:
            print(f"    另有 {skipped} 个题目组题型暂不支持或未渲染，已跳过")
        self._answer_api_report()
        if ai_skipped and not skipped and not rejected:
            self._last_tab_outcome = 'skipped_no_ai'
            return False
        if record_skipped and not skipped and not rejected:
            self._last_tab_outcome = 'skipped_record'
            return False
        if not handled and not skipped and not rejected and not record_skipped and not ai_skipped:
            pronunciations = getattr(self, '_publish_skipped_pronunciation', 0)
            if not videos and not reading and not (type(pronunciations) is int and pronunciations > 0):
                print("    当前任务没有可处理的题目或视频，请检查课程目录中的实际进度")
                return False
            print("    本任务正文已浏览，请以课程目录显示的进度为准")
        return not self._should_stop() and not skipped and not rejected and not record_skipped and not ai_skipped

    PUBLISH_READING_SELECTOR = (
        '.editor-content > [data-lexical-node-type="base-paragraph"], '
        '.editor-content > [data-lexical-node-type="highlight-block"], '
        '.editor-content > table, .editor-content > ul, .editor-content > ol, '
        '[data-ipublish-question-group-type="rich_text_read_group"]')
    PUBLISH_READING_NESTED_JS = (
        'const g = arguments[0].closest("[data-ipublish-question-group-type]");'
        'return !!g && g !== arguments[0];')

    def _publish_read_task(self):
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return None
            nodes = self.driver.find_elements(By.CSS_SELECTOR, self.PUBLISH_READING_SELECTOR)
            scoped = self._publish_scoped_groups([{'element': node} for node in nodes])
            count = 0
            for state in scoped:
                node = state['element']
                if not (node.get_attribute('textContent') or '').strip():
                    continue
                # 阅读材料块（rich_text_read_group）整块算一次；块内段落和作答题组里的内容不单独计
                if self.driver.execute_script(self.PUBLISH_READING_NESTED_JS, node):
                    continue
                self.driver.execute_script('arguments[0].scrollIntoView({block:"center"});', node)
                if self.stop_requested.wait(3):
                    return None
                count += 1
            return count

    PUBLISH_MEDIA_SELECTOR = '[data-lexical-node-type="insert-video"], [data-lexical-node-type="insert-audio"]'
    # 一次返回 {inGroup, pronunciation}：pronunciation 只认词表/Word bank 里的单词发音音频（高置信度特征）。
    PUBLISH_MEDIA_PROBE_JS = r"""
        const [w, title] = arguments;
        const inGroup = !!w.closest('[data-ipublish-question-group-type]');
        if (inGroup || w.getAttribute('data-lexical-node-type') !== 'insert-audio') return {inGroup, pronunciation: false};
        if (/^\s*vocabulary\s*$/i.test(title || '')) return {inGroup, pronunciation: true};
        const clean = t => (t || '').replace(/\s+/g, ' ').trim();
        const listening = /\b(listen|listening|audio|recording|passage|dialogue|conversation|interview|lecture)\b/i;
        const line = w.closest('li, tr, p, [data-lexical-node-type="base-paragraph"], [data-lexical-node-type="highlight-block"]');
        const lineText = clean(line ? line.textContent : '');
        if (listening.test(lineText)) return {inGroup, pronunciation: false};
        const shortEntry = lineText.length <= 260 && /[\u4e00-\u9fff]/.test(lineText) &&
            (/\/[^\/\n]{2,30}\//.test(lineText) || /\b(?:n|v|vt|vi|adj|adv|prep|conj|phr)\.(?=\s|[\u4e00-\u9fff]|$)/.test(lineText));
        if (shortEntry) return {inGroup, pronunciation: true};
        let top = w;
        while (top.parentElement && !top.parentElement.classList.contains('editor-content')) top = top.parentElement;
        const heading = /^(word bank|new words|vocabulary|glossary|key words)\b/i;
        if (top.parentElement && heading.test(clean(top.textContent))) return {inGroup, pronunciation: true};
        let prev = top.parentElement ? top.previousElementSibling : null;
        for (let i = 0; prev && i < 60; i++, prev = prev.previousElementSibling) {
            if (prev.matches('[data-ipublish-question-group-type], [data-lexical-node-type="insert-video"]') ||
                prev.querySelector('[data-ipublish-question-group-type], [data-lexical-node-type="insert-video"]')) break;
            const text = clean(prev.textContent);
            if (text.length <= 40 && heading.test(text)) return {inGroup, pronunciation: true};
            if (listening.test(text)) break;
        }
        return {inGroup, pronunciation: false};
    """
    PUBLISH_MEDIA_PLAY_JS = ('const m = arguments[0]; if (m.readyState === 0 && m.networkState === 0) m.load(); '
                             'm.muted = true; m.playbackRate = 2; const p = m.play(); if (p && p.catch) p.catch(() => {});')
    PUBLISH_MEDIA_DURATION_JS = ('const m = arguments[0]; if (m.error) return -1; '
                                 'return Number.isFinite(m.duration) && m.duration || 0')
    PUBLISH_MEDIA_DIAG_JS = r"""
        const [w, m] = arguments;
        const line = w.closest('li, tr, p, [data-lexical-node-type="base-paragraph"]') || w.parentElement;
        const text = ((line ? line.textContent : '') || '').replace(/\s+/g, ' ').trim();
        let host = '';
        try { host = m && m.currentSrc ? new URL(m.currentSrc).host : ''; } catch (e) {}
        return {readyState: m ? m.readyState : null, networkState: m ? m.networkState : null,
                error: m && m.error ? m.error.code : null, host, text: text.slice(0, 30),
                shortLine: text.length > 0 && text.length <= 60};
    """

    def _publish_play_task_media(self):
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return None
            wrappers = self.driver.find_elements(By.CSS_SELECTOR, self.PUBLISH_MEDIA_SELECTOR)
            scoped = self._publish_scoped_groups([{'element': wrapper} for wrapper in wrappers])
            played = 0
            self._publish_skipped_pronunciation = skipped_pronunciation = 0
            scope = getattr(self, '_publish_scope', None)
            task_title = scope.title if scope is not None and isinstance(scope.title, str) else ''
            for media_index, state in enumerate(scoped, 1):
                wrapper = state['element']
                probe = self.driver.execute_script(self.PUBLISH_MEDIA_PROBE_JS, wrapper, task_title)
                if not isinstance(probe, dict):
                    probe = {'inGroup': bool(probe)}
                if probe.get('inGroup'):
                    group = self.driver.execute_script('return arguments[0].closest("[data-ipublish-question-group-type]")', wrapper)
                    if not self.publish_parser.group_submitted(group):
                        continue
                elif probe.get('pronunciation') is True:
                    # 词表/Word bank 单词发音（1~5 秒），不是听力材料：不播放，时长记 0，听力材料筛选时排除
                    self._publish_media_durations[wrapper.id] = 0.0
                    skipped_pronunciation += 1
                    continue
                video = None
                media_label = f'媒体 {media_index}/{len(scoped)}'
                stage = '查找媒体标签'
                try:
                    self.driver.execute_script('arguments[0].scrollIntoView({block:"center"});', wrapper)
                    media_type = wrapper.get_attribute('data-lexical-node-type') or ''
                    tag = 'audio' if media_type == 'insert-audio' else 'video'
                    media_label += f' ({"音频" if tag == "audio" else "视频"})'
                    video = WebDriverWait(self.driver, 15).until(
                        lambda d: wrapper.find_elements(By.TAG_NAME, tag) or False)[0]
                    self.driver.execute_script(self.PUBLISH_MEDIA_PLAY_JS, video)
                    stage = '等待媒体时长'
                    duration = WebDriverWait(self.driver, 15).until(
                        lambda d: d.execute_script(self.PUBLISH_MEDIA_DURATION_JS, video))
                    if type(duration) in (int, float) and duration < 0:
                        print(f'    {media_label}播放失败，播放器报告错误（加载阶段）')
                        return None
                    stage = '播放过程'
                    self._publish_media_durations[wrapper.id] = duration
                    media_src = video.get_property('currentSrc') or video.get_attribute('src') or ''
                    source_id = hashlib.sha256(media_src.split('#')[0].encode('utf-8')).hexdigest()[:10] \
                        if media_src else '无媒体地址'
                    media_label += f'，来源标识 {source_id}'
                    print(f'    播放当前任务{media_label}（时长 {float(duration):.3f} 秒）')
                    deadline = time.monotonic() + duration + 60
                    while not self._should_stop() and time.monotonic() < deadline:
                        progress = self.driver.execute_script(
                            'return {ended:arguments[0].ended, error:!!arguments[0].error}', video)
                        if progress['ended']:
                            print(f'    {media_label}播放完成')
                            break
                        if progress['error']:
                            print(f'    {media_label}播放失败，播放器报告错误')
                            return None
                        if self.stop_requested.wait(0.5):
                            print(f'    {media_label}播放已停止')
                            return None
                    else:
                        reason = '任务已停止' if self._should_stop() else '等待播放完成超时'
                        print(f'    {media_label}未播放完成（{reason}）')
                        return None
                    played += 1
                except Exception as exc:
                    diag = self._publish_media_failure_diag(wrapper, video)
                    if (isinstance(exc, TimeoutException) and stage != '播放过程' and played > 0
                            and diag.get('shortLine') is True):
                        # 已播完主视频后，词表短行里的发音音频加载超时不算任务失败（12-16 实测 CDN 偶发挂起）
                        self._publish_media_durations[wrapper.id] = 0.0
                        skipped_pronunciation += 1
                        print(f'    {media_label}加载超时，所在行像单词发音，已跳过（{diag.get("summary", "")}）')
                        continue
                    reason = '超时 15 秒' if isinstance(exc, TimeoutException) else str(exc).strip()[:100]
                    print(f'    {media_label}播放失败（{stage}）：{reason or type(exc).__name__}；{diag.get("summary", "")}')
                    logger.warning('新版播放器媒体播放失败（%s，%s）：%s；%s', media_label, stage,
                                   reason or type(exc).__name__, diag.get('summary', ''))
                    return None
                finally:
                    try:
                        if video is not None:
                            self.driver.execute_script('arguments[0].pause()', video)
                    except Exception:
                        pass
            self._publish_skipped_pronunciation = skipped_pronunciation
            if skipped_pronunciation:
                print(f'    已跳过 {skipped_pronunciation} 段词表/单词发音音频')
        return None if self._should_stop() else played

    def _publish_media_failure_diag(self, wrapper, media) -> Dict:
        """只读采集播放失败现场，避免只打出空的「Message:」。"""
        try:
            diag = self.driver.execute_script(self.PUBLISH_MEDIA_DIAG_JS, wrapper, media)
        except Exception as exc:
            return {'summary': f'现场诊断失败 {type(exc).__name__}'}
        if not isinstance(diag, dict):
            return {}
        diag['summary'] = (f"readyState={diag.get('readyState')} networkState={diag.get('networkState')} "
                           f"error={diag.get('error')} host={diag.get('host') or '无'} "
                           f"文本=\"{str(diag.get('text') or '')[:30]}\"")
        return diag

    def _publish_prepare_scope(self, task_name: str = '', timeout: float = 30.0, announce: bool = True) -> bool:
        self._publish_scope = None
        deadline = time.monotonic() + timeout
        reason = '未能进入任务内容'
        relogin_tried = False
        next_popup_check = time.monotonic() + 2.0
        while not self._should_stop() and time.monotonic() < deadline:
            if self._on_sso_login_page():
                if relogin_tried or not self._recover_sso_login():
                    reason = '登录已失效，重新登录未完成'
                    self._last_tab_outcome = 'auth_failed'
                    break
                relogin_tried = True
                deadline = time.monotonic() + timeout
                continue
            try:
                route = self._publish_current_url()
                frame = PublishPlayer.find_frame(self.driver)
                if frame is None:
                    raise ValueError('无法定位内容 iframe')
                anchor = unquote(urlsplit(frame.get_attribute('src') or '').fragment)
                with PublishFrameContext(self.driver) as context:
                    if not context.entered:
                        raise ValueError('未能进入内容 iframe')
                    if task_name.startswith('quick_current_page_'):
                        scope = PublishTaskScope.capture_visible(self.driver)
                        if not scope.select(self.driver, self.publish_parser.collect_groups()):
                            raise ValueError('当前可见题块尚未加载出题目组')
                    else:
                        scope = PublishTaskScope.capture(self.driver, anchor)
                    if '/course-v3:' in route and not scope.start_anchor:
                        raise ValueError('新版任务没有明确的正文锚点')
                    if task_name and not task_name.startswith('quick_current_page_') and scope.title:
                        normalize = lambda text: re.sub(r'\s+', ' ', text).strip().casefold()
                        if normalize(task_name) != normalize(scope.title):
                            raise ValueError(f'打开的任务“{scope.title}”与勾选的“{task_name}”不一致')
                    if self._publish_current_url() != route:
                        raise ValueError('任务仍在切换中')
                    self._publish_scope = scope
                    self._publish_scope_url = route
                    if announce:
                        print(f"    作答范围：{scope.title or '当前独立题目页'}，到本任务末尾即停止")
                    return True
            except Exception as exc:
                reason = str(exc)
                # 「本单元学习规则」弹窗可能在流程开头那次关闭之后才弹出，等待期间每 2 秒补关一次
                if time.monotonic() >= next_popup_check:
                    next_popup_check = time.monotonic() + 2.0
                    try:
                        self.publish_executor.dismiss_rules_popup()
                    except Exception:
                        pass
            if self.stop_requested.wait(0.2):
                return False
        print(f"    无法确认当前任务范围：{reason}，停止当前任务")
        if not self._should_stop() and getattr(self, '_last_tab_outcome', '') != 'auth_failed':
            diag = PublishTaskScope.diagnose(self.driver, task_name)
            print(f"    任务范围现场诊断：{diag}")
            logger.info("iPublish 任务范围诊断 task=%s reason=%s %s", task_name, reason, diag)
        return False

    def _publish_scoped_groups(self, groups: List[Dict]) -> List[Dict]:
        scope = getattr(self, '_publish_scope', None)
        if scope is None:
            return groups
        route = getattr(self, '_publish_scope_url', '')
        if route:
            current = self._publish_current_url()
            if current != route:
                # 播放器在播放/滚动时会改写地址栏（hash、查询参数），只要仍是同一课程外壳就继续；
                # 任务边界由 scope.select 按 iframe 文档地址与起止锚点精确校验。
                if self._publish_route_key(current) != self._publish_route_key(route):
                    logger.warning("iPublish 课程路由变化: %s -> %s",
                                   self._publish_route_key(route), self._publish_route_key(current))
                    raise ValueError('当前课程页面已切换，停止处理本任务')
                logger.debug("iPublish 地址栏变化但课程路由未变，继续当前任务")
        return scope.select(self.driver, groups)

    @staticmethod
    def _publish_route_key(url: str):
        parts = urlsplit(url or '')
        fragment = parts.fragment.split('?', 1)[0]
        course = fragment.split('/courseware', 1)[0]
        return (parts.hostname or '', parts.path.rstrip('/'), course)

    def _publish_group_in_scope(self, group) -> bool:
        try:
            return bool(self._publish_scoped_groups([{'element': group}]))
        except Exception as exc:
            print(f"    题组范围校验失败：{exc}")
            return False

    def _publish_reveal_more_groups(self) -> bool:
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return False
            try:
                groups = self._publish_scoped_groups(self.publish_parser.collect_groups())
                before = len(groups)
                if not groups:
                    return False
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'end', inline: 'nearest'});",
                    groups[-1]['element'])
                if self.stop_requested.wait(1.2):
                    return False
                after = len(self._publish_scoped_groups(self.publish_parser.collect_groups()))
            except Exception:
                return False
            if after > before:
                print(f"    滚动加载出更多题目组: {before} -> {after}")
                return True
            return False

    def _publish_process_next_group(self) -> str:
        self.publish_executor.dismiss_rules_popup()
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                print("    未能进入 ipublish 内容 iframe")
                return 'error'

            parser = self.publish_parser
            groups = parser.collect_groups()
            if not groups:
                print("    内容层没有找到题目组（可能仍在加载）")
                return 'done'

            try:
                scoped_groups = self._publish_scoped_groups(groups)
            except ValueError as exc:
                print(f"    {exc}")
                return 'error'

            for passage in parser.collect_passages(groups):
                self.ai_client.add_passage_if_new(passage)

            pending = None
            answer_index = -1
            group_number = 0
            for state in scoped_groups:
                if state['kind'] in self.ANSWER_API_ITEM_KINDS:
                    answer_index += 1
                if state['kind'] == 'skip':
                    continue
                group_number += 1
                location = f'第 {group_number} 组'
                if parser.group_submitted(state['element']):
                    self._track_previously_submitted_group(parser, state, location)
                    continue
                key = parser.group_key(state['element'])
                if key in self._publish_processed_groups:
                    continue
                if state['kind'] == 'upload':
                    print(f"    需要手动上传附件的题目组: {state['type']}")
                    self._track_question_coverage(f'{location}需要手动上传，未读取题目明细。')
                    self._publish_processed_groups.add(key)
                    return 'skipped'
                if state['kind'] == 'ai_oral':
                    print('    AI 口语对话需要在平台内完成')
                    self._track_question_coverage(f'{location}需要在平台内完成口语对话，未读取题目明细。')
                    self._publish_processed_groups.add(key)
                    return 'skipped'
                if state['kind'] == 'record':
                    fast_skip = should_skip_publish_group_fast(state['type'], self._skip_record_mode())
                    if fast_skip is True:
                        print(f"    已按配置（{self._skip_record_mode()}）跳过跟读/录音题目组: {state['type']}")
                        self._track_question_coverage(f'{location}录音题按配置跳过，未读取题目明细。')
                        self._publish_processed_groups.add(key)
                        return 'skipped_record'
                pending = (state, key, answer_index, location)
                break

            if pending is None:
                return 'done'

            state, key, answer_index, location = pending
            outcome = self._publish_answer_group(state['element'], state['type'], key,
                                                 answer_index=answer_index, location=location)
            if outcome == 'submitted':
                return 'answered'
            if outcome == 'rejected':
                return 'rejected'
            if outcome == 'skipped_record':
                return 'skipped_record'
            if outcome == 'skipped_no_ai':
                return 'skipped_no_ai'
            if outcome == 'skipped':
                return 'skipped'
            return 'error'

    def _track_previously_submitted_group(self, parser, state, location):
        progress = getattr(self, '_question_progress', None)
        if progress is None or location in progress.submitted_locations:
            return
        unsupported_count = len(parser.unsupported)
        try:
            questions = parser.parse_group(state['element'], state['type'], 1)
            nodes = parser._question_nodes(state['element'])
            for progress_key in self._track_questions(questions, location):
                self._track_question(progress_key, 'done', '平台已有提交记录')
            if not questions or (nodes and len(nodes) != len(questions)):
                self._track_question_coverage(f'{location}已提交，但未能读取全部题目明细。')
        except Exception as exc:
            if self._is_fatal_driver_error(exc) or self._is_window_closed_error(exc):
                raise
            self._track_question_coverage(f'{location}已提交，但未能读取题目明细。')
        finally:
            del parser.unsupported[unsupported_count:]
        progress.submitted_locations.add(location)

    def _publish_answer_group(self, group, group_type: str, key: str,
                              answer_index: Optional[int] = None, location: str = '第 1 组'):
        parser = self.publish_parser
        if not self._publish_group_in_scope(group):
            print("    题目组不在当前勾选任务内，不作答")
            return False
        if not self.publish_executor.reveal_group(group, self.stop_requested):
            print("    未能展开题目所在的折叠面板，停止当前任务")
            self._track_question_coverage(f'{location}未展开，未能读取题目。')
            return False
        try:
            self.driver.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});", group)
        except Exception:
            pass
        time.sleep(0.4)

        if not self._publish_wait_group_rendered(group):
            print("    题目组滚动后仍未渲染，跳过该组（下次再处理）")
            self._track_question_coverage(f'{location}未加载，未能读取题目。')
            self._publish_processed_groups.add(key)
            return 'skipped'

        direction = parser.group_direction(group)
        unsupported_before = len(parser.unsupported)
        questions = parser.parse_group(group, group_type, 1)
        progress_keys = self._track_questions(questions, location)
        if len(parser.unsupported) > unsupported_before:
            print(f"    暂不支持自动作答的题型: {parser.unsupported[-1]}")

        print(f"\n    题目组 {group_type}：{len(questions)} 道题")
        if not questions:
            print("    该题目组没有可解析的题目，跳过")
            self._track_question_coverage(f'{location}未识别出可列出的题目。')
            self._publish_processed_groups.add(key)
            return 'skipped'
        self._last_question_types = set(getattr(self, '_last_question_types', None) or ()) | {q.q_type for q in questions}
        nodes = parser._question_nodes(group)
        if nodes and len(questions) != len(nodes):
            print("    本组有小题未能解析，不提交，请检查页面结构")
            self._track_question_coverage(f'{location}有部分小题未能识别。')
            return False

        skip_mode = self._skip_record_mode()
        if questions and all(should_skip_record_question(question, skip_mode)
                             for question in questions):
            print(f"    题目组 {group_type} 为跟读/录音题，已按配置（{skip_mode}）跳过")
            self._track_pending_questions(progress_keys, '按设置跳过跟读或录音')
            self._publish_processed_groups.add(key)
            return 'skipped_record'

        filled = 0
        if all(question.q_type == QuestionType.RECORD for question in questions):
            if any(question.needs_speech_script for question in questions) and not self._ai_available():
                print(f"    题目组 {group_type} 含主观口语题但未配置 AI 接口，跳过该组")
                self._track_pending_questions(progress_keys, '未配置 AI 接口，未填写')
                self._publish_processed_groups.add(key)
                return 'skipped_no_ai'
            if not self._publish_prepare_media(group):
                return False
            scoped = getattr(self, '_publish_scope', None) is not None
            if scoped:
                key = parser.group_key(group)
            for index, progress_key in enumerate(progress_keys):
                question = questions[index]
                if self._should_stop() or not self._publish_group_in_scope(group):
                    return False
                if not self._publish_select_record_question(group, question):
                    print("    无法切换到口语小题，不提交")
                    return False
                if self.publish_executor.publish_record_uploaded(question):
                    print("    本题已有上传录音，保留现有结果")
                    self._track_question(progress_key, 'filled', '平台已有录音，尚未确认整组提交')
                    filled += 1
                    continue
                answer = ''
                if question.needs_speech_script:
                    if group_type == 'oral_sentence_scoop_group':
                        prompt = ('将题目中的中文括注翻译成英文，填入相应空位，返回完整英文句子。'
                                  '去掉题号、空号、括号和中文提示，只返回可朗读的英文：\n' + question.text)
                    else:
                        prompt = self.prompt_builder.build_speaking_script(question, direction)
                    answer = self.ai_client.ask(
                        prompt, stop_requested=self.stop_requested,
                        screenshot=self._question_screenshot([question]),
                        require_image=self._requires_image_context([question]))
                    if not answer or self._should_stop():
                        print("    AI 未返回口语稿")
                        return False
                    if scoped:
                        # 截图改视口 + AI 写稿期间题组 DOM 会被替换（12-16 实测录音时 stale），按题组重绑再录
                        rebound = self._publish_rebind_record_question(key, group_type, questions, index)
                        if rebound is None:
                            return False
                        group, questions = rebound
                        question = questions[index]
                if self._execute_publish_question(question, answer, progress_key):
                    filled += 1
        else:
            official_answers = None
            api_provider = getattr(self, 'answer_api', None)
            if api_provider is not None and getattr(api_provider, 'active', False) \
                    and not getattr(api_provider, 'abandoned', False):
                official_answers = self._answer_api_publish_answers(questions, answer_index)
            if official_answers is not None:
                if not self._publish_prepare_media(group, skip_transcription=True):
                    return False
                print(f"    本组 {len(official_answers)} 题已使用官方答案填写，跳过 AI")
                mark_whole_text_answer(questions)
                self.publish_executor._exact_official_mode = True
                try:
                    for question, answer, progress_key in zip(questions, official_answers, progress_keys):
                        if self._should_stop() or not self._publish_group_in_scope(group):
                            return False
                        if not answer:
                            self._track_question(progress_key, 'pending', '本题没有可填写的答案')
                        if answer and self._execute_publish_question(question, answer, progress_key):
                            filled += 1
                finally:
                    self.publish_executor._exact_official_mode = False
            else:
                if not self._ai_available():
                    print(f"    题目组 {group_type} 需要 AI 作答，但未配置 AI 接口，跳过该组")
                    self._track_pending_questions(progress_keys, '未配置 AI 接口，未填写')
                    self._publish_processed_groups.add(key)
                    return 'skipped_no_ai'
                scoped = getattr(self, '_publish_scope', None) is not None
                if scoped:
                    # A collapsed group may only expose its question IDs after rendering.
                    key = parser.group_key(group)
                prepared_items = self._publish_prepare_ai_items(
                    group, questions, direction, progress_keys, group_type=group_type,
                )
                if prepared_items is None:
                    return False

                if scoped:
                    try:
                        group, questions = self._publish_rebind_ai_group(key, group_type, questions)
                    except (ValueError, TimeoutException) as exc:
                        reason = str(exc) if isinstance(exc, ValueError) else '未能重新定位已加载的原题组'
                        self._publish_hold_for_review(progress_keys, reason)
                        return False
                    if group is None:
                        return False
                mark_whole_text_answer(questions)  # 单题单框简答/写作整段写入，正文里的 (2) 不当题号截断

                for question, (_, answer), progress_key in zip(questions, prepared_items, progress_keys):
                    if self._should_stop() or not self._publish_group_in_scope(group):
                        return False
                    if not answer:
                        self._track_question(progress_key, 'pending', '本题没有可填写的答案')
                    if answer and self._execute_publish_question(question, answer, progress_key):
                        filled += 1
        print(f"    本组填写 {filled}/{len(questions)} 题")

        if filled != len(questions):
            print("    本组未完整填写，不提交，停止当前任务以免留下半成品")
            return False

        if self._should_stop():
            return False

        PublishPlayer.reset(self.driver)
        popup_closed = self.publish_executor.dismiss_rules_popup()
        if popup_closed:
            print("    提交前已关闭「本单元学习规则」弹窗")

        with PublishFrameContext(self.driver) as submit_context:
            if not submit_context.entered:
                print("    提交前未能重新进入内容 iframe")
                return False
            submit_group = group
            if popup_closed:
                relocated = self._publish_find_group_by_key(key)
                if relocated is not None:
                    submit_group = relocated
            if not self._publish_wait_group_rendered(submit_group, timeout=6):
                print("    提交前题目组未渲染，跳过该组")
                self._publish_processed_groups.add(key)
                return 'skipped'
            if not self._publish_group_in_scope(submit_group):
                print("    提交前任务边界校验失败，不提交")
                return False
            button = self.publish_executor.find_submit_button(submit_group)
            print(f"    提交按钮状态: text={PublishPlayer.button_text(button)!r} "
                  f"displayed={button.is_displayed() if button is not None else None}")
            submitted_before = self._publish_submitted_count()
            group_index = self._publish_group_index(key)
            if self._should_stop():
                return False
            submitted_ok = self.publish_executor.submit(
                submit_group,
                timeout=30.0,
                resolver=lambda: (self._publish_find_group_by_key(key)
                                  or self._publish_group_at(group_index)))
            if not submitted_ok:
                rejection = getattr(self.publish_executor, 'last_rejection', '')
                if rejection:
                    print(f"    平台拒绝提交（{rejection}），该组保持未提交状态并继续后面题目")
                    for progress_key in progress_keys:
                        self._track_question(progress_key, 'filled', '已填写，但平台拒绝提交')
                    self._publish_processed_groups.add(key)
                    return 'rejected'
                if self._publish_submitted_count() > submitted_before:
                    print("    已批改题目组数量增加，判定提交成功")
                    submitted_ok = True
            if not submitted_ok:
                submitted_ok = self._publish_confirm_graded_after_reload(group_index, key)
                if submitted_ok:
                    print("    重新进入播放器后确认已批改")
            if not submitted_ok:
                print("    提交失败或未进入已批改状态")
                for progress_key in progress_keys:
                    self._track_question(progress_key, 'filled', '已填写，但未确认平台收到提交')
                return False

        self._publish_processed_groups.add(key)
        progress = getattr(self, '_question_progress', None)
        if progress is not None:
            progress.submitted_locations.add(location)
        for progress_key in progress_keys:
            self._track_question(progress_key, 'done', '题目组提交已确认')
        print("    本组已提交")
        return 'submitted'

    def _publish_confirm_graded_after_reload(self, index: int, key: str) -> bool:
        PublishPlayer.reset(self.driver)
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return False
            fresh = self._publish_find_group_by_key(key) or self._publish_group_at(index)
            if fresh is None or not self._publish_group_in_scope(fresh):
                return False
            if self.publish_parser.group_submitted(fresh):
                return True
            try:
                text = fresh.text or ''
            except Exception:
                text = ''
            return '得分' in text and '重新作答' in text

    def _publish_find_group_by_key(self, key: str):
        parser = self.publish_parser
        matches = [state['element'] for state in self._publish_scoped_groups(parser.collect_groups())
                   if parser.group_key(state['element']) == key]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _publish_question_signature(question: Question):
        """重绑题组时用来确认是同一道题：题号、题型、题干、作答控件数量与选项都要一致。"""
        return (question.number, question.q_type, ' '.join(question.text.split()),
                question.directions, question.answer_count, len(question.inputs),
                question.banked_options,
                [(option.letter, option.text) for option in question.options])

    def _publish_rebind_ai_group(self, key: str, group_type: str, original_questions: List[Question]):
        parser = self.publish_parser
        question_content = AISolver._publish_question_signature
        expected = [question_content(question) for question in original_questions]

        def locate(driver):
            if self._should_stop():
                return None, []
            PublishPlayer.reset(driver)
            if not PublishFrameContext(driver).enter():
                return False
            group = self._publish_find_group_by_key(key)
            if group is None:
                return False
            if parser.group_submitted(group):
                raise ValueError('等待 AI 期间原题组已经提交')
            questions = parser.parse_group(group, group_type, 1)
            if len(questions) < len(expected):
                return False
            if [question_content(question) for question in questions] != expected:
                raise ValueError('重新加载后的题目或答题控件与原题组不一致')
            return group, questions

        return WebDriverWait(self.driver, 4, poll_frequency=0.25,
                             ignored_exceptions=(StaleElementReferenceException,)).until(locate)

    def _publish_rebind_record_question(self, key: str, group_type: str, questions: List[Question], index: int):
        """录音题在 AI 写完口语稿后重新定位题组和当前小题；失败返回 None（调用方停止，不提交）。"""
        try:
            group, fresh = self._publish_rebind_ai_group(key, group_type, questions)
        except (ValueError, TimeoutException) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else '未能重新定位原题组'
            print(f"    口语题组重新定位失败（{reason}），不提交")
            return None
        if group is None or index >= len(fresh):
            return None
        if not self._publish_select_record_question(group, fresh[index]):
            print("    重新定位后无法切换到口语小题，不提交")
            return None
        return group, fresh

    def _publish_group_index(self, key: str) -> int:
        parser = self.publish_parser
        try:
            for index, state in enumerate(parser.collect_groups()):
                if parser.group_key(state['element']) == key:
                    return index
        except Exception:
            pass
        return -1

    def _publish_group_at(self, index: int):
        if index < 0:
            return None
        try:
            groups = self.publish_parser.collect_groups()
        except Exception:
            return None
        if 0 <= index < len(groups):
            return groups[index]['element']
        return None

    def _publish_submitted_count(self) -> int:
        parser = self.publish_parser
        try:
            groups = self._publish_scoped_groups(parser.collect_groups())
        except Exception:
            return 0
        count = 0
        for state in groups:
            try:
                if parser.group_submitted(state['element']):
                    count += 1
            except Exception:
                continue
        return count

    def _publish_select_record_question(self, group, question: Question) -> bool:
        nodes = self.publish_parser._question_nodes(group)
        target = question.element.get_attribute('data-question-id')
        for _ in range(len(nodes) + 1):
            if self._should_stop():
                return False
            visible = [i for i, node in enumerate(nodes) if node.is_displayed()]
            desired = next((i for i, node in enumerate(nodes)
                            if node.get_attribute('data-question-id') == target), -1)
            if desired < 0:
                return False
            if desired in visible:
                return True
            if len(visible) != 1:
                return False
            label = '下一个' if visible[0] < desired else '上一个'
            buttons = group.find_elements(By.CSS_SELECTOR, '[class*="q-oral-header_handle-btn"]')
            button = next((item for item in buttons
                           if label in (item.text or '') and
                           'disabled' not in (item.get_attribute('class') or '').lower()), None)
            if not button or not WebDriverHelper.safe_click(self.driver, button):
                return False
            if self.stop_requested.wait(0.3):
                return False
        return False

    PUBLISH_CAPTIONS_SCRIPT = r"""
            const [media, done] = arguments;
            const tracks = [...(media.textTracks || [])].filter(track =>
                ['subtitles', 'captions'].includes(track.kind) && (!track.language || /^en(?:[-_]|$)/i.test(track.language)))
                .sort((left, right) => Number(!!right.language) - Number(!!left.language));
            if (!tracks.length) return done('');
            const modes = tracks.map(track => track.mode);
            tracks.forEach(track => { if (track.mode === 'disabled') track.mode = 'hidden'; });
            const deadline = Date.now() + 2000;
            const finish = text => {
                tracks.forEach((track, index) => { track.mode = modes[index]; });
                done(text);
            };
            const read = () => {
                const track = tracks.find(item => item.cues && item.cues.length);
                if (track) {
                    const texts = [...track.cues].map(cue => cue.text?.replace(/<[^>]*>/g, '').trim()).filter(Boolean);
                    return finish(texts.filter((text, index) => index === 0 || texts[index - 1] !== text).join('\n'));
                }
                if (Date.now() >= deadline) return finish('');
                setTimeout(read, 100);
            };
            read();
    """

    def _publish_media_transcript(self, wrapper, media, is_video) -> str:
        # 记录原文来源：官方字幕逐词精确；本地语音识别可能同音听错，核验时允许音近纠偏
        self._publish_last_transcript_from_asr = False
        try:
            captions = self.driver.execute_async_script(self.PUBLISH_CAPTIONS_SCRIPT, media)
        except (JavascriptException, TimeoutException) as exc:
            if self._is_fatal_driver_error(exc) or self._is_driver_timeout_error(exc):
                raise
            captions = ''
        if isinstance(captions, str) and captions.strip():
            print(f"    读取当前音视频字幕（{len(captions)} 字符）")
            return captions.strip()
        if self._should_stop():
            return ''
        current_src = media.get_property('currentSrc') or media.get_attribute('src')
        wrapper_src = wrapper.get_attribute('data-video-url') if is_video else None
        url = next((src for src in (wrapper_src, current_src)
                    if isinstance(src, str) and urlsplit(src).scheme in ('http', 'https')), '')
        if not url:
            return ''
        transcript = self.video_handler.transcriber.transcribe(url.split('#')[0], language='en')
        self._publish_last_transcript_from_asr = bool((transcript or '').strip())
        return (transcript or '').strip()

    PUBLISH_MIN_MATERIAL_SECONDS = 10

    def _publish_task_fill_media(self, group):
        scope = getattr(self, '_publish_scope', None)
        if scope is None or scope.block_only or not scope.start_anchor:
            return [], False
        states = self._publish_scoped_groups([
            {'element': wrapper} for wrapper in self.driver.find_elements(By.CSS_SELECTOR, self.PUBLISH_MEDIA_SELECTOR)
        ])
        candidates = [state['element'] for state in states if self.driver.execute_script("""
            const [wrapper, group] = arguments;
            return !wrapper.closest('[data-ipublish-question-group-type]') &&
                !!(wrapper.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING);
        """, state['element'], group)]
        durations = getattr(self, '_publish_media_durations', {})
        # 单词/例句发音音频只有 1~3 秒（实测 2.53 秒），不算听力材料；时长未知的按材料处理，宁可报歧义也不漏判。
        substantive = [wrapper for wrapper in candidates
                       if durations.get(wrapper.id) is None or durations[wrapper.id] > self.PUBLISH_MIN_MATERIAL_SECONDS]
        return substantive, bool(candidates)

    def _publish_fill_source(self, group, direction, use_task_media):
        wrappers = list(group.find_elements(By.CSS_SELECTOR, self.PUBLISH_MEDIA_SELECTOR))
        inline = bool(wrappers)
        if not inline:
            scope = getattr(self, '_publish_scope', None) if use_task_media else None
            wrappers, found = self._publish_task_fill_media(group) if use_task_media else ([], False)
            task_title = scope.title if scope else ''
            # 「Pre-viewing / Pre-listening」是看前/听前热身（预测、词汇），任务里没有材料，不能按标题强制要求音视频
            media_required = requires_media(direction) or re.search(
                r'(?<!pre-)\b(?:viewing|listening)\b', task_title, re.I)
            if not media_required and not found:
                return '', ''
            if len(wrappers) > 1:
                return '', '同一任务内有多个候选媒体，无法确认本题组对应哪一个'
            if not wrappers:
                return '', '找不到可明确关联到本题组的音视频'
        transcripts = []
        for wrapper in wrappers:
            is_video = wrapper.get_attribute('data-lexical-node-type') == 'insert-video'
            media = wrapper.find_elements(By.TAG_NAME, 'video' if is_video else 'audio')
            if not media or (inline and not self.publish_executor.play_material(media[0])):
                return '', '未能读取本题组音视频'
            self._publish_last_transcript_from_asr = False
            text = self._publish_media_transcript(wrapper, media[0], is_video)
            if not text:
                return '', '没有可用字幕，且音视频转写未成功'
            if getattr(self, '_publish_last_transcript_from_asr', False) is True:
                self._publish_fill_from_asr = True
            transcripts.append(text)
        return '\n\n'.join(transcripts), ''

    def _publish_prepare_ai_items(self, group, questions, direction, progress_keys, *,
                                  group_type, kind='', use_task_media=True):
        transcript = ''
        if questions and all(question.q_type == QuestionType.FILL_IN for question in questions):
            directions = '\n'.join(filter(None, [direction, *(question.directions for question in questions)]))
            self._publish_fill_from_asr = False
            transcript, reason = self._publish_fill_source(group, directions, use_task_media)
            if reason:
                self._publish_hold_for_review(progress_keys, reason)
                return None
        elif not self._publish_prepare_media(group):
            return None
        if self._should_stop():
            return None
        prompt = self._publish_build_group_prompt(questions, direction, group_type=group_type, kind=kind)
        is_fill_group = bool(questions) and all(
            question.q_type == QuestionType.FILL_IN for question in questions
        )
        if is_fill_group:
            blanks = sum(question.answer_count or 1 for question in questions)
            prompt += (
                '\n【填空输出要求】请只按空号 1 到 ' + str(blanks) +
                ' 依次输出答案，每空一行，格式为“1. 答案”。不要输出解释或省略空号。'
                '如果题目中的导图、图片或提示没有显示，请只输出“缺少题目上下文：”并简要说明缺少什么。\n'
            )
        kwargs = {}
        if transcript:
            blanks = sum(question.answer_count or 1 for question in questions)
            from_asr = getattr(self, '_publish_fill_from_asr', False) is True
            prompt = build_evidence_prompt(prompt, transcript, blanks, from_asr=from_asr)
            kwargs['remember'] = False
        retry_group_key = getattr(self, '_publish_redo_group_key', None)
        if retry_group_key is None or self.publish_parser.group_key(group) == retry_group_key:
            retry_prompt = AISolver._with_retry_answers(self, prompt)
            if retry_prompt != prompt:
                kwargs['remember'] = False
                prompt = retry_prompt
        response = self.ai_client.ask(
            prompt, stop_requested=self.stop_requested, screenshot=self._question_screenshot(questions),
            require_image=self._requires_image_context(questions), **kwargs,
        )
        if self._should_stop():
            return None
        if not response:
            self._publish_hold_for_review(progress_keys, 'AI 未返回答案')
            return None
        if is_fill_group:
            missing_context = re.search(
                r'缺少题目上下文\s*[：:]|MISSING_CONTEXT\s*[：:]', response, re.I
            )
            if missing_context:
                reason = response[missing_context.end():].strip() or '模型未能读取题目提示'
                self._publish_hold_for_review(progress_keys, reason[:180])
                return None
            if not transcript:
                numbered_answers = self._parse_numbered_fill_answers(response, blanks)
                if numbered_answers is None:
                    self._publish_hold_for_review(
                        progress_keys, f'填空答案格式不完整或空号不匹配（需要 {blanks} 空）'
                    )
                    return None
                response = '\n'.join(
                    f'{number}. {self._drop_fill_alias(answer, number)}'
                    for number, answer in enumerate(numbered_answers, 1)
                )
        if transcript:
            response, reason = verify_evidence_response(response, transcript, blanks, directions, from_asr=from_asr)
            if reason:
                self._publish_hold_for_review(progress_keys, reason)
                return None
        return self._publish_prepare_answers(questions, response)

    @staticmethod
    def _parse_numbered_fill_answers(response: str, expected_count: int) -> Optional[List[str]]:
        """Only accept a complete, ordered set of explicitly numbered blank answers."""
        text = re.sub(r'^\s*```(?:text|markdown)?\s*|\s*```\s*$', '', response or '', flags=re.I)
        marker = re.compile(
            r'(?<!\S)(?:空\s*|Blank\s*)?(\d{1,2})\s*[.、:：)）](?!\d)', re.I
        )
        matches = list(marker.finditer(text))
        if len(matches) != expected_count:
            return None
        if [int(match.group(1)) for match in matches] != list(range(1, expected_count + 1)):
            return None
        answers = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            answer = re.sub(r'[\s,，;；]+$', '', text[match.end():end].strip())
            if not answer:
                return None
            answers.append(answer)
        return answers

    # 模型常把「术语 + 括号别名/注释」整串填进一个空（12-16 Technical vocabulary 三次都填
    # hydraulic fracturing (fracking)，平台逐字比对必错）。括号内以字母开头才算别名，CO(2) 之类不动。
    _FILL_ALIAS = re.compile(r'^(?P<main>.*?[A-Za-z])\s*[(（](?P<alias>[A-Za-z][^()（）\n]{0,40})[)）]$')

    @classmethod
    def _drop_fill_alias(cls, answer: str, number: int = 0) -> str:
        match = cls._FILL_ALIAS.match((answer or '').strip())
        if not match:
            return answer
        print(f"    第 {number} 空去掉括号里的别名/注释：{answer} → {match.group('main')}")
        return match.group('main')

    def _publish_hold_for_review(self, progress_keys, reason):
        detail = f'待人工确认：{reason}，未提交'
        print(f'    {detail}')
        self._track_pending_questions(progress_keys, detail)

    def _publish_prepare_media(self, group, *, skip_transcription: bool = False) -> bool:
        if self._should_stop():
            return False
        wrappers = group.find_elements(By.CSS_SELECTOR, self.PUBLISH_MEDIA_SELECTOR)
        for wrapper in wrappers:
            kind = wrapper.get_attribute('data-lexical-node-type') or ''
            is_video = kind == 'insert-video'
            media = wrapper.find_elements(By.TAG_NAME, 'video' if is_video else 'audio')
            if not media:
                print("    音视频播放器未加载，不提交")
                return False
            if not self.publish_executor.play_material(media[0]):
                print("    未能确认音视频播放，不提交")
                return False
            if skip_transcription:
                continue
            transcript = self._publish_media_transcript(wrapper, media[0], is_video)
            if not (transcript or '').strip() or self._should_stop():
                print("    音视频转写失败，不提交")
                return False
            if is_video:
                self.ai_client.add_video_transcript_if_new(transcript)
            else:
                self.ai_client.add_audio_transcript_if_new(transcript)
        return not self._should_stop()

    def _publish_dropdown_options_prompt(self, questions: List[Question]) -> str:
        if not questions:
            return ''
        lines = []
        offset = 0
        for question in questions:
            blanks = self.publish_executor._dropdown_blanks(question)
            collected_blanks = []
            for local_index, blank in enumerate(blanks):
                index = offset + local_index + 1
                try:
                    options = self.publish_executor.collect_dropdown_options(blank)
                except Exception:
                    options = []
                collected_blanks.append({'index': local_index, 'options': list(options)})
                print(f"    空{index} 候选抓取: {len(options)} 个")
                if options:
                    lines.append(f"   空{index} 候选: {' / '.join(options)}")
            if collected_blanks:
                question.banked_blanks = collected_blanks
                all_opts = list(dict.fromkeys(
                    opt for b in collected_blanks for opt in b['options'] if opt
                ))
                if all_opts and not question.banked_options:
                    question.banked_options = all_opts
            offset += question.answer_count or len(blanks) or 1
        if not lines:
            return ''
        return ("\n【空位候选】每个空只能从下列候选中选择，尽量按原样（含大小写）作答：\n"
                + "\n".join(lines) + "\n")

    def _publish_fill_format_hint(self, questions: List[Question]) -> str:
        fill_questions = [q for q in questions
                          if q.q_type in (QuestionType.FILL_IN, QuestionType.DROPDOWN_SELECT)]
        total_blanks = sum(q.answer_count or 1 for q in fill_questions)
        if len(fill_questions) < 2 or total_blanks < 2:
            return ''
        ranges = []
        offset = 0
        for question in fill_questions:
            count = question.answer_count or 1
            ranges.append(f"小题{question.number} 的局部空号 1..{count} 对应整组空号 "
                          f"{offset + 1}..{offset + count}")
            offset += count
        return (
            "\n【本题组格式】\n"
            f"本题目组共 {len(fill_questions)} 道小题、{total_blanks} 个空，"
            f"请按空号 1..{total_blanks} 连续编号作答，"
            "不要按小题再分组，也不要在答案里加括号或额外题号，"
            "例如：1.answer1 2.answer2 3.answer3\n"
            + '\n'.join(ranges) + '\n'
        )

    def _publish_build_group_prompt(self, questions: List[Question], direction: str,
                                    group_type: str = '', kind: str = '') -> str:
        prompt = self.prompt_builder.build(questions, direction)
        prompt += self._publish_fill_format_hint(questions)
        if group_type == 'fill_blanks_dropdown_group' or kind == 'dropdown':
            prompt += self._publish_dropdown_options_prompt(questions)
        return prompt

    def _publish_prepare_answers(
        self, questions: List[Question], ai_response: str,
    ) -> Optional[List[Tuple[Question, str]]]:
        total_blanks = sum(
            question.answer_count or 1
            for question in questions
            if question.q_type in (QuestionType.FILL_IN, QuestionType.DROPDOWN_SELECT)
        )
        blank_offset = 0
        prepared_items: List[Tuple[Question, str]] = []
        for question in questions:
            if self._should_stop():
                return None
            answer = self._publish_answer_text(
                question, ai_response, blank_offset, total_blanks=total_blanks
            )
            if question.q_type == QuestionType.FILL_IN:
                answer = self._normalize_fill_answer_capitalization(question, answer)
            prepared_items.append((question, answer or ''))
            if question.q_type in (QuestionType.FILL_IN, QuestionType.DROPDOWN_SELECT):
                blank_offset += question.answer_count or 1
        return prepared_items

    def _publish_wait_group_rendered(self, group, timeout: float = 12.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._should_stop():
                return False
            try:
                length = self.driver.execute_script(
                    "return arguments[0] ? (arguments[0].innerText || '').length : 0;", group)
            except Exception:
                length = 0
            if length:
                return True
            if self.stop_requested.wait(0.5):
                return False
        return False

    def _publish_answer_text(self, question: Question, ai_response: str,
                             blank_offset: int = 0, total_blanks: int = 0) -> str:
        if question.q_type in (QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE,
                               QuestionType.TRUE_FALSE, QuestionType.SORTING):
            return self._extract_single_answer(ai_response, question.number)
        if question.q_type == QuestionType.LINK_MATCH:
            pairs = re.findall(r'(?<![\d.])(\d{1,2})\s*[.\-:：)）]\s*([A-Za-z])(?![A-Za-z])',
                               ai_response or '')
            return ' '.join(f'{n}.{letter}' for n, letter in pairs)
        answer = ai_response
        if question.q_type in (QuestionType.FILL_IN, QuestionType.DROPDOWN_SELECT):
            answer = self._sanitize_fill_answer(answer)
            count = question.answer_count or 1
            if blank_offset or total_blanks > count:
                return self._shift_blank_answer(answer, blank_offset, count, total_blanks)
        return answer

    @staticmethod
    def _sanitize_fill_answer(answer: str) -> str:
        cleaned = re.sub(r'(?<=\d\.)\s*\(\s*\d+\s*\)', ' ', answer or '')
        return re.sub(r'[ \t]+', ' ', cleaned).strip()

    def _normalize_fill_answer_capitalization(self, question: Question, answer: str) -> str:
        count = question.answer_count or 1
        values = AnswerExecutor._parse_banked_answer(answer, count)
        if not values or not any(values):
            return answer
        values = self._capitalize_sentence_initial_answers(question.text, values)
        return ' '.join(f'{index + 1}.{value}'
                        for index, value in enumerate(values) if value)

    @staticmethod
    def _capitalize_sentence_initial_answers(text: str, values: List[str]) -> List[str]:
        # 只补大写、从不改小写；判定规则见 text_rules.blank_starts_sentence（平台大小写也计分）
        result = []
        for index, value in enumerate(values, 1):
            if value and value[0].islower() and blank_starts_sentence(text, f'({index})'):
                value = value[0].upper() + value[1:]
            result.append(value)
        return result

    @staticmethod
    def _shift_blank_answer(answer: str, offset: int, count: int,
                            total_blanks: int = 0) -> str:
        parse_count = max(offset + count, total_blanks)
        parsed = AnswerExecutor._parse_banked_answer(answer, parse_count)
        values = parsed[offset:offset + count]
        return ' '.join(f'{index + 1}.{value}'
                        for index, value in enumerate(values) if value)

    def _publish_advance_page(self) -> bool:
        before_url = self._publish_current_url()
        before_text = self._publish_content_length()
        if not self._publish_click_next():
            return False

        for _ in range(20):
            if self._should_stop():
                return False
            if self._publish_current_url() != before_url:
                return True
            after_text = self._publish_content_length()
            if after_text and after_text != before_text:
                return True
            time.sleep(0.5)
        print("    点击下一节后内容未变化")
        return False

    def _publish_current_url(self) -> str:
        try:
            return self.driver.current_url or ''
        except Exception:
            return ''

    def _publish_content_length(self) -> int:
        with PublishFrameContext(self.driver) as context:
            if not context.entered:
                return 0
            try:
                return self.driver.execute_script(
                    'return document.body ? document.body.innerText.length : 0;') or 0
            except Exception:
                return 0

    def _publish_click_next(self) -> bool:
        with PublishFrameContext(self.driver) as context:
            if context.entered:
                button = self._publish_find_next_button()
                if button is not None:
                    print("    尝试进入下一节（内容层）...")
                    if WebDriverHelper.safe_click(self.driver, button):
                        time.sleep(2.5)
                        return True

        PublishPlayer.reset(self.driver)
        button = self._publish_find_next_button()
        if button is None:
            return False
        print("    尝试进入下一节（外壳层）...")
        if not WebDriverHelper.safe_click(self.driver, button):
            return False
        time.sleep(2.5)
        return True

    def _publish_find_next_button(self):
        keywords = ('下一节', '下一课', '下一题', '下一页', '下一个', 'next')
        blocked = PublishPlayer.SUBMITTED_KEYWORDS + ('提交', '上一')
        try:
            candidates = self.driver.find_elements(
                By.CSS_SELECTOR,
                'button, a, [role="button"], div[class*="btn"], div[class*="next"]')
        except Exception:
            return None
        for element in candidates[:500]:
            try:
                if not element.is_displayed() or not element.is_enabled():
                    continue
                haystack = (PublishPlayer.button_text(element)
                            + (element.get_attribute('aria-label') or '')
                            + (element.get_attribute('title') or '')).lower()
            except Exception:
                continue
            if any(word in haystack for word in blocked):
                continue
            if any(word in haystack for word in keywords):
                return element
        return None
