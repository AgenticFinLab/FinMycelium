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


APPOINTMENT = 'Example Person accepted the appointment in 1995.'


def review_appointment(controller, task_id):
    """Record the two independently checked claims in the authored appointment notice."""
    from finmy.search.handoff import assemble
    from finmy.search.review import record_checks
    from finmy.search.sources import SourceStore
    from finmy.search.state import SearchState

    state = SearchState(controller.root, task_id)
    selected = controller.inspect(task_id)['selection']['selected']
    location = selected[0]
    block = SourceStore(state).document(location['source_id'], location['version'])['blocks'][location['block']]
    start = block['text'].index(APPOINTMENT)
    assert location['start'] <= start and start + len(APPOINTMENT) <= location['end']
    ref = {k: location[k] for k in ('source_id', 'version', 'block')}
    ref.update(start=start, end=start + len(APPOINTMENT))
    checks = [dict(question=r['question'], status='supported', source_ids=[ref['source_id']], evidence=[ref],
                   detail=APPOINTMENT) for r in state.data['scope_contract']['requirements'] if r['required']]
    record_checks(state, checks, mark_support=True)
    assert not state.data['evidence_feedback']['fact_checks']['rejected']
    assemble(state, selected, gaps=['The end of the term is unknown.'], reason='supported')
    assert controller.inspect(task_id)['selection']['scope_coverage']['ready']
    state.data.update(status='finished', stop_reason='supported')
    state.save()
