"""Passage decisions for deterministic offline search agents."""
from finmy.search.inspection import LOCATION, context_passages
from finmy.search.reading import passage_id


def review_sources(context, source_ids):
    selected, excluded = [], {}
    for passage in context_passages(context):
        sid = passage['source_id']
        if sid in source_ids:
            selected.append({key: passage[key] for key in LOCATION})
        else:
            key = passage_id(sid, passage['version'], passage)
            excluded[key] = 'Outside the fixture question.'
    return dict(priority_passages=selected, passage_exclusions=excluded)


def save_unscoped_run(state):
    """Model a saved whole-block run for tests of the earlier reader and allocator."""
    state.data.pop('retrieval_plan', None)
    state.save()
