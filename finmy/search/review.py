"""Located finish checks over saved originals, independent of domain."""

from .fact_ledger import (
    _normalize_check_annotations as _normalize_check_annotations,
    _validate_check as _validate_check,
    record_checks as record_checks,
)

# Older clients and saved evaluation workflows import these names from review.
from .question_plan import (
    question_attempts as question_attempts,
    research_steps as research_steps,
)
from .source_recovery import (
    SOURCE_RECOVERY_CALLS as SOURCE_RECOVERY_CALLS,
    SOURCE_RECOVERY_CASES as SOURCE_RECOVERY_CASES,
    SOURCE_RECOVERY_READS as SOURCE_RECOVERY_READS,
    _recovery_cached as _recovery_cached,
    _recovery_complete as _recovery_complete,
    _recovery_current_candidate as _recovery_current_candidate,
    _recovery_names as _recovery_names,
    _recovery_read as _recovery_read,
    _recovery_skipped as _recovery_skipped,
    _recovery_source_candidate as _recovery_source_candidate,
    _recovery_unread as _recovery_unread,
    lead_reviews as lead_reviews,
    prepare_source_recovery as prepare_source_recovery,
    record_lead_decisions as record_lead_decisions,
    record_source_recovery as record_source_recovery,
    recovery_steps as recovery_steps,
    require_source_leads as require_source_leads,
    source_recovery_gaps as source_recovery_gaps,
)
from .sources import SourceStore, canonical_url as canonical_url
from .state import digest as digest


def selection_ranges(state, entry):
    if 'ranges' in entry:
        return entry['ranges']
    if all(k in entry for k in ('block', 'start', 'end')):
        return [{k: entry[k] for k in ('block', 'start', 'end')}]
    doc = SourceStore(state).document(entry['source_id'], entry['version'])
    return [dict(block=b, start=0, end=len(doc['blocks'][b]['text'])) for b in entry['blocks']]


def delivery_steps(state, issues):
    """Route known missing citations by location; do not reopen general search."""
    from .evidence import UninspectedPassage, validate_passage
    from .reading import unread_ranges

    steps = []
    for issue in issues:
        if not issue['evidence']:
            steps.append(
                dict(
                    question=issue['question'],
                    remedy='correct_citation',
                    reason='Supply the supporting original location or retain the gap.',
                )
            )
        for ref in issue['evidence']:
            step = dict(question=issue['question'], evidence=ref)
            try:
                mark = validate_passage(state, ref)
            except UninspectedPassage as exc:
                step.update(
                    remedy='read_source',
                    reason=str(exc),
                    source=ref['source_id'],
                    location=dict(block=ref['block'], offset=ref['start']),
                )
            except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
                step.update(remedy='correct_citation', reason=str(exc))
            else:
                marks = [
                    m
                    for m in state.data.get('priority_passages', [])
                    if m['source_id'] == mark['source_id'] and m['version'] == mark['version']
                ]
                marked = not any(unread_ranges(mark['block'], mark['start'], mark['end'], marks))
                step.update(
                    remedy='revise_selection' if marked else 'mark_passage',
                    reason='Support was marked but omitted; inspect exclusions, duplicates and the material limit.'
                    if marked
                    else 'Support is already inspected; mark this location without reading it again.',
                )
            steps.append(step)
    return steps


def saved_gap_evidence(state, questions, *, max_chars, selected=None):
    """Return whole saved ranges relevant to gap wording, within the existing allowance."""
    import json
    import re

    from .budget import rank_blocks
    from .reading import unread_ranges

    store, documents, passages, seen = SourceStore(state), {}, [], set()
    delivered = {e['source_id']: e for e in selected} if selected is not None else None
    for mark in state.data.get('priority_passages', []):
        sid, version = mark['source_id'], mark['version']
        if state.data['sources'][sid].get('version') != version:
            continue
        if delivered is not None:
            entry = delivered.get(sid)
            if (
                not entry
                or entry['version'] != version
                or any(unread_ranges(mark['block'], mark['start'], mark['end'], selection_ranges(state, entry)))
            ):
                continue
        key = (sid, version)
        if key not in documents:
            documents[key] = store.document(sid, version)
        text = documents[key]['blocks'][mark['block']]['text'][mark['start'] : mark['end']]
        if not text or text in seen:
            continue
        seen.add(text)
        passages.append(
            dict(
                source_id=sid,
                version=version,
                block=mark['block'],
                start=mark['start'],
                end=mark['end'],
                text=text,
            )
        )
    # A known quantity in one clause must not drown out the missing fact in another.
    queries = [part for question in questions for part in re.split(r'[;；]|\.\s+', question) if part.strip()]
    ranked = rank_blocks({'blocks': list(range(len(passages)))}, {'blocks': passages}, queries)
    queues = [[i for i, score in row['ranking'] if score > 0] for row in ranked]
    order = dict.fromkeys(
        i
        for rank in range(max(map(len, queues), default=0))
        for queue in queues
        for i in queue[rank : rank + 1]
    )
    result = []
    for i in order:
        trial = result + [passages[i]]
        if len(json.dumps(trial, ensure_ascii=False)) + 32 <= max_chars:
            result = trial  # Never truncate a saved sentence to fit the review.
    return result


def review_before_finish(state, issues, *, gaps=(), selected=None):
    """Repair citations or compare free-form gaps with saved support once."""
    if state.data.get('finalization_trigger') or state.data['usage']['model'] >= state.config.max_model_calls:
        return None
    if not issues:
        if state.data.get('finish_gap_review') is not None:
            return None
        checks = state.data.get('fact_checks', [])
        names = {q for c in checks for q in [c['question'], *c.get('replaces', [])]}
        notes = [
            g
            for g in gaps
            if not g.startswith(('Core scope: ', 'Secondary question: '))
            and not any(g == q or g.startswith(q + ':') for q in names)
        ]
        # A named dispute is filtered out of free-form gaps above. Give it the
        # same single review opportunity, independent of classification backlog.
        scoped = state.data.get('scope_contract', {}).get('version') == 2
        disputes = [c['question'] for c in checks if scoped and c['status'] == 'conflicting']
        if not disputes and (
            not notes or not saved_gap_evidence(state, notes, max_chars=3200, selected=selected)
        ):
            return None
        feedback = dict(
            kind='finish_gap_review',
            operation_deferred=True,
            gaps=disputes + notes,
            hint='Compare these proposed gaps with saved_gap_evidence. Preserve facts and '
            'announced quantities already present; distinguish missing confirmation of '
            'completion. Correct fact_checks and gaps together. '
            'Do not search or reread solely to restate saved evidence.',
        )
        if scoped:
            feedback['hint'] += (
                ' Compare the named person’s own words with third-party descriptions. Check who acted, '
                'who decided, whose amounts are reported and in what order. Pursue a specific lead only '
                'if it can resolve a material dispute and research is allowed. Otherwise retain the '
                'conflict in fact_checks and finish with the limitation.'
            )
        state.data['finish_gap_review'] = state.data['feedback'] = feedback
        state.save()
        state.trace(dict(action='finish_gap_review', **feedback))
        return feedback
    if state.data.get('finish_delivery_review') is not None:
        return None
    feedback = dict(
        kind='finish_delivery_review',
        operation_deferred=True,
        delivery_issues=list(issues),
        next_steps=delivery_steps(state, issues),
        hint='Repair these exact citations or retain their gaps. No general candidate rescan is needed.',
    )
    state.data['finish_delivery_review'] = state.data['feedback'] = feedback
    state.save()
    state.trace(dict(action='finish_delivery_review', **feedback))
    return feedback


def delivered_checks(checks, selected, *, state=None):
    """Validate located citations against delivered intervals, without a model."""
    from .reading import unread_ranges

    delivered = {e['source_id']: e for e in selected}
    result, issues = [], []
    for original in checks:
        check = dict(original)
        if check['status'] != 'supported':
            result.append(check)
            continue
        refs = check.get('evidence')
        missing_refs = []
        if refs is None:
            # Older callers cite only sources. Preserve that contract and label its
            # limited resolution instead of inventing supporting coordinates.
            valid = all(sid in delivered for sid in check['source_ids'])
            check['citation_status'] = 'source_only'
        else:
            valid = bool(refs)
            for ref in refs:
                entry = (
                    delivered.get(ref['source_id'], {})
                    if isinstance(ref, dict) and isinstance(ref.get('source_id'), str)
                    else {}
                )
                if not entry or ref['source_id'] not in check['source_ids']:
                    missing_refs.append(ref)
                    continue
                b, a, z = (ref.get(k) for k in ('block', 'start', 'end'))
                ranges = selection_ranges(state, entry) if state is not None else entry.get('ranges', [])
                if not (
                    ref.get('version', entry['version']) == entry['version']
                    and all(type(v) is int for v in (b, a, z))
                    and 0 <= a < z
                    and not any(unread_ranges(b, a, z, ranges))
                ):
                    missing_refs.append(ref)
                elif state is not None and 'passage_id' in ref:
                    from .inspection import passage_id_covers

                    if not passage_id_covers(
                        state, ref['passage_id'], ref['source_id'], entry['version'], b, a, z
                    ):
                        missing_refs.append(ref)
            valid = valid and not missing_refs
            check['citation_status'] = 'delivered' if valid else 'not_delivered'
        if not valid:
            issues.append(
                dict(
                    question=check['question'],
                    source_ids=check['source_ids'],
                    evidence=missing_refs,
                    reason='Supporting original was not delivered',
                )
            )
            check.update(
                status='missing',
                detail='Supporting original was not delivered.',
                citation_status='not_delivered',
            )
        result.append(check)
    return result, issues


def delivered_person_evidence(person, checks, issues, *, derive=False):
    """Build a linked personal assessment from the same delivered fact checks."""
    if not person:
        return person
    result = dict(person)
    if derive:
        aliases = {q: c['question'] for c in checks for q in c.get('replaces', [])}
        result['questions'] = list(dict.fromkeys(aliases.get(q, q) for q in person.get('questions', [])))
        person = result
    if 'questions' in person:
        by_question = {c['question']: c for c in checks}
        linked = [by_question.get(q, dict(question=q, status='missing')) for q in person['questions']]
        supported = [c['detail'] for c in linked if c['status'] == 'supported']
        missing = [c['question'] for c in linked if c['status'] != 'supported']
        result['detail'] = ' '.join(supported)
        if derive:
            result['status'] = (
                'supported'
                if linked and not missing
                else ('unattempted' if person['status'] == 'unattempted' and not linked else 'limited')
            )
        if missing or not linked:
            result.update(
                status='unattempted' if person['status'] == 'unattempted' and not linked else 'limited',
                detail=(
                    result['detail']
                    + ' Unresolved personal evidence: '
                    + '; '.join(missing or ['No fact checks were linked.'])
                ).strip(),
            )
    elif issues:
        # Old checkpoints have no links. Do not carry their unchecked narrative
        # forward when a cited original has just failed delivery validation.
        result.update(
            status='limited',
            detail='Personal assessment requires review against delivered originals. '
            + 'Unresolved: '
            + '; '.join(i['question'] for i in issues),
        )
    return result


def check_gaps(checks, notes=()):
    """Derive factual gaps once; retain acquisition and other operational notes."""
    names = {q for c in checks for q in [c['question'], *c.get('replaces', [])]}
    gaps = [g for g in notes if not any(g == q or g.startswith(q + ':') for q in names)]
    gaps += [
        c['question'] + ': ' + c['status'] + '; ' + c['detail'] for c in checks if c['status'] != 'supported'
    ]
    return list(dict.fromkeys(gaps))


def finish_review(state, action):
    rows = lead_reviews(state, action.get('source_lead_decisions'))
    state.data['source_lead_review'] = rows
    gaps = list(action['gaps']) + source_recovery_gaps(state)
    if state.data.get('person_evidence', {}).get('status') == 'unattempted':
        gaps.append('Requested personal participation: unattempted.')
        if action['reason'] == 'supported':
            action['reason'] = 'low_gain'
    for row in rows:
        if row['status'] != 'read':
            gaps.append(
                'Source lead ' + row['url'] + ': ' + (row['reason'] or 'not inspected; no skip reason supplied')
            )
    checks = state.data.get('fact_checks', [])
    action['fact_checks'] = checks
    rejected = state.data.get('evidence_feedback', {}).get('fact_checks', {}).get('rejected', [])
    for row in rejected:
        gaps.append(
            'Fact update rejected: ' + str(row.get('question') or row.get('index')) + ': ' + row['reason']
        )
    if rejected and action['reason'] == 'supported':
        action['reason'] = 'low_gain'
    if action['reason'] == 'supported' and (
        any(r['status'] in {'unresolved', 'unavailable'} for r in rows)
        or any(c['status'] != 'supported' for c in checks)
    ):
        action['reason'] = 'low_gain'
    action['gaps'] = check_gaps(checks, gaps)
