---
name: review-person-epg
description: Recheck cached Person Event Search evidence before Build or audit and repair a Person Event EPG draft, including targeted source collection and replayable revisions when a review identifies missing evidence. For a partial build, resolve evidence-backed work offline and identify any unfinished Builder step that needs a checkpoint resume. Deliver a version-bound review and recommendation for the dataset owner.
---

# Review a Person Event EPG

For a pre-build Search recheck, use the [pre-build prompt](references/launch-template.md#recheck-a-search-before-build) and [original passage procedure](references/search-evidence.md). Return the evidence assessment or precise gap to the supervisor. Stop before the graph workflow below.

Review one event and one identifiable build at a time. A verified draft goes straight to content review and supported repairs. A partial needs a decision about the work still missing. The owner makes the formal collection decision.

Use the [launch prompts and session settings](references/launch-template.md). The workbench and this Skill use the same [review.md template](assets/review-template.md). Keep stable section headings and artifact IDs. Write the report in English by default, or in the requested language. Preserve quotations in their source language.

At the start of each content review or re-review turn, verify the actual model and effort using the launch template's session check. Use a verified GPT-6.2 Sol High turn for the version-bound recommendation. Previously prepared evidence, graph revisions and native Builder checkpoints keep their original attribution and remain available for that review.

For a returned draft with an evidence gap, the supervisor assigns one event and pins its parent version and prior review. Open one fresh event window with the project profile `gpt6.2-sol-high`. Use the [supplement assignment](references/launch-template.md#supplement-and-revise-one-event) and [evidence revision procedure](references/revising-drafts.md#extending-a-reviewed-draft-with-new-evidence). Keep source collection, graph edits, independent replay and self-review in that window. Return the package and recommendation to the supervisor for verification and the owner's decision.

## 1. Establish exactly what is under review

For a member batch, use the [supervisor runbook](../../docs/person-epg/workflow/supervisor-collection.md) and the [batch prompt](references/launch-template.md). Inspect the original PR branch before merge. Copy an intake run to the review workspace for repairs; retain the member snapshot. Return each reviewed package and report, or its actionable closeout, on the original branch. The owner confirms the list and merges before formal collection.

Start with the native run directory, the version directory from the dataset, or the ZIP downloaded from the workbench. In a batch, keep each event's evidence and report separate. Use the FinMycelium checkout and its Python environment.

```bash
python skills/review-person-epg/scripts/review_event.py "/path/to/run-or-package"
```

Use the input actually consumed by the build. When the Builder appended evidence, the base input explains the change and the effective input supplies the offsets. Preserve the submission and earlier reviews. For an old ZIP without its checks or manifest, obtain the matching native run or a fresh export.

For native runs inspect `triage.next_step` and `triage.groups`. Each group points back to every
unresolved task, the affected candidates, original citation locations and the latest objections.
Verify the original reports, accepted neighbors and conflicts. Reconcile every underlying receipt
even when a group has a single root cause. An unchanged support reference preserves its original
premises and explanation. Check whether the quoted source actually supports the resulting claim.
Use the guidance to prioritize inspection. Only the version-bound checks and a complete content
review establish readiness. A failed final repair with complete coverage can merit offline closeout.
Missing bodies, organization or relation-discovery scopes still require the corresponding native work.

| What the records show | What Codex does |
| --- | --- |
| The helper verifies a native `draft` or a complete workbench package and returns its `binding`. | Start at step 3. Review and fix attribution, time, omissions, relationships and other content issues. Warnings, documented uncertainty and `review_required` are part of this review. |
| A `partial` has a pending decision that the frozen passages, accepted facts and saved receipts can settle. | Use step 2 to apply and replay the supported change. Once its successor passes the draft checks, continue directly to step 3 in the same task. |
| A required construction step has no usable result, such as a body range never processed or a required relation pass interrupted before it returned. | Identify the earliest missing step. Use the original Builder task and its compatible checkpoints when available. Carry out any independent offline work in a separate working directory. Reinspect the actual result after Builder runs. |

Read `execution_status`, `result_status` and `render_status` separately. While a worker is active, use its progress record and wait for a stable result. If a verified source graph only needs its Gantt regenerated, use the offline renderer and recheck the binding. Procedures for mixed cases, resume eligibility and authorization are in [partial closeout](references/partial-closeout.md).

## 2. Resolve unfinished construction

Follow [partial closeout](references/partial-closeout.md) per unresolved item. Apply reproducible evidence-backed decisions yourself. For a required Builder pass, preserve the resumable parent and identify the missing stage and usable checkpoints. Use existing authorization for any new Builder calls within its scope and budget. If work must wait, deliver `closeout.md` with the version, completed work, outstanding dependency and next action.

Resume content review as soon as the latest output passes the draft checks. Bind the report to that version.

## 3. Audit the draft in both directions

Read the [content review guide](references/content-review.md) and use its links to the structural specification and native graph contract to resolve disputed cases. Apply these rules to this Event, including fields with no automatic warning.

Create the prefilled template outside the immutable package, or work on a separate copy of the downloaded form. Existing reports can be revised in a new working copy. For a v1 form, generate the current template with the original package bindings.

```bash
python skills/review-person-epg/scripts/review_event.py "/path/to/run-or-package" --template "/working/directory/review.md"
```

- **Graph to source.** For each material assertion trace the object ID, specific field, evidence ID, source, sample and passage. Read the surrounding turn or paragraph. Test who spoke, who acted, when the action occurred, and whose knowledge the source establishes. Distinguish a document's wording (`O`), a source's factual claim (`A`) and an inference (`I`). A question can supply context while the answer supplies the claim. Read split passages independently.
- **Search handoff.** [Check the initial evidence](references/search-evidence.md#during-graph-review) for personal attribution, partial text, direct versus second-hand accounts and unresolved qualifications.
- **Source to graph.** Read through the frozen samples within the event scope. Look for consequential actions, responses, constraints, contrary accounts or changes of circumstances that the graph misses, duplicates or assigns to the wrong person. Give a passage and the affected or missing object. Record the actual scope inspected if access or time cuts review short.
- **Process and relationships.** Check that Stage boundaries correspond to changes in the situation and Phase boundaries to changes in behavior. Verify occurrence windows, duration, one-sided dates and source precision. For a consequential edge, trace both endpoints, direction and predicate. Check that context was knowable at the time and applies to the correct action or phase. Confirm that the bound Gantt represents the graph you read.
- **Consequences.** Explain which findings change the event's interpretation, which can remain as expressly bounded uncertainties, and which require correction. Link a finding to the smallest repair and the evidence that would resolve it. Represent disagreement between sources explicitly. Use the [field evidence rules](../../docs/person-epg/structures/4-evidence.md) when the kind of support is disputed.

## 4. Apply supported repairs and re-review

Act on your findings and any earlier reviewer or owner feedback. Follow the [draft revision procedure](references/revising-drafts.md) to edit supported fields, correct dependent evidence or edges, save an immutable successor, run native checks and rerender the Gantt. Reopen the affected passages and review the successor. Iterate while the frozen evidence supports a concrete improvement. Document how each significant finding was resolved. Escalate the specific question only when evidence, scope or permission actually prevents further progress.

## 5. Review the report and advise the owner

Complete the template with the actual reviewer (e.g. `Codex`) and an ISO 8601 review time with time zone. Use `recommendation: accept` when the evidence supports collection of this exact draft, or `recommendation: needs_revision` when a material issue or incomplete review prevents it. Leave `decision: pending` for the owner.

Reread the finished **review.md** as a reviewer. Independently reopen passages that drive the recommendation, check their speakers and offsets, and look for a counterexample in the effective input. Resolve any contradiction between the findings, limitations and recommendation. Enter what you checked and corrected in the final section. Then run the binding and completeness check.

```bash
python skills/review-person-epg/scripts/review_event.py "/path/to/run-or-package" --check-review "/working/directory/review.md"
```

When assigned to stage a shared event, add `--prepare-for-owner "/path/to/EPG-dataset"` to the final check. This makes the report and the reviewed version available in the local pending queue. Deliver the report path, exact version, recommendation, consequential repairs and remaining limits. The owner can give their decision in the supervisor conversation or use the workbench. The supervisor records an authorized, version-specific outcome using the [collection runbook](../../docs/person-epg/workflow/supervisor-collection.md). An independent archive can also be staged from its verified native draft with the procedure in that runbook.
