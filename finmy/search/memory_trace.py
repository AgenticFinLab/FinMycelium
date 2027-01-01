"""Trace only IDs, sizes and positions. Nothing here is added to the model view."""
import json

from .memory import fact_memory_id


def _work(context):
    workspace = context.get('research_workspace', {})
    frontier = workspace.get('frontier', {})
    question = workspace.get('goal', {}).get('question')
    return dict(goal=fact_memory_id(question) if question else None,
                open=[q['question_id'] for q in frontier.get('open_questions', []) if 'question_id' in q],
                paths=[p['path_id'] for p in frontier.get('paths', []) if 'path_id' in p],
                prior=len(context.get('prior_actions', [])), attempts=len(context.get('search_attempts', [])),
                feedback=bool(context.get('feedback')))


def snapshot(context):
    return dict(work=_work(context), expanded=set(), requested=[],
                sources=[s['source_id'] for s in context.get('sources', [])],
                fact_checks=[fact_memory_id(c['question']) for c in context.get('fact_checks', [])])


def _positions(serialized, compact):
    """Zero-based character offsets in the user JSON, including its actual escaping.

    Legacy requests split source titles into source_catalog. Walk the wire order
    so repeated text, nested records and that extra section cannot shift offsets.
    """
    comma, colon = (',', ':') if compact else (', ', ': ')
    encode = json.JSONEncoder(ensure_ascii=False, separators=(comma, colon)).encode

    def walk(obj, start, nested=False):
        pos = start + 1
        for key, value in obj.items():
            pos += len(encode(key)) + len(colon)
            if key in (('records',) if nested else ('sources', 'source_catalog', 'fact_checks')):
                offset = pos + 1
                for row in value:
                    size = len(encode(row))
                    yield key, row, offset, size
                    offset += size + len(comma)
            elif key == 'feedback' and isinstance(value, dict) and value.get('kind') == 'memory_recall':
                yield from walk(value, pos, True)
            pos += len(encode(value)) + len(comma)
    yield from walk(json.loads(serialized), 0)


def report(state, context, serialized):
    before = state._memory_before
    tiered = 'memory_view' in context
    visible = {'sources': set(), 'fact_checks': set()}
    injected = {}
    for key, row, offset, size in _positions(serialized, tiered or 'context_compaction' in context):
        mid = row.get('memory_id') or row.get('source_id') or fact_memory_id(row['question'])
        if key in visible:
            visible[key].add(mid)
        if key == 'records':
            level = 'fragment' if 'json_fragment' in row else 'record'
        elif key == 'source_catalog':
            level = 'catalog'
        elif not tiered or mid in before['expanded']:
            level = 'detail'
        elif 'detail' in row:
            level = 'answer'
        elif 'detail_preview' in row:
            level = 'preview'
        else:
            level = 'index'
        injected.setdefault(key, []).append(dict(id=mid, level=level, start=offset, chars=size))
    review = context.get('semantic_gain_review', {})
    result = dict(rankings=state._rank_trace, injected=injected,
                  omitted={k:[mid for mid in before[k] if mid not in ids] for k, ids in visible.items()},
                  detail_denied=[mid for mid in before['requested'] if mid not in before['expanded']],
                  work=_work(context))
    if review or 'review_unavailable' in before:
        from .research_gain import pending_reviews
        result['review'] = {k:[r['gain_id'] for r in review.get(k, [])] for k in ('neighbors','related_knowledge')}
        result['review']['pending'] = [r['id'] for r in review.get('pending', [])]
        offered = set(result['review']['pending'])
        unavailable = before.get('review_unavailable', set())
        deferred = {r['id']: 'original_unavailable' if r['id'] in unavailable else 'context_limit'
                    for r in pending_reviews(state) if r['id'] not in offered}
        if deferred:
            result['review']['deferred'] = deferred
    if context.get('context_reset'):
        result['reset'] = dict(mode=context['context_reset']['mode'], before=before['work'])
    return result
