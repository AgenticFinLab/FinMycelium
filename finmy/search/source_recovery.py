"""Recover missing originals within the existing model-call window.

Preparation updates the ledger. Navigation is read-only. Only an associated
executed operation spends an attempt. Only located evidence resolves a gap.
"""

from .policy_limits import (
    SOFT_FINALIZATION,
    SOURCE_RECOVERY_CALLS,
    SOURCE_RECOVERY_CASES,
    SOURCE_RECOVERY_READS,
    finalization_reserve,
)
from .sources import SourceStore, canonical_url
from .state import digest


def lead_reviews(state, decisions=None):
    """Derive lead readiness from actual inspection, saved decisions and access state."""
    decisions = {} if decisions is None else decisions
    if not isinstance(decisions, dict) or any(
        not isinstance(v, str) or not v.strip() for v in decisions.values()
    ):
        raise ValueError('source_lead_decisions maps source IDs or seed URLs to concrete reasons')
    seeds = [(url, canonical_url(url)) for url in state.data['task'].get('seed_urls', [])]
    by_url = {entry['url']: sid for sid, entry in state.data['sources'].items()}
    valid = {key for url, canonical in seeds for key in (url, canonical, by_url.get(canonical)) if key}
    if any(key not in valid for key in decisions):
        raise ValueError('source_lead_decisions must identify an explicitly supplied seed URL or its source ID')
    # Retain explicit decisions from older checkpoints too. Inspection and access
    # failure are always recomputed from the current version, never from this log.
    saved = {
        canonical_url(row['url']): row['reason']
        for row in state.data.get('source_lead_review', [])
        if row.get('status') == 'skipped' and row.get('reason')
    }
    saved.update(state.data.get('source_lead_decisions', {}))
    rows = []
    for url, canonical in seeds:
        sid = by_url.get(canonical)
        entry = state.data['sources'].get(sid, {})
        read = any(
            r['version'] == entry.get('version') and r['end'] > r['start'] for r in entry.get('read_ranges', [])
        )
        reason = decisions.get(sid) or decisions.get(url) or decisions.get(canonical) or saved.get(canonical)
        match = SourceStore(state).target_match(sid) if sid else None
        if match == 'mismatch' or (match == 'uncertain' and read):
            # Keep the requested original open, without sending the model to the same body again.
            status = 'unavailable' if match == 'mismatch' else 'unresolved'
            rows.append(
                dict(
                    url=url,
                    source_id=sid,
                    target_match=match,
                    status='skipped' if reason else status,
                    reason=reason
                    or (
                        'Wrong landing page; find another original.'
                        if match == 'mismatch'
                        else 'Document identity unconfirmed; check another link or version.'
                    ),
                )
            )
            continue
        status = 'read' if read else 'skipped' if reason else 'unresolved'
        if status == 'unresolved':
            if entry.get('status') == 'fetch_failed' or (
                entry.get('version') and entry.get('status') not in {'success', 'partial'}
            ):
                status, reason = 'unavailable', 'Source acquisition failed: ' + entry['status']
            elif (
                sid not in state.data['read_sources']
                and len(state.data['read_sources']) >= state.config.max_read_sources
            ):
                reason = 'Not inspected: read-source budget exhausted.'
        rows.append(dict(url=url, source_id=sid, status=status, reason=reason))
    return rows


def record_lead_decisions(state, decisions):
    rows = lead_reviews(state, decisions)  # Validate before changing the saved ledger.
    state.data['source_lead_decisions'] = {
        canonical_url(r['url']): r['reason'] for r in rows if r['status'] in {'read', 'skipped'} and r['reason']
    }
    state.save()


def require_source_leads(state):
    """A voluntary finish must resolve supplied leads through the normal read loop."""
    if state.data.get('finalization_trigger') or state.data['usage']['model'] >= state.config.max_model_calls:
        return None
    pending = [
        r
        for r in lead_reviews(state)
        if r['status'] == 'unresolved'
        and r.get('target_match') != 'uncertain'
        and (
            r['source_id'] in state.data['read_sources']
            or len(state.data['read_sources']) < state.config.max_read_sources
        )
    ]
    if not pending:
        return None
    return dict(
        kind='source_leads_pending',
        operation_deferred=True,
        pending_count=len(pending),
        next_steps=[
            dict(action='read_source', source=r['source_id'] or r['url'], location=dict(block=0, offset=0))
            for r in pending[:3]
        ],
        hint='Explicitly supplied sources remain uninspected. Read these leads, or supply '
        'source_lead_decisions with concrete skip reasons in finish. A saved body is not an inspection.',
    )


def _recovery_names(state, case):
    names = set(case.get('question_aliases', []))
    if case.get('question'):
        names.add(case['question'])
    for check in state.data.get('fact_checks', []):
        aliases = {check['question'], *check.get('replaces', [])}
        if names & aliases:
            names |= aliases
    return names


def _recovery_skipped(state, case):
    if case.get('question') or case['kind'] not in {'unavailable_source', 'unread_seed'}:
        return False
    skipped = {r['url'] for r in lead_reviews(state) if r['status'] == 'skipped'}
    return all(source['url'] in skipped for source in case['failed_sources'])


def _recovery_cached(state, query, *, unread_only=True):
    from .retrieval import cached_candidates

    rows = cached_candidates(
        state,
        dict(question=query, fact_checks=state.data.get('fact_checks', [])),
        unread_only=unread_only,
        max_chars=min(1600, state.config.max_read_chars),
    )
    return [
        dict(
            source_id=r['source_id'],
            version=r['version'],
            ranges=[{k: s[k] for k in ('block', 'start', 'end')} for s in r['spans']],
            status='pending',
        )
        for r in rows
    ]


def _recovery_unread(state, candidate, *, skip_excluded=False):
    from .inspection import excluded_ranges
    from .reading import unread_ranges

    entry = state.data['sources'].get(candidate['source_id'], {})
    if not candidate.get('version') or entry.get('version') != candidate['version']:
        return []
    covered = [r for r in entry.get('read_ranges', []) if r['version'] == candidate['version']]
    if skip_excluded:
        covered += excluded_ranges(state, candidate['source_id'], candidate['version'])
    return [
        dict(block=r['block'], start=a, end=b)
        for r in candidate['ranges']
        for a, b in unread_ranges(r['block'], r['start'], r['end'], covered)
    ]


def _recovery_read(state, candidate):
    entry = state.data['sources'].get(candidate['source_id'], {})
    return bool(
        candidate.get('ranges')
        and candidate.get('version') == entry.get('version')
        and not _recovery_unread(state, candidate)
    )


def _recovery_complete(state, case):
    """A read is an attempt; only located support resolves a factual gap."""
    from .evidence import validate_passage
    from .inspection import excluded_ranges
    from .reading import unread_ranges

    names = _recovery_names(state, case)
    from .scope import coverage

    report = coverage(state)
    obligations = [
        r for r in (report or {}).get('requirements', []) if names & {r['question'], *r['questions']}
    ]
    if obligations:
        return all(r['status'] == 'supported' for r in obligations)
    for check in state.data.get('fact_checks', []):
        if check['status'] != 'supported' or check['question'] not in names or not check.get('evidence'):
            continue
        try:
            for item in check['evidence']:
                ref = validate_passage(state, item)
                if ref['source_id'] not in check['source_ids']:
                    raise ValueError('Recovery support must cite its source')
                kept = [
                    m
                    for m in state.data.get('priority_passages', [])
                    if m['source_id'] == ref['source_id'] and m['version'] == ref['version']
                ]
                # Exclusions can cover a shown container whose useful subrange
                # was retained. Preserve that existing selection precedence.
                excluded = excluded_ranges(state, ref['source_id'], ref['version'])
                if any(
                    start < ref['end'] and end > ref['start']
                    for r in excluded
                    if r['block'] == ref['block']
                    for start, end in unread_ranges(r['block'], r['start'], r['end'], kept)
                ):
                    raise ValueError('Recovery support was excluded')
        except (ValueError, KeyError, IndexError, TypeError, OSError):
            continue
        else:
            return True
    # With no linked question, the obligation is access to the named original.
    # Its own current read can settle that obligation; another candidate cannot.
    if case['kind'] in {'unavailable_source', 'unread_seed'} and not names:
        originals = [state.data['sources'].get(s['source_id'], {}) for s in case['failed_sources']]
        return bool(originals) and all(
            entry.get('status') in {'success', 'partial'}
            and SourceStore(state).target_match(entry['source_id']) == 'matched'
            and any(
                r['version'] == entry.get('version') and r['end'] > r['start']
                for r in entry.get('read_ranges', [])
            )
            for entry in originals
        )
    return False


def _recovery_source_candidate(state, sid, query, *, allow_read=False):
    """Locate current cached originals, or leave acquisition to a normal read."""
    from .inspection import excluded_ranges
    from .metadata import source_metadata
    from .reading import unread_ranges
    from .retrieval import metadata_conflict

    entry = state.data['sources'].get(sid, {})
    if entry and SourceStore(state).can_resume_pdf(sid):
        return dict(source_id=sid, version=entry['version'], ranges=[], status='pending', ocr_pending=True)
    if not entry or entry.get('status') not in {'unread', 'success', 'partial'}:
        return None
    if not entry.get('version'):
        return dict(source_id=sid, version=None, ranges=[], status='pending')
    if SourceStore(state).target_match(sid) == 'mismatch':
        return None
    match = next(
        (c for c in _recovery_cached(state, query, unread_only=not allow_read) if c['source_id'] == sid), None
    )
    if match:
        return match
    # A returned original remains a lead. Read its first unread exact range;
    # neither a shared title nor this cursor asserts document equivalence.
    doc = SourceStore(state).document(sid)
    covered = [] if allow_read else [r for r in entry.get('read_ranges', []) if r['version'] == doc['version']]
    covered += excluded_ranges(state, sid, doc['version'])
    scope = dict(doc.get('metadata', {}).get('evidence_scope', {}))
    metadata = source_metadata(entry, doc)
    if metadata.get('published_at'):
        scope['published_at'] = metadata['published_at']
    for block, row in enumerate(doc['blocks']):
        if metadata_conflict(
            state.data['task'].get('retrieval_constraints', {}),
            dict(scope, **row.get('evidence_scope', {})),
            state.config.publication_start,
            state.config.publication_end,
        ):
            continue
        for start, end in unread_ranges(block, 0, len(row['text']), covered):
            if row['text'][start:end].strip():
                return dict(
                    source_id=sid,
                    version=doc['version'],
                    status='pending',
                    ranges=[dict(block=block, start=start, end=min(end, start + state.config.max_read_chars))],
                )
    return None


def _recovery_current_candidate(state, case, candidate):
    entry = state.data['sources'].get(candidate['source_id'], {})
    if entry and SourceStore(state).target_match(candidate['source_id']) == 'mismatch':
        return None
    if candidate.get('version') != entry.get('version'):
        return _recovery_source_candidate(state, candidate['source_id'], case['query_hint'], allow_read=True)
    if candidate.get('ocr_pending') or (
        case.get('question') and not _recovery_unread(state, candidate, skip_excluded=True)
    ):
        return _recovery_source_candidate(state, candidate['source_id'], case['query_hint'])
    return candidate


def _lead_cases(state, checks, core):
    """Group failed originals under their latest explicitly associated question."""
    cases = []
    for lead in lead_reviews(state):
        if lead['status'] not in {'unavailable', 'unresolved'}:
            continue
        sid = lead['source_id'] or SourceStore(state).register(lead['url'])
        entry = state.data['sources'].get(sid, {})
        previous = [
            a
            for a in state.data.get('actions', [])
            if a.get('action') == 'read_source' and a.get('source') in {sid, lead['url']} and a.get('question')
        ]
        check = next(
            (
                c
                for a in reversed(previous)
                for c in checks
                if a['question'] in {c['question'], *c.get('replaces', [])}
            ),
            None,
        )
        source = dict(source_id=sid, url=lead['url'], title=entry.get('title', ''))
        if lead.get('target_match') == 'mismatch':
            source['title'] = ''  # Never form a replacement query from a generic landing page.
        # Several unavailable URLs for the same missing fact share one allowance.
        existing = next((c for c in cases if check and check['question'] in _recovery_names(state, c)), None)
        if existing:
            existing['failed_sources'].append(source)
            continue
        task = state.data['task']
        query = (
            check['question']
            if check
            else (source['title'] or task.get('target_name') or task['query_text'].partition('\n')[0])[:500]
        )
        kind = 'unavailable_source' if lead['status'] == 'unavailable' else 'unread_seed'
        candidate = (
            None if lead.get('target_match') == 'uncertain' else _recovery_source_candidate(state, sid, query)
        )
        case = dict(
            case_id='source-recovery-' + digest(lead['url'])[:16],
            kind=kind,
            status='pending',
            failed_sources=[source],
            gap=(
                'Find an accessible original for unavailable source: '
                if kind == 'unavailable_source'
                else 'Inspect the unread seed original: '
            )
            + lead['url'],
            query_hint=query,
            candidates=([candidate] if candidate else _recovery_cached(state, query)),
            search_attempts=[],
            read_attempts=[],
        )
        if check:
            case.update(
                question=check['question'], question_aliases=[check['question'], *check.get('replaces', [])]
            )
        cases.append(case)
        if len(cases) >= SOURCE_RECOVERY_CASES and not core:
            break
    return cases


def _add_gap_cases(state, checks, core, cases, untried=()):
    """Reuse lead cases first, then look for outstanding requirements in cache."""
    for check in checks:
        fresh = check['question'] in untried
        if len(cases) >= SOURCE_RECOVERY_CASES and check['question'] not in core and not fresh:
            continue
        if any(check['question'] in _recovery_names(state, c) for c in cases):
            continue
        candidates = _recovery_cached(state, check['question'])
        # Seed originals and previously cited documents also need parse/location
        # work when no keyword match exists in their currently cached prefix.
        if check['question'] in core:
            leads = [r['source_id'] for r in lead_reviews(state) if r['status'] != 'skipped']
            for sid in dict.fromkeys([*check['source_ids'], *leads]):
                candidate = _recovery_source_candidate(state, sid, check['question'])
                if candidate and sid not in {c['source_id'] for c in candidates}:
                    candidates.append(candidate)
        if candidates or check['question'] in core or fresh:
            cases.append(
                dict(
                    case_id='source-recovery-' + digest(check['question'])[:16],
                    kind='core_gap' if check['question'] in core else 'untried_gap' if fresh else 'cached_gap',
                    status='pending',
                    question=check['question'],
                    question_aliases=[check['question'], *check.get('replaces', [])],
                    gap='Inspect cached original for missing fact: ' + check['question'],
                    query_hint=check['question'],
                    candidates=candidates,
                    search_attempts=[],
                    read_attempts=[],
                )
            )


def prepare_source_recovery(state):
    """Create one bounded recovery ledger; resume and new queries never renew it."""
    saved_recovery = state.data.get('source_recovery')
    if (
        saved_recovery
        and state.data['usage']['model'] - saved_recovery['started_call'] >= SOURCE_RECOVERY_CALLS
    ):
        return saved_recovery
    from .scope import coverage, ordered_checks
    from .scope_schedule import schedule

    report = coverage(state)
    plan = schedule(state, report)
    core = {
        q
        for r in (report or {}).get('requirements', [])
        if r['required'] and r['status'] != 'supported'
        for q in [r['question'], *r['questions']]
    }
    checks = [
        c
        for c in ordered_checks(state)
        if c['status'] != 'supported' or core.intersection({c['question'], *c.get('replaces', [])})
    ]
    cases = _lead_cases(state, checks, core)
    untried = set()
    if plan:
        checks = [c for c in checks if plan.owner(c) in plan.eligible]
        untried = {c['question'] for c in checks if plan.owner(c) in plan.untried}
    _add_gap_cases(state, checks, core, cases, untried)
    cases.sort(key=lambda c: not bool(core & _recovery_names(state, c)))
    recovery = saved_recovery or dict(started_call=state.data['usage']['model'], cases=[])
    for case in cases:
        if not any(
            old['case_id'] == case['case_id'] or _recovery_names(state, old) & _recovery_names(state, case)
            for old in recovery['cases']
        ):
            recovery['cases'].append(case)
    state.data['source_recovery'] = recovery
    state.save()
    return recovery


def _next_read(state, case, common):
    """Offer the first admissible original, respecting version and cursor order."""
    for saved in case['candidates']:
        if saved.get('status') == 'failed':
            continue
        candidate = _recovery_current_candidate(state, case, saved)
        if not candidate:
            continue
        sid = candidate['source_id']
        entry = state.data['sources'].get(sid, {})
        if entry.get('status') not in {'unread', 'success', 'partial'} and not candidate.get('ocr_pending'):
            continue
        if (
            sid not in state.data['read_sources']
            and len(state.data['read_sources']) >= state.config.max_read_sources
        ):
            continue
        unread = _recovery_unread(state, candidate, skip_excluded=True)
        if candidate.get('ranges') and not unread:
            continue  # Already inspected/excluded is not resolved, nor a reason to replay it.
        location = (
            dict(block=unread[0]['block'], offset=unread[0]['start']) if unread else dict(block=0, offset=0)
        )
        return dict(
            common,
            remedy='read_source',
            source=sid,
            version=candidate['version'],
            ranges=candidate['ranges'],
            location=location,
            document=dict(url=entry['url'], title=entry.get('title', '')),
            reason=(
                'Resume unfinished OCR from the cached PDF.'
                if candidate.get('ocr_pending')
                else 'Verify document identity and locate the target passage; a read alone does not resolve the question.'
            ),
        )
    return None


def _case_step(state, case):
    """Prefer the first admissible read before suggesting a targeted search."""
    common = dict(case_id=case['case_id'], gap=case['gap'])
    if case.get('question'):
        names = _recovery_names(state, case)
        common['question'] = next(
            (c['question'] for c in state.data.get('fact_checks', []) if c['question'] in names),
            case['question'],
        )
    if len(case['read_attempts']) >= SOURCE_RECOVERY_READS:
        return None
    step = _next_read(state, case, common)
    if step:
        return step
    if (
        case['kind'] in {'unavailable_source', 'core_gap', 'cached_gap', 'unread_seed', 'untried_gap'}
        and not case['search_attempts']
        and state.data['usage']['search'] < state.config.max_search_requests
        and len(state.data['read_sources']) < state.config.max_read_sources
    ):
        return dict(
            common,
            remedy='search',
            query_hint=case['query_hint'],
            failed_sources=case.get('failed_sources', []),
            reason='Form one targeted query for an accessible original using the observed source clues.',
        )
    return None


def recovery_steps(state):
    """Read-only recovery navigation. Merely requesting steps spends no attempt."""
    recovery = state.data.get('source_recovery')
    call = state.data['usage']['model']
    trigger = state.data.get('finalization_trigger')
    if (
        not recovery
        or (trigger and trigger not in SOFT_FINALIZATION)
        or call >= state.config.max_model_calls - finalization_reserve(state.config)
        or call - recovery['started_call'] >= SOURCE_RECOVERY_CALLS
    ):
        return []
    from .scope_schedule import schedule

    plan = schedule(state)
    if plan and not plan.eligible:
        return []
    steps = []
    for case in recovery['cases']:
        if _recovery_skipped(state, case) or _recovery_complete(state, case):
            continue
        step = _case_step(state, case)
        if step and plan:
            if not step.get('question'):
                step['question'] = plan.questions[plan.eligible[0]]
            if plan.owner(step) not in plan.eligible and plan.owner(step) != plan.follow_up:
                continue
            if plan.check(dict(step, action=step['remedy'])):
                continue
        if step is not None:
            steps.append(step)
    return steps


def _record_search(state, case, action, result) -> bool:
    """True when this case consumed the search, ending the attribution scan."""
    if case['search_attempts']:
        return False
    case['search_attempts'].append(
        dict(call=state.data['usage']['model'], query=action.get('query', ''), status='executed')
    )
    returned = result.get('source_ids', [])
    candidates = []
    for found in dict.fromkeys(returned):
        candidate = _recovery_source_candidate(state, found, case['query_hint'])
        if candidate:
            candidates.append(candidate)
        if len(candidates) >= SOURCE_RECOVERY_READS:
            break
    case['candidates'] = candidates
    case['status'] = 'pending' if candidates else 'failed'
    case['failure'] = 'Alternative search returned no readable original.' if not candidates else ''
    return True


def _matches_read(action, result, targets, had_targets, spans):
    # A query on the same source can be unrelated to the proposed range.
    at = action.get('location') or {}
    located = not had_targets or any(
        at.get('block') == r['block'] and r['start'] <= at.get('offset', 0) < r['end'] for r in targets
    )
    overlap = any(
        s['block'] == r['block'] and s['start'] < r['end'] and s['end'] > r['start']
        for s in spans
        for r in targets
    )
    return located or overlap or result.get('kind') == 'source_version_changed'


def _record_read(state, case, sid, action, result, offered) -> bool:
    """A version change or intersecting original can spend the read."""
    matches = [c for c in case['candidates'] if c['source_id'] == sid and c.get('status') != 'failed']
    if not matches or len(case['read_attempts']) >= SOURCE_RECOVERY_READS:
        return False
    candidate = matches[0]
    had_targets = bool(candidate.get('ranges'))
    if candidate.get('version') != state.data['sources'][sid].get('version'):
        replacement = _recovery_current_candidate(state, case, candidate)
        if replacement:
            candidate.update(replacement)
        case['status'] = 'pending'
    spans = result.get('spans', [])
    targets = list(candidate.get('ranges', []))
    for step in offered:
        if (step['case_id'] == case['case_id'] and step.get('source') == sid
                and step['version'] == candidate.get('version')):
            targets.extend(step['ranges'])
    if not _matches_read(action, result, targets, had_targets, spans):
        return False
    case['read_attempts'].append(
        dict(
            call=state.data['usage']['model'],
            source_id=sid,
            version=result.get('version'),
            status=result.get('kind') or result.get('status') or 'deferred',
        )
    )
    if result.get('kind') == 'source_version_changed':
        replacement = _recovery_source_candidate(state, sid, case['query_hint'])
        candidate.update(replacement or dict(status='failed'))
    elif result.get('operation_deferred') or result.get('status') not in {'success', 'partial'}:
        candidate['status'] = 'failed'
        case['failure'] = 'Original acquisition or reading failed: ' + str(
            result.get('status') or result.get('kind') or 'deferred'
        )
    else:
        if candidate.get('version') != result.get('version') and spans:
            # A read from offset zero can expand a partial document and
            # immediately return its new original, without a deferred
            # source_version_changed response. Locate targets anew;
            # old coordinates never certify coverage of the new version.
            replacement = _recovery_source_candidate(state, sid, case['query_hint'], allow_read=True)
            if replacement:
                candidate.update(replacement)
        if _recovery_read(state, candidate):
            case['status'] = 'completed' if _recovery_complete(state, case) else 'inspected'
        elif not spans:
            candidate['status'] = 'failed'
            case['failure'] = 'Reading returned no usable original text.'
    if case.get('status') != 'completed' and len(case['read_attempts']) >= SOURCE_RECOVERY_READS:
        case['status'] = 'failed'
        case['failure'] = 'Original reading allowance exhausted without resolving source recovery.'
    return True


def record_source_recovery(state, action, result, *, offered=()):
    """Record only an executed, associated recovery action, never a suggested step."""
    recovery = state.data.get('source_recovery')
    if not recovery or action.get('action') not in {'search', 'read_source'}:
        return
    if result.get('operation_deferred') and result.get('kind') != 'source_version_changed':
        return  # Evidence review and policy rejection did not execute a tool.
    from .attempt_ledger import source_id

    kind = action['action']
    sid = result.get('source_id') or source_id(state, action)
    for case in recovery['cases']:
        if _recovery_skipped(state, case):
            continue
        associated = action.get('gap') == case['gap'] or action.get('question') in _recovery_names(state, case)
        if not associated:
            continue
        if kind == 'search':
            consumed = _record_search(state, case, action, result)
        else:
            consumed = _record_read(state, case, sid, action, result, offered)
        if consumed:
            state.save()
            break


def source_recovery_gaps(state):
    """Inspected candidates and exhausted attempts remain unresolved gaps."""
    recovery = state.data.get('source_recovery', {})
    gaps = []
    for case in recovery.get('cases', []):
        if _recovery_skipped(state, case) or _recovery_complete(state, case):
            continue
        exhausted = state.data['usage']['model'] - recovery['started_call'] >= SOURCE_RECOVERY_CALLS
        detail = case.get('failure') or (
            'Recovery decision window exhausted without resolving source recovery.'
            if exhausted
            else 'Recovery ended without resolving source recovery.'
        )
        label = case.get('question') or case['failed_sources'][0]['url']
        gaps.append('Source recovery ' + label + ': ' + detail)
    return gaps
