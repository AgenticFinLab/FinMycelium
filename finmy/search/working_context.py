"""Project a search state into the model view, preserving insertion order."""

import json
from copy import deepcopy

from . import decision_policy, finalization, memory_trace, reflexion, research_gain
from . import research_direction as directions
from .context_excerpts import add_excerpts
from .html import navigation_hints
from .inspection import presentation_queue, presented_ranges, review_context
from .memory import project_memory
from .metadata import publication_metadata
from .policy_limits import finalization_reserve
from .progress import provider_observations
from .prompt import SYSTEM_PROMPT
from .protocol import model_context
from .reading import read_coverage
from .sources import SourceStore, canonical_url
from .stopping import Decision
from .tools import search_constraints


def context_sizes(context, serialize, *, state=None, system=None):
    serialized = serialize(context)
    sizes = dict(
        total_chars=len(serialized),
        components={k: len(json.dumps(v, ensure_ascii=False)) for k, v in context.items()},
    )
    if system is not None:
        from .token_ledger import profile

        sizes['token_profile'] = profile(
            system, serialized, compact='memory_view' in context or 'context_compaction' in context
        )
    if state is not None:
        from .memory_trace import report

        sizes['memory_trace'] = report(state, context, serialized)
    if 'context_compaction' in context:
        sizes['compaction'] = {k: v for k, v in context['context_compaction'].items() if k != 'note'}
    if 'memory_view' in context:
        sizes['memory'] = {k: v for k, v in context['memory_view'].items() if k != 'instruction'}
    return sizes


def _passage_groups(source):
    """Share annotations without merging ranges, claims, roles or source versions."""
    groups = {}
    for mark in source.pop('priority_passages', []):
        annotation = {k: v for k, v in mark.items() if k not in {'block', 'start', 'end'}}
        for key in ('source_id', 'version'):
            if annotation.get(key) == source.get(key):
                annotation.pop(key, None)  # Inherited from the enclosing source.
        key = json.dumps(annotation, ensure_ascii=False, sort_keys=True)
        group = groups.setdefault(key, dict(annotation, locations=[]))
        group['locations'].append({k: mark[k] for k in ('block', 'start', 'end')})
    if groups:
        source['saved_passage_groups'] = list(groups.values())


def _compact_source(source):
    """Remove duplicate annotations on the detached copy only."""
    progress = source.get('read_progress')
    if isinstance(progress, dict):
        # Ranked IDs/scores are implementation diagnostics. Keep candidate
        # locations, cursor, query, match status and all navigation hints.
        progress.pop('ranking', None)
        if progress.get('version') == source.get('version'):
            progress.pop('version', None)
    acquisition = source.get('acquisition')
    if isinstance(acquisition, dict):
        for key in ('started_at', 'duration_seconds', 'raw_sha256', 'artifact', 'previous_version'):
            acquisition.pop(key, None)
        if acquisition.get('navigation') == source.get('navigation'):
            acquisition.pop('navigation', None)
    # Keep both discovery clues whenever their contents differ.
    for lead in source.get('leads', []):
        if lead.get('summary') == lead.get('snippet'):
            lead.pop('summary', None)
    _passage_groups(source)


def compact_context(context, serialize, *, system_chars, max_chars, reserve_chars=0):
    """Compact before excerpt allocation, at 75% of the existing character ceiling.

    The persistent state is authoritative. This projection never edits it, hides a
    source/question, summarizes factual prose, or records text as read. Recompute
    on each decision (including resume) so new statuses cannot become stale notes.
    reserve_chars accounts for the upcoming shared excerpt/review allowance.
    """
    before = system_chars + len(serialize(context))
    if before + reserve_chars < max_chars * 0.75 or 'context_compaction' in context:
        return context
    compact = deepcopy(context)
    for source in compact.get('sources', []):
        _compact_source(source)
    compact['context_compaction'] = dict(
        strategy='lossless_annotations_and_diagnostic_clearing',
        before_chars=before,
        after_chars=0,
        saved_chars=0,
        note='Full records remain persisted. All sources and fact checks remain visible. '
        'Saved passage groups inherit source_id/version from their source; each '
        'location retains the shared annotations. They are already selected, '
        'not newly shown originals. Omitted ranking diagnostics are not evidence.',
    )
    # Include this report and JSON encoding in the measured request size.
    report = compact['context_compaction']
    for _ in range(8):
        after = system_chars + len(serialize(compact))
        if after == report['after_chars']:
            break
        report.update(after_chars=after, saved_chars=before - after)
    return compact if report['saved_chars'] > 0 else context


def _model_task(task):
    """Drop only catalog copies already present in this person-event request."""
    catalog = task.get('catalog', {})
    if catalog.get('kind') != 'person_event':
        return task
    view = catalog.copy()
    # search_task joins full sections with blank lines. A recovery question
    # may follow the plan, so the final section need not end the query.
    plan = task['query_text'].partition(
        '\n\nPlanning context below guides research and is not source evidence:\n\n'
    )[2]
    if plan:
        plan = '\n\n' + plan + '\n\n'
        for key in ('description', 'connection', 'further_research'):
            value = catalog.get(key)
            if isinstance(value, str) and value and f'\n\n{value}\n\n' in plan:
                view.pop(key)
        leads = catalog.get('source_leads')
        if (
            leads
            and '\n\nSource leads (to verify):\n\n' + json.dumps(leads, ensure_ascii=False) + '\n\n' in plan
        ):
            view.pop('source_leads')
    if isinstance(catalog.get('seed_urls'), list) and catalog['seed_urls'] == task.get('seed_urls'):
        view.pop('seed_urls')
    return dict(task, catalog=view)


def research_attempts(state):
    """Compact question history survives the recent-action window and finalization.

    These are attempted operations, not assertions of support or exhaustive reading.
    """
    searches, questions = [], {}
    urls = {entry['url']: sid for sid, entry in state.data['sources'].items()}
    for action in state.data.get('actions', []):
        if action.get('action') == 'search':
            item = {k: action[k] for k in ('query', 'gap', 'provider_queries', 'question') if k in action}
            if item not in searches:
                searches.append(item)
        elif action.get('action') == 'read_source' and action.get('query'):
            sid = action.get('source')
            if sid not in state.data['sources']:
                try:
                    sid = urls.get(canonical_url(sid))
                except (ValueError, TypeError):
                    continue
            if sid in state.data['sources']:
                values = questions.setdefault(sid, [])
                if action['query'] not in values:
                    values.append(action['query'])
    return searches, questions


def build_context(state, decision: Decision, *, compact=compact_context):
    """Order matters for serialized requests, prefix caching and context fit."""
    from .topic import POLICY

    located = state.data.get('retrieval_plan', {}).get('policy') == POLICY
    searches, questions = research_attempts(state)
    queued, fresh_count = presentation_queue(state)

    sources, documents = _source_catalog(state, questions, queued, located, decision.finalizing)
    context = _base_view(state, decision, searches, sources)
    _add_workspace(state, context, decision)
    context = _project(state, context, queued, compact)
    return add_excerpts(
        state,
        context,
        decision,
        sources=sources,
        documents=documents,
        questions=questions,
        queued=queued,
        fresh_count=fresh_count,
        located=located,
    )


def _source_summary(sid, entry, match, reviewed, questions, finalizing):
    source = dict(
        source_id=sid,
        url=entry['url'],
        title=entry['title'],
        status=entry['status'],
        reviewed=reviewed,
        read_progress=entry.get('read_progress'),
        last_read=entry.get('last_read'),
        reading_questions_attempted=questions.get(sid, []),
    )
    publication = publication_metadata(entry)
    if publication['publication_candidates']:
        source.update(
            published_at=publication['published_at'], publication_status=publication['publication_status']
        )
    source['body_available'] = bool(entry.get('version')) and entry['status'] in {'success', 'partial'}
    source['acquisition_state'] = (
        'obtained'
        if source['body_available']
        else 'access_failed'
        if entry['status'] == 'fetch_failed'
        else 'parse_failed'
        if entry.get('version')
        else 'not_attempted'
    )
    if match in {'mismatch', 'uncertain'}:
        source.update(target_match=match, reviewed=False)
        if match == 'mismatch':
            source['body_available'] = False
    if entry.get('document_metadata'):
        source['navigation'] = navigation_hints(entry['document_metadata'], limit=3 if finalizing else 6)
    if entry.get('acquisition_attempts'):
        source['acquisition'] = list(entry['acquisition_attempts'].values())[-1]
    return source


def _add_source_hints(source, entry, reviewed, finalizing):
    if not reviewed or source.get('unread_saved_chars', 0):
        # Keep discovery hints for uncached candidates as well as cached ones.
        # Short hints survive finalization so unresolved leads can be named;
        # they are never treated as inspected evidence or fetched implicitly.
        limit = 160 if finalizing else 350
        source['leads'] = [
            {k: str(d.get(k) or '')[:limit] for k in ('provider', 'query', 'snippet', 'summary')}
            for d in entry['discoveries'][-1 if finalizing else -2 :]
        ]
    if entry.get('status') == 'fetch_failed':
        source['fetch_error'] = entry.get('error_type', 'Acquisition failed')
        source['acquisition_error'] = entry.get('fetch_error')
        source['fetch_attempts'] = len(entry.get('fetch_attempts', []))
    # Do not spend the decision context on empty optional fields or repeat
    # a title already shown in the candidate. Full metadata stays on disk.
    for key in ('last_read', 'reading_questions_attempted'):
        if not source.get(key):
            source.pop(key, None)
    if finalizing:
        # Finish cannot read again; visited ranges/counts already establish
        # inspection. Cursor details need not displace final source choices.
        source.pop('read_progress', None)
        source.pop('last_read', None)
    navigation = source.get('navigation', {})
    if navigation.get('title') == source['title']:
        navigation.pop('title', None)
    if not navigation:
        source.pop('navigation', None)


def _source_catalog(state, questions, queued, located, finalizing):
    sources, documents = [], {}
    store = SourceStore(state)
    for sid, entry in state.data['sources'].items():
        match = store.target_match(sid)
        reviewed = any(
            r['version'] == entry.get('version') and r['end'] > r['start'] for r in entry.get('read_ranges', [])
        )
        # An uncertain match keeps local coverage, even though the summary
        # reports reviewed=False. A mismatch also rules out loading the body.
        if match == 'mismatch':
            reviewed = False
        source = _source_summary(sid, entry, match, reviewed, questions, finalizing)
        if reviewed or source['body_available']:
            document = store.document(sid)
            source['saved_chars'], source['read_chars'] = read_coverage(document, entry.get('read_ranges', []))
            source['unread_saved_chars'] = source['saved_chars'] - source['read_chars']
            if located:
                _, source['shown_chars'] = read_coverage(
                    document, presented_ranges(state, sid, entry['version'])
                )
                unseen_chars = sum(r['end'] - r['start'] for r in queued if r['source_id'] == sid)
                if unseen_chars:
                    source['tool_returned_unpresented_chars'] = unseen_chars
        if reviewed:
            documents[sid] = document
            source['version'] = entry['version']
            source['priority_passages'] = [
                p
                for p in state.data.get('priority_passages', [])
                if p['source_id'] == sid and p['version'] == entry['version']
            ]
        _add_source_hints(source, entry, reviewed, finalizing)
        sources.append(source)

    return sources, documents


def _base_view(state, decision, searches, sources):
    finalizing, finalization_reason = decision.finalizing, decision.reason
    remaining_model = decision.remaining_model
    feedback = state.data.get('feedback')
    if isinstance(feedback, dict):
        # Original ranges are rendered once under the shared excerpt budget below.
        # Older checkpoints may contain copies from obsolete preview/finish paths.
        feedback = {k: v for k, v in feedback.items() if k not in {'spans', 'body_previews', 'candidates'}}
        if isinstance(feedback.get('reading'), dict):
            feedback = dict(feedback, reading={k: v for k, v in feedback['reading'].items() if k != 'ranking'})
    from .source_recovery import lead_reviews

    # The targeted question is in query_text. Parent IDs, budgets and notes are local audit data.
    task = {
        k: v
        for k, v in state.data['task'].items()
        if k not in {'supersedes_search', 'search_ancestors', 'recovery', 'lineage_limits'}
    }
    context = dict(
        source_leads=lead_reviews(state),
        task=task,
        sources=sources,
        feedback=feedback,
        evidence_feedback=state.data.get(
            'evidence_feedback', dict(priority_passages=state.data.get('priority_feedback'))
        ),
        provider_observations=provider_observations(state),
        research_progress=state.data.get('research_progress'),
        search_attempts=searches,
        finalization_reason=finalization_reason,
        reading_summary=dict(
            candidates=len(sources),
            inspected=sum(s['reviewed'] for s in sources),
            unread_candidates=sum(not s['reviewed'] for s in sources),
            saved_unread=sum(s['body_available'] and not s['reviewed'] for s in sources),
            unfetched_candidates=sum(
                not s['reviewed'] and not s['body_available'] and s['status'] == 'unread' for s in sources
            ),
            fetch_failed=sum(s['status'] == 'fetch_failed' for s in sources),
            parse_failed=sum(s['acquisition_state'] == 'parse_failed' for s in sources),
        ),
        phase='finalize' if finalizing else 'research',
        allowed_actions=['finish'] if finalizing else ['search', 'read_source', 'finish'],
        tool_constraints={} if finalizing else search_constraints(state.config),
        remaining=dict(
            search=state.config.max_search_requests - state.data['usage']['search'],
            read_sources=state.config.max_read_sources - len(state.data['read_sources']),
            model=remaining_model,
        ),
        finalization_calls_reserved=finalization_reserve(state.config),
        prior_actions=[]
        if finalizing
        else [
            {
                k: v
                for k, v in a.items()
                if k not in {'priority_passages', 'fact_checks', 'person_evidence', 'passage_exclusions'}
            }
            for a in state.data.get('actions', [])[-6:]
        ],
    )

    return context


def _add_workspace(state, context, decision):
    task = context['task']
    finalizing, recovery_steps = decision.finalizing, decision.recovery_steps
    gain_enabled = decision.gain_enabled
    if state.data.get('retrieval_plan'):
        context['retrieval_plan'] = state.data['retrieval_plan']
        context['retrieval_guidance'] = (
            'Use the facets as separate reading/search questions; pursue the current evidence gap. '
            'Exclusions are constraints, not positive queries. Local lexical no_match is not absence of evidence; '
            'use an explicit original location for indirect personal statements or unfamiliar aliases.'
        )
    if recovery_steps and not finalizing:
        context['source_recovery'] = dict(
            next_steps=recovery_steps,
            instruction='Use ordinary search/read_source within existing budgets. Keep gap and any question; '
            'form a focused query from query_hint. Other fields are navigation, not arguments. '
            'Inspect usable originals before finish; attempts alone do not support facts.',
        )
    if state.data.get('fact_checks'):
        # Saved citations remain in state; do not repeat their coordinates beside
        # the existing source marks on every decision call.
        from .scope import ordered_checks

        context['fact_checks'] = [
            {k: c[k] for k in ('question', 'status', 'source_ids', 'detail')} for c in ordered_checks(state)
        ]
    if state.data.get('scope_contract'):
        from .question_plan import research_steps
        from .scope import coverage, targets
        from .scope_schedule import schedule

        report = coverage(state)
        context['core_scope'] = dict(
            ready=report['ready'],
            requirements=[
                {k: r[k] for k in ('question', 'required', 'status', 'detail')} for r in report['requirements']
            ],
            document_clues=targets(state),
            instruction=(
                'Prioritize the central event and the named person’s action or statement. Assess each required '
                'question separately with located, selected original text. A passage may support both when its '
                'wording establishes both. Keep unresolved secondary questions in fact_checks. '
                'Verify archive number, reporting year and target page; similar titles do not prove document identity. '
                'Document clues only guide navigation. Distinguish speakers, contributors and decision-makers. '
                'Membership alone cannot establish personal decisions or payments. Flag disputed attribution. '
                'Use insufficient if a required question still lacks original support. Secondary gaps alone allow delivery.'
            ),
        )
        plan = schedule(state, report)
        if plan:
            core = context['core_scope']
            core['schedule'] = plan.project(core['requirements'], finalizing=finalizing)
        if not finalizing:
            context['next_research_steps'] = research_steps(state, report=report, plan=plan)
    if gain_enabled:
        context['research_workspace'] = decision_policy.workspace_view(state, finalizing=finalizing)
        scheduling = context.get('core_scope', {}).get('schedule')
        if scheduling and not finalizing:
            workspace = context['research_workspace']
            workspace['goal'] = dict(
                question=scheduling['assigned_question'], objective='Use the eligible questions in core_scope.'
            )
        context['information_gain_guidance'] = research_gain.guidance(state)
        reset = reflexion.offer(state, finalizing=finalizing)
        if reset:
            context['context_reset'] = reset
        if not finalizing:
            notes = reflexion.notes(state)
            if notes:
                context['strategy_notes'] = notes
        if finalizing:
            context['finalization_guidance'] = finalization.finish_guidance(task)
    elif state.config.research_direction.get('enabled', False):
        context['research_directions'] = (
            decision_policy.view(state) if decision_policy.v2(state) else directions.view(state)
        )
    if state.config.adaptive_reading.get('enabled', False) and not finalizing:
        context['reading_policy'] = (
            'read_source accepts reading_mode: auto (default), full (cursor, '
            'paginate with next_location), section (query with bounded adjacent context), or focused '
            '(existing query retrieval). Auto reads short selected documents in full; partial '
            'acquisition remains partial. Read is not selection: judge all shown originals.'
        )


def _project(state, context, queued, compact):
    task = context['task']
    # The persistent ledger remains complete; only its model-facing projection
    # is paged. Reserve the existing excerpt allowance before loading details.
    if getattr(state, '_rank_trace', None) is not None:
        # A rebuilt view supersedes the draft, including its retrieval results.
        state._rank_trace = []
        state._memory_before = memory_trace.snapshot(context)
    memory_args = dict(
        system_chars=len(SYSTEM_PROMPT),
        max_chars=state.config.max_model_context_chars,
        reserve_chars=max(3200, state.config.max_read_chars) + 2048,
    )
    if state.config.memory_mode == 'tiered':
        context['task'] = _model_task(task)
        context = project_memory(context, state, model_context, queued=queued, **memory_args)
    if 'memory_view' not in context:
        # Identical legacy behavior for the control arm and small states.
        context = compact(
            context,
            model_context,
            system_chars=len(SYSTEM_PROMPT),
            max_chars=state.config.max_model_context_chars,
            reserve_chars=max(3200, state.config.max_read_chars) + 1024,
        )
    review_context(state, context, model_context, len(SYSTEM_PROMPT))

    return context
