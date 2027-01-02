"""One lifecycle for shown originals: present, select or exclude, then advance.

The ledger stores locations, not another copy of evidence or fact status. Kept
ranges are derived from validated priority_passages; exclusions apply only to
explicitly shown ranges. Cached/read ranges alone never enter this ledger.
"""
import json

from .reading import passage_id, unread_ranges, record_presented
from .sources import SourceStore

LOCATION = ('source_id', 'version', 'block', 'start', 'end')


def context_passages(context):
    for source in context.get('sources', []):
        for span in source.get('read_evidence', []):
            yield dict(source_id=source['source_id'], version=source['version'], **span)
    for source in context.get('cached_evidence', []):
        for span in source['spans']:
            yield dict(source_id=source['source_id'], version=source['version'], **span)
    yield from context.get('pending_evidence', [])


def with_passage_decisions(review):
    """Include the same required fields when sizing and sending a review."""
    schema = dict(review['response_schema'], required=['action', 'passage_exclusions'])
    return dict(review, phase='review_then_act', response_schema=schema)


def review_context(state, context, serialize, system_chars):
    """Expose the exact forthcoming review obligation without committing a read."""
    from .topic import POLICY
    from .finalization import add_finish_contract
    from .tool_contract import add_contract
    if state.data.get('retrieval_plan', {}).get('policy') != POLICY or 'allowed_actions' not in context:
        return context
    # Choose once before allocating original excerpts. Keep that choice during the final fit pass.
    previous = context.get('evidence_review', {}).get('response_schema', {}).get('allOf')
    compact = ('properties' not in previous[0]['then']) if previous else None
    while True:
        ids = list(dict.fromkeys(passage_id(r['source_id'], r['version'], r)
                                for r in context_passages(context)))
        context['evidence_review'] = dict(
            phase='choose_action', required_passage_ids=ids,
            instruction='In this response, keep useful ranges and explicitly exclude each remaining '
                        'shown remainder. Submit those decisions WITH the next action. Fully kept '
                        'passages need no exclusion: use passage_exclusions: {} when none remain.',
            response_schema=dict(type='object', required=['action'], properties={
                'action': {'enum': context['allowed_actions']},
                'fact_checks': {'type': 'array'}, 'priority_passages': {'type': 'array'},
                'passage_exclusions': {'type': 'object', 'additionalProperties': {
                    'type': 'string', 'minLength': 1, 'maxLength': 300}}}))
        if ids:
            context['evidence_review'] = with_passage_decisions(context['evidence_review'])
        add_finish_contract(state, context['evidence_review']['response_schema'])
        if (context.get('phase') == 'research' and
                context.get('context_reset', {}).get('mode') == 'reflexion'):
            context['evidence_review']['response_schema']['properties']['strategy_reflection'] = {
                'type': 'string', 'maxLength': 500}
        # Field descriptions must yield to the original reading allowance.
        if compact is None:
            space = state.config.max_model_context_chars - system_chars - len(serialize(context))
            compact = space < getattr(state.config, 'max_read_chars', 0) + 2048
        add_contract(state, context, compact=compact)
        if system_chars + len(serialize(context)) <= state.config.max_model_context_chars:
            return context
        # Charge the obligation itself to the same context ceiling. Remove only
        # whole previews; never mark a trimmed/unshown original as inspected.
        # Optional repeat offers yield to first presentation and required decisions.
        from .classification import batch
        optional = batch(context)
        if optional:
            optional.pop()
            continue
        containers = [context.get('pending_evidence', [])]
        recent = (context.get('feedback') or {}).get('source_id')
        sources = sorted(context.get('sources', []), key=lambda s:s['source_id'] != recent)
        containers += [s.get('read_evidence', []) for s in sources]
        containers += [s.get('spans', []) for s in context.get('cached_evidence', [])]
        container = next((c for c in reversed(containers) if c), None)
        if container is None:
            return context  # Caller already handles an oversized non-evidence base.
        container.pop()
        if context.get('pending_evidence_count') and not context.get('pending_evidence'):
            context.update(phase='finalize', allowed_actions=['finish'],
                           finalization_reason=context.get('finalization_reason') or 'context_limit')


def accept_presentation(state, context):
    """Call only after a successful model response, including malformed responses."""
    from .topic import POLICY
    if state.data.get('retrieval_plan', {}).get('policy') != POLICY:
        # Historical document-selection tasks do not require passage decisions.
        return record_presented(state, [dict(source_id=r['source_id'], version=r['version'], spans=[r])
                                        for r in context_passages(context)])
    rows = list(context_passages(context))
    candidates = [dict(source_id=r['source_id'], version=r['version'], spans=[r]) for r in rows]
    new_chars = record_presented(state, candidates)
    ledger = state.data.setdefault('passage_reviews', {})
    for row in rows:
        key = passage_id(row['source_id'], row['version'], row)
        ledger.setdefault(key, {k: row[k] for k in LOCATION})
    if rows:
        state.trace(dict(action='evidence_presented', model_call=state.data['usage']['model'],
                         passages=[dict(passage_id=passage_id(r['source_id'], r['version'], r),
                                        **{k: r[k] for k in LOCATION}) for r in rows]))
        state.save()
    return new_chars


def passage_id_covers(state, key, sid, version, block, start, end):
    from .topic import POLICY
    if not isinstance(key, str):
        return False
    source = state.data['sources'][sid]
    row = state.data.get('passage_reviews', {}).get(key) or source.get('shown_passages', {}).get(key)
    if row is not None:
        return (row.get('source_id', sid) == sid and row['version'] == version and row['block'] == block
                and row['start'] <= start < end <= row['end'])
    if 'shown_passages' in source or state.data.get('retrieval_plan', {}).get('policy') == POLICY:
        return False
    # Earlier document-selection checkpoints retained only merged presentation ranges.
    return any(r['version'] == version and r['block'] == block and r['start'] <= start < end <= r['end']
               and passage_id(sid, version, r) == key for r in source.get('presented_ranges', []))


def excluded_ranges(state, source_id, version):
    return [r for r in state.data.get('passage_reviews', {}).values()
            if r.get('excluded_reason') and r['source_id'] == source_id and r['version'] == version]


def presented_ranges(state, source_id, version):
    """Old checkpoints already record actual presentation in passage_reviews."""
    return ([r for r in state.data['sources'][source_id].get('presented_ranges', [])
             if r['version'] == version] +
            [r for r in state.data.get('passage_reviews', {}).values()
             if r['source_id'] == source_id and r['version'] == version])


def _decided_ranges(state, sid, version):
    marks = [
        m for m in state.data.get('priority_passages', [])
        if m['source_id'] == sid and m['version'] == version
    ]
    return marks + excluded_ranges(state, sid, version)


def _uncovered_text(sid, version, row, document, covered):
    """Reserve each gap once, including whitespace, before yielding nonempty text."""
    block = row['block']
    gaps = list(unread_ranges(block, row['start'], row['end'], covered))
    for start, end in gaps:
        ref = dict(source_id=sid, version=version, block=block, start=start, end=end)
        covered.append(ref)
        if document['blocks'][block]['text'][start:end].strip():
            yield ref


def unpresented_passages(state):
    return presentation_queue(state)[0]


def presentation_queue(state):
    """Derive the presentation queue from existing read locations, never body copies.

    Return the ordered queue and the length of its latest-read prefix. Unshown tails survive
    feedback replacement, context clipping, failed requests and checkpoint resume.
    Marks/exclusions remain authoritative, including on older checkpoints.
    """
    from .topic import heading
    store, result = SourceStore(state), []
    fresh_count = 0
    recent = state.data.get('feedback') or {}
    for sid, entry in state.data['sources'].items():
        version = entry.get('version')
        if not version or not entry.get('read_ranges') or store.target_match(sid) == 'mismatch':
            continue
        doc = store.document(sid, version)
        covered = presented_ranges(state, sid, version) + _decided_ranges(state, sid, version)
        latest = recent.get('spans', []) if (recent.get('source_id') == sid
                   and recent.get('version') == version) else []
        ranges = latest + [r for r in entry['read_ranges'] if r['version'] == version]
        for index, r in enumerate(ranges):
            for ref in _uncovered_text(sid, version, r, doc, covered):
                block = doc['blocks'][r['block']]
                is_title = heading(block) or block['text'].strip().lstrip('# ') == entry['title']
                # _uncovered_text reserves each interval on first encounter.
                fresh = index < len(latest)
                fresh_count += int(fresh)
                result.append((not fresh, is_title, ref))
    return [r for _, _, r in sorted(result, key=lambda x:x[:2])], fresh_count


def pending_passages(state):
    """Subtract saved selections/exclusions, preserving unhandled sentence tails."""
    store, result, covered, documents = SourceStore(state), [], {}, {}
    for row in state.data.get('passage_reviews', {}).values():
        sid, version = row['source_id'], row['version']
        if state.data['sources'].get(sid, {}).get('version') != version or store.target_match(sid) == 'mismatch':
            continue  # Old decisions cannot apply to a replacement original.
        key = (sid, version)
        if key not in covered:
            documents[key] = store.document(sid, version)
            covered[key] = _decided_ranges(state, sid, version)
        result.extend(_uncovered_text(sid, version, row, documents[key], covered[key]))
    return result


def selected_prefix(state, ref, text):
    """Restore a nearby kept referent without exposing an uninspected gap."""
    marks = [m for m in state.data.get('priority_passages', [])
             if all(m[k] == ref[k] for k in ('source_id', 'version', 'block'))
             and m['start'] < m['end'] <= ref['start']]
    start = end = ref['start']
    for mark in sorted(marks, key=lambda m: (m['end'], m['start']), reverse=True):
        if mark['end'] < start and text[mark['end']:start].strip():
            break
        if end - mark['start'] > 800:
            break  # Keep complete marked ranges; do not invent a truncated prefix.
        start = min(start, mark['start'])
    if start < end and text[start:end].strip():
        return dict(block=ref['block'], start=start, end=end, text=text[start:end])
    return None


def pending_preview(state, pending, limit, *, read_metadata=False, grouped=False,
                    fresh_count=0, fresh_limit=0):
    """Fit exact originals and charge grouped spans as they appear on the wire."""
    result, store, documents = [], SourceStore(state), {}
    carriers = set()
    used = 0 if grouped else 2  # flat list brackets

    def size(row):
        if not grouped:
            return used + (2 if result else 0) + len(json.dumps(row, ensure_ascii=False))
        # Each source already carries the ID and version. Charge a new array
        # once per carrier, and one entry in the required decision IDs array.
        span = {k: v for k, v in row.items() if k not in ('source_id', 'version')}
        envelope = 1 if row['source_id'] in carriers else len(',"read_evidence":[]')
        return (used + envelope + len(json.dumps(span, ensure_ascii=False, separators=(',', ':')))
                + int(bool(result)) + len(json.dumps(row['passage_id'])))

    for index, ref in enumerate(pending):
        budget = max(fresh_limit, limit) if index < fresh_count else limit
        if used >= budget:
            break
        key = ref['source_id'], ref['version']
        if key not in documents:
            documents[key] = store.document(*key)
        text = documents[key]['blocks'][ref['block']]['text']
        row = dict(ref, passage_id=passage_id(ref['source_id'], ref['version'], ref), text='')
        if read_metadata:
            row.update(read_location=dict(block=ref['block'],offset=ref['start']),mark_status='unmarked')
        prefix = selected_prefix(state, ref, text)
        # Undecided text has priority. Add its kept referent only when both fit,
        # charging all context text/coordinates to the same serialized allowance.
        if prefix and len(json.dumps(prefix, ensure_ascii=False)) <= budget // 4:
            trial = dict(row, text=text[ref['start']:ref['end']], selected_context_before=prefix)
            if size(trial) <= budget:
                row['selected_context_before'] = prefix
        room = budget - size(row)
        if room < 1:
            break
        row['text'] = text[ref['start']:min(ref['end'], ref['start'] + room)]
        while row['text']:
            row['end'] = row['start'] + len(row['text'])
            row['passage_id'] = passage_id(ref['source_id'], ref['version'], row)
            excess = size(row) - budget
            if excess <= 0:
                used = budget + excess
                carriers.add(ref['source_id'])
                result.append(row)
                break
            # Escaping may cost several characters per code point. Back off
            # gradually so an encodable prefix cannot be discarded wholesale.
            n = len(row['text'])
            row['text'] = row['text'][:max(n - excess, n // 2)]
        if grouped and (not row['text'] or row['end'] < ref['end']):
            break
    return result


def _uncommitted_selection(state, action, shown):
    """An exclusion must not erase a selected range that failed to save."""
    refs = list(action.get('priority_passages', [])) if isinstance(action.get('priority_passages'), list) else []
    checks = action.get('fact_checks', [])
    if isinstance(checks, list):
        for check in checks:
            if isinstance(check, dict) and isinstance(check.get('evidence'), list):
                refs.extend(check['evidence'])
    saved = [m for m in state.data.get('priority_passages', [])
             if m['source_id'] == shown['source_id'] and m['version'] == shown['version']]
    for ref in refs:
        if not isinstance(ref, dict) or ref.get('source_id') != shown['source_id']:
            continue
        if type(ref.get('block')) is int and ref['block'] != shown['block']:
            continue
        start, end = shown['start'], shown['end']
        if all(type(ref.get(k)) is int for k in ('start', 'end')) and ref['start'] < ref['end']:
            start, end = max(start, ref['start']), min(end, ref['end'])
        if start < end and any(unread_ranges(shown['block'], start, end, saved)):
            return True
    return False


def _record_exclusions(state, action):
    """Apply exclusions only after the independent selections have been recorded."""
    items = action['passage_exclusions']
    accepted, rejected = 0, []
    if not isinstance(items, dict):
        rejected.append(dict(reason='passage_exclusions must map shown passage IDs to reasons'))
    else:
        ledger = state.data.get('passage_reviews', {})
        for key, reason in items.items():
            if (key not in ledger or not isinstance(reason, str)
                    or not reason.strip() or len(reason) > 300):
                rejected.append(dict(passage_id=key, reason='Use a shown passage ID and a brief nonempty reason'))
                continue
            if _uncommitted_selection(state, action, ledger[key]):
                ledger[key].pop('excluded_reason', None)
                rejected.append(dict(passage_id=key, reason=
                    'Selected original was not saved; correct its evidence fields before '
                    'excluding the remainder. This passage remains pending; no reread is needed.'))
                continue
            ledger[key]['excluded_reason'] = reason
            accepted += 1
    return dict(accepted=accepted, rejected=rejected)


def commit_evidence(state, action):
    """Commit independent evidence before validating or executing the next tool."""
    if not {'priority_passages', 'fact_checks', 'passage_exclusions'} & action.keys():
        return
    from .evidence import record_passages
    from .review import record_checks
    report = state.data['evidence_feedback'] = {}
    if 'priority_passages' in action:
        report['priority_passages'] = record_passages(state, action['priority_passages'])
    record_checks(state, action.get('fact_checks', []), mark_support=True)
    if 'passage_exclusions' in action:
        report['passage_exclusions'] = _record_exclusions(state, action)
    state.save()


def require_decisions(state, action):
    """Use the same pending ranges for ordinary actions and finish, without reads."""
    pending = pending_passages(state)
    if not pending:
        return None
    if action['action'] == 'finish' and (state.data.get('finalization_trigger')
            or state.data['usage']['model'] >= state.config.max_model_calls):
        action['gaps'] = list(action['gaps']) + [
            f"Shown original left undecided: {r['source_id']} version={r['version']} "
            f"block={r['block']} chars={r['start']}:{r['end']}." for r in pending]
        if action['reason'] == 'supported':
            action['reason'] = 'low_gain'
        return None
    return dict(kind='pending_evidence', operation_deferred=True, pending_count=len(pending),
                hint='Judge pending_evidence against the whole confirmed event/person scope, not only the active question. '
                     'Use selected_context_before to resolve a kept referent; preserve distinct process facts. '
                     'Select useful ranges via fact_checks.evidence or priority_passages; '
                     'exclude the rest with passage_exclusions: {passage_id: reason}. '
                     'Submit those decisions with your next action. No reread is needed.')
