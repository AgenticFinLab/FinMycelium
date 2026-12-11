# Passage retrieval and evidence selection

Evidence delivery combines validated original spans with coverage-aware selection.
The material budget is an upper limit; unused budget may remain.
Scanned PDFs can use [local Tesseract OCR](search-pdf-ocr.md) before passage retrieval.

## Review decisions and working context

For scoped research, each decision context includes `evidence_review` with the
exact `required_passage_ids` being shown and a JSON response schema. The agent
submits useful evidence through `fact_checks.evidence` or `priority_passages`,
and records remaining text in `passage_exclusions`, together with its next action.
When every shown passage is fully selected, return `passage_exclusions: {}`.
This contract is shown on the first
presentation, before a missing-decision error can occur. JSON mode supplies the
object; existing application validators verify IDs, original ranges and coverage.
The schema is part of the prompt, not a provider-specific structured-output setting.
Preparing the context does not mark evidence read. Only a completed response can
commit a presentation; interrupted streams cannot change evidence state.

The persisted ledger holds every source, passage mark, question and search attempt.
With the default question-driven policy, the agent receives relevant details and
lightweight indices. During research, it can page through earlier records with a
local `recall` action. Pending decisions and original excerpts share the existing
excerpt allowance. See [search working memory](search-memory.md) for the full-view
compatibility mode and [person Event search](../person-epg/search/0-overview.md)
for the path into the Builder.

## Defaults and separate comparisons

New person-catalog Agent searches inherit `configs/search.yml` through the Python
and workbench entry points. The evaluation CLI also loads that profile.
It selects Ark DeepSeek V4.1 Flash (`ark/deepseek-v4-1-flash-261017`), high
reasoning, JSON output and `retrieval: {mode: bm25}`. Explicit overrides take priority. BM25 ranks passages within saved sources and offers
located cached excerpts before the next research decision. The research agent
decides which originals to mark and which sources need further reading.

For a person Event selected from the workbench catalog, the Search Agent uses
`entity_attribute_windows_v2` for its normal Builder handoff, including when
the event title has no named counterparty. Both readers and all embedding
settings use this policy. New scoped agent runs also freeze the source-context
revision described below. The assembler can leave capacity unused.

`retrieval: {}` or `{mode: topic}` selects the existing topic reader, including
its lexical ranking. New workbench tasks inherit saved profile overrides.
Runs saved before the reader setting existed resume with the topic reader.
Both readers run locally. A Baidu or Bocha result with a missing body can
trigger an original-page fetch. The body becomes eligible for selection after
the agent has inspected an original passage from that version.

Optional BM25 settings, passed to the existing `--config` argument:

```json
{
  "retrieval": {
    "mode": "bm25",
    "top_k": 24,
    "window_chars": 1600
  }
}
```

`top_k` limits passage candidates, not final material length. The accepted options
are `mode`, `top_k` and `window_chars`. Removed retrieval modes and model options
are rejected explicitly. Existing `topic`, `bm25` and empty-config checkpoints
remain resumable with their saved configuration.

Feature-level results and the decision to retain default BM25 are recorded in
[搜索功能演进与效果对比](../person-epg/experiments/search-feature-comparison.md).

## Baidu and Bocha original bodies

Baidu `content` is stored as a partial original. Bocha `summary` and provider
snippets remain leads. For Baidu/Bocha results without a saved body, search now
fetches the original URL once and caches its parsed text before source selection.
Up to three URLs download concurrently, using the existing 20-second acquisition
timeout (or a shorter configured timeout); saved bodies and failed discovery downloads are reused across searches
and resume. Downloads add HTTP work, not model or search-provider calls.

Search feedback returns source IDs and provider results. Fetching alone does not
mark a body read. In BM25 mode, `cached_evidence` offers up to three selected original
excerpts during research, sharing the existing context allowance with `read_evidence`.
The serialized offer is capped at 3,200 characters, including locations and metadata;
whole bodies and provider summaries are not added to the decision context.

Before the first cached presentation, unread partial sources in that offer get
their existing one-time original-fetch attempt. The agent rebuilds the context
after acquisition so versions and offsets match. Failed expansion keeps the
partial cache; already inspected versions remain frozen. Context inspection alone
does not fetch, and newly ranked candidates wait rather than expanding the pool.

All decision excerpts share one serialized allowance of `max_read_chars` (with a
3,200-character floor for small read limits), also bounded by the remaining model
context. Outstanding shown passages get priority; otherwise the latest requested
read precedes older previews. Previews omit selected or explicitly excluded ranges. Mark coordinates and saved checks remain available without repeating their
original bodies or copying them into recent actions. Task and source-catalog fields
precede changing state in the model request, keeping the request prefix stable
between discoveries. Explicit reads can still revisit marked wording.

Candidates do not need an English full name in their paragraph or title. The
current query and its existing `provider_queries` variants rank saved originals,
including source-language passages and numerical matches beside abbreviations.
Long prose is split into bounded windows at available sentence boundaries,
including Chinese punctuation, without changing original offsets. A pronoun
beside a person's name in the page title does not establish personal attribution.
The agent verifies entities and marks useful support; ranking never selects delivery.

Only ranges actually presented in a successful model call become inspected. Their
source version and offsets are checked against the cached original before the
returned action is processed, so useful excerpts can be marked in that same action.
Calling the context builder or a failed model request does not establish a read.
`read_source` expands an excerpt or reads another location. Failed downloads retain
their leads and acquisition errors. Search summaries never become original evidence.

## Metadata and time

Optional `task.retrieval_constraints` and original document/block
`evidence_scope` metadata can specify `entity_id`, `event_id`, `activity_start`
and `activity_end`. IDs are compared only when both sides are explicitly supplied.
Activity intervals filter only when both endpoints are known and non-overlapping.
These fields are never inferred from names, URLs or publication years. An absent
or ambiguous value does not reject a candidate.

Publication is separate: only the user's explicit `publication_start` and
`publication_end` settings filter known publication dates. An activity window of
2008–2013 permits a 2025 retrospective. Existing publication conflicts remain
unknown rather than selecting an arbitrary provider's date.

## Final evidence selection

The model judges whether an original explains the event's process, participants,
decision setting, conditions or consequences within the original task. The active
question, registered checks and retrieval facets do not narrow that scope.

Retain linked financing and enabling actions even when they use a separate
instrument or involve another party. Retain company, counterparty and regulator
responses with their actual speakers and dates; an assessment establishes that
party's expressed view, not the truth of the assessment or the focal person's
intent. A source-linked prior experience or reluctance can explain or contrast the
present decision; preserve that connection and both time frames. Unrelated
biography, general policy or a shared name alone does not establish relevance.

"Corporate quote", "separate financing", "background", "no personal action" and
"no new terms" are not sufficient exclusion reasons. The short reason identifies
the missing task connection or an already-kept equivalent fact. Compare actors,
dates, states, conditions, qualifications and independent support before treating
two passages as duplicates. Record newly revealed scoped facts in the same
decision through atomic `fact_checks.evidence`; no extra planning call is needed.

Corporate acts remain attributed to their own actors. Shared paragraphs must
explicitly connect the target to those actions; group totals cannot be assigned to
the target alone. A later holding supports its dated state, not an unreported
acquisition or exact receipt.

Selected table values need their column names, units, as-of date and qualifying
footnotes. Mark separate header and footnote blocks explicitly. Another company's
first row is not a column header. Read missing nearby context or retain the
interpretation gap rather than infer meanings for unlabeled numbers.

For mixed passages, the model selects useful complete sentences with their
referents before excluding the remainder. Pending remainders can include
`selected_context_before`: up to 800 characters of an adjacent already-selected
prefix in the same source/version/block. This preserves the antecedent of phrases
such as "these commitments" when the prefix has left the ordinary preview. It uses
the existing serialized excerpt allowance, is omitted if it would displace the
remainder, and never exposes non-whitespace gaps or creates another delivery mark.
Distinct responses, financing steps, decision background and constraints get their
own atomic fact keys. An answered broader question does not cover them all, and
`context` is not a discard label for non-personal evidence. Necessary attribution
and qualifications stay with the supported fact.

Delivery still starts exclusively from validated, previously read priority spans.
Evidence selection and fact-ledger updates are committed independently: a bad
question status or rename cannot discard an otherwise valid inspected original.
An overlapping exclusion is rejected if an explicitly selected range did not save;
the original remains pending for correction in the next response without a reread.
Valid unrelated selections and exclusions still commit. These decisions persist
across checkpoint/resume.

Passage annotations belong inside `fact_checks[].evidence[]`. Known annotations
placed on a fact check are accepted as defaults for its explicit evidence items;
per-passage values take precedence. Invalid annotations, unread ranges and stale
source versions still fail validation. Unknown fact-check fields are named in
feedback rather than reported as missing required fields. A rejected fact update
does not become supported merely because its original text was saved.

Optional mark annotations describe evidence for review and historical replay:

```json
{
  "source_id": "runtime-id",
  "block": 3,
  "start": 0,
  "end": 220,
  "reason": "Original completion statement and its condition",
  "fact_ids": ["settlement-completion"],
  "claim_id": "delivered-on-confirmed-date",
  "evidence_role": "outcome"
}
```

Allowed roles: `terms`, `personal`, `condition`, `outcome`, `corroboration`,
`contradiction`, `context`. Equivalent claims share a `claim_id`; planned versus
completed actions, different conditions, dates or opposing statements do not.
An independently verified corroboration may include `independence_key` naming the
original evidence origin. Reprints share one key; different URLs alone do not
establish independence. These annotations remain model advice, not source facts.

New entity-attribute handoffs freeze `coverage_policy: semantic_coverage_v1` and
the original ranges of accepted new/strengthening gains. First allocate marked
ranges cited by supported checks, then those intersecting accepted substantive
gains, then other marked ranges. No fact/claim/role weights determine redundancy.
The existing semantic review can optionally record `whole_span_redundant: true`
on a redundant verdict after comparing both originals. A shared proposition
alone is insufficient. Omit a complete marked span only when the reviewed
equivalence covers that exact span (or an exact-original link is revalidated),
its representative is actually delivered, and the span has no protected
citation, substantive gain, independent support, contradiction or table range.
Otherwise retain it if budget allows. No independent Judge is introduced.

Historical manifests without this policy still replay their original marginal
selector (`marginal_evidence_v1`, weights 4/2/2/1). No saved input is migrated
implicitly.

Every `fact_checks.evidence` location explicitly selects useful original text, even
when its question remains `planned`, `missing` or `conflicting`. The ordinary action
saves it through the existing mark validator; this does not promote the fact to
`supported`. The model need not submit duplicate `priority_passages`. Unread or
invalid locations cannot become marks. Existing marked annotations are preserved.
New handoffs prioritize validated ranges cited by supported `fact_checks`. Shared fact/claim labels cannot let a shorter question displace its
cited answer. Citations receive allocation priority only inside validated marks;
they never establish a read or bypass version, coordinate or budget validation.
The material ceiling still applies, and any undelivered citation remains a gap.

Necessary attribution, dates and qualifications must be included inside the marked
support span, or marked as a specific condition. A reviewed context mark need
not introduce a new fact ID to be eligible. Unreviewed or ambiguous equivalence
is not a reason to drop an original. The whole-source duplicate policy and
original-coordinate validation are unchanged.

All original files, versions, hashes, marks and omitted ranges remain intact.
`selection.json` records the frozen coverage policy, priority tiers, and
`retained`, `redundant` or `material_limit` decisions. A semantic omission records
the reviewed representative and review ID. Retained text always comes from
original coordinates.

### Context supplied to the Builder

New scoped runs freeze `source_context_v2` alongside `entity_attribute_windows_v2`
and its coverage policy. The expansion must respect whole-span semantic
omissions, including context-role marks, as well as its existing frozen exclusions.
After selecting the marked core, the assembler uses the remaining character
budget for original text from sources that contributed to that core. It works
from the frozen parse, event scope, source questions and marked locations.

| Reading situation | What can enter the handoff |
|---|---|
| A short statement or passage | A whole section of up to 4,096 characters can enter when it contains a marked passage and a second topical cue. A section explicitly introduced by a marked summary can also qualify when its opening identifies the subject and matches the topic. For ordinary prose, at least half its text by character length must be marked or connected through its wording, reference or qualification. An incidental sentence can travel with the passage. |
| An interview | A short, contiguous exchange or sequence of exchanges can be kept with its questions, replies and speaker labels. A marked summary immediately above a transcript can open it under the same subject check. In a longer interview the exchange containing the mark, or the opening exchange introduced by that summary, can qualify on its own. |
| A gap in a longer account | Two consecutive marked ranges can enclose an explanation, response or condition in the same section. The gap may contain at most two intervening blocks and at most 1,200 characters including separators. The endpoints need a common subject term, question or reference. The intervening text needs a topical or connective cue, which may come through the adjoining paragraph inside the gap. |
| Other relevant passages | The assembler still considers immediate neighbours and runs local BM25 with event facets and source-linked reading and fact questions. A distant passage needs both topical wording and a focal-person or event cue. These additions never become new anchors. |

The recognizer uses source structure across sites. Section breaks, explicit
changes of subject, table rows and saved exclusions limit expansion. HTML
navigation and controls are handled during parsing. In flattened text, a
standalone fields listing contact names, labelled phone numbers or email addresses can mark a boundary. A
narrative mention of a contact, date, institution or publisher can remain.
Layout lost in the original parse can leave some peripheral text in a short unit.

The marked core is allocated first. Sentence completion, a needed referent or
qualification, and a bounded gap between two core passages get first access to
the remainder. Candidates share each priority level across questions. If a
whole unit does not fit, a smaller eligible exchange or self-contained prose
passage can still enter. A recognized question and answer are allocated together.
Headers and separators count toward the ceiling, normally 90,000 characters.
Unused space is allowed.

Each addition records its source version, reason and original coordinates.
Multi-block decisions record all member ranges. A bridge records both marked
endpoints. The rendered sample records offsets and marks a discontinuity with
an ellipsis. Additional text gives the Builder material to inspect. Only the
delivered marked core counts toward the search agent's verified fact checks.

Ordinary replay follows the frozen manifest, including `source_context_v1`
and earlier core-only runs. To upgrade deliberately,
`SearchController.reassemble(task_id, max_chars, expand_context=True)` saves
a successor linked by `parent_complete_id`. A v1 successor inherits its frozen
scope and exclusions.

## Read coverage and sentence boundaries

For evidence-selected tasks (`entity_attribute_windows_v2`), `inspection.py`
maintains one location ledger for originals actually included in a successful
model request. Each excerpt carries a stable `passage_id` tied to its source,
version, block and offsets. Context construction, failed requests, cached bodies
and read ranges omitted from the context do not create pending decisions.

The agent selects useful ranges using `fact_checks.evidence` or `priority_passages`
and excludes other shown text with `passage_exclusions: {"passage_id": "reason"}`
in the same ordinary action. A partial mark leaves the remaining text pending;
an exclusion covers only the unselected remainder of that shown excerpt. It
cannot exclude an entire source. Old decisions never apply to a new version.

Verified ranges come from validated marks. Reading context added during assembly
has its own coordinate record. Pending originals return under the same shared excerpt allowance,
before new candidates. Search, read and finish wait for their decisions. Deferred
actions are not counted as attempted searches or reads. Legacy document-selection
tasks retain their source-level contract.

`commit_evidence` saves independently valid updates before validating the next
tool action. One bad fact, rename, annotation or tool field cannot roll back a
valid selection. `evidence_feedback` identifies rejected items. The ledger and
marks survive checkpoints; resumed tasks need no duplicate fetch or model review.

New annotations may expand clipped prose to closed sentence boundaries inside
the same source block. Each extension must be fully covered by existing reads in
that version. Blank lines delimit paragraphs; tables and unfinished source
tails are not completed by this rule. Saved marks and frozen handoffs keep their
exact coordinates. A repeated mark is matched against its original and aligned
coordinates to avoid retaining both copies.

Alignment preserves the source wording. It does not correct a relevance mistake:
an endpoint already inside company boilerplate may include the rest of that
sentence. The agent still chooses the supporting passage. These checks are local
and introduce no model calls or additional search requests.

## Research questions and finishing

The pipeline has one research loop: acquire originals, navigate with local BM25,
select useful support and update `fact_checks`, then choose the next action from
those checks. Final selection and citation validation use the same evidence.
There is no separate LLM review or reranking stage.

Establish important questions from the confirmed task scope during ordinary
research, including task-derived questions whose sources have not yet been found.
Each question names one verifiable fact. A supported answer to one condition or
reason does not close an entire direction about conditions or reasons. Narrow the
answered check and keep important unresolved parts as separate checks.
New originals may add a distinct
reason, condition, response or outcome even when a broader check is supported.
An announcement can support what was announced while actual completion remains a
separate `planned` or `missing` question. These are model judgments about originals;
no evaluation fact list or event-specific rules are injected.

`fact_checks` updates accompany `search`, `read_source` or `finish`. Omitted checks
persist. Supported updates cite exact inspected locations; new source-only support
cannot establish delivery. Use `replaces: ["exact old question"]` to rename or merge
checks, preserving unresolved obligations as separate questions. Citation locations
and historical attempts follow the replacement.

Both search and read actions use `question` to identify the saved question while
`query` contains the search keywords. The first discovery search can omit it.
Accepted actions provide the attempt history; rewording keywords does not reset a
question. A new question explicitly named by an action is retained as missing until
support is recorded. The existing source/version/range and no-gain guards still control reads.

| Component | Responsibility |
|---|---|
| Sources | Acquire and version original bodies; acquisition alone is not inspection. |
| BM25 and previews | Offer bounded original passages for discovery or a named question; ranking does not establish support. |
| Agent and fact checks | Select useful originals and update atomic questions in the same action. |
| `inspection.py` | Track shown ranges, commit independent selections/exclusions, and defer the next action while decisions remain pending. |
| `research_steps` | Suggest review of inspected text, a cached location, or a previously unattempted targeted search. |
| Selection and delivery checks | Deduplicate, retain marginal evidence within the ceiling, and validate actual delivered support. |

Ordinary research follows the original task and new source leads. `question` is
optional on every search/read, and `fact_checks` records evidence rather than bounding
the exploration plan. Ordinary context no longer injects question-led `next_steps`.
Inspected sources receive rotating per-source preview allowances under the existing
shared excerpt and total-context limits. Unread cached discovery remains available.
Two similar queries are deferred only after repeated returned locations without new
marks; changing a question label does not bypass duplicate control, and different
queries, dates, negation or returned locations are not merged by a shared question.

Every first read, including a nonzero cursor, attempts eligible partial-body
completion before recording inspected text. If completion changes the version,
a nonzero cursor returns `source_version_changed` with a fresh `next_location`;
it records no inspected ranges or query attempt. Acquisition progress prevents a
stagnation stop while the next read is pending. Failed completion keeps the old
body and cursor. Already inspected versions and their saved marks stay fixed.

Finish uses the same pending-range check as ordinary actions. Voluntary finish
also requires explicitly supplied seed sources to be inspected or skipped with
concrete reasons. Deferred finish returns ordinary read actions; it never marks
cached bodies inspected. Skip decisions persist across deferred actions and
resume. Failed acquisition, exhausted source slots and forced finalization leave
explicit source gaps and cannot claim supported completion. Both source-based
and legacy span-based finish use this gate. Other candidates remain optional.

Unavailable seed originals and unresolved fact checks with unread cached matches
now share a persisted `source_recovery` receipt. The first voluntary finish or
soft stagnation stop prepares at most three recovery cases. Each uses the ordinary
Agent actions: inspect a located cache match first; for an unavailable original,
otherwise propose one targeted alternative-source search and inspect a usable
returned original. Finding a URL or reading a candidate does not resolve the gap.
Source versions and exact target ranges remain authoritative; partial downloads
retain their existing expansion policy and changed versions require new locations.

The recovery window uses at most six further model decisions and three read
attempts per case within existing budgets. Refreshing context, rewriting a query,
or resuming a checkpoint does not renew it. Explicit seed skip decisions remain
valid. An inspected candidate is skipped on subsequent recovery navigation so
another candidate, or the existing alternative-search allowance, can be used.
A linked question is resolved only by a supported fact check with valid,
current-version passage evidence; excluded text cannot supply that support
unless its cited subrange was explicitly retained. For an unavailable seed with
no linked question, restoring and reading that same original resolves access;
reading an alternative alone does not establish that it replaces the original.
Existing evidence review and explicit seed skip decisions handle that judgment.
Hard model/context limits and pause still stop research. Soft-stop counters are
not reset. Exhausted attempts may finish with gaps; inspected candidates and old
checkpoint completion labels cannot silently clear unresolved recovery gaps.

Before finish, the agent compares the original task with actual answers and records
unresolved requirements in fact checks or gaps. There is no separate `scope_review`
gate or followup turn. Historical scope-review fields are accepted but do not reopen
questions, defer finish or certify coverage. Existing saved fact checks and gaps persist.

Finish then performs one located citation repair if necessary. Once finalization
is imposed, undecided originals become
explicit source/version/offset gaps and cannot support a completeness claim.

Free-form gap notes with matching saved support receive at most one ordinary
finish-review turn within the existing model budget. `saved_gap_evidence` brings
whole selected ranges back under the shared excerpt allowance, including at
forced finalization, without marking new text. The model reconciles gap wording
and fact checks together, preserving announced quantities and dates while keeping
unconfirmed completion separate. Canonical ledger gaps need no extra review turn.

No model, reranker or provider stage is added. Decisions accompany existing model
calls. Ignored passages may consume existing retry turns; the current no-progress,
model, source, context and material budgets still bound the run.

Factual `gaps` derive from the checks after delivery validation. Other notes retain
acquisition failures and operational limits. `person_evidence.questions` links to
the same delivered checks, including renamed questions; status and detail are
recomputed rather than preserving an independent narrative. Invalid or omitted
support remains a gap even if a model described the fact as supported.

New manifests use `question_flow_v3`. Frozen older manifests retain their previous
selection and assessment behavior and exact original coordinates. The configured
model, search, context and final material limits are unchanged.

Changing the handoff budget in the workbench preserves the scoped manifest's
selection policy. A larger limit can admit additional marked evidence that
previously did not fit. The previous revision remains available.

## Frozen-source comparison

Use independently reviewed case labels against fixed source versions:

```json
[
  {
    "source_id": "saved-source-id",
    "version": "saved-source-version",
    "query": "What confirms completed delivery?",
    "expected_ranges": [{"block": 12, "start": 0, "end": 240}]
  }
]
```

Run the zero-extra-model baseline first:

```bash
python -m finmy.search.retrieval_eval \
  --run-dir output/search-eval/TASK/runs/initial \
  --cases cases.json --modes topic bm25 --output baseline.json
```

The comparison does not rerun web searches or alter the original run. Each mode
has its own checkpoint next to the report. Reports include original returned
ranges, labeled-evidence character recall and delivered characters. This is recall
against supplied range labels, not whole-web recall or overall precision. Keep the
source versions, labels and read limit fixed across modes.

Offline tests:

```bash
python -m pytest -q tests/test_search_retrieval.py tests/test_search_coverage.py \
  tests/test_search_passage_boundaries.py tests/test_search_evidence_selection.py \
  tests/test_search_evidence_routing.py tests/test_search_cache_selection.py \
  tests/test_search_question_flow.py tests/test_search_inspection.py \
  tests/test_search_acquisition.py tests/test_search_flow_transitions.py
```


### Pressure-triggered compaction of the full ledger view

This path applies when the context has no tiered memory view, including the
`legacy` memory setting and small states without a research workspace.
Before allocating excerpts or testing the hard context ceiling, the search agent
checks the serialized system/context size plus the upcoming excerpt allowance.
At 75% of `max_model_context_chars`, it builds a compact model-facing projection.
This is deterministic and adds no model call. The same projection is recomputed
on each decision and resume; `run.json` and source artifacts remain authoritative.

- Remove BM25 ranking diagnostics and acquisition timestamps, hashes and artifact
  paths from the prompt. Retain cursor locations, query outcomes, retry information
  and observed links.
- Group saved passage locations only when their annotations are identical. Groups
  inherit the enclosing source ID/version; all ranges, reasons, fact IDs, claim IDs
  and evidence roles remain recoverable. Different claims or versions stay separate.
- Keep every source, original task, full fact-check detail, unresolved question and
  conflicting status. No current-question filtering or prose summarization applies.
- Preserve pending-passage decisions, rotating source previews and the existing
  shared excerpt budget. Compaction cannot approve evidence or mark text as read.

`trace.jsonl` context-size events include `compaction.before_chars`, `after_chars`
and `saved_chars` for the base context including the system prompt, before excerpt
allocation. The existing `total_chars` measures the final user context without the
system prompt. Actual hard-limit handling remains in place if protected content
itself cannot fit. Final Builder delivery still uses the complete persisted marks.

This follows Anthropic's [context-engineering guidance](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents):
clear redundant tool results, preserve unresolved work, and retain persistent
records outside the working context. It uses structural compaction rather than
an additional model-generated summary.
