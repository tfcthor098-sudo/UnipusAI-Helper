"""C 组：读当前页面的题目上下文（extract_page_context）与音视频原文（transcribe_page_media）（1c）。

- 旧版播放器用 ``solver.parser.parse_all()``；新版 iPublish 在 iframe 内用 ``publish_parser.collect_groups / parse_group``。
  解析可能展开题组，所以不标只读（方案 §10 待核实）；
- 音视频原文优先读官方字幕（``PUBLISH_CAPTIONS_SCRIPT``，旧版/新版通用的 textTracks），没有或 force=True 时用本地
  Whisper（``video_handler.transcriber``）下载转写，作为 job 运行。
"""
from typing import Any, Dict, List, Tuple

from unipus_helper.mcp import guards
from unipus_helper.mcp.dom_snapshot import frame_scope
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager

PARSE_TIMEOUT = 60
MAX_QUESTIONS = 80

MEDIA_JS = r"""
return [...document.querySelectorAll('video, audio')].map((m, index) => {
  const source = m.querySelector('source');
  const wrapper = m.closest('[data-video-url]');
  const r = m.getBoundingClientRect();
  return {index, tag: m.tagName.toLowerCase(),
          src: m.currentSrc || m.getAttribute('src') || (source && source.src) || '',
          wrapper_src: wrapper ? wrapper.getAttribute('data-video-url') : '',
          duration: isFinite(m.duration) ? Math.round(m.duration) : null,
          paused: m.paused, visible: r.width > 2 && r.height > 2,
          tracks: [...(m.textTracks || [])].map(t => t.kind + ':' + (t.language || '')).slice(0, 5)};
});
"""


def _question_dict(question) -> Dict[str, Any]:
    q_type = getattr(question, 'q_type', None)
    data = {
        'number': getattr(question, 'number', None),
        'type': getattr(q_type, 'name', str(q_type or '')),
        'text': str(getattr(question, 'text', '') or '')[:600],
        'options': [{'letter': o.letter, 'text': str(o.text or '')[:200]} for o in getattr(question, 'options', [])],
        'answer_count': getattr(question, 'answer_count', 0) or None,
        'banked_options': list(getattr(question, 'banked_options', []) or [])[:40],
        'directions': str(getattr(question, 'directions', '') or '')[:400],
    }
    return {key: value for key, value in data.items() if value not in (None, '', [])}


def _media_summary(driver) -> List[Dict[str, Any]]:
    try:
        items = driver.execute_script(MEDIA_JS) or []
    except Exception:
        return []
    for item in items:
        item['has_url'] = bool(item.pop('src', '') or item.pop('wrapper_src', ''))
        item.pop('wrapper_src', None)
    return items


def _parse_publish(solver, include_passage: bool) -> Tuple[Dict[str, Any], List[Any]]:
    parser = solver.publish_parser
    parser.unsupported = []
    groups = parser.collect_groups()
    questions, number = [], 1
    for state in groups:
        if state.get('kind') == 'skip':
            continue
        parsed = parser.parse_group(state['element'], state['type'], number)
        number += len(parsed)
        questions.extend(parsed)
    data = {'player_type': 'ipublish', 'groups': [{'type': g['type'], 'kind': g['kind'], 'visible': g['visible']}
                                                  for g in groups],
            'unsupported_groups': list(parser.unsupported)}
    if include_passage:
        data['passages'] = [text[:6000] for text in parser.collect_passages(groups)]
    return data, questions


def _parse_legacy(solver, include_passage: bool) -> Tuple[Dict[str, Any], List[Any]]:
    questions, passage = solver.parser.parse_all()
    data = {'player_type': 'explorationpc', 'incomplete': bool(getattr(solver.parser, 'incomplete', False))}
    if include_passage and passage:
        data['passages'] = [str(passage)[:6000]]
    return data, questions


def extract_page_context(session: McpSessionManager, include_passage: bool = True,
                         include_media_info: bool = True) -> Dict[str, Any]:
    from unipus_helper.web_helper import command_timeout, pause_popup_watcher
    with session.browser_op() as driver, command_timeout(driver, PARSE_TIMEOUT), pause_popup_watcher(driver):
        solver = session.solver
        url = driver.current_url or ''
        with frame_scope(driver, 'auto') as entered:
            if entered == 'publish':
                data, questions = _parse_publish(solver, include_passage)
            else:
                data, questions = _parse_legacy(solver, include_passage)
            if include_media_info:
                data['media'] = _media_summary(driver)
    directions = next((q.directions for q in questions if getattr(q, 'directions', '')), '')
    data.update({'ok': True, 'url': guards.redact_value(url), 'page_kind': guards.classify_page(url),
                 'question_count': len(questions), 'directions': str(directions)[:600],
                 'questions': [_question_dict(q) for q in questions[:MAX_QUESTIONS]]})
    if len(questions) > MAX_QUESTIONS:
        data['truncated'] = True
    if not questions:
        data['hint'] = '没有解析出题目：可用 screenshot_page(annotate=True) 看页面，或滚动/翻页后重试。'
    return data


# ---- transcribe_page_media ---------------------------------------------------
def _find_media(driver, solver, force: bool):
    """返回 (字幕文本, 媒体地址, 所在 frame)。"""
    from selenium.webdriver.common.by import By
    for frame in ('auto', 'top'):
        with frame_scope(driver, frame) as entered:
            elements = driver.find_elements(By.CSS_SELECTOR, 'video, audio')
            if not elements:
                continue
            infos = driver.execute_script(MEDIA_JS) or []
            index = next((i['index'] for i in infos if i.get('visible')), 0)
            captions = ''
            if not force:
                try:
                    captions = driver.execute_async_script(solver.PUBLISH_CAPTIONS_SCRIPT, elements[index]) or ''
                except Exception:
                    captions = ''
            info = infos[index] if index < len(infos) else {}
            url = next((u for u in (info.get('wrapper_src'), info.get('src'))
                        if isinstance(u, str) and u.split(':', 1)[0] in ('http', 'https')), '')
            return str(captions).strip(), url.split('#')[0], entered
    return '', '', ''


def transcribe_page_media(session: McpSessionManager, force: bool = False, max_chars: int = 12000,
                          wait_seconds: float = 25) -> Dict[str, Any]:
    limit = max(500, min(50000, int(max_chars or 12000)))
    session.require_driver()

    def work(job):
        with session.browser_job(job) as (driver, solver):
            captions, url, frame = _find_media(driver, solver, bool(force))
        if captions:
            text, source = captions, 'subtitle'
        elif not frame:
            raise McpToolError('no_media', '当前页面没有找到音频或视频。')
        elif not url:
            raise McpToolError('no_media_url', '找到了音视频，但拿不到可下载的地址（可能还没开始加载）。',
                               hint='先播放一下（click_ref 播放键）再重试。')
        else:
            session.jobs.update(job, '正在用本地 Whisper 转写（可能需要几分钟）')
            text = (solver.video_handler.transcriber.transcribe(url, language='en') or '').strip()
            source = 'whisper'
            if not text:
                raise McpToolError('transcribe_failed', '本地转写结果为空。', hint='查看 recent_logs（FFmpeg / Whisper 是否可用）。')
        return {'source': source, 'frame': frame, 'chars': len(text), 'truncated': len(text) > limit,
                'text': text[:limit]}

    return session.jobs.run('transcribe', work, wait_seconds, '转写当前页音视频')
