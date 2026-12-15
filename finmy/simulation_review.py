"""Offline comparison of proposed decisions. Never authorizes dispatch or training."""
from collections import defaultdict
from itertools import combinations

from finmy.research_targets import OBSERVATIONS, goal_routes


def _requirements(goal):
    if 'simulation_required' in goal:
        return goal['simulation_required']
    required = {'information', 'alternatives', 'constraints', 'action', *goal['required']}
    return [field for field in OBSERVATIONS if field in required]


def _case(event, target, required):
    observation = target['observation']
    links = target.get('observation_sources', {})
    factors = target.get('factors', {})
    gaps = []
    for field in required:
        if observation[field] is None:
            gaps.append('missing:' + field)
        elif not links.get(field):
            gaps.append('unlinked:' + field)
        elif field == 'constraints' and 'binding' not in factors:
            gaps.append('unclassified:constraints')
    if 'comparison' not in target:
        gaps.append('missing:comparison')
    return dict(event_id=event, target_id=target['id'], situation_id=target['situation_id'],
                behavior_type=target['behavior_type'], gaps=gaps, factors=factors,
                comparison=target.get('comparison'))


def _contrasts(cases):
    # Two descriptions of a choice must never become two independent decisions.
    # Reject contradictory coding rather than selecting whichever row came first.
    codes = defaultdict(set)
    for case in cases:
        c = case['comparison']
        if c:
            codes[case['situation_id']].add((case['behavior_type'], c['episode'], c['role'],
                                             c['setting'], c['choice']))
    ready = {}
    for case in cases:
        sid = case['situation_id']
        if len(codes.get(sid, ())) > 1:
            case['gaps'].append('conflict:comparison')
        if not case['gaps']:
            ready[sid] = case
    pairs = []
    for left, right in combinations(sorted(ready), 2):
        a, b = ready[left], ready[right]
        x, y = a['comparison'], b['comparison']
        if (a['behavior_type'] != b['behavior_type'] or x['role'] != y['role']
                or x['episode'] == y['episode']):
            continue
        same_setting = x['setting'] == y['setting']
        same_choice = x['choice'] == y['choice']
        if same_setting != same_choice:
            pairs.append(dict(left=left, right=right,
                              kind='different_choice' if same_setting else 'different_setting',
                              cross_event=a['event_id'] != b['event_id']))
    return ready, pairs


def assess_goal(goal, records):
    """One assessment per person and purpose, based on whole targets only."""
    required = _requirements(goal)
    cases, pending = [], set()
    for event, record in records.items():
        if not record.get('simulation_goals'):
            continue
        for target, route in zip(record['research_targets'], goal_routes(record, goal['id'])):
            if route['route'] == 'candidate':
                cases.append(_case(event, target, required))
            elif route['route'] == 'verify':
                pending.add(target['situation_id'])
    candidates = {row['situation_id'] for row in cases}
    ready, pairs = _contrasts(cases)
    episodes = {row['comparison']['episode'] for row in ready.values()}
    if not cases:
        status = 'verify_only' if pending else 'no_match'
    elif not ready:
        status = 'evidence_gap'
    elif len(episodes) < 2:
        status = 'single_episode'
    elif not pairs:
        status = 'no_contrast'
    else:
        status = 'contrast_for_review'
    return dict(goal_id=goal['id'], status=status, required=required,
                candidate_situations=sorted(candidates), verify_situations=sorted(pending - candidates),
                screened_situations=sorted(ready), episodes=sorted(episodes), pairs=pairs, cases=cases)


def uncovered_behaviors(goals, records):
    """Surface potential new uses without manufacturing a goal or relabeling a target."""
    covered = {kind for g in goals for kind in g['behavior_types']}
    groups = defaultdict(list)
    for event, record in records.items():
        if not record.get('simulation_goals'):
            continue
        for t in record['research_targets']:
            kind = t['behavior_type']
            if kind in covered or t['priority'] == 'background':
                continue
            groups[kind].append(dict(event_id=event, target_id=t['id'], priority=t['priority'],
                                     situation_id=t['situation_id'], behavior=t['behavior'],
                                     action_sources=t.get('observation_sources', {}).get('action', [])))
    return dict(sorted(groups.items()))
