# Research direction management and adaptive reading

Incremental to the presentation/selection and hierarchical memory patches on
`person-epg-yuntao-consolidation` (base `04d1ec2`). No embedding, network service,
extra model stage, EPG schema or Builder handoff change.

## Configuration

The repository `configs/search.yml` enables both policies for new eval runs.
Library `SearchConfig()` callers and checkpoints without the new fields preserve
legacy behavior. Override the two dictionaries separately using `--config`.

```yaml
memory_mode: tiered
research_direction: {enabled: true}
adaptive_reading: {enabled: true, short_document_max_chars: 6000}
```

A/B/C/D: neither / direction only / adaptive only / both. Keep the task, model,
network providers and existing model/read/search/character budgets identical.
Use `--fresh` for independent trials. Do not compare against a modified old checkpoint.

## Direction ledger

`run.json.research_directions` persists task-local work directions. Each accepted
research operation records its query, source/version/cursor, returned original
ranges and prior marks. The normal evidence review commits before the next
operation. The direction ledger credits newly covered located marks only when
they intersect the originating read, and waits while returned ranges remain
unpresented or undecided. A new URL is a lead, not verified evidence. This is a
conservative progress proxy; it does not certify semantic correctness, novelty,
causation or task completeness. Marks arriving through unrelated automatic
candidate presentation are not attributed to a read solely by timing.

Model-facing direction rows are bounded (10); full rows are recoverable with
`{"action":"recall","type":"direction","ids":["R-..."]}` in tiered mode. Use
`direction_id` on search/read to group related questions; `direction_label` may
name a new direction. Exact saved questions/aliases, lexical overlap and recent
same-source queries supply fallback routing. No fact checks are merged. Two
low-gain attempts invite a change of direction; four defer repeated paths.
Deferral rejects repeated exact search or closely repeated same-version reads
with no gain; new source/version, unread cursor and materially changed queries
are allowed. Different quantities and negation protect near-repeat queries.
There is no per-direction hard quota, global forced rotation or new model call.
A deferred question is unresolved, never proven false. The global progress and
finish checks still use the original persistent state.

## Reading policy

`read_source` accepts `reading_mode`: `auto`, `full`, `section`, `focused`.
Auto query reads on short saved bodies (<=6000 chars, within read budget) use
the existing sequential reader; fully covered bodies fall back to focused
retrieval. Full with explicit cursor paginates via `next_location`; no query.
Section with a query expands bounded adjacent original ranges, with core hits
first; auto also tries this near explicit headings/Q&A in medium documents.
Adjacent blocks are not claimed to be complete semantic sections. Focused
retains current BM25/topic behavior. Long reports remain focused by default.
For an already-marked short source, one bounded unread completion offer can
share the normal candidate budget. It is not a new tool read and does not
commit visibility or selection before a successful model response. Version
changes continue to invalidate obsolete cursors. Partial acquisition remains
partial even if the whole saved body was read. No original is selected by this
policy; the existing evidence review and handoff remain authoritative.

## Verification

```
python -m pytest -q tests/test_search_research_policies.py tests/test_search_research_policies_integration.py tests/test_search_memory.py tests/test_search_memory_integration.py tests/test_search_presentation_scheduling.py tests/test_search_evidence_commit.py
```

Observe `direction_attempt`, `direction_review`, `direction_path_deferred` in
trace; group by stable direction ID. Read feedback exposes `adaptive_mode`.
Evaluate actual Builder input with the existing 20 facts, 8 actions, 51 Context
checklist. Report model calls, tokens, latency, termination trigger, duplicate
low-gain reads, direction concentration and short-document presentation
coverage. Compare all four arms, repeat independent runs before attribution.
