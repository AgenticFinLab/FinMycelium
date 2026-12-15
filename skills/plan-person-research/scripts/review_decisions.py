"""Inspect gaps in a person plan before handoff. No services, registration, or writes."""
import argparse
import json
from pathlib import Path
import re
import sys

# Like export_sources.py, this runs before the user has an events.csv.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from finmy.dataset import section, table_rows
from finmy.simulation_review import assess_goal, uncovered_behaviors
from finmy.research_targets import OBSERVATIONS, goal_routes, read_goals, read_targets


def read_plan(path):
    text = path.read_text(encoding='utf-8-sig')
    header = section(text, 2, r'1\.\s*person and research scope')
    people = [r[1] for r in table_rows(header) if len(r) > 1 and r[0] == 'person_id']
    if len(people) != 1 or not people[0]:
        raise ValueError('Expected one person_id in section 1')
    person = people[0]
    goals = read_goals(person, text, header)
    sources = list(table_rows(section(text, 2, r'6\.\s*Source index')))
    master = list(table_rows(section(text, 2, r'3\.\s*event master table')))
    if not master or master[0][0] != 'event_id':
        raise ValueError('Expected the event master table in section 3')
    events = [r[0] for r in master[1:]]
    if len(events) != len(set(events)) or any(not e for e in events):
        raise ValueError('Empty or duplicate event_id in section 3')
    body = section(text, 2, r'4\.\s*event research descriptions')
    headings = re.findall(r'^###[ \t]+(\S+?)[ \t]*[·—:][ \t]*.+$', body, re.M)
    if sorted(events) != sorted(headings):
        raise ValueError('Check the event IDs in sections 3 and 4 for missing or duplicate entries')
    records = {}
    for event in events:
        desc = section(body, 3, re.escape(event) + r'\s*[·—:]\s*.+')
        _, records[event] = read_targets(event, desc, section(desc, 4, 'Further research'), sources, goals)
    return person, goals, records


def _targets(records):
    return {(event, t['id']): t for event, record in records.items()
            for t in record.get('research_targets', [])}


def _compare(person, records, baseline):
    previous, _, old = read_plan(baseline)
    if previous != person:
        raise ValueError('The baseline and current plan must refer to the same person_id')
    before, after = _targets(old), _targets(records)
    lost, changed = [], []
    for key in sorted(before.keys() & after.keys()):
        earlier = before[key].get('observation', {})
        current = after[key].get('observation', {})
        missing = [f for f in OBSERVATIONS if earlier.get(f) and not current.get(f)]
        if missing:
            lost.append(dict(event_id=key[0], target_id=key[1], fields=missing))
        if (before[key]['behavior'] != after[key]['behavior']
                or earlier.get('action') != current.get('action')):
            changed.append(dict(event_id=key[0], target_id=key[1],
                                previous=before[key]['behavior'], current=after[key]['behavior'],
                                previous_action=earlier.get('action'), current_action=current.get('action')))
    return dict(missing_events=sorted(old.keys() - records.keys()),
                added_events=sorted(records.keys() - old.keys()),
                missing_targets=[dict(event_id=e, target_id=t, behavior=before[e, t]['behavior'])
                                 for e, t in sorted(before.keys() - after.keys())],
                observations_to_recheck=lost, changed_choices=changed,
                # Old event prose can contain valuable actions without a target ID.
                compare_manually=sorted(e for e in old.keys() & records.keys()
                                        if not old[e].get('research_targets')))


def _counts(items):
    return {field: sum(field not in t['unknown'] for t in items) for field in OBSERVATIONS}


def review(plan, baseline=None, *, simulation=False):
    person, goals, records = read_plan(plan)
    items, unassessed = [], []
    for event, record in records.items():
        if 'simulation_goals' not in record:
            unassessed.append(event)
            continue
        routes = {g['id']: goal_routes(record, g['id']) for g in goals}
        for i, target in enumerate(record['research_targets']):
            obs = target['observation']
            unknown = [k for k in OBSERVATIONS if obs[k] is None]
            refs = target.get('observation_sources', {})
            # One link must point to evidence read for THIS target. Do not fill a
            # missing field from a second target that happens to share its ID.
            unlinked = [k for k in OBSERVATIONS if k not in unknown and k not in refs]
            fits = {g: rows[i]['route'] for g, rows in routes.items()
                    if rows[i]['route'] in ('candidate', 'verify')}
            if target['priority'] == 'background':
                status = 'background'
            elif 'candidate' in fits.values():
                status = 'candidate'
            else:
                status = 'verify' if fits else 'unmatched'
            items.append(dict(event_id=event, target_id=target['id'], behavior=target['behavior'],
                              behavior_type=target['behavior_type'], situation_id=target['situation_id'],
                              priority=target['priority'], status=status, routes=fits,
                              unknown=unknown, unlinked=unlinked, observation_sources=refs,
                              supplemental_goals=sorted(target.get('questions_by_goal', {}))))

    coverage = []
    for goal in goals:
        gid = goal['id']
        proposed = [t for t in items if t['routes'].get(gid) == 'candidate']
        candidates = {t['situation_id'] for t in proposed}
        pending = {t['situation_id'] for t in items if t['routes'].get(gid) == 'verify'}
        required = set(goal['required'])
        # This is a separate, stricter diagnostic, not a new dispatch threshold.
        comparison = required | {'information', 'action', 'alternatives', 'constraints'}
        filled = {t['situation_id'] for t in proposed if comparison.isdisjoint(t['unknown'])}
        linked = {t['situation_id'] for t in proposed
                  if comparison.issubset(t['observation_sources'])}
        coverage.append(dict(goal_id=gid, candidate_situations=sorted(candidates),
                             verify_situations=sorted(pending - candidates),
                             candidate_events=sorted({t['event_id'] for t in proposed}),
                             filled_comparison_situations=sorted(filled),
                             linked_comparison_situations=sorted(linked),
                             candidate_observations=_counts(proposed)))
    eligible = [t for t in items if t['status'] == 'candidate']
    report = dict(person_id=person, events=len(records), unassessed_events=unassessed,
                  assessed_targets=len(items), candidates=len(eligible),
                  candidate_observations=_counts(eligible),
                  candidate_missing_both=sum({'alternatives', 'constraints'}.issubset(t['unknown'])
                                             for t in eligible),
                  unmatched=[dict(event_id=t['event_id'], target_id=t['target_id'],
                                  behavior_type=t['behavior_type'], priority=t['priority'])
                             for t in items if t['status'] == 'unmatched'],
                  goals=coverage, targets=items)
    if simulation:
        report['simulation'] = [assess_goal(g, records) for g in goals]
        report['uncovered_behaviors'] = uncovered_behaviors(goals, records)
    if baseline:
        report['baseline'] = _compare(person, records, baseline)
    return report


def show(report):
    print(f"{report['person_id']} | {report['events']} events | {report['assessed_targets']} assessed targets")
    print(f"{report['candidates']} distinct candidate targets | missing both alternatives and constraints: "
          f"{report['candidate_missing_both']}")
    print('Candidate observations:', report['candidate_observations'])
    print('Goal | candidate situations | events with candidates | verify only | fields filled | fields linked')
    for g in report['goals']:
        print(g['goal_id'], *(len(g[k]) for k in ('candidate_situations', 'candidate_events',
                                                'verify_situations', 'filled_comparison_situations',
                                                'linked_comparison_situations')), sep=' | ')
    print('Count a situation once if one candidate records information, action, alternatives, constraints '
          'and goal requirements. Linked means that same candidate cites each field. '
          'Inspect timing, actor and comparability manually.')
    if report['unassessed_events']:
        print('Unassessed events:', ', '.join(report['unassessed_events']))
    for t in report['targets']:
        if t['status'] == 'background':
            continue
        print(f"{t['event_id']}/{t['target_id']} {t['status']} ({t['priority']}, {t['behavior_type']})",
              'unknown:', ','.join(t['unknown']) or '-', 'unlinked:', ','.join(t['unlinked']) or '-')
    for key, values in report.get('baseline', {}).items():
        if values:
            print(key, json.dumps(values, ensure_ascii=False))


    if 'simulation' in report:
        print('Simulation review by purpose. No training approval is implied.')
        for goal in report['simulation']:
            print(goal['goal_id'], goal['status'], 'required:', ','.join(goal['required']),
                  'screened situations:', len(goal['screened_situations']), 'episodes:', len(goal['episodes']))
            for row in goal['cases']:
                print(' ', row['event_id'], row['target_id'], row['situation_id'],
                      ', '.join(row['gaps']) or 'screened', 'factors:', ','.join(row['factors']) or '-')
            for pair in goal['pairs']:
                print(' ', pair['kind'], pair['left'], pair['right'])
        for kind, rows in report['uncovered_behaviors'].items():
            print('Outside current goals:', kind)
            for row in rows:
                print(' ', row['event_id'], row['target_id'], row['priority'], row['behavior'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('--baseline-plan', type=Path, help='Compare stable IDs and surface lost observations')
    parser.add_argument('--json', action='store_true', help='Write the full review to stdout')
    parser.add_argument('--simulation', action='store_true',
                        help='Check comparable decisions and uncovered behaviors without changing research routes')
    args = parser.parse_args()
    try:
        report = review(args.plan, args.baseline_plan, simulation=args.simulation)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        show(report)


if __name__ == '__main__':
    main()
