"""Question identity, deferrals, ordered workspace and suggested next steps.

Historical accepted actions drive search suggestions. Per-direction attempts
and rejected paths instead measure activity for ranking the open questions.
Those histories differ and must stay distinct.
"""

from . import research_path
from .policy_limits import MAX_RESEARCH_STEPS
from .research_direction import question_driven
from .structural_memory import links


def resolve_question(state, action):
    from .memory import fact_memory_id

    qid = action.pop('question_id', None)
    if qid is None:
        return action
    if not isinstance(qid, str):
        raise ValueError('question_id must be text')
    for c in state.data.get('fact_checks', []):
        names = {c['question'], *c.get('replaces', [])}
        if qid in {fact_memory_id(q) for q in names}:
            if action.get('question') and action['question'] not in names:
                raise ValueError('question_id and question disagree')
            action['question'] = c['question']
            return action
    raise ValueError('question_id must name a current or replaced fact memory ID')


def _check(state, name):
    from .memory import fact_memory_id

    if not isinstance(name, str):
        return None
    for c in state.data.get('fact_checks', []):
        names = [c['question'], *c.get('replaces', [])]
        if name in names or name in {fact_memory_id(q) for q in names}:
            return c
    return None


def _deferral(state, check):
    rows = state.data.get('question_deferrals', {})
    matches = [rows[q] for q in [check['question'], *check.get('replaces', [])] if q in rows]
    return max(matches, key=lambda row: row['call']) if matches else None


def record_deferrals(state, requested):
    """Optional planning decisions; never mutate the factual status or evidence."""
    if not question_driven(state) or requested is None:
        return
    if not isinstance(requested, dict):
        state.trace(dict(action='question_deferral_ignored', reason='Expected question/ID to reason mapping'))
        return
    saved = state.data.setdefault('question_deferrals', {})
    accepted, ignored = [], []
    for key, reason in requested.items():
        c = _check(state, key)
        if c is None or c['status'] == 'supported' or not isinstance(reason, str) or not reason.strip():
            ignored.append(str(key)[:180])
            continue
        q = c['question']
        saved[q] = dict(reason=reason.strip()[:300], call=state.data['usage']['model'])
        accepted.append(q)
    state.trace(dict(action='question_deferrals', accepted=accepted, ignored=ignored))
    state.save()


def reopen_question(state, action):
    """A genuinely executed alternative is allowed to revisit a deferred gap."""
    if not question_driven(state):
        return
    c = _check(state, action.get('question'))
    if c is None or not _deferral(state, c):
        return
    saved = state.data['question_deferrals']
    for q in [c['question'], *c.get('replaces', [])]:
        saved.pop(q, None)
    state.trace(dict(action='question_reopened', question=c['question']))
    state.save()


def _question_activity(state, check):
    names = {check['question'], *check.get('replaces', [])}
    history = [a for _, a in research_path.attempts(state) if a.get('question') in names]
    last_gain = max((a['call'] for a in history if a.get('outcome') == 'gain'), default=-1)
    failures = {a['call'] for a in history if a['call'] > last_gain and a.get('outcome') == 'no_gain'}
    failures.update(
        a['call']
        for row in state.data.get('research_path_rejections', {}).values()
        for a in row.get('attempts', [])
        if a.get('question') in names and a['call'] > last_gain
    )
    return len(history), len(failures)


def _ordered_questions(state, data, active_q):
    from .memory import fact_memory_id

    opened, deferred = [], []
    for c in data.get('fact_checks', []):
        if c['status'] == 'supported':
            continue
        n, failures = _question_activity(state, c)
        annotation = _deferral(state, c)
        ref = dict(
            question_id=fact_memory_id(c['question']),
            question=c['question'][:180],
            status=c['status'],
            attempts=n,
            no_gain_attempts=failures,
        )
        if annotation:
            deferred.append(dict(ref, reason=annotation['reason']))
        else:
            # An exhausted route is NOT an exhausted question. Demote the
            # stalled question in navigation only; allow a new admissible route.
            ref['needs_alternative'] = failures >= research_path.STALL
            opened.append(ref)
    opened.sort(
        key=lambda c: (
            c['needs_alternative'],
            c['attempts'],
            c['question_id'] != (fact_memory_id(active_q) if active_q else None),
        )
    )
    return opened, deferred


def _question_frontier(state, data, rid, active_q, finalizing):
    opened, deferred = _ordered_questions(state, data, active_q)
    frontier = dict(open_questions=opened, deferred_questions=deferred, deferred_count=len(deferred))
    if not finalizing:
        frontier['paths'] = research_path.frontier_paths(state, rid)
        frontier['instruction'] = (
            'Choose the next action for its expected material contribution to the ORIGINAL task. '
            'question is a research intent; only explicit fact_checks create durable factual gaps. '
            'Keep durable questions source-independent unless the task genuinely requires a particular speaker/document. '
            'For an exhausted path, change the evidentiary route, not just the wording. '
            'If a question is low-value or has no promising route, optionally send defer_questions: '
            '{"exact existing question or Q-ID":"why further work is not worthwhile"} with the next action. '
            'Deferral does not assert absence or resolution. A genuinely new admissible action can reopen it. '
            'Consider other important gaps; finish with honest gaps when further material gain is unlikely. '
            'Directions are navigation metadata, not required action fields.'
        )
    return frontier


def _question_workspace(state, *, finalizing=False):
    from .memory import fact_memory_id

    data = state.data
    rid = data.get('active_research_direction')
    row = data.get('research_directions', {}).get(rid, {})
    attempts = research_path.attempts(state)
    last = attempts[-1][1] if attempts else {}
    intent = last.get('question') or (row.get('questions') or [None])[-1]
    active = _check(state, intent)
    active_q = active['question'] if active else None
    frontier = _question_frontier(state, data, rid, active_q, finalizing)

    from . import research_gain

    linked = set(links(data, rid)['fact']) if rid else set()
    supported = [
        dict(question_id=fact_memory_id(c['question']), question=c['question'][:180], status=c['status'])
        for c in data.get('fact_checks', [])
        if c['status'] == 'supported' and fact_memory_id(c['question']) in linked
    ]
    goal = dict(question=active_q, direction_id=rid, objective=row.get('label'))
    if intent and not active:
        goal['temporary_intent'] = intent[:180]
    if active:
        goal['question_status'] = active['status']
    if active and _deferral(state, active):
        goal['question_deferred'] = True
    return dict(
        goal=goal,
        progress=dict(
            substantive_gain=research_gain.summary(state),
            operational_progress=data.get('research_progress', {}),
            supported_questions=supported,
        ),
        frontier=frontier,
    )


def question_attempts(state, check):
    """Reuse accepted actions, including a question's explicit rename history."""
    names = {check['question'], *check.get('replaces', [])}
    return [
        a
        for a in state.data.get('actions', [])
        if a.get('action') in {'search', 'read_source'}
        and (
            a.get('question') in names
            or not a.get('question')
            and (a.get('query') in names or a.get('gap') in names)
        )
    ]


def _question_step(state, check, checks, cached_candidates, query_read_feedback):
    """Suggest one usable cached passage or the first targeted search."""
    question = check['question']
    attempts = question_attempts(state, check)
    candidates = cached_candidates(
        state, dict(question=question, fact_checks=checks), max_chars=min(1600, state.config.max_read_chars)
    )
    candidate = next(
        (
            c
            for c in candidates
            if not query_read_feedback(state, c['source_id'], question, question=question)
        ),
        None,
    )
    if candidate:
        span = candidate['spans'][-1]
        return dict(
            question=question,
            remedy='read_source'
            if candidate['reading_status'] == 'cached_unread'
            else 'review_passage',
            source=candidate['source_id'],
            version=candidate['version'],
            location=dict(block=span['block'], offset=span['start']),
            reason='Check this candidate against the question; cite useful shown support in fact_checks.',
        )
    if not any(a['action'] == 'search' for a in attempts) and (
        state.data['usage']['search'] < state.config.max_search_requests
        and len(state.data['read_sources']) < state.config.max_read_sources
    ):
        return dict(
            question=question,
            remedy='search',
            reason='No usable cached match; this task question has no recorded targeted search.',
        )
    return None


def research_steps(state, checks=None, *, report=None, plan=None):
    """One question-driven route for ordinary decisions and a proposed finish.

    These are navigation suggestions, never evidence judgments or tool execution.
    Candidate text is presented only by the normal, budgeted decision context.
    """
    from .progress import query_read_feedback
    from .retrieval import cached_candidates
    from .scope import coverage, ordered_checks
    from .scope_schedule import schedule

    checks = ordered_checks(state, checks)
    report = report or coverage(state, checks=checks)
    plan = plan or schedule(state, report)
    missing = {
        q
        for r in (report or {}).get('requirements', [])
        if (plan or r['required']) and r['status'] != 'supported'
        for q in [r['question'], *r['questions']]
    }
    steps = []
    for check in checks:
        if plan and plan.owner(check) not in plan.eligible:
            continue
        if check['status'] == 'supported' and not missing.intersection(
            {check['question'], *check.get('replaces', [])}
        ):
            continue
        step = _question_step(state, check, checks, cached_candidates, query_read_feedback)
        if step is not None:
            steps.append(step)
        if len(steps) == MAX_RESEARCH_STEPS:
            break
    return steps
