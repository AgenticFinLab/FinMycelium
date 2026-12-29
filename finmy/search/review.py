"""Located finish checks over saved originals, independent of domain."""
from .sources import SourceStore, canonical_url
from .state import digest


def selection_ranges(state, entry):
    if 'ranges' in entry:
        return entry['ranges']
    if all(k in entry for k in ('block', 'start', 'end')):
        return [{k:entry[k] for k in ('block', 'start', 'end')}]
    doc = SourceStore(state).document(entry['source_id'],entry['version'])
    return [dict(block=b,start=0,end=len(doc['blocks'][b]['text'])) for b in entry['blocks']]


def question_attempts(state, check):
    """Reuse accepted actions, including a question's explicit rename history."""
    names = {check['question'], *check.get('replaces', [])}
    return [a for a in state.data.get('actions', [])
            if a.get('action') in {'search', 'read_source'}
            and (a.get('question') in names or
                 not a.get('question') and (a.get('query') in names or a.get('gap') in names))]


def research_steps(state, checks=None):
    """One question-driven route for ordinary decisions and a proposed finish.

    These are navigation suggestions, never evidence judgments or tool execution.
    Candidate text is presented only by the normal, budgeted decision context.
    """
    from .retrieval import cached_candidates
    from .progress import query_read_feedback
    from .scope import ordered_checks, coverage
    checks = ordered_checks(state, checks)
    report = coverage(state, checks=checks)
    missing = {q for r in (report or {}).get('requirements', []) if r['required'] and r['status'] != 'supported'
               for q in [r['question'], *r['questions']]}
    steps = []
    for check in checks:
        if check['status'] == 'supported' and not missing.intersection({check['question'], *check.get('replaces', [])}):
            continue
        question = check['question']
        attempts = question_attempts(state, check)
        candidates = cached_candidates(state, dict(question=question, fact_checks=checks),
                                       max_chars=min(1600, state.config.max_read_chars))
        candidate = next((c for c in candidates if not query_read_feedback(
            state, c['source_id'], question, question=question)), None)
        if candidate:
            span = candidate['spans'][-1]
            steps.append(dict(question=question,
                remedy='read_source' if candidate['reading_status']=='cached_unread' else 'review_passage',
                source=candidate['source_id'], version=candidate['version'],
                location=dict(block=span['block'], offset=span['start']),
                reason='Check this candidate against the question; cite useful shown support in fact_checks.'))
        elif not any(a['action']=='search' for a in attempts) and (
                state.data['usage']['search'] < state.config.max_search_requests
                and len(state.data['read_sources']) < state.config.max_read_sources):
            steps.append(dict(question=question, remedy='search',
                reason='No usable cached match; this task question has no recorded targeted search.'))
        if len(steps) == 3:
            break
    return steps



SOURCE_RECOVERY_CALLS = 6
SOURCE_RECOVERY_CASES = 3
SOURCE_RECOVERY_READS = 3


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
    rows = cached_candidates(state, dict(question=query, fact_checks=state.data.get('fact_checks', [])),
                             unread_only=unread_only, max_chars=min(1600, state.config.max_read_chars))
    return [dict(source_id=r['source_id'], version=r['version'],
                 ranges=[{k:s[k] for k in ('block', 'start', 'end')} for s in r['spans']],
                 status='pending') for r in rows]


def _recovery_unread(state, candidate, *, skip_excluded=False):
    from .reading import unread_ranges
    from .inspection import excluded_ranges
    entry = state.data['sources'].get(candidate['source_id'], {})
    if not candidate.get('version') or entry.get('version') != candidate['version']:
        return []
    covered = [r for r in entry.get('read_ranges', []) if r['version'] == candidate['version']]
    if skip_excluded:
        covered += excluded_ranges(state, candidate['source_id'], candidate['version'])
    return [dict(block=r['block'], start=a, end=b) for r in candidate['ranges']
            for a,b in unread_ranges(r['block'], r['start'], r['end'], covered)]


def _recovery_read(state, candidate):
    entry = state.data['sources'].get(candidate['source_id'], {})
    return bool(candidate.get('ranges') and candidate.get('version') == entry.get('version')
                and not _recovery_unread(state, candidate))


def _recovery_complete(state, case):
    """A read is an attempt; only located support resolves a factual gap."""
    from .evidence import validate_passage
    from .inspection import excluded_ranges
    from .reading import unread_ranges
    names = _recovery_names(state, case)
    from .scope import coverage
    report = coverage(state)
    obligations = [r for r in (report or {}).get('requirements', []) if names & {r['question'], *r['questions']}]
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
                kept = [m for m in state.data.get('priority_passages', [])
                        if m['source_id'] == ref['source_id'] and m['version'] == ref['version']]
                # Exclusions can cover a shown container whose useful subrange
                # was retained. Preserve that existing selection precedence.
                excluded = excluded_ranges(state, ref['source_id'], ref['version'])
                if any(start < ref['end'] and end > ref['start']
                       for r in excluded if r['block'] == ref['block']
                       for start, end in unread_ranges(r['block'], r['start'], r['end'], kept)):
                    raise ValueError('Recovery support was excluded')
        except (ValueError, KeyError, IndexError, TypeError, OSError):
            continue
        else:
            return True
    # With no linked question, the obligation is access to the named original.
    # Its own current read can settle that obligation; another candidate cannot.
    if case['kind'] in {'unavailable_source', 'unread_seed'} and not names:
        originals = [state.data['sources'].get(s['source_id'], {}) for s in case['failed_sources']]
        return bool(originals) and all(entry.get('status') in {'success', 'partial'}
            and SourceStore(state).target_match(entry['source_id']) == 'matched'
            and any(r['version'] == entry.get('version') and r['end'] > r['start']
                    for r in entry.get('read_ranges', [])) for entry in originals)
    return False


def _recovery_source_candidate(state, sid, query, *, allow_read=False):
    """Locate current cached originals, or leave acquisition to a normal read."""
    from .reading import unread_ranges
    from .inspection import excluded_ranges
    from .metadata import source_metadata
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
    match = next((c for c in _recovery_cached(state, query, unread_only=not allow_read)
                  if c['source_id'] == sid), None)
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
        if metadata_conflict(state.data['task'].get('retrieval_constraints', {}),
                dict(scope, **row.get('evidence_scope', {})),
                state.config.publication_start, state.config.publication_end):
            continue
        for start,end in unread_ranges(block, 0, len(row['text']), covered):
            if row['text'][start:end].strip():
                return dict(source_id=sid, version=doc['version'], status='pending',
                            ranges=[dict(block=block, start=start,
                                         end=min(end, start + state.config.max_read_chars))])
    return None


def _recovery_current_candidate(state, case, candidate):
    entry = state.data['sources'].get(candidate['source_id'], {})
    if entry and SourceStore(state).target_match(candidate['source_id']) == 'mismatch':
        return None
    if candidate.get('version') != entry.get('version'):
        return _recovery_source_candidate(state, candidate['source_id'], case['query_hint'], allow_read=True)
    if candidate.get('ocr_pending') or (case.get('question') and not _recovery_unread(state, candidate, skip_excluded=True)):
        return _recovery_source_candidate(state, candidate['source_id'], case['query_hint'])
    return candidate


def prepare_source_recovery(state):
    """Create one bounded recovery ledger; resume and new queries never renew it."""
    saved_recovery = state.data.get('source_recovery')
    if saved_recovery and state.data['usage']['model'] - saved_recovery['started_call'] >= SOURCE_RECOVERY_CALLS:
        return saved_recovery
    from .scope import ordered_checks, coverage
    report = coverage(state)
    core = {q for r in (report or {}).get('requirements', []) if r['required'] and r['status'] != 'supported'
            for q in [r['question'], *r['questions']]}
    checks = [c for c in ordered_checks(state) if c['status'] != 'supported'
              or core.intersection({c['question'], *c.get('replaces', [])})]
    cases = []
    for lead in lead_reviews(state):
        if lead['status'] not in {'unavailable', 'unresolved'}:
            continue
        sid = lead['source_id'] or SourceStore(state).register(lead['url'])
        entry = state.data['sources'].get(sid, {})
        previous = [a for a in state.data.get('actions', []) if a.get('action') == 'read_source'
                    and a.get('source') in {sid, lead['url']} and a.get('question')]
        check = next((c for a in reversed(previous) for c in checks
                      if a['question'] in {c['question'], *c.get('replaces', [])}), None)
        source = dict(source_id=sid, url=lead['url'], title=entry.get('title', ''))
        if lead.get('target_match') == 'mismatch':
            source['title'] = ''  # Never form a replacement query from a generic landing page.
        # Several unavailable URLs for the same missing fact share one allowance.
        existing = next((c for c in cases if check and check['question'] in _recovery_names(state, c)), None)
        if existing:
            existing['failed_sources'].append(source)
            continue
        task = state.data['task']
        query = check['question'] if check else (source['title'] or task.get('target_name')
                                                or task['query_text'].partition('\n')[0])[:500]
        kind = 'unavailable_source' if lead['status'] == 'unavailable' else 'unread_seed'
        candidate = None if lead.get('target_match') == 'uncertain' else _recovery_source_candidate(state, sid, query)
        case = dict(case_id='source-recovery-' + digest(lead['url'])[:16], kind=kind,
                    status='pending', failed_sources=[source],
                    gap=('Find an accessible original for unavailable source: ' if kind == 'unavailable_source'
                         else 'Inspect the unread seed original: ') + lead['url'],
                    query_hint=query, candidates=([candidate] if candidate else _recovery_cached(state, query)),
                    search_attempts=[], read_attempts=[])
        if check:
            case.update(question=check['question'], question_aliases=[check['question'], *check.get('replaces', [])])
        cases.append(case)
        if len(cases) >= SOURCE_RECOVERY_CASES and not core:
            break
    for check in checks:
        if len(cases) >= SOURCE_RECOVERY_CASES and check['question'] not in core:
            break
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
        if candidates or check['question'] in core:
            cases.append(dict(case_id='source-recovery-' + digest(check['question'])[:16],
                kind='core_gap' if check['question'] in core else 'cached_gap',
                status='pending', question=check['question'],
                question_aliases=[check['question'], *check.get('replaces', [])],
                gap='Inspect cached original for missing fact: ' + check['question'],
                query_hint=check['question'], candidates=candidates, search_attempts=[], read_attempts=[]))
    cases.sort(key=lambda c: not bool(core & _recovery_names(state, c)))
    recovery = saved_recovery or dict(started_call=state.data['usage']['model'], cases=[])
    for case in cases:
        if not any(old['case_id'] == case['case_id'] or
                   _recovery_names(state, old) & _recovery_names(state, case) for old in recovery['cases']):
            recovery['cases'].append(case)
    state.data['source_recovery'] = recovery
    state.save()
    return recovery


def recovery_steps(state):
    """Read-only recovery navigation. Merely requesting steps spends no attempt."""
    from .agent import finalization_reserve
    recovery = state.data.get('source_recovery')
    call = state.data['usage']['model']
    trigger = state.data.get('finalization_trigger')
    if (not recovery or trigger and trigger not in {'substantive_stall', 'research_path_stall', 'no_reading_progress'}
            or call >= state.config.max_model_calls - finalization_reserve(state.config)
            or call - recovery['started_call'] >= SOURCE_RECOVERY_CALLS):
        return []
    steps = []
    for case in recovery['cases']:
        if _recovery_skipped(state, case) or _recovery_complete(state, case):
            continue
        common = dict(case_id=case['case_id'], gap=case['gap'])
        if case.get('question'):
            names = _recovery_names(state, case)
            common['question'] = next((c['question'] for c in state.data.get('fact_checks', [])
                                       if c['question'] in names), case['question'])
        if len(case['read_attempts']) < SOURCE_RECOVERY_READS:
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
                if sid not in state.data['read_sources'] and len(state.data['read_sources']) >= state.config.max_read_sources:
                    continue
                unread = _recovery_unread(state, candidate, skip_excluded=True)
                if candidate.get('ranges') and not unread:
                    continue  # Already inspected/excluded is not resolved, nor a reason to replay it.
                location = dict(block=unread[0]['block'], offset=unread[0]['start']) if unread else dict(block=0, offset=0)
                steps.append(dict(common, remedy='read_source', source=sid, version=candidate['version'],
                                  ranges=candidate['ranges'], location=location,
                                  document=dict(url=entry['url'], title=entry.get('title', '')),
                                  reason=('Resume unfinished OCR from the cached PDF.' if candidate.get('ocr_pending') else
                                    'Verify document identity and locate the target passage; a read alone does not resolve the question.')))
                break
            else:
                if (case['kind'] in {'unavailable_source', 'core_gap', 'cached_gap', 'unread_seed'}
                        and not case['search_attempts']
                        and state.data['usage']['search'] < state.config.max_search_requests
                        and len(state.data['read_sources']) < state.config.max_read_sources):
                    steps.append(dict(common, remedy='search', query_hint=case['query_hint'],
                        failed_sources=case.get('failed_sources', []),
                        reason='Form one targeted query for an accessible original using the observed source clues.'))
    return steps


def record_source_recovery(state, action, result):
    """Record only an executed, associated recovery action, never a suggested step."""
    recovery = state.data.get('source_recovery')
    if not recovery or action.get('action') not in {'search', 'read_source'}:
        return
    if result.get('operation_deferred') and result.get('kind') != 'source_version_changed':
        return  # Evidence review and policy rejection did not execute a tool.
    from .research_direction import source_id
    kind = action['action']
    sid = result.get('source_id') or source_id(state, action)
    for case in recovery['cases']:
        if _recovery_skipped(state, case):
            continue
        associated = (action.get('gap') == case['gap'] or
                      action.get('question') in _recovery_names(state, case))
        if not associated:
            continue
        if kind == 'search':
            if case['search_attempts']:
                continue
            case['search_attempts'].append(dict(call=state.data['usage']['model'], query=action.get('query', ''),
                status='executed'))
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
        else:
            matches = [c for c in case['candidates'] if c['source_id'] == sid and c.get('status') != 'failed']
            if not matches or len(case['read_attempts']) >= SOURCE_RECOVERY_READS:
                continue
            candidate = matches[0]
            had_targets = bool(candidate.get('ranges'))
            if candidate.get('version') != state.data['sources'][sid].get('version'):
                replacement = _recovery_current_candidate(state, case, candidate)
                if replacement:
                    candidate.update(replacement)
                case['status'] = 'pending'
            # A query on the same source can be unrelated to the proposed range.
            spans = result.get('spans', [])
            at = action.get('location') or {}
            targets = candidate.get('ranges', [])
            located = (not had_targets or any(at.get('block') == r['block'] and
                       r['start'] <= at.get('offset', -1) < r['end'] for r in targets))
            # A subsequent offered cursor may advance within the same immutable
            # document. Its returned original, not a repeated query, is the receipt.
            advanced = any(at.get('block') == s['block'] and
                           s['start'] <= at.get('offset', -1) < s['end'] for s in spans)
            overlap = any(s['block'] == r['block'] and s['start'] < r['end'] and s['end'] > r['start']
                          for s in spans for r in targets)
            if not (located or advanced or overlap or result.get('kind') == 'source_version_changed'):
                continue
            case['read_attempts'].append(dict(call=state.data['usage']['model'], source_id=sid,
                version=result.get('version'), status=result.get('kind') or result.get('status') or 'deferred'))
            if result.get('kind') == 'source_version_changed':
                replacement = _recovery_source_candidate(state, sid, case['query_hint'])
                candidate.update(replacement or dict(status='failed'))
            elif result.get('operation_deferred') or result.get('status') not in {'success', 'partial'}:
                candidate['status'] = 'failed'
                case['failure'] = 'Original acquisition or reading failed: ' + str(result.get('status') or result.get('kind') or 'deferred')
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
        detail = case.get('failure') or ('Recovery decision window exhausted without resolving source recovery.'
                                        if exhausted else 'Recovery ended without resolving source recovery.')
        label = case.get('question') or case['failed_sources'][0]['url']
        gaps.append('Source recovery '+label+': '+detail)
    return gaps


def delivery_steps(state, issues):
    """Route known missing citations by location; do not reopen general search."""
    from .evidence import validate_passage, UninspectedPassage
    from .reading import unread_ranges
    steps = []
    for issue in issues:
        if not issue['evidence']:
            steps.append(dict(question=issue['question'],remedy='correct_citation',
                              reason='Supply the supporting original location or retain the gap.'))
        for ref in issue['evidence']:
            step = dict(question=issue['question'],evidence=ref)
            try:
                mark = validate_passage(state,ref)
            except UninspectedPassage as exc:
                step.update(remedy='read_source',reason=str(exc),source=ref['source_id'],
                            location=dict(block=ref['block'],offset=ref['start']))
            except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:
                step.update(remedy='correct_citation',reason=str(exc))
            else:
                marks = [m for m in state.data.get('priority_passages',[]) if
                         m['source_id']==mark['source_id'] and m['version']==mark['version']]
                marked = not any(unread_ranges(mark['block'],mark['start'],mark['end'],marks))
                step.update(remedy='revise_selection' if marked else 'mark_passage',
                            reason='Support was marked but omitted; inspect exclusions, duplicates and the material limit.'
                            if marked else 'Support is already inspected; mark this location without reading it again.')
            steps.append(step)
    return steps


def saved_gap_evidence(state, questions, *, max_chars, selected=None):
    """Return whole saved ranges relevant to gap wording, within the existing allowance."""
    import json
    import re
    from .budget import rank_blocks
    from .reading import unread_ranges
    store, documents, passages, seen = SourceStore(state), {}, [], set()
    delivered = {e['source_id']:e for e in selected} if selected is not None else None
    for mark in state.data.get('priority_passages', []):
        sid, version = mark['source_id'], mark['version']
        if state.data['sources'][sid].get('version') != version:
            continue
        if delivered is not None:
            entry = delivered.get(sid)
            if (not entry or entry['version'] != version or any(unread_ranges(
                    mark['block'], mark['start'], mark['end'], selection_ranges(state, entry)))):
                continue
        key = (sid, version)
        if key not in documents:
            documents[key] = store.document(sid, version)
        text = documents[key]['blocks'][mark['block']]['text'][mark['start']:mark['end']]
        if not text or text in seen:
            continue
        seen.add(text)
        passages.append(dict(source_id=sid, version=version, block=mark['block'],
                             start=mark['start'], end=mark['end'], text=text))
    # A known quantity in one clause must not drown out the missing fact in another.
    queries = [part for question in questions for part in re.split(r'[;；]|\.\s+',question) if part.strip()]
    ranked = rank_blocks({'blocks':list(range(len(passages)))}, {'blocks':passages}, queries)
    queues = [[i for i,score in row['ranking'] if score > 0] for row in ranked]
    order = dict.fromkeys(i for rank in range(max(map(len,queues),default=0))
                         for queue in queues for i in queue[rank:rank+1])
    result = []
    for i in order:
        trial = result + [passages[i]]
        if len(json.dumps(trial,ensure_ascii=False)) + 32 <= max_chars:
            result = trial  # Never truncate a saved sentence to fit the review.
    return result


def review_before_finish(state, issues, *, gaps=(), selected=None):
    """Repair citations or compare free-form gaps with saved support once."""
    if (state.data.get('finalization_trigger')
            or state.data['usage']['model'] >= state.config.max_model_calls):
        return None
    if not issues:
        if state.data.get('finish_gap_review') is not None:
            return None
        checks = state.data.get('fact_checks', [])
        names = {q for c in checks for q in [c['question'], *c.get('replaces', [])]}
        notes = [g for g in gaps if not g.startswith(('Core scope: ', 'Secondary question: '))
                 and not any(g == q or g.startswith(q+':') for q in names)]
        # A named dispute is filtered out of free-form gaps above. Give it the
        # same single review opportunity, independent of classification backlog.
        scoped = state.data.get('scope_contract', {}).get('version') == 2
        disputes = [c['question'] for c in checks if scoped and c['status'] == 'conflicting']
        if not disputes and (not notes or not saved_gap_evidence(state, notes, max_chars=3200,
                                                                 selected=selected)):
            return None
        feedback = dict(kind='finish_gap_review', operation_deferred=True, gaps=disputes + notes,
            hint='Compare these proposed gaps with saved_gap_evidence. Preserve facts and '
                 'announced quantities already present; distinguish missing confirmation of '
                 'completion. Correct fact_checks and gaps together. '
                 'Do not search or reread solely to restate saved evidence.')
        if scoped:
            feedback['hint'] += (
                ' Compare the named person’s own words with third-party descriptions. Check who acted, '
                'who decided, whose amounts are reported and in what order. Pursue a specific lead only '
                'if it can resolve a material dispute and research is allowed. Otherwise retain the '
                'conflict in fact_checks and finish with the limitation.')
        state.data['finish_gap_review'] = state.data['feedback'] = feedback
        state.save()
        state.trace(dict(action='finish_gap_review', **feedback))
        return feedback
    if state.data.get('finish_delivery_review') is not None:
        return None
    feedback = dict(kind='finish_delivery_review', operation_deferred=True,
        delivery_issues=list(issues), next_steps=delivery_steps(state, issues),
        hint='Repair these exact citations or retain their gaps. No general candidate rescan is needed.')
    state.data['finish_delivery_review'] = state.data['feedback'] = feedback
    state.save()
    state.trace(dict(action='finish_delivery_review', **feedback))
    return feedback


def delivered_checks(checks, selected, *, state=None):
    """Validate located citations against delivered intervals, without a model."""
    from .reading import unread_ranges
    delivered = {e['source_id']:e for e in selected}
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
                entry = (delivered.get(ref['source_id'], {}) if isinstance(ref,dict)
                         and isinstance(ref.get('source_id'),str) else {})
                if not entry or ref['source_id'] not in check['source_ids']:
                    missing_refs.append(ref)
                    continue
                b,a,z = (ref.get(k) for k in ('block','start','end'))
                ranges = selection_ranges(state,entry) if state is not None else entry.get('ranges',[])
                if not (ref.get('version',entry['version']) == entry['version']
                         and all(type(v) is int for v in (b,a,z)) and 0 <= a < z
                         and not any(unread_ranges(b,a,z,ranges))):
                    missing_refs.append(ref)
                elif state is not None and 'passage_id' in ref:
                    from .inspection import passage_id_covers
                    if not passage_id_covers(state, ref['passage_id'], ref['source_id'], entry['version'], b, a, z):
                        missing_refs.append(ref)
            valid = valid and not missing_refs
            check['citation_status'] = 'delivered' if valid else 'not_delivered'
        if not valid:
            issues.append(dict(question=check['question'],source_ids=check['source_ids'],
                               evidence=missing_refs,reason='Supporting original was not delivered'))
            check.update(status='missing',detail='Supporting original was not delivered.',
                         citation_status='not_delivered')
        result.append(check)
    return result,issues


def delivered_person_evidence(person, checks, issues, *, derive=False):
    """Build a linked personal assessment from the same delivered fact checks."""
    if not person:
        return person
    result = dict(person)
    if derive:
        aliases = {q:c['question'] for c in checks for q in c.get('replaces',[])}
        result['questions'] = list(dict.fromkeys(aliases.get(q,q) for q in person.get('questions',[])))
        person = result
    if 'questions' in person:
        by_question = {c['question']:c for c in checks}
        linked = [by_question.get(q,dict(question=q,status='missing')) for q in person['questions']]
        supported = [c['detail'] for c in linked if c['status']=='supported']
        missing = [c['question'] for c in linked if c['status']!='supported']
        result['detail'] = ' '.join(supported)
        if derive:
            result['status'] = 'supported' if linked and not missing else (
                'unattempted' if person['status']=='unattempted' and not linked else 'limited')
        if missing or not linked:
            result.update(status='unattempted' if person['status']=='unattempted' and not linked else 'limited',
                          detail=(result['detail']+' Unresolved personal evidence: '
                          + '; '.join(missing or ['No fact checks were linked.'])).strip())
    elif issues:
        # Old checkpoints have no links. Do not carry their unchecked narrative
        # forward when a cited original has just failed delivery validation.
        result.update(status='limited',detail='Personal assessment requires review against delivered originals. '
                      + 'Unresolved: ' + '; '.join(i['question'] for i in issues))
    return result


def check_gaps(checks, notes=()):
    """Derive factual gaps once; retain acquisition and other operational notes."""
    names = {q for c in checks for q in [c['question'], *c.get('replaces', [])]}
    gaps = [g for g in notes if not any(g == q or g.startswith(q+':') for q in names)]
    gaps += [c['question']+': '+c['status']+'; '+c['detail'] for c in checks if c['status']!='supported']
    return list(dict.fromkeys(gaps))


def lead_reviews(state, decisions=None):
    """Derive lead readiness from actual inspection, saved decisions and access state."""
    decisions = {} if decisions is None else decisions
    if not isinstance(decisions, dict) or any(not isinstance(v,str) or not v.strip() for v in decisions.values()):
        raise ValueError('source_lead_decisions maps source IDs or seed URLs to concrete reasons')
    seeds = [(url, canonical_url(url)) for url in state.data['task'].get('seed_urls', [])]
    by_url = {entry['url']: sid for sid, entry in state.data['sources'].items()}
    valid = {key for url, canonical in seeds for key in (url, canonical, by_url.get(canonical)) if key}
    if any(key not in valid for key in decisions):
        raise ValueError('source_lead_decisions must identify an explicitly supplied seed URL or its source ID')
    # Retain explicit decisions from older checkpoints too. Inspection and access
    # failure are always recomputed from the current version, never from this log.
    saved = {canonical_url(row['url']): row['reason']
             for row in state.data.get('source_lead_review', [])
             if row.get('status') == 'skipped' and row.get('reason')}
    saved.update(state.data.get('source_lead_decisions', {}))
    rows = []
    for url, canonical in seeds:
        sid = by_url.get(canonical)
        entry = state.data['sources'].get(sid, {})
        read = any(r['version']==entry.get('version') and r['end']>r['start'] for r in entry.get('read_ranges', []))
        reason = decisions.get(sid) or decisions.get(url) or decisions.get(canonical) or saved.get(canonical)
        match = SourceStore(state).target_match(sid) if sid else None
        if match == 'mismatch' or (match == 'uncertain' and read):
            # Keep the requested original open, without sending the model to the same body again.
            status = 'unavailable' if match == 'mismatch' else 'unresolved'
            rows.append(dict(url=url, source_id=sid, target_match=match, status='skipped' if reason else status,
                reason=reason or ('Wrong landing page; find another original.' if match == 'mismatch' else
                                  'Document identity unconfirmed; check another link or version.')))
            continue
        status = 'read' if read else 'skipped' if reason else 'unresolved'
        if status == 'unresolved':
            if entry.get('status') == 'fetch_failed' or (entry.get('version')
                    and entry.get('status') not in {'success', 'partial'}):
                status, reason = 'unavailable', 'Source acquisition failed: ' + entry['status']
            elif sid not in state.data['read_sources'] and len(state.data['read_sources']) >= state.config.max_read_sources:
                reason = 'Not inspected: read-source budget exhausted.'
        rows.append(dict(url=url,source_id=sid,status=status,reason=reason))
    return rows


def record_lead_decisions(state, decisions):
    rows = lead_reviews(state, decisions)  # Validate before changing the saved ledger.
    state.data['source_lead_decisions'] = {canonical_url(r['url']): r['reason']
        for r in rows if r['status'] in {'read', 'skipped'} and r['reason']}
    state.save()


def require_source_leads(state):
    """A voluntary finish must resolve supplied leads through the normal read loop."""
    if state.data.get('finalization_trigger') or state.data['usage']['model'] >= state.config.max_model_calls:
        return None
    pending = [r for r in lead_reviews(state) if r['status'] == 'unresolved' and r.get('target_match') != 'uncertain'
        and (r['source_id'] in state.data['read_sources']
             or len(state.data['read_sources']) < state.config.max_read_sources)]
    if not pending:
        return None
    return dict(kind='source_leads_pending', operation_deferred=True, pending_count=len(pending),
        next_steps=[dict(action='read_source', source=r['source_id'] or r['url'],
                         location=dict(block=0, offset=0)) for r in pending[:3]],
        hint='Explicitly supplied sources remain uninspected. Read these leads, or supply '
             'source_lead_decisions with concrete skip reasons in finish. A saved body is not an inspection.')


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
            check['evidence'] = [dict(defaults, **ref) if isinstance(ref, dict) else ref
                                 for ref in check['evidence']]
    return check


def _validate_check(state, check, previous, updated):
    """Validate one update and its rename dependencies before changing the ledger."""
    if isinstance(check, dict):
        unknown = set(check)-{'question','status','source_ids','detail','evidence','citation_status','replaces'}
        if unknown:
            raise ValueError('Unknown fact check fields: ' + ', '.join(sorted(map(str, unknown))))
    if (not isinstance(check,dict)
            or not {'question','status','source_ids','detail'} <= set(check)
            or check['status'] not in {'supported','planned','missing','conflicting'}
            or not isinstance(check['question'],str) or not check['question'].strip()
            or not isinstance(check['detail'],str) or not check['detail'].strip()
            or not isinstance(check['source_ids'],list)):
        raise ValueError('Each fact check needs question, status, inspected source_ids, detail')
    if 'evidence' in check and not isinstance(check['evidence'],list):
        raise ValueError('Fact-check evidence must be a list of original passage locations')
    replaces = check.get('replaces',[])
    if (not isinstance(replaces,list) or any(not isinstance(q,str) or not q.strip() for q in replaces)
            or check['question'] in replaces):
        raise ValueError('replaces must name other saved questions being merged into this check')
    if any(q not in previous and q not in previous.get(check['question'],{}).get('replaces',[]) for q in replaces):
        raise ValueError('replaces must refer to a saved question')
    if any(q in updated for q in replaces):
        raise ValueError('Do not replace a question that is also updated in this action')
    if replaces and state.data.get('scope_contract'):
        from .scope import required_questions
        inherited = {check['question'], *replaces}
        for name in (check['question'], *replaces):
            inherited.update(previous.get(name, {}).get('replaces', []))
        if len(required_questions(state.data['scope_contract']) & inherited) > 1:
            raise ValueError('Assess each core question separately; cite the same original twice if it supports both.')
    for sid in check['source_ids']:
        entry=state.data['sources'].get(sid,{}) if isinstance(sid,str) else {}
        if not any(r['version']==entry.get('version') and r['end']>r['start'] for r in entry.get('read_ranges',[])):
            raise ValueError('Fact checks must cite inspected source IDs')
    if check['status']=='supported' and not check['source_ids']:
        raise ValueError('A supported fact requires an inspected source')


def record_checks(state, checks, *, mark_support=False):
    """Keep valid fact updates even when a different update is malformed."""
    previous = {c['question']:c for c in state.data.get('fact_checks', [])}
    accepted, rejected, selections = [], [], []
    if not isinstance(checks, list):
        rejected.append(dict(index=None, reason='fact_checks must be a list'))
    else:
        updated = {c['question'] for c in checks if isinstance(c, dict) and isinstance(c.get('question'), str)}
        for index, check in enumerate(checks):
            try:
                check = _normalize_check_annotations(check)
                # Selecting an inspected original does not depend on whether its
                # question/status/rename can be committed to the fact ledger.
                if isinstance(check, dict):
                    selections.append(check)
                _validate_check(state, check, previous, updated)
                accepted.append(check)
            except (ValueError, TypeError, KeyError) as exc:
                rejected.append(dict(index=index, question=check.get('question') if isinstance(check, dict) else None,
                                     reason=str(exc)))
    report = dict(accepted=len(accepted), rejected=rejected)
    state.data.setdefault('evidence_feedback', {})['fact_checks'] = report
    if checks:
        state.trace(dict(action='fact_checks', **report))
    merged = dict(previous)
    for check in accepted:
        check = dict(check)
        check.pop('citation_status',None)  # Delivery status is computed, never model supplied.
        # Keep explicit merge history for idempotent retries and checkpoint replay.
        replaces = previous.get(check['question'],{}).get('replaces',[]) + check.get('replaces',[])
        replaces = list(dict.fromkeys(replaces + [q for old in replaces
                         for q in previous.get(old,{}).get('replaces',[])]))
        if replaces:
            check['replaces'] = replaces
        for question in replaces:
            merged.pop(question,None)
        if mark_support and 'evidence' not in check:
            prior = previous.get(check['question'], {})
            check['evidence'] = (prior.get('evidence', []) if
                prior.get('source_ids') == check['source_ids'] else [])
        if 'evidence' in check:
            check['evidence'] = [dict(ref,version=ref.get('version') or
                state.data['sources'][ref['source_id']].get('version'))
                if isinstance(ref,dict) and isinstance(ref.get('source_id'),str)
                and ref['source_id'] in state.data['sources'] else ref for ref in check['evidence']]
        merged[check['question']] = check
    state.data['fact_checks'] = list(merged.values())
    if mark_support:
        # Explicitly selected useful originals survive even if the question is
        # still planned, missing or conflicting. Saving text does not promote a fact.
        # The existing location/version/inspection validator remains authoritative.
        from .evidence import record_passages
        from .reading import unread_ranges
        marks = state.data.get('priority_passages', [])
        # Preserve short keys; hash the full long question to avoid truncation collisions.
        refs = []
        for check in state.data['fact_checks'] + selections:
            evidence = check.get('evidence', [])
            if not isinstance(evidence, list):
                continue
            question = check.get('question')
            for ref in evidence:
                if not isinstance(ref, dict):
                    continue
                ref = dict(ref)
                sid = ref.get('source_id')
                if isinstance(sid, str) and sid in state.data['sources']:
                    ref.setdefault('version', state.data['sources'][sid].get('version'))
                if isinstance(question, str) and question.strip():
                    if 'fact_id' not in ref:
                        ref.setdefault('fact_ids', [question if len(question) <= 120
                                                   else 'question:' + digest(question)])
                    ref.setdefault('reason', question)
                if (not all(type(ref.get(k)) is int for k in ('block','start','end')) or
                        any(unread_ranges(ref['block'],ref['start'],ref['end'],[m for m in marks
                            if m['source_id']==sid and m['version']==ref.get('version')]))):
                    if ref not in refs:
                        refs.append(ref)
        if refs:
            state.data['evidence_feedback']['support_passages'] = record_passages(state, refs)
    return state.data['fact_checks']


def finish_review(state, action):
    rows = lead_reviews(state, action.get('source_lead_decisions'))
    state.data['source_lead_review'] = rows
    gaps = list(action['gaps']) + source_recovery_gaps(state)
    if state.data.get('person_evidence',{}).get('status') == 'unattempted':
        gaps.append('Requested personal participation: unattempted.')
        if action['reason'] == 'supported':
            action['reason'] = 'low_gain'
    for row in rows:
        if row['status'] != 'read':
            gaps.append('Source lead '+row['url']+': '+(row['reason'] or 'not inspected; no skip reason supplied'))
    checks = state.data.get('fact_checks', [])
    action['fact_checks'] = checks
    rejected = state.data.get('evidence_feedback', {}).get('fact_checks', {}).get('rejected', [])
    for row in rejected:
        gaps.append('Fact update rejected: ' + str(row.get('question') or row.get('index')) + ': ' + row['reason'])
    if rejected and action['reason'] == 'supported':
        action['reason'] = 'low_gain'
    if action['reason']=='supported' and (any(r['status'] in {'unresolved', 'unavailable'} for r in rows)
                                         or any(c['status']!='supported' for c in checks)):
        action['reason']='low_gain'
    action['gaps']=check_gaps(checks,gaps)
