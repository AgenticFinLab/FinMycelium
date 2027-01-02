"""Bounded, rebuildable working memory over the authoritative SearchState.

No memory record is evidence by itself. The original source/inspection/selection
ledgers remain the only authority for reads, coordinates, and final handoff.
This module never writes state, fetches a URL, or records presentation.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import re


# A soft *working-window* target, not a new provider/model or read budget.
WORKING_TARGET = 168_000
RECALL_LIMIT = 8_000
SOURCE_DETAILS = 4
FACT_DETAILS = 6


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


def _key(prefix, value):
    return prefix + '-' + hashlib.sha256(_json(value).encode()).hexdigest()[:24]


def fact_memory_id(question):
    return _key('Q', question)


def _location(mark):
    return {k: mark[k] for k in ('source_id', 'version', 'block', 'start', 'end')}


def evidence_memory_id(mark):
    return _key('E', _location(mark))


def _records(data, kind):
    """Records are derived from persisted data, never a second mutable store."""
    if kind == 'source':
        return {sid: entry for sid, entry in data.get('sources', {}).items()}
    if kind == 'fact':
        return {fact_memory_id(c['question']): c for c in data.get('fact_checks', [])}
    if kind == 'evidence':
        result = {}
        for mark in data.get('priority_passages', []):
            mid = evidence_memory_id(mark)
            row = result.setdefault(mid, dict(location=_location(mark), marks=[]))
            row['marks'].append(mark)
        return result
    if kind == 'direction':
        return dict(data.get('research_directions', {}))
    if kind == 'path':
        return dict(data.get('research_path_rejections', {}))
    if kind == 'gain':
        # Preserve legacy per-call IDs and expose individual gain references
        # used by semantic comparisons without copying the authoritative ledger.
        rows = {f'G-{r["call"]:06d}':r for r in data.get('substantive_progress',{}).get('history',[])}
        if data.get('config',{}).get('research_direction',{}).get('embedding',{}).get('enabled'):
            rows.update({f'G-{r["call"]:06d}-{i+1:03d}':claim
                         for r in data.get('substantive_progress',{}).get('history',[])
                         for i,claim in enumerate(r.get('accepted',[]))})
        # Review IDs are addressable through the existing gain registry; there
        # is no second knowledge store. Full records remain in SearchState.
        progress = data.get('substantive_progress', {})
        for link in progress.get('additional_sources', []):
            gid = link['gain_id']
            if gid in rows:
                row = dict(rows[gid])
                row['additional_sources'] = row.get('additional_sources', []) + [link['source']]
                rows[gid] = row
        rows.update(progress.get('semantic_review_records', {}))
        from .research_gain import review_id
        rows.update({p.get('id') or review_id(p['claim']): p for p in progress.get('semantic_pending', [])})
        return rows
    if kind == 'history':
        # Do not include recall itself: paging through history must not create
        # more history results or make its own cursor stale.
        result = {f'H-{i+1:06d}': action for i, action in enumerate(data.get('actions', []))
                  if action.get('action') != 'recall'}
        for key in ('finish_gap_review', 'finish_delivery_review'):
            if key in data:
                result['H-' + key] = data[key]
        return result
    raise ValueError('recall type must be fact, source, evidence, history, direction, path or gain')


def _terms(text):
    return set(re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', str(text).lower()))


def _score(query, value):
    q = _terms(query)
    return len(q & _terms(value)) / max(1, len(q))


def _searchable(kind, record):
    if kind == 'source':
        clues = ' '.join(str(d.get(k, '')) for d in record.get('discoveries', [])
                         for k in ('query', 'snippet', 'summary'))
        return ' '.join((str(record.get('title', '')), str(record.get('url', '')), clues))
    if kind == 'fact':
        return ' '.join((record['question'], record.get('detail', ''),
                         ' '.join(record.get('replaces', []))))
    if kind == 'gain' and 'detail' in record:
        return str(record['detail'])
    if kind == 'gain' and 'claim' in record:
        return str(record['claim'].get('detail', '')) + ' ' + str(record.get('status', 'pending'))
    if kind == 'direction':
        return ' '.join([record.get('label',''), *record.get('questions',[])])
    if kind == 'history':
        return ' '.join(str(record.get(k, '')) for k in ('action','question','query','gap','source','kind'))
    return _json(record)


def _recall_keys(state, action, kind, records):
    """Resolve aliases and rank the complete result before pagination."""
    ids, query = action.get('ids'), action.get('query')
    if ids is not None:
        aliases = {}
        if kind == 'fact':
            aliases = {
                fact_memory_id(old): mid for mid, row in records.items() for old in row.get('replaces', [])
            }
        resolved = []
        for mid in ids:
            canonical = mid if mid in records else aliases.get(mid)
            if canonical is None:
                raise ValueError('Unknown memory ID: ' + mid)
            resolved.append(canonical)
        return list(dict.fromkeys(resolved))
    if query is None:
        return list(records)  # Browse the entire registry in insertion order.

    from . import structural_memory

    if structural_memory.enabled(state):
        return structural_memory.rank(state, kind, records, query, linked=False)
    scored = [(mid, _score(query, _searchable(kind, row))) for mid, row in records.items()]
    return [mid for mid, score in sorted(scored, key=lambda item: (-item[1], item[0])) if score]


def _recall_position(cursor, fingerprint, total):
    index = offset = 0
    if cursor is not None:
        match = re.fullmatch(r'(R-[0-9a-f]{24}):(\d+):(\d+)', cursor) if isinstance(cursor, str) else None
        if not match or match[1] != fingerprint:
            raise ValueError('Memory cursor is invalid or records changed; restart this recall')
        index, offset = int(match[2]), int(match[3])
        if index >= total:
            raise ValueError('Memory cursor is outside the result set')
    return index, offset


def recall_memory(state, action):
    """Read a bounded page from local memory. No read/search counter is consumed.

    An oversized record is returned as an exact JSON fragment, with a cursor;
    the caller can recover the entire record, including all source coordinates.
    Cursor fingerprints reject changed result sets instead of silently skipping.
    """
    from .tool_contract import arguments, validate
    validate(arguments(state.config, 'recall'), dict(action, action='recall'))
    kind = action['type']
    records = _records(state.data, kind)
    if kind == 'gain' and 'ids' not in action:
        # A page request remains addressable by call ID, like any other decision.
        records = {mid: row for mid, row in records.items() if not row.get('recall_only')}
    keys = _recall_keys(state, action, kind, records)
    return _recall_page(state, action, kind, records, keys)


def _recall_page(state, action, kind, records, keys):
    fingerprint = _key('R', [kind, [(mid, records[mid]) for mid in keys]])
    index, offset = _recall_position(action.get('cursor'), fingerprint, len(keys))
    # Leave room for task/rules, feedback envelope and original evidence, even
    # with unusually small configured windows. All accounting is in characters.
    limit = min(RECALL_LIMIT, max(512, state.config.max_model_context_chars // 12))
    page = dict(kind='memory_recall', type=kind, total=len(keys), records=[], next_cursor=None,
                note='Saved memory, not newly read original evidence. Verify via read_source and original coordinates.')

    def cursor_for(i, o=0):
        return f'{fingerprint}:{i}:{o}' if i < len(keys) else None

    def fits(rows, next_cursor):
        # Use the same compact serializer as the tiered view, and account for
        # its full result envelope. No silent clipping of quoted JSON values.
        return len(_json(dict(page, records=rows, next_cursor=next_cursor))) <= limit

    while index < len(keys):
        mid = keys[index]
        record = records[mid]
        row = dict(memory_id=mid, record=record)
        if not offset and fits(page['records'] + [row], cursor_for(index+1)):
            page['records'].append(deepcopy(row))
            index += 1
            continue
        if page['records']:
            break
        # A single source/old action can be much larger than a working window.
        # Page that record losslessly, rather than failing or omitting fields.
        encoded = _json(record)
        if offset >= len(encoded):
            raise ValueError('Memory cursor is outside this record')
        lo, hi, best = 1, min(len(encoded)-offset, limit), 0
        while lo <= hi:
            n = (lo+hi)//2
            end = offset+n
            fragment = dict(memory_id=mid, json_fragment=encoded[offset:end],
                            start=offset, end=end, total_chars=len(encoded))
            following = cursor_for(index+1) if end == len(encoded) else cursor_for(index, end)
            if fits([fragment], following):
                best = n
                lo = n+1
            else:
                hi = n-1
        if best == 0:
            raise ValueError('Configured memory window cannot fit a recall record; use a larger context limit')
        end = offset+best
        page['records'].append(dict(memory_id=mid, json_fragment=encoded[offset:end],
                                    start=offset, end=end, total_chars=len(encoded)))
        if end == len(encoded):
            index, offset = index+1, 0
        else:
            offset = end
        break
    page['next_cursor'] = cursor_for(index, offset)
    return page


def _light_source(source):
    fields = ('source_id', 'title', 'status', 'target_match', 'reviewed', 'body_available', 'acquisition_state', 'fetch_error',
              'version', 'saved_chars', 'read_chars', 'shown_chars', 'unread_saved_chars',
              'tool_returned_unpresented_chars', 'published_at', 'publication_status')
    row = {k: source[k] for k in fields if k in source}
    if len(str(row.get('title', ''))) > 240:
        row['title_preview'] = row.pop('title')[:240]
    row['selected_count'] = len(source.get('priority_passages', []))
    url = source.get('url', '')
    if url:
        row['url' if len(url) <= 200 else 'url_preview'] = url[:200]
    # Preserve a small discovery clue even when the source is not active.
    leads = source.get('leads', [])
    if leads:
        lead = leads[-1]
        hint = lead.get('snippet') or lead.get('summary') or lead.get('query') or ''
        if hint:
            row['lead_preview'] = str(hint)[:160]
    # Use the runtime ID, not a shortened URL, for subsequent reads.
    return row


def _light_fact(check):
    row = dict(memory_id=fact_memory_id(check['question']), question=check['question'],
               status=check['status'], source_count=len(check.get('source_ids', [])),
               evidence_count=len(check.get('evidence', [])))
    ids = check.get('source_ids', [])
    if ids:
        row['source_ids' if len(ids) <= 3 else 'source_id_preview'] = ids[:3]
    return row


def _active_query(state):
    actions = [a for a in state.data.get('actions', []) if a.get('action') in ('search', 'read_source')]
    last = actions[-1] if actions else {}
    return ' '.join(str(last.get(k, '')) for k in ('question','query','gap')), last


def _decision_reason(workspace, actions, view):
    """Recover one omitted planning reason, never a new claim or instruction."""
    goal = workspace['goal']
    question = goal.get('question')
    if (question and not goal.get('question_deferred')
            and goal.get('question_status') in ('planned', 'missing', 'conflicting')):
        for action in reversed(actions):
            if action.get('action') not in ('search', 'read_source'):
                continue
            if action.get('question') != question:
                break
            gap = action.get('gap')
            if not isinstance(gap, str) or not gap.strip():
                continue
            if len(gap) <= 300 and not any(a.get('gap') == gap for k in ('prior_actions', 'search_attempts')
                                           for a in view.get(k, [])):
                return dict(decision=action['action'], question_id=fact_memory_id(question), reason=gap)
            break
    # The frontier already resolves renamed, reopened and supported questions.
    visible = view['research_workspace']['frontier'].get('deferred_questions', [])
    for row in workspace['frontier'].get('deferred_questions', [])[len(visible):]:
        if row.get('reason'):
            return dict(decision='defer', question_id=row['question_id'],
                        question=row['question'], reason=row['reason'])


def _mandatory_view(context, workspace):
    """Keep the decision essentials separate from rows that compete for space."""
    mandatory = {
        k: deepcopy(v)
        for k, v in context.items()
        if k
        not in {
            'sources',
            'fact_checks',
            'search_attempts',
            'prior_actions',
            'provider_observations',
            'context_compaction',
            'feedback',
            'evidence_feedback',
            'research_workspace',
        }
    }
    if workspace is not None:
        # Keep the decision essentials in Hot Memory. Optional registry rows
        # compete with other memory in the same projection, not a second cap.
        core = deepcopy(workspace)
        for key in ('open_questions', 'deferred_questions', 'paths', 'other_directions'):
            core['frontier'].pop(key, None)
        core['progress'].pop('supported_questions', None)
        # Keep progress and its optional reason after the variable-length frontier.
        core['progress'] = core.pop('progress')
        mandatory['research_workspace'] = core
    return mandatory


@dataclass
class _Catalog:
    """Admission order and expansion candidates before character budgeting."""

    query: str
    checks: list
    source_map: dict
    queue_ids: list
    sources: list
    facts: list
    active_ids: list
    active_facts: list


def _include_alternate(state, workspace, resetting, source_map, active_facts, related_sources):
    """Keep the existing alternate open question and untried source policy."""
    frontier = workspace['frontier']
    current_q = workspace['goal'].get('question')
    open_ids = [q['question_id'] for q in frontier.get('open_questions', []) if not q.get('needs_alternative')]
    records = _records(state.data, 'fact')
    if resetting:
        # Use the existing global frontier ordering instead of old-query similarity.
        active_facts = [records[mid] for mid in open_ids if mid in records][:FACT_DETAILS]
    alternate = next(
        (records[mid] for mid in open_ids if mid in records and records[mid]['question'] != current_q), None
    )
    if alternate:
        if alternate not in active_facts:
            active_facts = [*active_facts[: FACT_DETAILS - 1], alternate]
        attempted = {
            a.get('source_id')
            for r in state.data.get('research_directions', {}).values()
            for a in r.get('attempts', [])
        }
        from .research_path import focus

        words = focus(alternate['question'])
        candidates = [
            (len(words & focus(_searchable('source', state.data['sources'][sid]))), sid)
            for sid in source_map
            if sid not in attempted and state.data['sources'][sid].get('status') != 'fetch_failed'
        ]
        candidates = [(n, sid) for n, sid in candidates if n >= min(2, len(words)) and n]
        if candidates:
            sid = max(candidates)[1]
            if sid not in related_sources:
                related_sources = [*related_sources[: SOURCE_DETAILS - 1], sid]
    return active_facts, related_sources


def _active_details(state, view, checks, source_map, query, resetting):
    """Rank facts and sources before inserting the alternate question."""
    from . import structural_memory

    if structural_memory.enabled(state) and view.get('phase') != 'finalize' and not resetting:
        records = _records(state.data, 'fact')
        matches = structural_memory.rank(state, 'fact', records, query)
        active_facts = [records[mid] for mid in matches[:FACT_DETAILS]]
        records = _records(state.data, 'source')
        related_sources = structural_memory.rank(state, 'source', records, query)[:SOURCE_DETAILS]
    else:
        related_facts = sorted(
            checks, key=lambda c: (-_score(query, c['question']), c['status'] == 'supported', c['question'])
        )
        if view.get('phase') == 'finalize':
            active_facts = [c for c in related_facts if c['status'] != 'supported'][:FACT_DETAILS]
        else:
            active_facts = [c for c in related_facts if query and _score(query, c['question']) > 0][
                :FACT_DETAILS
            ]
        related_sources = sorted(
            source_map,
            key=lambda sid: (-_score(query, _searchable('source', state.data['sources'].get(sid, {}))), sid),
        )
        related_sources = [
            sid
            for sid in related_sources
            if query and _score(query, _searchable('source', state.data['sources'].get(sid, {}))) > 0
        ][:SOURCE_DETAILS]
    return active_facts, related_sources


def _catalog(state, context, view, workspace, feedback, queued, resetting, compact_finish):
    checks = state.data.get('fact_checks', [])
    sources = context.get('sources', [])
    query, last = _active_query(state)
    if resetting:
        query, last = context['task']['query_text'], {}
    source_map = {s['source_id']: s for s in sources}
    current_sid = None if resetting else feedback.get('source_id') or last.get('source')
    if not resetting and current_sid not in source_map:
        current_sid = next((sid for sid, row in source_map.items() if row.get('url') == current_sid), None)
    queue_ids = list(dict.fromkeys(r['source_id'] for r in queued))
    if compact_finish:
        # Only unresolved questions need detailed inspection at finish; the
        # complete supported ledger remains authoritative on disk.
        checks = [c for c in checks if c['status'] != 'supported']
    active_facts, related_sources = _active_details(state, view, checks, source_map, query, resetting)
    from .research_direction import question_driven

    if workspace is not None and question_driven(state) and not compact_finish:
        active_facts, related_sources = _include_alternate(
            state, workspace, resetting, source_map, active_facts, related_sources
        )
    active_ids = list(
        dict.fromkeys(
            [
                *queue_ids,
                current_sid,
                *(sid for c in active_facts for sid in c.get('source_ids', [])),
                *related_sources,
            ]
        )
    )
    active_ids = [sid for sid in active_ids if sid in source_map]
    order = {sid: i for i, sid in enumerate(active_ids)}
    sources = sorted(
        sources,
        key=lambda s: (order.get(s['source_id'], len(order)), not s.get('reviewed', False), s['source_id']),
    )
    facts = sorted(
        checks, key=lambda c: (c['status'] == 'supported', -_score(query, c['question']), c['question'])
    )
    if workspace is not None and question_driven(state) and not compact_finish:
        order_questions = {
            q['question_id']: i for i, q in enumerate(workspace['frontier'].get('open_questions', []))
        }
        deferred_ids = {q['question_id'] for q in workspace['frontier'].get('deferred_questions', [])}
        # Keep deferred facts in the catalog, but don't prioritize them as work.
        facts.sort(
            key=lambda c: (
                fact_memory_id(c['question']) in deferred_ids,
                c['status'] == 'supported',
                order_questions.get(fact_memory_id(c['question']), len(order_questions)),
            )
        )
    return _Catalog(query, checks, source_map, queue_ids, sources, facts, active_ids, active_facts)


def _describe(view, state, before, cap, reserve, sources, queued, resetting):
    from . import structural_memory

    view['memory_view'] = dict(
        strategy='tiered_v1',
        base_before_chars=before,
        base_limit_chars=cap,
        base_after_chars=0,
        reserved_chars=reserve,
        source_total=len(sources),
        source_visible=0,
        fact_total=len(state.data.get('fact_checks', [])),
        fact_visible=0,
        evidence_total=len(_records(state.data, 'evidence')),
        fact_status_counts=dict(Counter(c['status'] for c in state.data.get('fact_checks', []))),
        history_total=len(_records(state.data, 'history')),
        unpresented_ranges=len(queued),
        retrieval_mode=(
            'task_scope_reset'
            if resetting
            else 'hybrid_lexical_links'
            if structural_memory.enabled(state)
            else 'lexical_v1'
        ),
        instruction=(
            'Sources and fact_checks are lightweight indices, not the complete ledger. '
            'Omitted detail is saved, not missing or excluded. Use runtime source_id to read; '
            'memory_id is only for recall; update fact_checks using the exact original question '
            'and normal fields (not memory_id). To restore saved records: '
            '{"action":"recall","type":"fact","ids":["Q-..."]}; type can also be source, '
            'evidence, history, direction, path or gain. Query or no ids/query browses a registry; repeat the same '
            'selector with next_cursor as cursor for another page. Recall is metadata/annotations, '
            'NOT a newly shown original or a new fact. It consumes a decision call. '
            'Full state remains authoritative for retrieval, evidence validation and finish; '
            'do not exclude unlisted sources or assume unlisted facts were absent. '
            'In finalize return finish only.'
        ),
    )
    if view.get('phase') != 'finalize' and 'recall' not in view.get('allowed_actions', []):
        view['allowed_actions'] = list(view.get('allowed_actions', [])) + ['recall']
    if state.data.get('semantic_memory_status'):
        view['memory_view']['semantic_memory'] = state.data['semantic_memory_status']


class _WorkingView:
    """Allocate optional rows against one serialized view, in order of admission."""

    def __init__(self, view, serialize, system_chars, cap):
        self.view = view
        self.serialize = serialize
        self.system_chars = system_chars
        self.cap = cap

    def size(self):
        return self.system_chars + len(self.serialize(self.view))

    def fits(self):
        return self.size() <= self.cap - 256

    def reserve_reviews(self, state, context, pending, max_chars, reserve_chars, reserve):
        view, cap, serialize = self.view, self.cap, self.serialize
        if pending:
            # Measure after required feedback, before optional details. Protect
            # the full shared read allowance even when the feasible share is small.
            from .semantic_memory import review_reserve

            room = min(max_chars, WORKING_TARGET) - self.size() - 2_048 - reserve_chars
            cost = review_reserve(state, context, serialize, room)
            if cost:
                reserve = reserve_chars + cost
                view['memory_view']['reserved_chars'] = reserve
                cap = WORKING_TARGET - reserve

        # The soft target must never displace the latest tool feedback or mandatory
        # scope. Allow a small catalog headroom above it, only within the hard limit
        # and the already-reserved read allowance. Oversized mandatory input is
        # still caught by the original hard guard, not silently truncated.
        cap = min(max_chars - reserve, max(cap, self.size() + 2_048))
        view['memory_view']['base_limit_chars'] = cap
        self.cap = cap

    def append_if(self, key, row):
        self.view[key].append(row)
        if self.fits():
            return True
        self.view[key].pop()
        return False

    def index_source(self, s):
        row = {
            k: s[k]
            for k in ('source_id', 'version', 'reviewed', 'status', 'body_available', 'target_match')
            if k in s
        }
        label = s.get('title') or s.get('url') or s['source_id']
        row['title_preview'] = str(label)[:96]
        if not self.append_if('sources', row):
            self.append_if(
                'sources',
                {k: row[k] for k in ('source_id', 'version', 'reviewed', 'status', 'target_match') if k in row},
            )

    def latest(self, state, recent, catalog, resetting):
        view, sources, queue_ids = self.view, catalog.sources, catalog.queue_ids
        if recent and view.get('phase') == 'research' and not resetting:
            # Protect the next queued carrier. A long backlog must not exhaust
            # the entire budget before the last operation has been admitted.
            if sources and sources[0]['source_id'] in queue_ids:
                self.index_source(sources[0])
                sources = sources[1:]
            # Keep the existing feedback separate: it may also be an error or a
            # deferred decision, and must not be attributed to an older action.
            view['prior_actions'] = []
            latest = recent[-1]
            if not self.append_if('prior_actions', deepcopy(latest)):
                selector = {
                    k: latest[k]
                    for k in ('action', 'source', 'query', 'location', 'reading_mode', 'type', 'ids', 'cursor')
                    if k in latest
                }
                if not self.append_if('prior_actions', deepcopy(selector)):
                    # Never shorten an ID, cursor or query into a different selector.
                    if latest['action'] == 'recall':
                        self.append_if('prior_actions', dict(action='recall', type=latest['type']))
                    elif state.data.get('actions'):
                        self.append_if(
                            'prior_actions',
                            dict(action=latest['action'], memory_id=f'H-{len(state.data["actions"]):06d}'),
                        )
        return sources

    def workspace(self, workspace, compact_finish):
        view = self.view
        if workspace is not None:
            # Reuse existing working-set detail limits (not a new character budget).
            # Full directions, rejections and gain history remain recallable.
            for section, key, limit in (
                ('frontier', 'paths', SOURCE_DETAILS),
                ('frontier', 'open_questions', FACT_DETAILS),
                ('frontier', 'deferred_questions', FACT_DETAILS),
                ('frontier', 'other_directions', SOURCE_DETAILS),
                ('progress', 'supported_questions', FACT_DETAILS),
            ):
                if key not in workspace[section] or (
                    compact_finish and key not in ('open_questions', 'deferred_questions')
                ):
                    continue
                target = view['research_workspace'][section]
                rows = workspace[section][key]
                target[key] = []
                target[key + '_total'] = len(rows)
                for row in rows[:limit]:
                    target[key].append(row)
                    if not self.fits():
                        target[key].pop()
                        break

    def indices(self, sources, facts):
        # Round-robin the two catalogs, admitting compact index entries BEFORE
        # enriching any record. This avoids paging later facts/sources just because
        # earlier discovery snippets or metadata were large. The exact source
        # version stays in every reviewed carrier for the original-preview code.
        for i in range(max(len(sources), len(facts))):
            if i < len(sources):
                self.index_source(sources[i])
            if i < len(facts):
                c = facts[i]
                row = dict(memory_id=fact_memory_id(c['question']), question=c['question'], status=c['status'])
                if not self.append_if('fact_checks', row):
                    self.append_if(
                        'fact_checks',
                        dict(
                            memory_id=row['memory_id'],
                            status=row['status'],
                            question_preview=row['question'][:96],
                        ),
                    )

    def expand(self, state, catalog, compact_finish):
        view, source_map = self.view, catalog.source_map
        # Enrich existing index entries only when the bounded view can afford it.
        # Restore precise cursor, last read, discovered hints and saved marks for
        # active sources. Otherwise keep the indexed source navigable by ID.
        active_source_ids = set(catalog.active_ids[:SOURCE_DETAILS])
        active_fact_ids = {fact_memory_id(c['question']) for c in catalog.active_facts}
        observation = getattr(state, '_memory_before', None)
        if observation is not None:
            observation['requested'] = sorted(
                active_fact_ids | (set() if compact_finish else active_source_ids)
            )
        by_fact_id = {fact_memory_id(c['question']): c for c in catalog.checks}
        # First add cheap navigation links for as many entries as possible.
        for key, lookup, convert, identity in (
            ('sources', source_map, _light_source, 'source_id'),
            ('fact_checks', by_fact_id, _light_fact, 'memory_id'),
        ):
            for i, row in enumerate(view[key]):
                candidate = convert(lookup[row[identity]])
                view[key][i] = candidate
                if not self.fits():
                    view[key][i] = row
        # Protect the active answers and citations before expanding bulky
        # source metadata. The navigation indices above are already present.
        for i, row in enumerate(view['fact_checks']):
            if row['memory_id'] in active_fact_ids:
                c = by_fact_id[row['memory_id']]
                candidate = dict(
                    row,
                    **{
                        k: deepcopy(c[k])
                        for k in ('question', 'source_ids', 'detail', 'evidence', 'replaces')
                        if k in c
                    },
                )
                candidate.pop('question_preview', None)
                candidate.pop('source_id_preview', None)
                view['fact_checks'][i] = candidate
                if not self.fits():
                    view['fact_checks'][i] = row
                elif observation is not None:
                    observation['expanded'].add(row['memory_id'])
        for i, row in enumerate(view['sources']):
            if not compact_finish and row['source_id'] in active_source_ids:
                source = source_map[row['source_id']]
                # Full current source projection, not raw acquisition artifacts.
                candidate = deepcopy(source)
                view['sources'][i] = candidate
                if not self.fits():
                    view['sources'][i] = row
                elif observation is not None:
                    observation['expanded'].add(row['source_id'])
        # A supported question alone may not tell the model what was learned. Use
        # spare capacity for verbatim short answers (or explicitly labeled previews),
        # but never trade away an entire index entry to carry a long answer.
        for i, row in enumerate(view['fact_checks']):
            if 'detail' in row:
                continue
            detail = by_fact_id[row['memory_id']].get('detail', '')
            if not detail:
                continue
            field = 'detail' if len(detail) <= 180 else 'detail_preview'
            row[field] = detail[:180]
            if not self.fits():
                row.pop(field)

    @staticmethod
    def provider_summary(item):
        summary = {k: v for k, v in item.items() if k != 'queries'}
        return dict(summary, query_count=len(item.get('queries', [])), queries=[])

    def recent_history(self, context, recent):
        """Protect recent searches even when the last three operations were reads."""
        # Spend at most one existing recall page before optional details. Do
        # not let a long rationale or provider query displace the whole catalog.
        view = self.view
        floor = _WorkingView(view, self.serialize, self.system_chars, min(self.cap, self.size() + RECALL_LIMIT))
        upgrades = []
        searches = context.get('search_attempts', [])[-3:]
        if searches:
            rows = view['search_attempts'] = []
            for attempt in reversed(searches):
                # Keep the exact selector. A clipped query would describe a different search.
                selector = {k: attempt[k] for k in ('query', 'provider_queries') if k in attempt}
                if not selector:
                    break
                if not floor.append_if('search_attempts', deepcopy(selector)):
                    if not attempt.get('query') or not floor.append_if('search_attempts', dict(query=attempt['query'])):
                        break
            rows.reverse()
            for i, attempt in enumerate(searches[len(searches) - len(rows):]):
                upgrades.append((rows, i, attempt))

        observations = context.get('provider_observations', [])
        if observations:
            rows = view['provider_observations'] = []
            for item in observations:
                queries = item.get('queries', [])
                summary = self.provider_summary(item)
                if floor.append_if('provider_observations', summary):
                    upgrades.append((rows, len(rows) - 1, dict(summary, queries=queries[-2:])))

        # latest() admitted the most recent action (or its exact selector).
        # Preserve a contiguous tail; never silently skip an intervening action.
        if view.get('prior_actions'):
            for action in reversed(recent[:-1]):
                if not floor.append_if('prior_actions', deepcopy(action)):
                    break
            view['prior_actions'].reverse()
        return upgrades

    def fill_tail(self, rows, recent):
        """Retry a contiguous suffix with any space left after expansion."""
        for item in reversed(recent[:len(recent) - len(rows)]):
            rows.insert(0, deepcopy(item))
            if not self.fits():
                rows.pop(0)
                break

    def history(self, context, recent, query, resetting, compact_finish, upgrades):
        view = self.view
        if compact_finish:
            return
        if resetting:
            # A reset deliberately withholds old actions and query strings.
            if context.get('provider_observations'):
                view['provider_observations'] = []
                for row in context['provider_observations']:
                    self.append_if('provider_observations', self.provider_summary(row))
            return

        for rows, i, full in upgrades:
            previous = rows[i]
            rows[i] = deepcopy(full)
            if not self.fits():
                rows[i] = previous

        if view.get('prior_actions'):
            self.fill_tail(view['prior_actions'], recent)
        elif 'prior_actions' not in view and recent:
            view['prior_actions'] = []
            for action in recent:
                self.append_if('prior_actions', deepcopy(action))
        attempts = context.get('search_attempts', [])
        if not attempts:
            return
        rows = view['search_attempts']
        # Any remaining recent searches precede optional older lexical matches.
        self.fill_tail(rows, attempts[-3:])
        related = sorted(
            range(max(0, len(attempts) - 3)), key=lambda i: (-_score(query, _json(attempts[i])), i)
        )
        for i in sorted(related[:3], reverse=True):
            if query and _score(query, _json(attempts[i])):
                rows.insert(0, deepcopy(attempts[i]))
                if not self.fits():
                    rows.pop(0)

    def finish(self, state, workspace, resetting):
        from .research_direction import question_driven

        view = self.view
        if (
            workspace is not None
            and not resetting
            and view.get('phase') == 'research'
            and question_driven(state)
        ):
            reason = _decision_reason(workspace, state.data.get('actions', []), view)
            if reason and _json(reason['reason']) not in self.serialize(view):
                progress = view['research_workspace']['progress']
                progress['decision_reason'] = reason
                if not self.fits():
                    progress.pop('decision_reason')
        report = view['memory_view']
        report.update(source_visible=len(view['sources']), fact_visible=len(view['fact_checks']))
        for _ in range(8):
            n = self.size()
            if n == report['base_after_chars']:
                break
            report['base_after_chars'] = n
        return view


def _projection_limits(max_chars, mandatory_size, reserve_chars):
    feasible = max(0, (max_chars - mandatory_size - 2_048) // 2)
    reserve = min(reserve_chars, feasible)
    cap = min(max_chars - reserve, max(WORKING_TARGET - reserve, mandatory_size + 2_048))
    return reserve, cap


def project_memory(context, state, serialize, *, system_chars, max_chars, reserve_chars, queued=()):
    """Project a bounded hot view, preserving exact authoritative state.

    For small states retain the existing view. On larger states give all records
    light indices if possible; if even these overflow, page explicitly, always
    prioritizing the next queued original and unresolved checks. Only a small
    active working set receives full details. There is no LLM summarization.

    The reserve is for the existing original-preview budget, plus envelope and
    review overhead; it does NOT increase max_read_chars or change retrieval.
    """
    from . import reflexion

    resetting = reflexion.active(context)
    workspace = context.get('research_workspace')
    if resetting:
        workspace = reflexion.reset_workspace(workspace)
    compact_finish = workspace is not None and context.get('phase') == 'finalize'
    before = system_chars + len(serialize(context))
    # Very small explicitly configured windows cannot promise a full 16k read.
    # Reserve a feasible share without treating the soft target as a hard limit.
    mandatory = _mandatory_view(context, workspace)
    mandatory_size = system_chars + len(serialize(mandatory))
    reserve, cap = _projection_limits(max_chars, mandatory_size, reserve_chars)
    feedback = context.get('feedback') or {}
    recalled = feedback.get('kind') == 'memory_recall'
    pending = state.data.get('substantive_progress', {}).get('semantic_pending')
    # Small histories keep their full context unless a working view is required.
    if before <= cap and not recalled and workspace is None and not resetting and not pending:
        return context

    view = mandatory
    for key in ('feedback', 'evidence_feedback'):
        if key in context and (key != 'feedback' or not resetting or reflexion.keep_feedback(feedback)):
            view[key] = deepcopy(context[key])
    if compact_finish:
        # Preserve the latest review diagnostics but discard tool feedback
        # describing past research actions. Pending originals are added later.
        view.pop('feedback', None)
    # Current feedback is deliberately not summarized or replaced by stale notes.
    # If mandatory data itself is too large, fail honestly at the existing hard
    # guard; we never hide the task, a required evidence decision or an error.
    view['sources'] = []
    view['fact_checks'] = []
    catalog = _catalog(state, context, view, workspace, feedback, queued, resetting, compact_finish)
    _describe(view, state, before, cap, reserve, catalog.sources, queued, resetting)

    working = _WorkingView(view, serialize, system_chars, cap)
    working.reserve_reviews(state, context, pending, max_chars, reserve_chars, reserve)
    recent = context.get('prior_actions', [])[-3:]
    sources = working.latest(state, recent, catalog, resetting)
    working.workspace(workspace, compact_finish)
    working.indices(sources, catalog.facts)
    upgrades = [] if resetting or compact_finish else working.recent_history(context, recent)
    working.expand(state, catalog, compact_finish)
    working.history(context, recent, catalog.query, resetting, compact_finish, upgrades)
    return working.finish(state, workspace, resetting)
