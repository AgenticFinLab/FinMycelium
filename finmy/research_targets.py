"""Person-level simulation goals and event-local behavior proposals."""
from copy import deepcopy
import json
import re
from urllib.parse import urlsplit

from finmy.search.state import digest, now


VERSION = 'person-targets-v1'
GOAL_VERSION = 'person-targets-v2'
OBSERVATIONS = ('information', 'alternatives', 'constraints', 'action', 'rationale')
_MARKER = re.compile(r'^[ \t]*(?:(?:`+|~+)[ \t]*)?person-targets\b[^\r\n]*', re.M | re.I)
_BLOCK = re.compile(r'^[ \t]*```(person-targets-v[12])[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*\r?$', re.M | re.S)
_GOAL_MARKER = re.compile(r'^[ \t]*(?:(?:`+|~+)[ \t]*)?person-goals\b', re.M | re.I)
_GOAL_BLOCK = re.compile(r'^[ \t]*```person-goals-v1[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*\r?$', re.M | re.S)


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'重复字段 {key}')
        obj[key] = value
    return obj


def _fields(obj, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError('需要 JSON 对象')
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f'缺少字段 {sorted(missing)}，未知字段 {sorted(extra)}')


def _text(obj, key, *, blank=False):
    value = obj[key]
    if not isinstance(value, str) or (not blank and not value.strip()):
        raise ValueError(f'{key} 需要有效文本')
    if re.search(r'https?://', value, re.I):
        raise ValueError(f'{key} 中请使用第 6 节的来源 ID，仅 target.url 可指定原件链接')
    return value.strip()


def _slug(value, field):
    if not isinstance(value, str) or value == 'general' or not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', value):
        raise ValueError(f'{field} 无效或保留')


def _check_goal(goal):
    _fields(goal, ('id', 'choice', 'unit', 'behavior_types', 'required'), ('simulation_required',))
    _slug(goal['id'], 'goal id')
    for field in ('choice', 'unit'):
        _text(goal, field)
    for field in ('behavior_types', 'required'):
        values = goal[field]
        if not isinstance(values, list) or not values:
            raise ValueError(f'{field} 需要非空列表')
        for value in values:
            _slug(value, field)
        if len(set(values)) != len(values):
            raise ValueError(f'{field} 不能重复')
    if 'action' not in goal['required'] or set(goal['required']) - set(OBSERVATIONS):
        raise ValueError('required 应包含 action 且只能引用 observation 的字段')
    if 'simulation_required' in goal:
        fields = goal['simulation_required']
        minimum = {'information', 'alternatives', 'action', *goal['required']}
        if (not isinstance(fields, list) or any(k not in OBSERVATIONS for k in fields)
                or len(set(fields)) != len(fields) or not minimum.issubset(fields)):
            raise ValueError('simulation_required 需覆盖研究要求、当时信息、备选和行动，字段不得重复')


def read_goals(person_id, plan, header):
    """Purpose is a person-level research choice, never inferred from an event title."""
    markers = _GOAL_MARKER.findall(plan)
    if not markers:
        return []
    block = _GOAL_BLOCK.search(header)
    if len(markers) != 1 or not block:
        raise ValueError('person-goals-v1 只能在研究计划第 1 节出现一次')
    try:
        obj = json.loads(block[1], object_pairs_hook=_unique)
        _fields(obj, ('person_id', 'goals'))
        if obj['person_id'] != person_id:
            raise ValueError('person_id 不匹配')
        goals = obj['goals']
        if not isinstance(goals, list) or not goals:
            raise ValueError('goals 需要非空列表')
        for goal in goals:
            _check_goal(goal)
        if len({g['id'] for g in goals}) != len(goals):
            raise ValueError('模拟用途 ID 重复')
    except ValueError as exc:
        raise ValueError(f'{person_id} 的 person-goals-v1 无效，{exc}') from exc
    return goals


def _check_observation(target):
    for field in ('behavior_type', 'situation_id'):
        _slug(target[field], field)
    obs = target['observation']
    _fields(obs, OBSERVATIONS)
    for field in OBSERVATIONS:
        if obs[field] is not None:
            _text(obs, field)


def selected_goal(goals, goal_id):
    goal = next((g for g in goals if g['id'] == goal_id), None)
    if not goal:
        raise ValueError('请明确选择计划中已有的模拟用途 goal_id')
    return goal


def _route(target, goal):
    # Evidence quality is authored independently of fit. A candidate is still
    # a research proposal, never a positive example of the modeled action.
    missing = [field for field in goal['required'] if target['observation'][field] is None]
    if target['priority'] == 'background':
        route = 'background'
    elif target['behavior_type'] not in goal['behavior_types']:
        route = 'other'
    elif target['priority'] == 'verify' or missing:
        route = 'verify'
    else:
        route = 'candidate'
    return dict(target_id=target['id'], behavior_type=target['behavior_type'], route=route, missing=missing)


def goal_routes(selection, goal_id):
    goal = selected_goal(selection.get('simulation_goals', []), goal_id)
    return [_route(t, goal) for t in selection['research_targets']]


def _source(row):
    # As in export_sources.py, keep parentheses inside the indexed original URL.
    link = re.fullmatch(r'\[(?:\\.|[^\]\\])+\]\((?:<([^>\n]+)>|(\S+))\)', row[1])
    url = (link[1] or link[2]) if link else ''
    parsed = urlsplit(url)
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or re.search(r'\s', url)):
        raise ValueError(f'{row[0]} 缺少有效的原件链接')
    return dict(id=row[0], record=' | '.join(row), url=url)


def _check_questions(target, urls):
    questions = target.get('core_questions', [])
    if not isinstance(questions, list) or (not questions and target['priority'] != 'background'):
        raise ValueError('可选目标需要非空 core_questions 列表')
    seen = set()
    for item in questions:
        row = {'question': item} if isinstance(item, str) else item
        _fields(row, ['question'], ['target'])
        key = ' '.join(_text(row, 'question').casefold().split())
        if key in seen:
            raise ValueError('同一目标中存在重复的 core_questions')
        seen.add(key)
        if 'target' in row:
            doc = row['target']
            _fields(doc, ['url'], ['page'])
            if not isinstance(doc['url'], str) or doc['url'] not in urls:
                raise ValueError('target.url 必须来自本目标的 evidence 或 leads 原件')
            if 'page' in doc and (type(doc['page']) is not int or doc['page'] < 1):
                raise ValueError('target.page 必须为正整数')


def _source_ids(target):
    return [row['source_id'] for key in ('evidence', 'leads') for row in target.get(key, [])]


def _check_observation_sources(target):
    """A source reference locates a claim for review. It does not verify the claim."""
    if 'observation_sources' not in target:
        return
    links = target['observation_sources']
    if not isinstance(links, dict) or not links:
        raise ValueError('observation_sources 需要非空的字段到来源 ID 对照表')
    evidence = {row['source_id'] for row in target['evidence']}
    for key, ids in links.items():
        if key not in OBSERVATIONS or target['observation'][key] is None:
            raise ValueError(f'observation_sources 不能为未知字段或空值标注来源 {key}')
        if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in evidence for i in ids)
                or len(ids) != len(set(ids))):
            raise ValueError(f'observation_sources.{key} 需要来自本目标已读 evidence 的不重复来源 ID')


def _check_decision_notes(target):
    """Optional planning annotations. Never upgrade an old free-text constraint."""
    obs = target['observation']
    links = target.get('observation_sources', {})
    if 'factors' in target:
        factors = target['factors']
        kinds = ('uncertainty', 'preference', 'cost')
        _fields(factors, (), ('binding', *kinds))
        if not factors or ('binding' in factors) != (obs['constraints'] is not None):
            raise ValueError('factors.binding 必须与已记录的 constraints 同时出现，其他因素不能替代约束')
        if 'binding' in factors:
            binding = factors['binding']
            _fields(binding, ('actor', 'period', 'effect'))
            for key in ('actor', 'period', 'effect'):
                _text(binding, key)
            if not links.get('constraints'):
                raise ValueError('binding 需要 constraints 的已读来源')
        sources = {e['source_id'] for e in target['evidence']}
        for kind in kinds:
            if kind not in factors:
                continue
            entries = factors[kind]
            if not isinstance(entries, list) or not entries:
                raise ValueError(f'factors.{kind} 需要非空列表')
            for entry in entries:
                _fields(entry, ('detail', 'source_ids'))
                _text(entry, 'detail')
                ids = entry['source_ids']
                if (not isinstance(ids, list) or not ids
                        or any(not isinstance(x, str) or x not in sources for x in ids)
                        or len(set(ids)) != len(ids)):
                    raise ValueError(f'factors.{kind} 只能引用本目标已读来源，不能重复')
    if 'comparison' in target:
        comparison = target['comparison']
        keys = ('episode', 'role', 'setting', 'choice')
        _fields(comparison, (*keys, 'basis'))
        for field in keys:
            _slug(comparison[field], field)
        _text(comparison, 'basis')
        if target['priority'] != 'priority' or not {'information', 'alternatives', 'action'} <= links.keys():
            raise ValueError('comparison 需要具名行为及当时信息、备选和行动的逐字段来源')


def _check_goal_questions(target, goals, urls):
    if 'questions_by_goal' not in target:
        return
    groups = target['questions_by_goal']
    if target['priority'] == 'background' or not isinstance(groups, dict) or not groups:
        raise ValueError('questions_by_goal 仅适用于可查证目标，需要非空对象')
    eligible = {g['id'] for g in goals if target['behavior_type'] in g['behavior_types']}
    for gid, extra in groups.items():
        if gid not in eligible or not isinstance(extra, list) or not extra:
            raise ValueError(f'questions_by_goal.{gid} 需要匹配的模拟用途和非空附加题列表')
        # Each list is an extension of the shared questions. Distinct goals may
        # share a probe, but a single confirmed ledger must not repeat one.
        _check_questions(dict(target, core_questions=target['core_questions'] + extra), urls)


def _validate(targets, rows, version, goals):
    if not isinstance(targets, list) or not targets:
        raise ValueError('targets 必须是非空列表')
    index = {}
    for row in rows:
        if len(row) > 1 and re.fullmatch(r'SRC-?\d+', row[0]):
            if row[0] in index:
                raise ValueError(f'来源 ID 重复 {row[0]}')
            index[row[0]] = row
    sources = {}
    ids = set()
    for target in targets:
        labels = ('id', 'behavior', 'period', 'context', 'attribution', 'limits', 'priority')
        additional = ('behavior_type', 'situation_id', 'observation') if version == GOAL_VERSION else ()
        optional = ('core_questions', 'leads', 'include', 'exclude')
        if additional:
            optional += ('observation_sources', 'questions_by_goal', 'factors', 'comparison')
        _fields(target, (*labels, 'evidence', *additional), optional)
        if additional:
            _check_observation(target)
        for label in (*labels, 'include', 'exclude'):
            if label in target:
                _text(target, label, blank=label == 'exclude')
        tid = target['id']
        _slug(tid, '目标 ID')
        if tid in ids:
            raise ValueError(f'目标 ID 重复 {tid}')
        ids.add(tid)
        if target['priority'] not in ('priority', 'verify', 'background'):
            raise ValueError(f'{tid} 的 priority 无效')
        for kind, fields in [('evidence', ('source_id', 'locator', 'support')), ('leads', ('source_id', 'purpose'))]:
            entries = target.get(kind, [])
            if not isinstance(entries, list) or (kind == 'evidence' and not entries):
                raise ValueError(f'{tid} 的 {kind} 列表无效')
            for entry in entries:
                _fields(entry, fields)
                for field in fields:
                    _text(entry, field)
                sid = entry['source_id']
                if sid not in index:
                    raise ValueError(f'{tid} 引用了第 6 节中不存在的来源 {sid}')
                sources[sid] = _source(index[sid])
        urls = {sources[sid]['url'] for sid in _source_ids(target)}
        _check_questions(target, urls)
        if additional:
            _check_observation_sources(target)
            _check_decision_notes(target)
            _check_goal_questions(target, goals, urls)
    return sources


def read_targets(event_id, description, questions, rows, goals=()):
    """Return shared prose and preview-only fields. Never infer a target from prose."""
    markers = _MARKER.findall(description)
    if not markers:
        return questions, {}
    block = _BLOCK.search(questions)
    if len(markers) != 1 or not block:
        raise ValueError(f'{event_id} 的 Further research 仅允许一个完整的 {VERSION} 或 {GOAL_VERSION} 块')
    version = block[1]
    try:
        if version == GOAL_VERSION and not goals:
            raise ValueError('第 1 节缺少 person-goals-v1，不能按 person-targets-v1 派发')
        data = json.loads(block[2], object_pairs_hook=_unique)
        _fields(data, ('event_id', 'targets'))
        if data['event_id'] != event_id:
            raise ValueError('event_id 与所属事件不一致')
        sources = _validate(data['targets'], rows, version, goals)
    except ValueError as exc:
        raise ValueError(f'{event_id} 的 {version} 无效，{exc}') from exc
    shared = (questions[:block.start()] + questions[block.end():]).strip()
    fields = dict(research_targets=data['targets'], target_sources=sources)
    if version == GOAL_VERSION:
        fields['simulation_goals'] = goals
    return shared, fields


def select_target(selection, target_id, goal_id=None):
    """Bind a fresh preview to one target, or to explicit general event research."""
    record = deepcopy(selection)
    if record.get('target_id'):
        if target_id != record['target_id'] or goal_id != record.get('goal_id'):
            raise ValueError('切换目标或用途前请重新读取研究计划')
        return record
    if goal_id is not None and (not record.get('simulation_goals') or target_id == 'general'):
        raise ValueError('通用研究或未评估用途的计划不能绑定模拟用途')
    if 'research_targets' not in record:
        if target_id not in (None, 'general'):
            raise ValueError('旧计划未评估个人目标')
        return record
    if not target_id:
        raise ValueError('请明确选择个人目标或通用事件研究 general')
    record['target_id'] = target_id
    if target_id != 'general':
        target = next((t for t in record['research_targets'] if t['id'] == target_id), None)
        if target is None or target['priority'] == 'background':
            raise ValueError('目标不存在或仅作背景，不能按此目标派发')
        if record.get('simulation_goals'):
            goal = selected_goal(record['simulation_goals'], goal_id)
            route = _route(target, goal)
            if route['route'] == 'other':
                raise ValueError('目标与模拟用途不匹配，请另题保留')
            # Comparison coding belongs to the planning review, never to Search.
            goal = {k: v for k, v in goal.items() if k != 'simulation_required'}
            target = {k: v for k, v in target.items() if k not in ('comparison', 'factors')}
            record.update(goal_id=goal_id, simulation_goal=goal, simulation_route=route)
            # Keep other purposes out of the task and the confirmation digest.
            # The catalog preview retains the unmodified proposal for comparison.
            if 'questions_by_goal' in target:
                target = dict(target)
                extra = target.pop('questions_by_goal').get(goal_id, [])
                target['core_questions'] = target['core_questions'] + extra
        leads = [record['target_sources'][sid] for sid in dict.fromkeys(_source_ids(target))]
        record.update(research_target=target, period=target['period'].strip(),
                      scope_include=target.get('include', target['behavior']).strip(),
                      scope_exclude=target.get('exclude', record['scope_exclude']).strip(),
                      further_research='', source_leads=leads,
                      seed_urls=list(dict.fromkeys(s['url'] for s in leads)))
    record['snapshot_sha256'] = digest({k: v for k, v in record.items() if k not in ('selected_at', 'snapshot_sha256')})
    return record


def target_digest(task):
    """Bind the selected proposal and confirmed boundaries, independent of unrelated plan edits."""
    catalog = task['catalog']
    target = catalog.get('research_target')
    has_goal = any(k in catalog for k in ('goal_id', 'simulation_goal', 'simulation_route'))
    if has_goal != bool(target and 'observation' in target):
        raise ValueError('个人目标缺少匹配的模拟用途，请重新确认')
    if not target:
        if catalog.get('target_id') not in (None, 'general'):
            raise ValueError('缺少已选目标')
        return None
    if (catalog.get('target_id') != target['id'] or target['priority'] == 'background'
            or not task.get('core_questions') or task['core_questions'] != target.get('core_questions')):
        raise ValueError('个人目标与必答题不一致，请重新确认')
    binding = dict(version=VERSION, person=catalog['person_id'], storyline=catalog['storyline_id'],
                   event=catalog['event_id'], target=target, sources=catalog['source_leads'],
                   scope=task['research_scope'])
    if has_goal:
        goal = catalog.get('simulation_goal')
        _check_goal(goal)
        _check_observation(target)
        _check_observation_sources(target)
        if 'questions_by_goal' in target:
            raise ValueError('用途附加题尚未选择，请重新确认')
        route = _route(target, goal)
        if (catalog.get('goal_id') != goal['id'] or route != catalog.get('simulation_route')
                or route['route'] not in ('candidate', 'verify')):
            raise ValueError('模拟用途或选题去向不一致，请重新确认')
        binding.update(version=GOAL_VERSION, goal=goal, route=route)
    return digest(binding)


def confirm_scope(task, *, basis):
    confirmation = dict(time=now(), scope_sha256=digest(task['research_scope']), basis=basis)
    fingerprint = target_digest(task)
    if fingerprint:
        confirmation['target_sha256'] = fingerprint
        task['catalog']['target_sha256'] = fingerprint
    task['scope_confirmation'] = confirmation


def validate_target_confirmation(task):
    fingerprint = target_digest(task)
    if (task['catalog'].get('target_sha256') != fingerprint
            or task.get('scope_confirmation', {}).get('target_sha256') != fingerprint):
        raise ValueError('个人目标确认不一致，请重新确认')
