"""Carry inspected, unchanged originals across local OCR parse versions only."""
from copy import deepcopy

FIELDS = ('source_id', 'version', 'block', 'start', 'end')
REVIEW_REASON = 'OCR version changed; original reference needs rechecking'


def _paragraph_offset(page, paragraph):
    """Locate a unique, self-contained paragraph on a changed page."""
    start = page.find(paragraph)
    if start < 0 or page.find(paragraph.strip()) != page.rfind(paragraph.strip()):
        return None
    # Inspect across OCR block boundaries. A new prefix such as "Not " in
    # another block changes the meaning even if every cited byte survives.
    before = page[:start].rstrip()
    after = page[start + len(paragraph):].lstrip()
    stops = '.!?。！？'
    if (before and before[-1] not in stops) or (after and paragraph.rstrip()[-1] not in stops):
        return None
    return start


class ReferenceMap:
    def __init__(self, sid, old, new):
        self.sid, self.old, self.new = sid, old, new
        if (old.get('kind') != 'pdf' or new.get('kind') != 'pdf'
                or new.get('parent_version') != old['version']
                or new.get('raw_sha256') != old.get('raw_sha256', old['version'])):
            raise ValueError('OCR reference migration requires the same PDF and a direct parent')
        self.cache = {}

    def locate(self, ref):
        key = tuple(ref.get(k) for k in FIELDS)
        if key not in self.cache:
            self.cache[key] = self._locate(ref)
        return self.cache[key]

    def _locate(self, ref):
        b, a, z = (ref.get(k) for k in ('block', 'start', 'end'))
        if (any(type(v) is not int for v in (b, a, z))
                or not 0 <= b < len(self.old['blocks'])):
            return None
        block = self.old['blocks'][b]
        text, page = block['text'], block.get('page')
        if not page or not 0 <= a < z <= len(text) or not text[a:z].strip():
            return None
        old_page = [(i, v['text']) for i, v in enumerate(self.old['blocks']) if v.get('page') == page]
        new_page = [(i, v['text']) for i, v in enumerate(self.new['blocks']) if v.get('page') == page]
        # Identical page text supplies positional context even for repeated words
        # and changed paragraph boundaries. A span crossing new blocks is left
        # for review rather than silently dropping part of its original text.
        previous = ''.join(t for _, t in old_page)
        current = ''.join(t for _, t in new_page)
        if previous == current:
            offset = sum(len(t) for i, t in old_page if i < b)
        else:
            # An old duplicate disappearing must not collapse two references
            # onto one remaining occurrence. Multiple facts may share one ref.
            offset = _paragraph_offset(current, text)
            if offset is None or _paragraph_offset(previous, text) is None:
                return None
        cursor = 0
        for i, t in new_page:
            left, right = offset + a - cursor, offset + z - cursor
            if 0 <= left < right <= len(t) and t[left:right] == text[a:z]:
                return dict(source_id=self.sid, version=self.new['version'], block=i, start=left, end=right)
            cursor += len(t)
        return None


def migrate(state, sid, old, new):
    """Prepare all operational updates before committing; do not award gain.

    Immutable source files, trace events and frozen handoffs are untouched.
    The receipt preserves old/new coordinates; historical gain call IDs and
    counters stay fixed while their original-text references move together.
    """
    identity = (sid, old['version'], new['version'])
    receipts = state.data.get('ocr_reference_migrations', [])
    if any((r['source_id'], r['from_version'], r['to_version']) == identity for r in receipts):
        return False
    mapper = ReferenceMap(sid, old, new)
    roots = ('priority_passages', 'fact_checks', 'passage_reviews', 'substantive_progress')
    updates = {k: deepcopy(state.data[k]) for k in roots if k in state.data}
    entry = state.data['sources'][sid]
    source_updates = {k: deepcopy(entry[k]) for k in ('read_ranges', 'presented_ranges', 'shown_passages') if k in entry}
    mappings, unresolved, ids = {}, {}, {}

    def transform(value, implicit_source=None):
        if isinstance(value, list):
            return [transform(v, implicit_source) for v in value]
        if not isinstance(value, dict):
            return value
        row = {k: transform(v, implicit_source) for k, v in value.items()}
        source = row.get('source_id', implicit_source)
        if (source == sid and row.get('version') == old['version']
                and all(k in row for k in ('block', 'start', 'end'))):
            ref = dict(source_id=sid, **{k: row[k] for k in FIELDS[1:]})
            key = tuple(ref[k] for k in FIELDS)
            target = mapper.locate(ref)
            if target is None:
                unresolved[key] = dict(reference=ref, reason=REVIEW_REASON)
            else:
                mappings[key] = dict(before=ref, after=target)
                from .reading import passage_id
                ids[passage_id(sid, old['version'], ref)] = passage_id(sid, new['version'], target)
                row.update({k: target[k] for k in row if k in FIELDS})
        return row

    updates = {k: transform(v) for k, v in updates.items()}
    source_updates = {k: transform(v, sid) for k, v in source_updates.items()}
    # Semantic IDs are coordinate-derived. Re-key comparisons and every local
    # reference together; G-* call/index identities deliberately never change.
    from .research_gain import review_id
    for item in mappings.values():
        ids[review_id(item['before'])] = review_id(item['after'])

    def rekey(value):
        if isinstance(value, list):
            return [rekey(v) for v in value]
        if isinstance(value, dict):
            result = {}
            # Current-version records win if migration finds an existing key.
            for k, v in sorted(value.items(), key=lambda item: item[0] not in ids):
                result[ids.get(k, k)] = rekey(v)
            return result
        return ids.get(value, value) if isinstance(value, str) else value

    updates = {k: rekey(v) for k, v in updates.items()}
    source_updates = {k: rekey(v) for k, v in source_updates.items()}
    changed_checks = []
    for original, check in zip(state.data.get('fact_checks', []), updates.get('fact_checks', [])):
        refs = check.get('evidence', [])
        if any(tuple(ref.get(k) for k in FIELDS) in unresolved for ref in refs):
            changed_checks.append(deepcopy(original))
            if check['status'] == 'supported':
                check.update(status='planned', detail=REVIEW_REASON + '. ' + check['detail'])
            check['citation_status'] = 'needs_review'
        elif check != original:
            check.pop('citation_status', None)  # Recomputed against the next handoff.
    # OCR may have already created both old and current copies in saved runs.
    # Preserve annotations, but do not enqueue identical migrated locations twice.
    for k in ('read_ranges', 'presented_ranges'):
        if k in source_updates:
            # Frozen old-version evidence remains inspectable. Presentation
            # obligations, unlike this historical read coverage, move forward.
            previous = entry[k] if k == 'read_ranges' else []
            source_updates[k] = unique(previous + source_updates[k])
    if 'priority_passages' in updates:
        updates['priority_passages'] = unique(updates['priority_passages'])
    ledger = updates.get('substantive_progress', {})
    if 'unclassified_ranges' in ledger:
        from .research_gain import covered, loc
        classified = [loc(c) for h in ledger.get('history', [])
                      for c in h.get('accepted', []) + h.get('context_only', [])]
        targets = {tuple(v['after'][k] for k in FIELDS) for v in mappings.values()}
        ledger['unclassified_ranges'] = unique([r for r in ledger['unclassified_ranges']
            if not (loc(r) in targets and covered(loc(r), classified))])
    receipt = dict(source_id=sid, from_version=old['version'], to_version=new['version'],
                   status='needs_review' if unresolved else 'synchronized',
                   mappings=list(mappings.values()), unresolved=list(unresolved.values()),
                   previous_checks=changed_checks)
    entry.update(source_updates)
    state.data.update(updates)
    state.data.setdefault('ocr_reference_migrations', []).append(receipt)
    return True


def unique(rows):
    result = []
    for row in rows:
        if row not in result:
            result.append(row)
    return result


def needs_review(state, ref):
    key = tuple(ref.get(k) for k in FIELDS)
    return any(key == tuple(item['reference'].get(k) for k in FIELDS)
               for r in state.data.get('ocr_reference_migrations', [])
               for item in r['unresolved'])
