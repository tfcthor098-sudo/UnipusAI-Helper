
import re
from collections import Counter, defaultdict


READ_GRADING_JS = """
    const resource = arguments[0], units = arguments[1];
    const done = arguments[arguments.length - 1];
    if (location.origin !== 'https://ucloud.unipus.cn' || !/^\\d+$/.test(resource)) {
        done({units: [], error: 'RECORD_PAGE'});
        return;
    }
    const read = key => {
        try { return JSON.parse(localStorage.getItem(key) || '{}') || {}; }
        catch (_) { return {}; }
    };
    const legacy = read('__token'), portal = read('PORTAL_STATE_PERSISTENT');
    const jwt = legacy.jwt || portal.Authorization || (portal.tokenInfo || {}).jwt;
    const headers = jwt ? {Authorization: jwt} : {};
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 12000);
    const get = async path => {
        const response = await fetch(path, {
            headers, credentials: 'same-origin', cache: 'no-store', signal: controller.signal
        });
        if (response.status === 401 || response.status === 403) throw new Error('RECORD_AUTH');
        if (!response.ok) throw new Error('RECORD_HTTP');
        const body = await response.json().catch(() => { throw new Error('RECORD_RESPONSE'); });
        if (body.code !== 1 || body.success === false || !body.value)
            throw new Error('RECORD_RESPONSE');
        return body.value;
    };
    const reason = error => {
        if (controller.signal.aborted) return 'RECORD_TIMEOUT';
        if (['RECORD_AUTH', 'RECORD_HTTP', 'RECORD_RESPONSE'].includes(error.message)) return error.message;
        return 'RECORD_REQUEST';
    };
    (async () => {
        try {
            const {userInfo: user} = await get('/api/account/user/info');
            if (!user || !user.appUserId || !user.ssoId) throw new Error('RECORD_AUTH');
            const results = await Promise.all(units.map(async unit => {
                try {
                    const query = new URLSearchParams({
                        id: resource, nodeId: unit,
                        appUserId: user.appUserId, ssoId: user.ssoId
                    });
                    const value = await get(
                        '/api/tla/learningDetail/studyRecord/unitTaskSituation?' + query);
                    if (!Array.isArray(value.list)) throw new Error('RECORD_RESPONSE');
                    return {unit_id: unit, tree: value.list};
                } catch (error) { return {unit_id: unit, error: reason(error)}; }
            }));
            done({units: results.filter(item => !item.error), errors: results.filter(item => item.error)});
        } catch (error) {
            done({units: [], error: reason(error)});
        } finally { clearTimeout(timer); }
    })();
"""


SCORE_REASONS = {
    'NOT_SCORED': '平台将此任务标记为不计分，没有返回数字成绩。',
    'SCORE_MISSING': '已匹配到平台学习记录，但其中没有数字成绩；暂不能判断是待出分还是平台未提供。',
    'SCORE_FORMAT': '平台返回了成绩字段，但格式或范围不受支持，未将其当作分数。',
    'CHILD_SCORES_MISSING': '平台未提供任务总分，且部分计分子项没有可用分数，不能汇总。',
    'RECORD_NOT_FOUND': '已读取单元学习记录，但未按单元、章节和任务名匹配到此任务。',
    'RECORD_AMBIGUOUS': '同一单元和章节内存在同名任务或重复记录，无法唯一匹配成绩。',
    'RECORD_CONTEXT': '缺少可用的课程目录或单元标识，未查询学习记录。',
    'RECORD_PAGE': '未能打开当前课程的目录页，无法读取学习记录。',
    'RECORD_AUTH': '平台未授予学习记录访问权限，或未返回登录账号信息；请检查登录状态。',
    'RECORD_HTTP': '平台学习记录请求返回 HTTP 错误。',
    'RECORD_RESPONSE': '平台返回的学习记录响应不可用，或数据格式与预期不符。',
    'RECORD_TIMEOUT': '读取平台学习记录超时；可稍后重新扫描。',
    'RECORD_REQUEST': '学习记录请求失败，未收到可用响应。',
    'RECORD_UNIT': '平台未返回此单元的学习记录。',
    'RECORD_BROWSER': '浏览器读取学习记录时发生异常。',
    'HOMEWORK': '老师布置的作业，还没有提交；提交并批阅后可勾选它点「重新查分」读取分数。',
    'HOMEWORK_REVIEWING': '作业已提交，老师批阅中，暂无成绩。',
    'HOMEWORK_REPORT': '作业已批阅，但平台没有返回分数；可勾选后点「重新查分」再试。',
    'HOMEWORK_SUBMITTED': '作业已提交；批阅完成后勾选它点「重新查分」可读取分数。',
}


def task_score_diagnostic(task):
    if task.get('score') is not None:
        return None, None
    code = task.get('score_reason')
    if code not in SCORE_REASONS:
        code = 'NOT_SCORED' if task.get('is_scored') is False else 'RECORD_CONTEXT'
    return code, SCORE_REASONS[code]


def _clean(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip().casefold()


def _path(section):
    return tuple(_clean(part) for part in section.split('/') if _clean(part))


def _is_leaf_node(node):
    if not isinstance(node, dict) or node.get('role') in ('unit', 'section', 'node'):
        return False
    children = node.get('children')
    return not (isinstance(children, list) and children)


def normalize_score(raw):
    if isinstance(raw, str) and re.fullmatch(r'\d+(?:\.\d+)?', raw.strip()):
        raw = float(raw.strip())
    return float(raw) if type(raw) in (int, float) and 0 <= raw <= 100 else None


def _aggregate_leaf_children(children):
    if not children or not all(_is_leaf_node(child) for child in children):
        return None
    flags = [child.get('scoreTaskFlag') for child in children]
    if any(flag is True for flag in flags):
        scored = True
    elif all(flag is False for flag in flags):
        scored = False
    else:
        scored = None

    score = None
    if scored is True:
        counted = [child for child in children if child.get('scoreTaskFlag') is True]
        scores = [normalize_score(child.get('score')) for child in counted]
        weights = [child.get('taskQuesTotalScore') for child in counted]
        if all(value is not None for value in scores):
            if all(type(weight) in (int, float) and weight > 0 for weight in weights):
                score = round(sum(value * weight for value, weight in zip(scores, weights)) / sum(weights), 1)
            else:
                score = round(sum(scores) / len(scores), 1)
    else:
        scores = [normalize_score(child.get('score')) for child in children]
        scores = [value for value in scores if value is not None]
        if scores:
            score = round(sum(scores) / len(scores), 1)

    progresses = [child.get('finishProgress') for child in children]
    numeric = [float(p) for p in progresses if type(p) in (int, float)]
    if len(numeric) == len(children) and all(p >= 100 for p in numeric):
        progress = 100
    elif any(p > 0 for p in numeric):
        avg = sum(p for p in numeric) / len(children)
        progress = max(1, min(99, int(round(avg))))
    elif any(p == 0 for p in numeric):
        progress = 0
    else:
        progress = None

    return {'scored': scored, 'score': score, 'progress': progress}


def build_unit_names(units):
    names = {}
    for unit in units:
        unit_id = unit.get('unit_id')
        if not unit_id:
            continue
        for root in unit.get('tree', []):
            if isinstance(root, dict) and root.get('nodeId') == unit_id and root.get('role') == 'unit':
                label = str(root.get('name') or root.get('caption') or '').strip()
                if label:
                    names[unit_id] = re.sub(r'\s+', ' ', label)
                break
    return names


def build_record_index(units, score_reasons=None):
    candidates = defaultdict(list)
    container_candidates = defaultdict(list)

    def visit(node, unit_id, parents):
        if not isinstance(node, dict):
            return
        name = ' '.join(str(node.get(k) or '').strip() for k in ('caption', 'name')).strip()
        children = node.get('children')
        if isinstance(children, list) and children:
            if node.get('role') == 'node' and name:
                record = _aggregate_leaf_children(children)
                if record is not None:
                    direct_score = normalize_score(node.get('score'))
                    if direct_score is not None:
                        record['score'] = round(direct_score, 1)
                    key = (unit_id, tuple(_clean(p) for p in parents), _clean(name))
                    if score_reasons is not None and record['score'] is None:
                        score_reasons[key] = ('CHILD_SCORES_MISSING' if record['scored'] is True
                                              else missing_score_field(node))
                    container_candidates[key].append(record)
            for child in children:
                visit(child, unit_id, parents + ([name] if name else []))
        elif node.get('role') not in ('unit', 'section', 'node') and name:
            flag = node.get('scoreTaskFlag')
            score = normalize_score(node.get('score'))
            progress = node.get('finishProgress')
            key = (unit_id, tuple(_clean(p) for p in parents), _clean(name))
            if score_reasons is not None:
                score_reasons[key] = missing_score_field(node)
            candidates[key].append({
                'scored': flag if type(flag) is bool else None,
                'score': round(score, 1) if score is not None else None,
                'progress': int(progress) if type(progress) in (int, float) else None,
            })

    for unit in units:
        unit_id = unit.get('unit_id')
        if not unit_id:
            continue
        for root in unit.get('tree', []):
            if isinstance(root, dict) and root.get('nodeId') == unit_id and root.get('role') == 'unit':
                for child in root.get('children', []):
                    visit(child, unit_id, [])
    merged = {key: records[0] if len(records) == 1 else None
              for key, records in candidates.items()}
    for key, records in container_candidates.items():
        if key not in merged:
            merged[key] = records[0] if len(records) == 1 else None
    return merged


def build_grading_index(units):
    return {key: record['scored']
            for key, record in build_record_index(units).items()
            if record is not None}


def score_text(score):
    return f"{score:g}" if isinstance(score, (int, float)) else ""


def task_scoring(index, unit_id, section, name):
    return index.get((unit_id, _path(section), _clean(name)))


def _task_keys(tasks):
    keys = [(t.get('_unit_id'), _path(t.get('section') or ''), _clean(t.get('l1_title')))
            for t in tasks]
    return keys, Counter(keys)


def missing_score_field(node):
    raw = node.get('score')
    return 'SCORE_MISSING' if raw is None or isinstance(raw, str) and not raw.strip() else 'SCORE_FORMAT'


def task_score_reasons(tasks, index, field_reasons, unit_errors):
    keys, counts = _task_keys(tasks)
    for key in keys:
        unit, _, title = key
        record = index.get(key)
        if unit in unit_errors:
            yield unit_errors[unit]
        elif not unit or not title:
            yield 'RECORD_CONTEXT'
        elif counts[key] != 1 or (key in index and record is None):
            yield 'RECORD_AMBIGUOUS'
        elif record is None:
            yield 'RECORD_NOT_FOUND'
        elif record['score'] is not None:
            yield None
        elif record['scored'] is False:
            yield 'NOT_SCORED'
        else:
            yield field_reasons.get(key, 'SCORE_MISSING')


def assign_task_scoring(tasks, index):
    keys, counts = _task_keys(tasks)
    for task, key in zip(tasks, keys):
        task['is_scored'] = index.get(key) if key[0] and counts[key] == 1 else None


def assign_task_records(tasks, index):
    keys, counts = _task_keys(tasks)
    for task, key in zip(tasks, keys):
        record = index.get(key) if key[0] and counts[key] == 1 else None
        task['is_scored'] = record['scored'] if record else None
        task['score'] = record['score'] if record else None
        task['record_score'] = task['score']
        task['progress'] = record['progress'] if record else None
        if task.get('status') == 'unknown' and isinstance(task['progress'], int):
            status_text = (task.get('status_text') or '').strip()
            is_placeholder = not status_text or bool(
                re.fullmatch(r'已锁定|加载中\.{0,3}|loading\.{0,3}|locked', status_text, re.I)
            )
            if task['progress'] >= 100:
                task['status'] = 'done'
                if is_placeholder:
                    task['status_text'] = '已完成'
            elif task['progress'] > 0:
                task['status'] = 'doing'
                if is_placeholder:
                    task['status_text'] = '进行中'


# 平台学习记录在重做后可能不更新（仍返回首次成绩），答题页面/播放器上看到的分数才是当前成绩。
CONFIRMED_SCORE_SOURCES = ('player', 'page')


def confirm_task_score(task, score, source):
    """记录页面/播放器确认的分数，并记下当时学习记录里的分数，用来判断学习记录之后是否更新过。"""
    task['page_score_record'] = task.get('record_score')
    task['score'] = score
    task['score_source'] = source


def refresh_score_display(task):
    display = task.get('display')
    if not isinstance(display, str):
        return
    display = re.sub(r' · 已有 [0-9.]+ 分$', '', display)
    if type(task.get('score')) in (int, float):
        display += f" · 已有 {score_text(task['score'])} 分"
    task['display'] = display


def keeps_confirmed_score(task, record_score):
    """学习记录自页面确认后没有变化时，保留页面/播放器确认的分数，不被旧记录覆盖。"""
    return (task.get('score_source') in CONFIRMED_SCORE_SOURCES
            and type(task.get('score')) in (int, float)
            and record_score == task.get('page_score_record'))


def grading_text(scored):
    return '计分' if scored is True else '不计分' if scored is False else '计分未知'


def selectable_task(task, exclude_ungraded=False):
    return not (exclude_ungraded and task.get('is_scored') is False)
