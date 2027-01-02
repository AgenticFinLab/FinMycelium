"""Validate updates to the research fact ledger and retain independently selected originals."""

from .state import digest


def _normalize_check_annotations(check):
    """Accept misplaced passage annotations as defaults for explicit evidence."""
    if not isinstance(check, dict):
        return check
    check = dict(check)
    fields = ('fact_ids', 'claim_id', 'evidence_role', 'independence_key')
    defaults = {k: check[k] for k in fields if k in check}
    if defaults:
        from .coverage import annotation

        annotation(defaults)  # Invalid annotation values still require correction.
        for key in defaults:
            check.pop(key)
        if isinstance(check.get('evidence'), list):
            # Per-passage values are more specific than check-level defaults.
            check['evidence'] = [
                dict(defaults, **ref) if isinstance(ref, dict) else ref for ref in check['evidence']
            ]
    return check


def _validate_fields(check):
    if isinstance(check, dict):
        unknown = set(check) - {
            'question',
            'status',
            'source_ids',
            'detail',
            'evidence',
            'citation_status',
            'replaces',
        }
        if unknown:
            raise ValueError('Unknown fact check fields: ' + ', '.join(sorted(map(str, unknown))))
    if (
        not isinstance(check, dict)
        or not {'question', 'status', 'source_ids', 'detail'} <= set(check)
        or check['status'] not in {'supported', 'planned', 'missing', 'conflicting'}
        or not isinstance(check['question'], str)
        or not check['question'].strip()
        or not isinstance(check['detail'], str)
        or not check['detail'].strip()
        or not isinstance(check['source_ids'], list)
    ):
        raise ValueError('Each fact check needs question, status, inspected source_ids, detail')
    evidence = check.get('evidence', [])
    if not isinstance(evidence, list) or any(not isinstance(ref, dict) for ref in evidence):
        raise ValueError('Fact-check evidence must be a list of original passage locations')


def _validate_replacements(state, check, previous, updated):
    replaces = check.get('replaces', [])
    if (
        not isinstance(replaces, list)
        or any(not isinstance(q, str) or not q.strip() for q in replaces)
        or check['question'] in replaces
    ):
        raise ValueError('replaces must name other saved questions being merged into this check')
    if any(
        q not in previous and q not in previous.get(check['question'], {}).get('replaces', []) for q in replaces
    ):
        raise ValueError('replaces must refer to a saved question')
    if any(q in updated for q in replaces):
        raise ValueError('Do not replace a question that is also updated in this action')
    if replaces and state.data.get('scope_contract'):
        from .scope import required_questions

        inherited = {check['question'], *replaces}
        for name in (check['question'], *replaces):
            inherited.update(previous.get(name, {}).get('replaces', []))
        if len(required_questions(state.data['scope_contract']) & inherited) > 1:
            raise ValueError(
                'Assess each core question separately; cite the same original twice if it supports both.'
            )


def _validate_check(state, check, previous, updated):
    """Validate one update and its rename dependencies before changing the ledger."""
    _validate_fields(check)
    _validate_replacements(state, check, previous, updated)
    for sid in check['source_ids']:
        entry = state.data['sources'].get(sid, {}) if isinstance(sid, str) else {}
        if not any(
            r['version'] == entry.get('version') and r['end'] > r['start'] for r in entry.get('read_ranges', [])
        ):
            raise ValueError('Fact checks must cite inspected source IDs')
    if check['status'] == 'supported' and not check['source_ids']:
        raise ValueError('A supported fact requires an inspected source')


def _review_updates(state, checks, previous):
    """Validate individual proposals, reserving aliases only for accepted updates."""
    accepted, rejected, selections = [], [], []
    if not isinstance(checks, list):
        rejected.append(dict(index=None, reason='fact_checks must be a list'))
    else:
        updated = {c['question'] for c in checks if isinstance(c, dict) and isinstance(c.get('question'), str)}
        owners = {old: q for q, row in previous.items() for old in row.get('replaces', [])}
        names = dict(previous)
        for index, check in enumerate(checks):
            try:
                check = _normalize_check_annotations(check)
                # Selecting an inspected original does not depend on whether its
                # question/status/rename can be committed to the fact ledger.
                if isinstance(check, dict):
                    selections.append(check)
                _validate_check(state, check, names, updated)
                # Only valid updates can claim an alias. A retry by its owner is safe.
                question = check['question']
                replaces = check.get('replaces', [])
                if question in owners and owners[question] not in replaces:
                    raise ValueError('This question was replaced. Update its current question instead.')
                if any(old in owners and owners[old] != question for old in replaces):
                    raise ValueError('A saved question cannot be replaced by two different questions')
                # Include transitive aliases in later scope checks. Renaming back
                # to an older name makes that name canonical again.
                inherited = names.get(question, {}).get('replaces', []) + replaces
                inherited += [q for old in replaces for q in previous.get(old, {}).get('replaces', [])]
                if inherited:
                    aliases = list(dict.fromkeys(q for q in inherited if q != question))
                    check['replaces'] = aliases
                    names[question] = check
                    owners.pop(question, None)
                    owners.update(dict.fromkeys(aliases, question))
                accepted.append(check)
            except (ValueError, TypeError, KeyError) as exc:
                rejected.append(
                    dict(
                        index=index,
                        question=check.get('question') if isinstance(check, dict) else None,
                        reason=str(exc),
                    )
                )
    return accepted, rejected, selections


def _bind_evidence(state, previous, check, mark_support):
    """Preserve omitted support only for the same question and ordered source IDs."""
    if mark_support and 'evidence' not in check:
        prior = previous.get(check['question'], {})
        check['evidence'] = (
            prior.get('evidence', []) if prior.get('source_ids') == check['source_ids'] else []
        )
    if 'evidence' in check:
        check['evidence'] = [
            dict(ref, version=ref.get('version') or state.data['sources'][ref['source_id']].get('version'))
            if isinstance(ref, dict)
            and isinstance(ref.get('source_id'), str)
            and ref['source_id'] in state.data['sources']
            else ref
            for ref in check['evidence']
        ]


def _merge_updates(state, previous, accepted, mark_support):
    merged = dict(previous)
    for check in accepted:
        check = dict(check)
        check.pop('citation_status', None)  # Delivery status is computed, never model supplied.
        for question in check.get('replaces', []):
            merged.pop(question, None)
        _bind_evidence(state, previous, check, mark_support)
        merged[check['question']] = check
    state.data['fact_checks'] = list(merged.values())


def _support_mark(state, question, ref):
    """Derive mark defaults without rewriting the fact or its explicit metadata."""
    ref = dict(ref)
    sid = ref.get('source_id')
    if isinstance(sid, str) and sid in state.data['sources']:
        ref.setdefault('version', state.data['sources'][sid].get('version'))
    if isinstance(question, str) and question.strip():
        if 'fact_id' not in ref:
            ref.setdefault(
                'fact_ids', [question if len(question) <= 120 else 'question:' + digest(question)]
            )
        ref.setdefault('reason', question)
    return ref


def _retain_support(state, selections):
    # Explicitly selected useful originals survive even if the question is
    # still planned, missing or conflicting. Saving text does not promote a fact.
    # The existing location/version/inspection validator remains authoritative.
    from .evidence import record_passages
    from .reading import unread_ranges

    marks = state.data.get('priority_passages', [])
    refs = []
    for check in state.data['fact_checks'] + selections:
        evidence = check.get('evidence', [])
        if not isinstance(evidence, list):
            continue
        question = check.get('question')
        for ref in evidence:
            if not isinstance(ref, dict):
                continue
            ref = _support_mark(state, question, ref)
            sid = ref.get('source_id')
            if not all(type(ref.get(k)) is int for k in ('block', 'start', 'end')) or any(
                unread_ranges(
                    ref['block'],
                    ref['start'],
                    ref['end'],
                    [m for m in marks if m['source_id'] == sid and m['version'] == ref.get('version')],
                )
            ):
                if ref not in refs:
                    refs.append(ref)
    if refs:
        state.data['evidence_feedback']['support_passages'] = record_passages(state, refs)


def record_checks(state, checks, *, mark_support=False):
    """Keep valid fact updates even when a different update is malformed."""
    previous = {c['question']: c for c in state.data.get('fact_checks', [])}
    accepted, rejected, selections = _review_updates(state, checks, previous)
    report = dict(accepted=len(accepted), rejected=rejected)
    state.data.setdefault('evidence_feedback', {})['fact_checks'] = report
    if checks:
        state.trace(dict(action='fact_checks', **report))
    _merge_updates(state, previous, accepted, mark_support)
    if mark_support:
        _retain_support(state, selections)
    return state.data['fact_checks']
