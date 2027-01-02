"""Deterministic read sizing over versioned parsed originals, not evidence selection."""
from .reading import unread_ranges


def select_mode(config, document, requested='auto', *, query=None, location=None, ranges=()):
    if requested not in ('auto','full','section','focused'):
        raise ValueError('reading_mode must be auto, full, section or focused')
    if not getattr(config,'adaptive_reading',{}).get('enabled',False):
        if requested not in ('auto','focused'):
            raise ValueError('Adaptive reading is disabled')
        return 'focused' if query else 'sequential'
    if requested == 'full':
        if query is not None:
            raise ValueError('Full reading uses a cursor, not a query')
        return 'full'
    if requested == 'section' and not query:
        raise ValueError('Section reading needs a query')
    if requested != 'auto':
        return requested if query else 'sequential'
    if not query:
        return 'sequential'  # explicit cursor semantics unchanged
    size = sum(len(b['text']) for b in document['blocks'])
    if 0 < size <= min(config.max_read_chars,config.adaptive_reading.get('short_document_max_chars',6000)):
        current = [r for r in ranges if r.get('version') == document['version']]
        if any(any(unread_ranges(i,0,len(b['text']),current)) for i,b in enumerate(document['blocks'])):
            return 'full'
    return 'focused'


def section_spans(document, spans, limit, ranges=()):
    """Bounded neighboring blocks for explicit section reads; no invented Q/A boundaries.

    Keep every ranked core span first. Expand only within the current version,
    and charge all added chars to the same existing per-read allowance.
    """
    blocks = document['blocks']
    result = [dict(s) for s in spans]
    remaining = limit - sum(s['end']-s['start'] for s in result)
    if remaining <= 0:
        return result
    covered = list(result) + [r for r in ranges if r.get('version') == document['version']]
    for hit in spans:
        b = hit['block']
        # Nearby same-block tails, then immediate neighboring blocks. Do not
        # imply that layout alone proves a complete semantic section.
        for i in (b,b-1,b+1):
            if not 0 <= i < len(blocks):
                continue
            text = blocks[i]['text']
            if not text.strip():
                continue
            for start,end in unread_ranges(i,0,len(text),covered):
                if end-start > remaining or end-start > 2400:
                    continue  # no arbitrary mid-sentence expansion
                span = dict(block=i,start=start,end=end,text=text[start:end],
                            locator={k:v for k,v in blocks[i].items() if k!='text'})
                result.append(span); covered.append(span); remaining -= end-start
    return sorted(result,key=lambda s:(s['block'],s['start'],s['end']))


def _completion_span(row, block, text, start, end, max_chars):
    """Fit an exact unread prefix including its coordinates, ID and JSON envelope."""
    from .inspection import passage_id
    import json

    def candidate(stop):
        span = dict(
            block=block, start=start, end=stop, text=text[start:stop],
            read_location=dict(block=block, offset=start),
        )
        span['passage_id'] = passage_id(row['source_id'], row['version'], span)
        return span

    def fits(span):
        trial = dict(row, spans=row['spans'] + [span])
        return len(json.dumps([trial], ensure_ascii=False)) + 32 <= max_chars

    span = candidate(end)
    if fits(span):
        return span, False
    lo, hi, best = start + 1, end, start
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(candidate(mid)):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if best > start and text[start:best].strip():
        return candidate(best), True
    return None, True


def short_completion_candidates(state, max_chars, *, exclude_sources=()):
    """Offer one already-selected short source's unread original, not all cache hits.

    No state mutation, acquisition or inspection. The existing presentation
    transaction commits only the actually shown spans after a successful response.
    """
    if not getattr(state.config,'adaptive_reading',{}).get('enabled', False) or max_chars < 400:
        return []
    from .sources import SourceStore
    marks = state.data.get('priority_passages', [])
    ids = list(dict.fromkeys(m['source_id'] for m in reversed(marks)))
    store = SourceStore(state)
    for sid in ids:
        entry = state.data['sources'].get(sid, {})
        version = entry.get('version')
        if (sid in exclude_sources or sid not in state.data['read_sources'] or not version
                or entry.get('status') not in ('success','partial') or store.target_match(sid) == 'mismatch' or
                not any(m['source_id']==sid and m['version']==version for m in marks)):
            continue
        doc = store.document(sid,version)
        size = sum(len(b['text']) for b in doc['blocks'])
        if not 0 < size <= min(state.config.max_read_chars,state.config.adaptive_reading.get('short_document_max_chars',6000)):
            continue
        covered = [r for r in entry.get('read_ranges',[]) if r['version']==version]
        row = dict(source_id=sid,version=version,query='Complete already-selected short source',
                   slot='short_completion',reading_status='cached_unread',spans=[])
        for i,block in enumerate(doc['blocks']):
            text=block['text']
            for a,b in unread_ranges(i,0,len(text),covered):
                if not text[a:b].strip():
                    continue
                span, clipped = _completion_span(row, i, text, a, b, max_chars)
                if span is not None:
                    row['spans'].append(span)
                if clipped and row['spans']:
                    return [row]
        if row['spans']:
            return [row]
    return []


def auto_section(document, spans):
    """Only promote medium-length hits with nearby explicit structural cues."""
    import re
    blocks=document['blocks']
    if sum(len(b['text']) for b in blocks) > 60000:
        return False
    for hit in spans:
        i=hit['block']
        for b in blocks[max(0,i-1):i+2]:
            if b.get('heading_level') is not None or re.match(r'^\s*(?:Q(?:uestion)?|A(?:nswer)?|问|答)\s*[:：]', b['text'], re.I):
                return True
    return False
