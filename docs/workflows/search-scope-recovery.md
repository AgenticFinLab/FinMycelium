# Search scope, recovery and delivery

New confirmed `person_event` searches open two required questions. One covers the
event's central action or decision. The other covers the focal person's own action
or statement. Each needs a separate assessment tied to an inspected original
passage that actually reaches the Builder input. Both may cite the same passage
when its wording supports both claims. Details from `research_scope.include`
guide additional questions. Unresolved details stay in the handoff's gaps.

The agent sees core questions first in `core_scope` and receives normal
`next_research_steps`. Questions may be refined using the existing `replaces`
history. Each required question keeps its own assessment through a rename. The model must judge the
claim and actor from original text. The deterministic gate verifies inspected
source/version/coordinates, selected ranges and the actual delivered text. It
does not infer a personal donation from trustee totals or interpret membership
as a particular investment decision.

Task creators can additionally specify `core_questions`, a list of strings or
objects such as `{"question":"What does the named archive's page establish?",
"target":{"url":"https://example.org/archive.pdf","page":156}}`. A pinned
target requires that document URL and PDF page. Use this only when the question
specifically concerns that document; general factual questions may use alternative
originals. PDF pages are one-based parser pages, not printed page labels. Normal
seed fragments remain navigation clues. Compare archive number, reporting year,
title and target passage before recording support.

## One recovery path

The existing question-linked `source_recovery` ledger is shared by normal finish
and soft stagnation. It offers unfinished local OCR, unread cached sections or
seed originals, then one targeted alternative-original search. A finished prefix
does not mean a PDF is fully parsed. These are the ordinary `read_source` and
`search` actions; there is no second search loop or automatic evidence approval.

Reading a candidate records an attempt. Only valid located support resolves its
linked question. New source versions invalidate old cursors; reading advances
within the new version. Hard budget/context limits and user pause still win.
The six-call window, per-case search/read counts, pending judgments and unresolved
gaps survive restart. Newly discovered questions can join the same active window;
they do not restart it. Exhaustion retains the missing evidence and its reason.

## Freeze and compatibility

Core citations are allocated before other citations and gain-marked passages.
If a core citation does not fit the material budget, the handoff is `insufficient`
and `scope_coverage` identifies what is missing. The original research fact ledger
is retained so reassembly can use the same established evidence at a larger
budget. The delivered assessment belongs to that handoff version.

`freeze_search_input()` recomputes coverage against the selected immutable source
versions and actual samples. Confirmation of an incomplete input no longer bypasses
a missing core requirement. Supplement the research or explicitly adjust and
reconfirm the scope in a new task. Unresolved non-core details may remain gaps.
Simple collection and emergency handoffs can deliver original text before the
two assessments exist. Such material still requires evidence review for a new
build. A legacy handoff can be replayed byte-for-byte when a saved build
confirmation or dataset receipt matches the task ID, revision and input hash.
A legacy handoff with no such record needs a reviewed successor. An unfinished
legacy agent search adopts the questions when it runs again, keeping its source
versions, earlier calls and budget. Opening an old result preserves its checkpoint.

This patch also includes the cached PDF OCR continuation described in
[PDF OCR](search-pdf-ocr.md): completed pages are retained and only unfinished
pages are retried. Installing OCR dependencies and increasing a timeout does not
turn uninspected text into selected evidence.

## Offline verification

Install the project's test dependencies and run from the repository root:

```console
python -m pytest -q tests/test_search_scope_contract.py tests/test_search_substantive_gain.py tests/test_search_semantic_memory.py tests/test_search_source_recovery.py tests/test_search_source_recovery_v2.py tests/test_search_recovery_completion.py tests/test_search_pdf_ocr.py tests/test_search_pdf_ocr_resume.py tests/test_search_materials.py tests/test_search_handoff_context.py
```

Expected: all tests pass without a search provider, paid model call or network
fetch. `tests/fixtures/search_scope_failures.json` records the supplied five-event
archive hash, each original input hash, scope text, the actual E0005 wrong-archive
excerpt and all five E0026 frozen samples. Positive completion/page transitions
use explicitly synthetic tool fixtures. Tests cover:

- Scope questions start missing for all five events; planning is not evidence.
- E0005's 30484915 cover cannot satisfy a pinned 30484412/page-156 question.
- E0026 membership and aggregate donations leave fees/payments unresolved.
- Fully read prefixes can still enter OCR continuation and bounded recovery.
- Pending comparisons do not count as no gain; valid later judgments can earn gain.
- Core evidence survives selection or blocks freeze; forged ready flags and
  payloads missing the cited text cannot bypass the gate.

The uploaded archive contains frozen inputs, not raw PDF caches or provider
checkpoints. These tests reproduce their delivery failures; they do not claim a
new live search recovered all missing historical evidence.
