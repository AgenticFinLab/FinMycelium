"""One optional gain-classification offer per kept range, within ordinary calls."""
from collections import defaultdict

from .reading import unread_ranges
from .research_direction import loc

FIELDS = ('source_id', 'version', 'block', 'start', 'end')
BATCH = 4


def coordinates(row):
    return {k: row[k] for k in FIELDS}


def remaining(rows, excluded):
    """Subtract the union per immutable block, preserving FIFO and retry metadata."""
    used = defaultdict(list)
    for row in excluded:
        used[loc(row)[:3]].append(row)
    for row in rows:
        block = used[loc(row)[:3]]
        for start, end in unread_ranges(row['block'], row['start'], row['end'], block):
            yield dict(row, start=start, end=end)
        block.append(row)


def queues(state, *, classified=()):
    """Reconcile legacy, overlapping and OCR-remapped rows before offering them."""
    ledger = state.data.get('substantive_progress', {})
    known = [r for h in ledger.get('history', [])
             for r in h.get('accepted', []) + h.get('context_only', [])]
    known.extend(r['claim'] for r in ledger.get('semantic_pending', []))
    known.extend(r['claim'] for r in ledger.get('semantic_review_records', {}).values()
                 if r.get('claim'))
    known.extend(classified)
    deferred = list(remaining(ledger.get('deferred_ranges', []), known))
    marks = [coordinates(m) for m in state.data.get('priority_passages', [])]
    # A migrated retry must win over a fresh duplicate of the same mark.
    previous = ledger.get('unclassified_ranges', [])
    ordered = sorted(previous, key=lambda r: not r.get('failed_calls'))
    active = list(remaining(ordered + marks, known + deferred))
    return active, deferred


def batch(context):
    return (context.get('research_workspace', {}).get('progress', {})
            .get('substantive_gain', {}).get('unclassified_ranges', []))


def offer(state, context, serialize, allowance):
    """Include only whole, previously shown originals within the shared budget."""
    from .inspection import presented_ranges
    from .research_gain import covered, _text
    items = batch(context)
    if allowance <= 0 or items:
        return 0
    active, _ = queues(state)
    if not active:
        return 0
    before = len(serialize(context))
    presented = {}
    for row in active:
        sid, version, *_ = ref = loc(row)
        if state.data['sources'].get(sid, {}).get('version') != version:
            continue
        if ref[4] - ref[3] > allowance:
            continue
        if sid not in presented:
            presented[sid] = [loc(dict(r, source_id=sid)) for r in presented_ranges(state, sid, version)]
        if not covered(ref, presented[sid]):
            continue
        text = _text(state, ref)
        if len(text) != ref[4] - ref[3] or not text.strip():
            continue
        items.append(dict(coordinates(row), original_text=text))
        if len(serialize(context)) - before > allowance:
            items.pop()
        if len(items) == BATCH:
            break
    return len(serialize(context)) - before


def settle(state, offered, *, classified=(), failure=False):
    """Only residual portions of an actual offer can be deferred."""
    ledger = state.data.setdefault('substantive_progress', dict(consecutive_no_gain=0, history=[]))
    call = state.data['usage']['model']
    if ledger.get('last_classification_call') == call:
        return
    active, deferred = queues(state, classified=classified)
    pending = []
    for row in active:
        if not any(loc(row)[:3] == loc(o)[:3] and o['start'] <= row['start']
                   and row['end'] <= o['end'] for o in offered):
            pending.append(row)
            continue
        failed = row.get('failed_calls', [])
        if failure and not failed:
            pending.append(dict(row, failed_calls=[call]))
            continue
        deferred.append(dict(row, status='deferred', call=call, attempts=len(failed) + 1,
                             reason='call_failed_twice' if failure else 'no_valid_classification'))
    ledger.update(unclassified_ranges=pending, deferred_ranges=deferred,
                  last_classification_call=call)


def failed_attempt(state, context):
    """Charge a failed send once. The normal transport owns all retries."""
    items = batch(context)
    if not items:
        return
    settle(state, items, failure=True)
    state.trace(dict(action='classification_call_failed', model_call=state.data['usage']['model'],
                     offered=[coordinates(r) for r in items]))
    state.save()
    # An existing idle retry can still run for the main action. Strip items
    # that have already used both sends before the transport resends it.
    active = {loc(r) for r in state.data['substantive_progress']['unclassified_ranges']}
    items[:] = [r for r in items if loc(r) in active]
