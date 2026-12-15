"""U校园「我的作业」（老师布置的课后作业）：扫描待作答列表、打开作答页、按平台弹窗流程提交。

作答页（/app/homework/my-homework/do/<id>）使用与旧版教材相同的题目组件，
题目解析与 AI 作答复用 AISolver 的旧版流程；这里只负责列表、打开和提交。
提交只能进行一次：平台提示有未作答题目时一律取消，不交白卷。

限制（2026-12-15 用户要求）：作答完成后一律不自动提交，作答页保持打开，由用户核对后手动点击「提交」。
`submit_homework` 保留但不在作答流程中使用。
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from urllib.parse import urlsplit

from . import window_guard
from .question_progress import QuestionProgress

HOMEWORK_LIST_URL = 'https://ucloud.unipus.cn/app/homework/my-homework'
HOMEWORK_UNIT_LABEL = '我的作业'
HOMEWORK_UNIT_NAME = '老师布置的作业'
START_BUTTON_TEXTS = ('继续作答', '去作答', '开始作答')
REPORT_BUTTON_TEXTS = ('查看报告',)
# 「我的作业」三个标签页：待作答可作答；批阅中、已批阅都是已提交的作业，只读。
HOMEWORK_TABS = (('pending', '待作答'), ('reviewing', '批阅中'), ('reviewed', '已批阅'))
TAB_LABELS = dict(HOMEWORK_TABS)
TAB_SCORE_REASONS = {'pending': 'HOMEWORK', 'reviewing': 'HOMEWORK_REVIEWING', 'reviewed': 'HOMEWORK_REPORT'}
CARD_FIELDS = {'发布课程': 'course', '发布班级': 'classes', '发布教师': 'teacher', '提交截止': 'deadline',
               '提交时间': 'submitted_at'}
# 作答流程的提交钩子返回它，表示「已作答完毕，留给用户手动提交」（page_flow 据此结束任务但不算完成）。
MANUAL_SUBMIT = 'manual_submit'
QUESTION_READY_CSS = ('.question-common-abs-question-container, .layoutBody-container, '
                      '.question-common-abs-reply')


def _clean(text) -> str:
    return re.sub(r'\s+', '', str(text or ''))


def is_homework_task(task) -> bool:
    return isinstance(task, dict) and task.get('kind') == 'homework'


def is_homework_answer_url(url) -> bool:
    parts = urlsplit(str(url or ''))
    return (parts.scheme == 'https' and parts.hostname == 'ucloud.unipus.cn'
            and parts.path.startswith('/app/homework/my-homework/do/'))


def is_submitted_homework(task) -> bool:
    """已提交（批阅中 / 已批阅 / 本次已提交）的作业不能再作答。"""
    return is_homework_task(task) and task.get('_homework_tab', 'pending') != 'pending'


def parse_card_text(text, tab='pending'):
    """把作业卡片的 innerText 解析为字段。待作答卡片必须有作答按钮，否则返回 None。"""
    lines = [line.strip() for line in str(text or '').splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    if tab == 'pending':
        button = next((line for line in reversed(lines) if _clean(line) in START_BUTTON_TEXTS), '')
        if not button:
            return None
    else:
        last = _clean(lines[-1])
        button = lines[-1] if (last in REPORT_BUTTON_TEXTS or last.startswith('查看')) else ''
    card = {'title': lines[0], 'button': _clean(button), 'tags': []}
    for line in lines[1:]:
        if card['button'] and _clean(line) == card['button']:
            continue
        match = re.match(r'^([^：:]{2,6})[：:]\s*(.*)$', line)
        if match and match.group(1).strip() in CARD_FIELDS:
            card[CARD_FIELDS[match.group(1).strip()]] = match.group(2).strip()
        elif len(line) <= 8:
            card['tags'].append(line)
    return card


def build_homework_tasks(card_texts, tab='pending'):
    """把某个标签页的卡片文本列表转成工作台任务；同名作业按该标签页内的出现顺序区分。"""
    tasks = []
    seen = {}
    pending = tab == 'pending'
    for text in card_texts:
        card = parse_card_text(text, tab)
        if card is None:
            continue
        title = card['title']
        occurrence = seen.get(title, 0)
        seen[title] = occurrence + 1
        deadline = card.get('deadline') or '-'
        tags = '·'.join(card['tags']) or '作业'
        if pending:
            section = f'{tags}｜截止 {deadline}'
            status = 'doing' if card['button'] == '继续作答' else 'todo'
        else:
            section = f'{TAB_LABELS.get(tab, tab)}｜{tags}｜提交 {card.get("submitted_at") or "-"}'
            status = 'done'
        task = {
            'kind': 'homework',
            'l1_title': title,
            'display': f'{HOMEWORK_UNIT_LABEL} / {title}',
            'unit_label': HOMEWORK_UNIT_LABEL,
            'unit_name': HOMEWORK_UNIT_NAME,
            'section': section,
            'is_compulsory': True,
            'is_scored': None,
            'score': None,
            'score_reason': TAB_SCORE_REASONS.get(tab, 'HOMEWORK'),
            'status': status,
            '_homework_tab': tab,
            '_homework_title': title,
            '_homework_occurrence': occurrence,
            '_homework_deadline': deadline,
            '_homework_submitted_at': card.get('submitted_at', ''),
            '_homework_course': card.get('course', ''),
            '_homework_teacher': card.get('teacher', ''),
        }
        if not pending:
            task['redo_unavailable'] = True  # 已提交的作业不能重做，不进入「低分重做」
        tasks.append(task)
    return tasks



def classify_dialog(text) -> str:
    """识别作答页弹窗：success / unanswered / blocked / confirm / pending / unknown。"""
    value = _clean(text)
    if not value:
        return 'unknown'
    if re.search(r'(?<!未)提交成功', value):
        return 'success'
    if re.search(r'还有\d*道题(?:没有|未)作答|未完成的试题|请完成后提交', value):
        return 'unanswered'
    if any(word in value for word in ('已在其他地方作答', '强制交卷', '已重置', '被延时', '已截止', '不允许',
                                      '提交失败', '请修改后再提交', '网络错误')):
        return 'blocked'
    if re.search(r'(?:确定|确认)(?:要)?提交吗|提交后.{0,20}(?:无法|不可)修改', value):
        return 'confirm'
    if re.fullmatch(r'正在提交.{0,10}', value):
        return 'pending'
    return 'unknown'


_ACTIVE_PANE = "(document.querySelector('.ucloud-work-tabs-tabpane-active') || document)"

_CARD_TEXTS_JS = r"""
const pane = %s;
return [...pane.querySelectorAll('.ucloud-work-card')]
  .filter(el => el.getClientRects().length)
  .map(el => el.innerText || '');
""" % _ACTIVE_PANE

_LIST_STATE_JS = r"""
const pane = %s;
const body = document.body ? document.body.innerText : '';
const total = (body.match(/共\s*(\d+)\s*条/) || [])[1];
const next = [...document.querySelectorAll('.ucloud-work-pagination-next')].find(el => el.getClientRects().length);
const cards = [...pane.querySelectorAll('.ucloud-work-card')].filter(el => el.getClientRects().length).length;
return {
  cards: cards,
  empty: !cards && /暂无/.test(pane.innerText || ''),
  total: total ? Number(total) : null,
  hasNext: !!next && !next.classList.contains('ucloud-work-pagination-disabled')
           && next.getAttribute('aria-disabled') !== 'true',
  activeTab: ([...document.querySelectorAll('.ucloud-work-tabs-tab-active')]
    .map(t => (t.innerText || '').trim()).find(Boolean)) || '',
};
""" % _ACTIVE_PANE

_FIND_START_BUTTON_JS = r"""
// 返回 {btn}：本页找到第 occurrence 个同名卡片的按钮；否则返回 {seen}：本页同名卡片数（用于翻页后继续计数）。
const [title, occurrence, labels] = arguments;
const clean = t => (t || '').replace(/\s+/g, '');
const pane = %s;
let seen = 0;
for (const card of pane.querySelectorAll('.ucloud-work-card')) {
  if (!card.getClientRects().length) continue;
  const first = clean((card.innerText || '').split('\n').find(l => l.trim()) || '');
  if (first !== clean(title)) continue;
  if (seen++ !== occurrence) continue;
  const btn = [...card.querySelectorAll('button')].find(b => b.getClientRects().length && labels.includes(clean(b.innerText)));
  if (btn) { btn.scrollIntoView({block: 'center'}); return {btn: btn}; }
  return {btn: null, missing: true};
}
return {btn: null, seen: seen};
""" % _ACTIVE_PANE

_SWITCH_TAB_JS = r"""
const tab = [...document.querySelectorAll('.ucloud-work-tabs-tab')]
  .find(t => (t.innerText || '').trim() === arguments[0]);
if (!tab) return null;
if (tab.classList.contains('ucloud-work-tabs-tab-active')) return 'active';
(tab.querySelector('[role=tab]') || tab).click();
return 'clicked';
"""

_NEXT_PAGE_JS = r"""
const next = [...document.querySelectorAll('.ucloud-work-pagination-next')].find(el => el.getClientRects().length);
if (!next || next.classList.contains('ucloud-work-pagination-disabled')) return false;
(next.querySelector('button') || next).click();
return true;
"""

# 列表接口：记录平台自己请求「我的作业」列表时用的地址和请求头（只保存在页面内存里），
# 之后用同样的请求按状态读取全部作业：status 0 待作答、1 批阅中、2 已批阅。返回里直接带分数。
_LIST_API_HOOK_JS = r"""
if (!window.__hwListHook) {
  window.__hwListHook = true;
  const open = XMLHttpRequest.prototype.open, setHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.open = function(method, url) {
    this.__hwUrl = String(url || ''); this.__hwHeaders = {};
    return open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.setRequestHeader = function(key, value) {
    try {
      if (/\/api\/hwucs\/student\/work\/list(?:\?|$)/.test(this.__hwUrl) && !this.__hwOwn) {
        this.__hwHeaders[key] = value;
        window.__hwList = {url: this.__hwUrl, headers: this.__hwHeaders};
      }
    } catch (e) {}
    return setHeader.apply(this, arguments);
  };
}
return !!(window.__hwList && Object.keys(window.__hwList.headers || {}).length);
"""

_LIST_API_FETCH_JS = r"""
const [status, pageNum, pageSize] = arguments;
const done = arguments[arguments.length - 1];
const info = window.__hwList;
if (!info) { done({error: 'no-request'}); return; }
const xhr = new XMLHttpRequest();
xhr.__hwOwn = true;
xhr.open('POST', info.url);
xhr.__hwOwn = true;
for (const [key, value] of Object.entries(info.headers || {})) xhr.setRequestHeader(key, value);
xhr.timeout = 20000;
xhr.onload = () => { try { done({status: xhr.status, data: JSON.parse(xhr.responseText)}); }
                     catch (e) { done({error: 'parse', status: xhr.status}); } };
xhr.onerror = () => done({error: 'network'});
xhr.ontimeout = () => done({error: 'timeout'});
xhr.send(JSON.stringify({pageNum: pageNum, pageSize: pageSize, status: status}));
"""
API_STATUS = {'pending': 0, 'reviewing': 1, 'reviewed': 2}

_VISIBLE_DIALOG_JS = r"""
const vis = el => !!el && !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
const clean = t => (t || '').replace(/\s+/g, '');
const roots = [...document.querySelectorAll('[class*="modal-wrap"], [role="dialog"], [class*="modal-confirm"]')]
  .filter(vis)
  .filter(el => !el.parentElement || !el.parentElement.closest('[class*="modal-wrap"], [role="dialog"]'));
for (const root of roots.reverse()) {
  // 作业平台的提示框（tips-modal / icon-modal / load-modal）正文在 .msg-content 等节点里，
  // 「确 定」「取 消」是 div.ok / div.cancel，不是 <button>。
  const msg = root.querySelector('.msg-content, .icon-text, .load-text');
  const text = ((msg && msg.innerText) || root.innerText || '').trim();
  if (!text) continue;
  const buttons = [...root.querySelectorAll('button, .btn-wrap > .ok, .btn-wrap > .cancel, div.ok, div.cancel')]
    .filter(vis);
  const pick = names => buttons.find(b => names.includes(clean(b.innerText))) || null;
  const byClass = cls => buttons.find(b => b.tagName !== 'BUTTON' && b.classList.contains(cls)) || null;
  return {text: text.slice(0, 300),
          ok: byClass('ok') || pick(['确定', '确认', '确认提交', '提交', '继续提交', '我知道了', '知道了']),
          cancel: byClass('cancel') || pick(['取消', '返回作答', '继续作答', '返回'])};
}
return null;
"""

_SUBMIT_BUTTON_JS = r"""
const vis = el => !!el && !!el.getClientRects().length;
const clean = t => (t || '').replace(/\s+/g, '');
const btns = [...document.querySelectorAll('.container-homework-header button, .test-header button, button')]
  .filter(b => vis(b) && ['提交', '交卷'].includes(clean(b.innerText)));
if (!btns.length) return null;
const b = btns[0];
return {el: b, disabled: b.disabled || /btn-disabled/.test(b.className || '')};
"""


def _sleep(stop_event, seconds) -> bool:
    """可被停止打断的等待；返回 True 表示已请求停止。"""
    if stop_event is not None:
        return bool(stop_event.wait(seconds))
    time.sleep(seconds)
    return False


def _stopped(stop_event) -> bool:
    return stop_event is not None and stop_event.is_set()


def is_sso_login_url(url) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    path = parts.path or ''
    return host in ('sso.unipus.cn', 'uai.unipus.cn') and (
        path.startswith('/sso/') or path.startswith('/cas/login')
    )


def _wait_list_loaded(driver, stop_event, timeout=25, recover_login=None):
    deadline = time.time() + timeout
    state = None
    relogin_tried = False
    while time.time() < deadline:
        try:
            cur = getattr(driver, 'current_url', '')
        except Exception:
            cur = ''
        if is_sso_login_url(cur):
            if callable(recover_login) and not relogin_tried and recover_login():
                relogin_tried = True
                driver.get(HOMEWORK_LIST_URL)
                deadline = time.time() + timeout
                if _sleep(stop_event, 1.0):
                    return None
                continue
            return None
        try:
            state = driver.execute_script(_LIST_STATE_JS)
        except Exception:
            state = None
        if isinstance(state, dict) and (state.get('cards') or state.get('empty')
                                        or state.get('total') == 0):
            return state
        if _sleep(stop_event, 0.8):
            return None
    return state


def switch_homework_tab(driver, tab='pending', stop_event=None, timeout=25):
    """切到「我的作业」的指定标签页，等当前标签页的卡片稳定后返回列表状态；标签页不存在时返回 None。"""
    label = TAB_LABELS.get(tab, tab)
    result = driver.execute_script(_SWITCH_TAB_JS, label)
    if result is None:
        return None
    clicked_at = time.time()
    deadline = clicked_at + timeout
    previous = None
    state = None
    while time.time() < deadline:
        state = driver.execute_script(_LIST_STATE_JS) or {}
        texts = driver.execute_script(_CARD_TEXTS_JS) or []
        settled = result == 'active' or time.time() - clicked_at >= 1.5
        loaded = state.get('cards') or state.get('empty') or state.get('total') == 0
        if state.get('activeTab') == label and loaded and settled and texts == previous:
            return state
        previous = texts
        if _sleep(stop_event, 0.6):
            return None
    return state


def open_homework_list(driver, stop_event=None, timeout=25, tab='pending', recover_login=None):
    driver.get(HOMEWORK_LIST_URL)
    state = _wait_list_loaded(driver, stop_event, timeout, recover_login=recover_login)
    try:
        switched = switch_homework_tab(driver, tab, stop_event, timeout)
        if switched is not None:
            state = switched
    except Exception:
        pass
    return state


def _next_page(driver, stop_event, log) -> bool:
    """翻到下一页并等待卡片变化；没有下一页或翻页失败返回 False。"""
    state = driver.execute_script(_LIST_STATE_JS) or {}
    if not state.get('hasNext'):
        return False
    before = driver.execute_script(_CARD_TEXTS_JS) or []
    if not driver.execute_script(_NEXT_PAGE_JS):
        return False
    for _ in range(20):
        if _sleep(stop_event, 0.5):
            return False
        if (driver.execute_script(_CARD_TEXTS_JS) or []) != before:
            return True
    log('    作业列表翻页后内容未变化，停止翻页')
    return False


def _format_ms(value) -> str:
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return '-'
    if stamp <= 0:
        return '-'
    return datetime.fromtimestamp(stamp / 1000).strftime('%m/%d %H:%M')


def _number(value):
    try:
        return float(value) if value is not None and value != '' else None
    except (TypeError, ValueError):
        return None


def api_item_score(item):
    """接口条目的分数折算成百分制（翻译、写作等满分可能是 10 分）；返回 (百分制分数, 原始分, 满分)。"""
    raw = _number(item.get('score'))
    total = _number(item.get('totalPoints'))
    if raw is None:
        return None, None, total
    if total and total > 0 and total != 100:
        return round(raw * 100 / total, 1), raw, total
    return raw, raw, total


def build_api_homework_tasks(items, tab, doing_titles=()):
    """把列表接口（/api/hwucs/student/work/list）返回的作业转成工作台任务。"""
    tasks = []
    seen = {}
    pending = tab == 'pending'
    for item in items or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get('name') or '').strip()
        if not title:
            continue
        occurrence = seen.get(title, 0)
        seen[title] = occurrence + 1
        deadline = _format_ms(item.get('workEndTime') or item.get('endTime'))
        submitted_at = _format_ms(item.get('submitTime'))
        score, raw, total_points = api_item_score(item) if not pending else (None, None, None)
        extra = '·已截止' if item.get('startStatus') == 3 else ''
        if raw is not None and total_points not in (None, 100):
            full = f'·原始 {raw:g}/{total_points:g}'
        elif total_points not in (None, 100):
            full = f'·满分 {total_points:g}'
        else:
            full = ''
        if pending:
            section = f'待作答{extra}｜截止 {deadline}'
            status = 'doing' if title in doing_titles else 'todo'
            reason = 'HOMEWORK'
        else:
            section = f'{TAB_LABELS.get(tab, tab)}{extra}{full}｜提交 {submitted_at}'
            status = 'done'
            reason = None if score is not None else TAB_SCORE_REASONS.get(tab, 'HOMEWORK_REPORT')
        task = {
            'kind': 'homework',
            'l1_title': title,
            'display': f'{HOMEWORK_UNIT_LABEL} / {title}',
            'unit_label': HOMEWORK_UNIT_LABEL,
            'unit_name': HOMEWORK_UNIT_NAME,
            'section': section,
            'is_compulsory': True,
            'is_scored': None,
            'score': score,
            'score_reason': reason,
            'status': status,
            '_homework_tab': tab,
            '_homework_id': str(item.get('id') or ''),
            '_homework_title': title,
            '_homework_occurrence': occurrence,
            '_homework_deadline': deadline,
            '_homework_submitted_at': submitted_at if not pending else '',
            '_homework_total_points': total_points,
            '_homework_course': str(item.get('courseName') or ''),
            '_homework_teacher': str(item.get('teacherName') or ''),
        }
        if score is not None:
            task['score_source'] = 'homework_list'
        if not pending:
            task['redo_unavailable'] = True  # 已提交的作业不能重做，不进入「低分重做」
        tasks.append(task)
    return tasks


def _prepare_list_api(driver, stop_event, timeout=12) -> bool:
    """在列表页装上请求记录，并切一次标签页让平台重新请求列表，拿到请求头后切回「待作答」。"""
    try:
        if driver.execute_script(_LIST_API_HOOK_JS):
            return True
        if driver.execute_script(_SWITCH_TAB_JS, TAB_LABELS['reviewing']) is None:
            return False
        deadline = time.time() + timeout
        ready = False
        while time.time() < deadline:
            if driver.execute_script(_LIST_API_HOOK_JS):
                ready = True
                break
            if _sleep(stop_event, 0.5):
                break
        driver.execute_script(_SWITCH_TAB_JS, TAB_LABELS['pending'])
        return ready
    except Exception:
        return False


def fetch_homework_items(driver, tab, page_size=50, max_pages=20):
    """用列表接口读取某个标签页的全部作业；失败返回 None。"""
    items = []
    for page in range(1, max_pages + 1):
        try:
            result = driver.execute_async_script(_LIST_API_FETCH_JS, API_STATUS[tab], page, page_size)
        except Exception:
            return None
        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, dict) or data.get('code') != 1:
            return None
        value = data.get('value') or {}
        batch = value.get('dataList') or []
        items.extend(batch)
        total = value.get('total')
        if not batch or (isinstance(total, int) and len(items) >= total):
            break
    return items


def _doing_titles(driver):
    """待作答卡片里显示「继续作答」的作业标题（已开始作答）。"""
    titles = set()
    for text in driver.execute_script(_CARD_TEXTS_JS) or []:
        card = parse_card_text(text)
        if card and card['button'] == '继续作答':
            titles.add(card['title'])
    return titles


def scan_homework(driver, stop_event=None, log=print, max_pages=20):
    """读取「我的作业」待作答、批阅中、已批阅三个标签页，返回任务列表；已批阅的作业带分数。

    优先用平台的列表接口（带分数）；接口不可用时退回读取各标签页的卡片（没有分数）。
    """
    state = open_homework_list(driver, stop_event)
    if state is None and _stopped(stop_event):
        return []
    if not isinstance(state, dict):
        raise RuntimeError('「我的作业」页面没有加载出来，请确认已登录后重试。')
    doing = _doing_titles(driver)
    if _prepare_list_api(driver, stop_event):
        tasks = []
        for tab, _label in HOMEWORK_TABS:
            items = fetch_homework_items(driver, tab)
            if items is None:
                break
            tasks.extend(build_api_homework_tasks(items, tab, doing))
        else:
            return tasks
    if _stopped(stop_event):
        return []
    log('    没能读取作业列表接口，改为读取页面卡片（不含分数）')
    return _scan_homework_cards(driver, stop_event, log, max_pages)


def _scan_homework_cards(driver, stop_event, log, max_pages):
    tasks = []
    for tab, label in HOMEWORK_TABS:
        if _stopped(stop_event):
            break
        state = switch_homework_tab(driver, tab, stop_event)
        if state is None:
            if not _stopped(stop_event):
                log(f'    没有找到「{label}」标签页，已跳过')
            continue
        texts = []
        for _ in range(max_pages):
            texts.extend(driver.execute_script(_CARD_TEXTS_JS) or [])
            state = driver.execute_script(_LIST_STATE_JS) or {}
            if state.get('total') is not None and len(texts) >= state['total']:
                break
            if _stopped(stop_event) or not _next_page(driver, stop_event, log):
                break
        found = build_homework_tasks(texts, tab)
        total = state.get('total') if isinstance(state, dict) else None
        if total is not None and len(found) < total and not _stopped(stop_event):
            log(f'    「{label}」显示共 {total} 条，实际读取到 {len(found)} 条')
        tasks.extend(found)
    return tasks


def _find_card_button(driver, task, labels, stop_event):
    """在当前标签页（含翻页）找到指定作业卡片的按钮。"""
    title = task.get('_homework_title') or task.get('l1_title') or ''
    remaining = int(task.get('_homework_occurrence') or 0)
    for _ in range(20):
        found = driver.execute_script(_FIND_START_BUTTON_JS, title, remaining, list(labels)) or {}
        if found.get('btn') is not None:
            return found['btn']
        if found.get('missing') or 'seen' not in found:  # 本页找到了卡片但没有对应按钮
            return None
        remaining -= int(found.get('seen') or 0)
        if remaining < 0 or not _next_page(driver, stop_event, lambda *_: None):
            return None
    return None


def _match_item(items, task):
    """按作业 id 匹配；没有 id 时按标题和同名序号匹配。"""
    work_id = str(task.get('_homework_id') or '')
    if work_id:
        return next((item for item in items if str(item.get('id') or '') == work_id), None)
    title = task.get('_homework_title') or task.get('l1_title') or ''
    same = [item for item in items if str(item.get('name') or '').strip() == title]
    occurrence = int(task.get('_homework_occurrence') or 0)
    return same[occurrence] if occurrence < len(same) else None


def read_homework_scores(driver, tasks, stop_event=None, log=print):
    """重新查分：用列表接口读取已提交作业的状态和分数。

    返回 {任务 id: (标签页, 分数, 接口条目)}；没找到的任务不在结果里。接口不可用时返回 None。
    """
    open_homework_list(driver, stop_event)
    if _stopped(stop_event) or not _prepare_list_api(driver, stop_event):
        return None
    lists = {}
    for tab in ('reviewed', 'reviewing'):
        items = fetch_homework_items(driver, tab)
        if items is None:
            return None
        lists[tab] = items
    result = {}
    for task in tasks:
        for tab in ('reviewed', 'reviewing'):
            item = _match_item(lists[tab], task)
            if item is not None:
                result[task['id']] = (tab, api_item_score(item)[0] if tab == 'reviewed' else None, item)
                break
    return result


def _wait_questions_ready(driver, stop_event, timeout=40, recover_login=None):
    deadline = time.time() + timeout
    relogin_tried = False
    while time.time() < deadline:
        try:
            cur = getattr(driver, 'current_url', '')
            if is_sso_login_url(cur):
                if callable(recover_login) and not relogin_tried and recover_login():
                    relogin_tried = True
                    deadline = time.time() + timeout
                    if _sleep(stop_event, 1.5):
                        return False
                    continue
                return False
            if is_homework_answer_url(cur) and driver.execute_script(
                    'return document.querySelectorAll(arguments[0]).length', QUESTION_READY_CSS):
                return True
            dialog = driver.execute_script(_VISIBLE_DIALOG_JS)
            if isinstance(dialog, dict) and classify_dialog(dialog.get('text')) == 'blocked':
                return False
        except Exception:
            pass
        if _sleep(stop_event, 0.8):
            return False
    return False


def open_homework(driver, task, stop_event=None, log=print, recover_login=None):
    """从作业列表点开指定作业。返回 (成功, 作答页窗口句柄)；作答页常在新标签页打开。"""
    title = task.get('_homework_title') or task.get('l1_title') or ''
    if is_submitted_homework(task):
        log(f'    「{title}」已提交，不能再次作答')
        return False, None
    open_homework_list(driver, stop_event, recover_login=recover_login)
    if _stopped(stop_event):
        return False, None
    button = _find_card_button(driver, task, START_BUTTON_TEXTS, stop_event)
    if button is None:
        log(f'    「我的作业 → 待作答」中没有找到「{title}」，可能已提交或已截止')
        return False, None
    before = set(driver.window_handles)
    handle = None
    # 作答按钮会新开标签页（window.open 会把最小化的浏览器还原到前台），整段放在后台保护里。
    with window_guard.keep_in_background(driver):
        try:
            from selenium.webdriver.common.action_chains import ActionChains
            ActionChains(driver).move_to_element(button).click().perform()
        except Exception:
            driver.execute_script('arguments[0].click()', button)
        for _ in range(20):
            if _sleep(stop_event, 0.5):
                return False, None
            new = [h for h in driver.window_handles if h not in before]
            if new:
                handle = new[-1]
                driver.switch_to.window(handle)
                break
            if is_homework_answer_url(driver.current_url):
                handle = driver.current_window_handle
                break
    if handle is None:
        log('    点击作答按钮后没有打开作答页')
        return False, None
    if not _wait_questions_ready(driver, stop_event, recover_login=recover_login):
        dialog = None
        try:
            dialog = driver.execute_script(_VISIBLE_DIALOG_JS)
        except Exception:
            pass
        detail = f'（{dialog.get("text", "")[:60]}）' if isinstance(dialog, dict) else ''
        log(f'    作答页题目没有加载出来{detail}')
        return False, handle
    return True, handle


# 只读：右侧题卡（.slide-wrap）里的题号块，item-undone 表示还没作答。查不到返回 null。
_ANSWER_CARD_JS = r"""
var items = document.querySelectorAll('.slide-wrap .order-item');
if (!items.length) return null;
return {total: items.length,
        undone: document.querySelectorAll('.slide-wrap .order-item.item-undone').length};
"""


def log_answer_card(driver, log=print):
    """提交前打印题卡完成度，纯诊断不拦截；最终是否有漏答仍以平台弹窗为准。"""
    try:
        card = driver.execute_script(_ANSWER_CARD_JS)
    except Exception:
        return None
    if not isinstance(card, dict):
        return None
    try:
        total, undone = int(card.get('total') or 0), int(card.get('undone') or 0)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    log(f'    作业题卡检查：共 {total} 题，已作答 {total - undone} 题，未作答 {undone} 题')
    return total, undone


def submit_homework(driver, stop_event=None, log=print, timeout=40):
    """点击「提交」并按平台弹窗确认。只有确认提交成功才返回 True；有未作答提示时取消并返回 False。"""
    info = driver.execute_script(_SUBMIT_BUTTON_JS)
    if not isinstance(info, dict):
        log('    没有找到作业的「提交」按钮')
        return False
    log_answer_card(driver, log)
    if info.get('disabled'):
        log('    「提交」按钮不可用：平台提示还有题目没有作答，未提交')
        return False
    try:
        driver.execute_script('arguments[0].scrollIntoView({block: "center"})', info['el'])
        info['el'].click()
    except Exception:
        driver.execute_script('arguments[0].click()', info['el'])
    deadline = time.time() + timeout
    confirmed = 0
    while time.time() < deadline:
        if _sleep(stop_event, 0.8):
            log('    已请求停止；如提交确认框仍在，请在浏览器中自行确认或取消')
            return False
        try:
            dialog = driver.execute_script(_VISIBLE_DIALOG_JS)
        except Exception:
            dialog = None
        if isinstance(dialog, dict):
            kind = classify_dialog(dialog.get('text'))
            text = re.sub(r'\s+', ' ', dialog.get('text') or '')[:80]
            if kind == 'success':
                log('    平台提示：提交成功')
                if dialog.get('ok') is not None:
                    try:
                        dialog['ok'].click()
                    except Exception:
                        pass
                return True
            if kind == 'unanswered':
                log(f'    平台提示有未作答题目（{text}），已取消提交')
                if dialog.get('cancel') is not None:
                    try:
                        dialog['cancel'].click()
                    except Exception:
                        pass
                return False
            if kind == 'blocked':
                log(f'    平台拦截了提交（{text}）')
                return False
            if kind == 'pending':
                deadline = max(deadline, time.time() + 20)
                continue
            if kind == 'confirm' and dialog.get('ok') is None:
                log(f'    提交确认框（{text}）里找不到「确定」按钮，未自动确认，请在浏览器中手动处理')
                return False
            if kind == 'confirm':
                if confirmed >= 3:
                    log('    提交确认框反复出现，停止自动确认')
                    return False
                log(f'    确认提交：{text}')
                dialog['ok'].click()
                confirmed += 1
                deadline = max(deadline, time.time() + 20)
                continue
            if kind == 'unknown':
                log(f'    出现未识别的弹窗（{text}），未自动处理')
                return False
        try:
            if not is_homework_answer_url(driver.current_url) and confirmed:
                log('    已离开作答页，视为提交完成')
                return True
            body = driver.find_element('tag name', 'body').text or ''
            if re.search(r'(?<!未)提交成功', body) or (confirmed and re.search(r'(?<!未)已提交', body)):
                log('    页面显示已提交')
                return True
        except Exception as exc:
            if confirmed and 'no such window' in str(exc).lower():
                log('    作答页已关闭，视为提交完成')
                return True
    log('    等待提交结果超时，请到「我的作业 → 批阅中」核对')
    return False


def hold_for_manual_submit(driver, log=print):
    """作答完毕后的提交钩子：只打印题卡完成度，不点击「提交」，返回 MANUAL_SUBMIT。"""
    card = log_answer_card(driver, log)
    if card and card[1]:
        log(f'    注意：题卡显示还有 {card[1]} 题未作答，请先补全再提交')
    log('    已作答完毕，按限制不自动提交：请在浏览器作答页核对答案后手动点击「提交」')
    return MANUAL_SUBMIT


def answer_homework(solver, task, log=print):
    """打开作业，用旧版答题流程作答；作答完毕后不自动提交，留给用户手动提交。

    返回 'filled'（已作答完毕、等待手动提交）、'skipped_no_ai'（未配置 AI）或 'error'。
    'filled' 时保留作答页（不关闭标签页），驱动切回原标签页以便继续下一项；其他结果关闭新开的作答页。
    """
    driver = solver.driver
    stop_event = getattr(solver, 'stop_requested', None)
    origin = None
    try:
        origin = driver.current_window_handle
    except Exception:
        pass
    handle = None
    outcome = 'error'
    try:
        recover_login = getattr(solver, '_recover_sso_login', None)
        opened, handle = open_homework(driver, task, stop_event, log, recover_login=recover_login)
        if not opened:
            return 'error'
        title = task.get('_homework_title') or task.get('l1_title') or 'homework'
        tab_name = f"homework_{title}_{int(time.time())}"
        solver.processed_hashes.clear()
        solver._publish_processed_groups = set()
        solver._inline_learning_tried = False
        solver._reading_ctx_tried = False
        solver._pending_reading_context = None
        solver._redo_current_attempt = False
        solver._redo_prepared_for_attempt = False
        solver._redo_original_score = None
        solver._quiz_result_score = None
        solver._retry_hint = ''
        solver._last_tab_outcome = ''
        solver._last_question_types = set()
        solver._question_progress = QuestionProgress(task)
        solver.ai_client.force_reset(tab_name)
        solver._page_submit_override = lambda: hold_for_manual_submit(driver, log)
        try:
            solver._process_current_tab_content('homework', tab_name, 0, 0)
        finally:
            solver._page_submit_override = None
            solver._question_progress = None
        last = getattr(solver, '_last_tab_outcome', '')
        if last == MANUAL_SUBMIT:
            outcome = 'filled'
        elif last == 'skipped_no_ai':
            outcome = 'skipped_no_ai'
        return outcome
    finally:
        try:
            keep_open = outcome == 'filled'
            if not keep_open and handle and origin and handle != origin and handle in driver.window_handles:
                window_guard.switch_to_window(driver, handle)
                driver.close()
            if origin and origin in driver.window_handles:
                window_guard.switch_to_window(driver, origin)
        except Exception:
            pass
