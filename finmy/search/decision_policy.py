"""Decision-time admissibility and one model-proposed fallback. No extra LLM call."""

from itertools import chain

from . import research_path, tool_contract
from .policy_limits import REJECTION_LIMIT as LIMIT
from .protocol import normalize_read_cursor
from .question_plan import _check as _check
from .question_plan import _deferral as _deferral
from .question_plan import _question_activity as _question_activity
from .question_plan import _question_workspace
from .question_plan import question_attempts as question_attempts
from .question_plan import record_deferrals as record_deferrals
from .question_plan import reopen_question as reopen_question
from .question_plan import research_steps as research_steps
from .question_plan import resolve_question as resolve_question
from .research_direction import question_driven, source_id
from .scope_schedule import schedule
from .structural_memory import links

REVIEW_FIELDS = {'priority_passages', 'fact_checks', 'passage_exclusions'}


def enabled(state):
    opts = getattr(state.config, 'research_direction', {})
    return opts.get('enabled', False) and opts.get('version') == 'v2' and opts.get('decision_policy', True)


def v2(state):
    opts = getattr(state.config, 'research_direction', {})
    return opts.get('enabled', False) and opts.get('version') == 'v2'


class _BudgetExhausted(ValueError):
    """Valid arguments for an operation with no remaining allowance."""


def _validate_fields(state, a, kind):
    common = {'action', 'question', 'gap', 'direction_id', 'direction_label'} | REVIEW_FIELDS
    allowed = common | (
        {'query', 'provider_queries'}
        if kind == 'search'
        else {'source', 'query', 'location', 'reading_mode', 'block', 'offset'}
    )
    if set(a) - allowed:
        raise ValueError('Unknown research action fields: ' + ', '.join(sorted(set(a) - allowed)))
    if 'direction_label' in a and (
        not isinstance(a['direction_label'], str) or not a['direction_label'].strip()
    ):
        raise ValueError('direction_label must be nonempty text')
    if len(a.get('direction_label', '')) > 240:
        raise ValueError('direction_label must be at most 240 characters')
    if 'direction_id' in a and (
        not isinstance(a['direction_id'], str)
        or a['direction_id'] not in state.data.get('research_directions', {})
    ):
        raise ValueError('Unknown direction_id')


def _check_budget_and_source(state, a, kind):
    if kind == 'search':
        if state.data['usage']['search'] >= state.config.max_search_requests:
            raise _BudgetExhausted('Search request budget exhausted')
    else:
        from urllib.parse import urlsplit

        sid = source_id(state, a)
        if sid not in state.data['sources'] and urlsplit(a['source']).scheme not in ('http', 'https'):
            raise ValueError('Unknown source ID')
        if (
            sid not in state.data['read_sources']
            and len(state.data['read_sources']) >= state.config.max_read_sources
        ):
            raise _BudgetExhausted('Source reading budget exhausted')


def _validate(state, a):
    if not isinstance(a, dict) or a.get('action') not in ('search', 'read_source'):
        raise ValueError('Research fallback must be a flat search/read_source action')
    a = resolve_question(state, dict(a))
    kind = a['action']
    _validate_fields(state, a, kind)
    if kind == 'read_source':
        a = normalize_read_cursor(state, a)
    rule = tool_contract.arguments(state.config, kind, follow_up=bool(state.data['usage']['search']))
    tool_contract.validate(rule, a)
    _check_budget_and_source(state, a, kind)
    return a


def _candidates(state, action, rejected):
    """Validate lazily so an unused fallback cannot emit cursor or error events."""
    primary = dict(action)
    fallback = primary.pop('fallback_action', None)
    options = [('primary', primary)]
    if fallback is not None:
        options.append(('fallback', fallback))
    for which, candidate in options:
        try:
            if which == 'fallback' and (
                not isinstance(candidate, dict) or set(candidate) & (REVIEW_FIELDS | {'fallback_action'})
            ):
                raise ValueError('Fallback cannot contain evidence decisions or another fallback')
            chosen = _validate(state, candidate)
        except ValueError as exc:
            kind = 'budget_exhausted' if isinstance(exc, _BudgetExhausted) else 'invalid_arguments'
            rejected.append(dict(candidate=which, reason=str(exc), kind=kind))
            continue
        yield which, chosen


class Proposals:
    """Check arguments once. Defer path checks until earlier reads have been credited."""

    def __init__(self, state, action):
        self.rejected = []
        candidates = _candidates(state, action, self.rejected)
        first = next(candidates, None)
        self.repair_only = first is None and all(r['kind'] == 'invalid_arguments' for r in self.rejected)
        self.valid = chain((first,), candidates) if first else ()


def choose(state, action, *, proposals=None):
    """Return (selected action, feedback). No acquisition or evidence mutation."""
    proposals = proposals or Proposals(state, action)
    rejected = proposals.rejected
    path_rejected = False
    plan = schedule(state)
    for which, chosen in proposals.valid:
        # A change of assignment is not an exhausted evidentiary path.
        if plan and (reason := plan.check(chosen)):
            rejected.append(dict(candidate=which, reason=reason, kind='scope_schedule'))
            continue
        blocked = research_path.guard(state, chosen)
        if blocked:
            path_rejected = True
            from .research_gain import enabled as gain_enabled

            if gain_enabled(state):
                blocked = research_path.record_rejection(state, chosen, blocked)
            rejected.append(dict(candidate=which, **blocked))
            continue
        if which == 'fallback':
            chosen.update({k: action[k] for k in REVIEW_FIELDS if k in action})
        if rejected:
            state.trace(dict(action='research_action_selected', selected=which, rejected=rejected))
        return chosen, None
    return _reject_proposals(state, proposals, rejected, path_rejected)


def _reject_proposals(state, proposals, rejected, path_rejected):
    """Count a blocked decision once, regardless of the number of rejected paths."""
    count = state.data.get('research_policy_rejections', 0) + int(path_rejected)
    state.data['research_policy_rejections'] = count
    feedback = dict(
        kind='research_actions_rejected',
        operation_deferred=True,
        rejected=rejected,
        consecutive_rejections=count,
        hint='Do not resubmit the exhausted path. Choose a new admissible action, '
        'or supply a valid alternative in fallback_action. Unresolved questions remain open.',
    )
    if question_driven(state):
        feedback['hint'] = (
            'Return to the factual gap, not the document-specific query. Choose an independent '
            'evidentiary route or another worthwhile gap; defer an existing low-yield question if appropriate. '
            'A repeated path rejection is not a new lead. Do not invent a fallback or a new fact check.'
        )
    if proposals.repair_only:
        feedback['repair_only'] = True
        feedback['hint'] = 'Keep the same question. ' + rejected[0]['reason']
        if rejected[0]['reason'].startswith('Choose query OR location'):
            feedback['hint'] = (
                'Keep the same question. Fix only the reading selector. For a keyword lookup '
                'send query without location/block/offset. For a cursor send location without '
                'query. Put the factual question in question. This was not a failed source.'
            )
    elif any(r.get('kind') == 'scope_schedule' for r in rejected):
        feedback['hint'] = 'Use an eligible original question from core_scope for the action and fallback, or finish.'
    elif not path_rejected:
        feedback['hint'] = 'Check the remaining tool budgets. Choose an available action or finish with gaps.'
    state.trace(dict(action='research_actions_rejected', **{k: v for k, v in feedback.items() if k != 'kind'}))
    state.save()
    return None, feedback


def stop(state):
    return enabled(state) and state.data.get('research_policy_rejections', 0) >= LIMIT


def _alternative_questions(state, data, checks, active):
    # Offer grounded alternatives from existing candidate metadata and unresolved
    # checks, not benchmark questions or program-invented web queries.
    from .research_path import focus

    attempted = {a.get('source_id') for _, a in research_path.attempts(state)}
    available = []
    open_checks = [(i, c) for i, c in checks.items() if c['status'] != 'supported']
    open_checks.sort(key=lambda x: (x[0] in links(data, active)['fact'], x[0]))
    for qid, c in open_checks[:6]:
        q = focus(c['question'])
        candidates = []
        for sid, entry in data['sources'].items():
            if sid in attempted or entry.get('status') == 'fetch_failed':
                continue
            clues = ' '.join(
                [
                    entry.get('title') or '',
                    *[
                        str(d.get(k) or '')
                        for d in entry.get('discoveries', [])[-2:]
                        for k in ('snippet', 'summary', 'query')
                    ],
                ]
            )
            overlap = len(q & focus(clues))
            if overlap >= min(2, len(q)) and overlap:
                candidates.append((overlap, sid))
        available.append(
            dict(
                question_id=qid,
                question=c['question'][:160],
                untried_source_ids=[sid for _, sid in sorted(candidates, key=lambda x: (-x[0], x[1]))[:2]],
                note='Candidate leads only; verify relevance and evidence independently.',
            )
        )
    return available


def view(state):
    from .memory import fact_memory_id

    data = state.data
    checks = {fact_memory_id(c['question']): c for c in data.get('fact_checks', [])}
    active = data.get('active_research_direction')
    rows = []
    directions = data.get('research_directions', {})
    paths = research_path.workspace(state, limit=10)
    for rid in sorted(directions, key=lambda k: (k != active, len(directions[k]['attempts']), k))[:8]:
        r = directions[rid]
        associated = links(data, rid)
        # Questions remain independent, including planned vs completed and
        # speaker-specific requirements. No automatic fact merge or verification.
        qs = [
            dict(
                question_id=i,
                question=checks[i]['question'][:160],
                status=checks[i]['status'],
                detail=checks[i].get('detail', '')[:130],
            )
            for i in associated['fact']
            if i in checks
        ]
        qs.sort(key=lambda q: q['status'] == 'supported')
        rows.append(
            dict(
                direction_id=rid,
                objective=r['label'],
                attempts=len(r['attempts']),
                questions=qs[:4],
                question_count=len(qs),
                evidence_ids=associated['evidence'][:4],
                recent_intent=(r.get('questions') or [''])[-1][:140],
                paths=[p['path_id'] for p in paths['paths'] if rid in p['direction_ids']],
            )
        )
    available = _alternative_questions(state, data, checks, active)
    return dict(
        active=active,
        directions=rows,
        total_directions=len(directions),
        **paths,
        alternative_questions=available,
        consecutive_rejections=data.get('research_policy_rejections', 0),
        instruction=(
            'Keep objective separate from each atomic question and source path. Reuse direction_id; '
            'question_id identifies an existing fact check (or provide question text). A supported transaction fact '
            'does not answer a speaker-specific explanation. Exhausted paths apply across direction IDs; '
            'continue via a new source, unread position or materially new matching query. '
            'Do not repeatedly rephrase an exhausted path. Review originals normally; recall direction for complete attempt history.'
            + (
                ' Give one optional flat fallback_action (search/read_source with its own fields, no evidence decisions) '
                'alongside the ordinary top-level action. Only one action executes.'
                if enabled(state)
                else ''
            )
        ),
    )


def workspace_view(state, *, finalizing=False):
    """Three-part working view; the complete state remains in the registries."""
    if question_driven(state):
        return _question_workspace(state, finalizing=finalizing)
    from . import research_gain
    from .memory import fact_memory_id

    data = state.data
    rid = data.get('active_research_direction')
    directions = data.get('research_directions', {})
    row = directions.get(rid, {})
    linked = set(links(data, rid)['fact']) if rid else set()
    checks = data.get('fact_checks', [])
    ordered = sorted(
        checks, key=lambda c: (fact_memory_id(c['question']) not in linked, c['status'] == 'supported')
    )

    # Compact references are navigation hints, not another fact database.
    def ref(c):
        return dict(question_id=fact_memory_id(c['question']), question=c['question'][:180], status=c['status'])

    opened = [ref(c) for c in ordered if c['status'] != 'supported']
    supported = [
        ref(c) for c in ordered if c['status'] == 'supported' and fact_memory_id(c['question']) in linked
    ]
    gain = research_gain.summary(state)
    progress = dict(
        substantive_gain=gain,
        operational_progress=data.get('research_progress', {}),
        supported_questions=supported,
    )
    frontier = dict(open_questions=opened)
    if not finalizing:
        frontier['paths'] = research_path.frontier_paths(state, rid)
        frontier['other_directions'] = [
            dict(direction_id=k, objective=v['label']) for k, v in directions.items() if k != rid
        ]
    return dict(
        goal=dict(direction_id=rid, objective=row.get('label'), question=(row.get('questions') or [None])[-1]),
        progress=progress,
        frontier=frontier,
    )
