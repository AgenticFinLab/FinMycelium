"""Review a single person research target before creating a catalog task."""

import json

import streamlit as st

from finmy.search.control import task_path


OBSERVATIONS = {'information': '当时信息', 'alternatives': '可选项', 'constraints': '约束',
                'action': '实际行动', 'rationale': '本人陈述的理由'}
PRIORITIES = {'priority': '优先核实', 'verify': '定向查证', 'background': '仅作背景'}
ROUTES = {'candidate': '研究候选', 'verify': '待补证', 'other': '另题保留', 'background': '仅作背景'}


def _fields(keys):
    return '、'.join(OBSERVATIONS[k] for k in keys)


SCREEN = {'no_match': '未发现该用途的目标', 'verify_only': '仅有待查情境',
          'evidence_gap': '候选仍缺证据或比较说明', 'single_episode': '仅一个独立过程',
          'no_contrast': '未找到同类选择的有效对照', 'contrast_for_review': '有对照待人工核实'}
FACTORS = {'binding': '适用约束', 'uncertainty': '信息不确定性', 'cost': '行动代价', 'preference': '主观偏好'}


def _gap(key):
    kind, field = key.split(':')
    if field == 'comparison':
        return '比较标记冲突' if kind == 'conflict' else '缺比较说明'
    return {'missing': '缺', 'unlinked': '无来源定位·', 'unclassified': '未核对适用性·'}[kind] + OBSERVATIONS[field]


def _show_simulation(coverage):
    result = coverage['simulation']
    st.caption(f"模拟证据初筛 · {SCREEN[result['status']]} · 情境 {len(result['screened_situations'])}"
               f" · 独立过程 {len(result['episodes'])} · 对照 {len(result['pairs'])}")
    with st.expander('核查模拟条件与用途外行为'):
        st.caption('逐项核对 · ' + _fields(result['required']) + '。初筛不改变研究派发，不批准训练。')
        for row in result['cases']:
            state = '、'.join(_gap(k) for k in row['gaps']) or '符合初筛条件'
            st.text(f"{row['event_id']} / {row['target_id']} · {row['situation_id']} · {state}")
            if row['comparison']:
                st.text(row['comparison']['basis'])
            for kind, entries in row['factors'].items():
                if kind == 'binding':
                    st.text(f"适用约束 · {entries['actor']} · {entries['period']} · {entries['effect']}")
                else:
                    for item in entries:
                        st.text(f"{FACTORS[kind]} · {item['detail']} 〔{'、'.join(item['source_ids'])}〕")
        for pair in result['pairs']:
            kind = '相似条件下选择不同' if pair['kind'] == 'different_choice' else '不同条件下选择相同'
            st.text(f"{kind} · {pair['left']} / {pair['right']}")
        for kind, rows in coverage['uncovered_behaviors'].items():
            st.caption(f'用途外行为 · {kind} · {len(rows)} 项')
            for row in rows:
                st.text(f"{row['event_id']} / {row['target_id']} · {PRIORITIES[row['priority']]} · {row['behavior']}")


def _show_coverage(catalog, goal_id):
    from finmy.dataset import DatasetCatalog

    coverage = DatasetCatalog(catalog['root']).goal_coverage(catalog['person_id'], goal_id, simulation=True)
    candidates = len(coverage['candidate_situations'])
    st.caption(f"本人物的独立情境 · 研究候选 {candidates} · 仅待补证 {len(coverage['verify_situations'])}"
               f" · 尚未评估用途的事件 {len(coverage['unassessed_events'])}")
    if candidates < 2:
        st.caption('可比的候选情境不足两个，跨情境模拟仍待验证。')
    _show_simulation(coverage)
    rows = [{'情境': r['situation_id'], '事件': r['event_id'], '目标': r['target_id'], '去向': ROUTES[r['route']]}
            for r in coverage['routes'] if r['route'] in ('candidate', 'verify')]
    if rows:
        with st.expander('对照同一用途下的行为目标'):
            st.caption('同一情境只计一次。已有研究候选的情境不再计入仅待补证。')
            st.table(rows)


def choose_target(catalog, key):
    from finmy.dataset import goal_routes, select_target

    goal_id, routes = None, {}
    if catalog.get('simulation_goals'):
        goals = {g['id']: g for g in catalog['simulation_goals']}
        covered = {kind for g in goals.values() for kind in g['behavior_types']}
        unmatched = [f"{t['id']}（{t['behavior_type']}）" for t in catalog['research_targets']
                     if t['priority'] != 'background' and t['behavior_type'] not in covered]
        if unmatched:
            st.caption(f"本事件尚无用途覆盖的行为 · {'、'.join(unmatched)}。可在研究计划中另拟用途后重新预览。")
        labels = {k: f"{k} · {g['choice']}" for k, g in goals.items()}
        labels['general'] = '通用事件研究'
        goal_id = st.selectbox('本次模拟用途', list(labels), format_func=labels.get, index=None,
                               placeholder='选择一种模拟用途或通用事件研究', key=key+'-goal')
        if goal_id is None:
            return None
        if goal_id == 'general':
            st.info('通用事件研究不绑定模拟用途、个人目标或专属线索。')
            return select_target(catalog, 'general')
        goal = goals[goal_id]
        st.text(f"选择单位 · {goal['unit']}\n需核对 · {_fields(goal['required'])}")
        _show_coverage(catalog, goal_id)
        routes = {r['target_id']: r for r in goal_routes(catalog, goal_id)}
        key += '-for-' + goal_id
    else:
        st.caption('本计划尚未评估模拟用途，沿用个人行为目标。')

    options = {}
    for target in catalog['research_targets']:
        title = f"{target['id']} · {target['behavior']} · {target['period']}"
        if target['priority'] == 'background':
            st.caption(f"仅作背景，暂不派发 · {title} · {target['limits']}")
            continue
        priority = PRIORITIES[target['priority']]
        if goal_id:
            route = routes[target['id']]
            if route['route'] == 'other':
                st.caption(f"另题保留 · {priority} · {title} · 行为类型 {target['behavior_type']}")
                continue
            priority = f"{ROUTES[route['route']]} · 证据评级 {priority}"
            if route['missing']:
                priority += ' · 缺少' + _fields(route['missing'])
        options[target['id']] = f'{priority} · {title}'
    if not goal_id:
        options['general'] = '通用事件研究'
    if not options:
        st.info('本事件在当前用途下没有可派发的行为目标。可切换用途或选择通用事件研究。')
        return None
    selected = st.selectbox('本次研究目标', list(options), format_func=options.get, index=None,
                            placeholder='选择一项个人行为' if goal_id else '选择一项个人行为或通用事件研究', key=key)
    if selected is None:
        return None
    if selected == 'general':
        st.info('通用事件研究不绑定个人行为，也不采用候选目标的必答题和专属线索。')
    return select_target(catalog, selected, goal_id)


def _question_text(questions):
    lines = []
    for item in questions:
        if isinstance(item, str):
            lines.append(item)
        else:
            source = item.get('target') or {}
            url = source.get('url', '')
            page = f" · p. {source['page']}" if source.get('page') else ''
            lines.append(item['question'] + (f" · {url}{page}" if url else ''))
    return '\n'.join(lines)


def _observation_text(target, key):
    value = target['observation'][key]
    if value is None:
        return '未知'
    sources = target.get('observation_sources', {}).get(key)
    return f"{value} 〔{'、'.join(sources) if sources else '未逐项标注来源'}〕"


def _goal_rows(catalog):
    goal = catalog.get('simulation_goal', {})
    route = catalog.get('simulation_route', {})
    target = catalog.get('research_target', {})
    return {'模拟用途': f"{goal['id']} · {goal['choice']}" if goal else '未绑定',
            '选择单位': goal.get('unit', ''), '适用类型': '、'.join(goal.get('behavior_types', [])),
            '行为类型': target.get('behavior_type', ''), '情境': target.get('situation_id', ''),
            '证据评级': PRIORITIES.get(target.get('priority'), ''), '本次去向': ROUTES.get(route.get('route'), ''),
            '需核对': _fields(goal.get('required', [])), '本用途缺失项': _fields(route.get('missing', [])) or '无',
            **{label: _observation_text(target, k) if goal else '' for k, label in OBSERVATIONS.items()}}


def show_target(task):
    target = task['catalog'].get('research_target')
    if not target:
        return
    if task['catalog'].get('simulation_goal'):
        st.markdown('**模拟用途与可观察信息**')
        st.text('\n'.join(f'{k} · {v}' for k, v in _goal_rows(task['catalog']).items()))
        gaps = [k for k in ('alternatives', 'constraints') if target['observation'][k] is None]
        if gaps:
            st.caption(f"决策细节待查 · {_fields(gaps)}。请回查当时的记录，避免从结果倒推。")
        st.caption('候选和待补证都需回查原件。未知项保持未知，不直接生成训练标签。')
    st.markdown('**个人行为目标**')
    st.text(f"{target['id']} · {target['behavior']} · 计划时期 {target['period']}")
    st.text(f"当时情境 · {target['context']}\n行为归属与待核实项 · {target['attribution']}\n证据上限 · {target['limits']}")
    for row in target['evidence']:
        st.caption(f"已读 · {row['source_id']} · {row['locator']} · {row['support']}")
    for row in target.get('leads', []):
        st.caption(f"待查 · {row['source_id']} · {row['purpose']}")
    with st.expander('核对本目标的来源索引'):
        for source in task['catalog']['source_leads']:
            st.text(source['record'])
    st.markdown('**本次必答题**')
    st.text(_question_text(task['core_questions']))
    st.caption('确认只确定研究问题。证据可能指向其他人，或仍不足以确定归属。')


def _scope_rows(task):
    scope = task['research_scope']
    catalog = task['catalog']
    target = catalog.get('research_target', {})
    return {**_goal_rows(catalog), '目标': catalog.get('target_id', '未评估'), '行为': target.get('behavior', ''),
            '计划时期': target.get('period', ''), '证据上限': target.get('limits', ''),
            '当时情境': target.get('context', ''),
            '归属与待核实项': target.get('attribution', ''),
            '已读证据': '\n'.join(f"{r['source_id']} · {r['locator']} · {r['support']}"
                                  for r in target.get('evidence', [])),
            '待查线索': '\n'.join(f"{r['source_id']} · {r['purpose']}" for r in target.get('leads', [])),
            '原件': '\n'.join(r['url'] for r in catalog.get('source_leads', []) if isinstance(r, dict) and 'url' in r),
            '必答题': _question_text(task.get('core_questions', [])),
            '研究时期': scope['period'], '纳入': scope['include'], '排除': scope['exclude']}


def show_changes(root, previous_task, preview):
    # Read just the saved task, without loading the full source package.
    try:
        path = task_path(root, previous_task) / 'runs/initial/run.json'
        previous = json.loads(path.read_text(encoding='utf-8'))['task']
        old = _scope_rows(previous)
    except (OSError, ValueError, KeyError, TypeError):
        st.warning('无法读取上次研究范围，请按本次预览重新核对。')
        return
    changes = [{'字段': k, '上次': old[k], '本次': v} for k, v in _scope_rows(preview).items() if old[k] != v]
    if changes:
        st.warning('研究目标或范围与最近一次检索不同，请重新确认。')
        st.table(changes)
