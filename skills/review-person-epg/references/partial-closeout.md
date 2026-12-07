# Resolving unfinished Person Event builds

Use the native run directory for construction work. A verified workbench draft package already has the artifacts for content review. Start from the input actually used and the attempt selected by `state.json`. Keep the original archive or registered task available.

## Identify the work that remains

Read the execution status and stopping reason, the adopted facts and graph, and the native checks. The [review helper](../scripts/review_event.py) reports body and proposal coverage for extraction ranges. Even with full extraction coverage, consolidation or relation tasks can remain open. Inspect the affected ranges, task IDs, rejection and retry receipts in the run. A run can have facts and checks before it produces a graph. Its state is still useful for recovery.

- **Work Codex can finish.** A response or passage is available and the remaining decision can be reproduced against the frozen evidence. Examples include resolving a duplicate candidate, repairing a merge that dropped a citation, assigning a recovered Action to a supported Phase, or retaining competing accounts. Check downstream dependencies as part of the repair. An empty `actionable` list means the shortcut found no matching operation. The saved facts and receipts may still support a replay.
- **Work the Builder needs to execute.** Identify a required step that has yet to produce usable output and cannot be completed by replaying the available evidence and receipts. Common cases are unread body ranges after a limit or an interrupted organization or relation pass with no usable result. A delivered source can have unprocessed ranges, and a processed range can still have unresolved proposals. Count and inspect these separately. A frozen source that leaves a date unknown can support a bounded Gap in a complete draft.
- **Work already completed by the Builder.** A verified `draft` goes straight to Codex for content and evidence review, supported repairs and self-review of `review.md`. A warning about personal attribution or source precision belongs here. If the graph is complete and the Gantt alone failed, regenerate it offline from the verified graph and effective input, then check the binding. [Native result statuses](../../../docs/person-epg/builder/5-validation-and-output.md) · [Rendering a saved graph](../../../docs/person-epg/visualization/usage.md#export-from-a-saved-json-file)

## When the original build should continue

Locate the registered task and the last usable attempt. Name the earliest unfinished step, the stopping reason and the prior work whose responses can be reused. Check the frozen input, protocol, code, semantic configuration and dependencies through the native recovery path. It validates checkpoints individually. An archive missing a checkpoint may still support offline fact corrections. Obtain the matching original run when its execution history is needed.

In the workbench, **准备恢复构建** prepares the task. **开始人物构建** starts it after authorization for model calls. The Builder retains cumulative usage, limits and prior attempts. Check that any new model calls, retrieval or budget increase are covered by the authorization for this run. If authorization is missing, give the operator the run ID, missing stage and specific action to authorize. Supported compatibility migrations have their own preconditions. When the original task cannot resume and construction is still needed, record why and identify the confirmed input for a separate build. A changed scope or material set needs its own frozen version. [Builder recovery](../../../docs/person-epg/builder/4-execution-and-recovery.md) · [Workbench controls](../../../docs/person-epg/builder/usage.md#construction-and-recovery)

For a member PR, inspect a working copy of the versioned `intake/<version>/run/`. The manifest lists transferred files, the member's Builder commit when recorded, and accepted tasks whose checkpoints are missing in an archive. Inspect the native state and the exact checks first. On a stopped native run awaiting another Builder step, `review_event.py` reports its stopping reason and remaining work. With explicit authorization, the native Python entry point can resume a compatible copy without the member's SQLite or workbench. Run it from a trusted FinMycelium checkout in the configured project environment:

```python
import json
from pathlib import Path
from finmy.person_epg.build import run_event

run = Path("path/to/working-copy")
evidence = json.loads((run / "input.json").read_bytes())
state = run_event(evidence, run, resume=True, allow_network=True)
```

Keep the original run, especially if another working copy has offline revisions. Honor the cumulative call limit; to raise it, pass an explicitly authorized `config={"max_calls": approved_total}`. Check the native implementation fingerprint and the compatible recovery procedure for older builds. An unfinished public Search supplement retains its usage ledger. If it still needs downloaded source bytes, restore the exact URL/version referenced there or record that dependency in `closeout.md` before resuming. For a finished draft successor use `--archive-parent` and `--from-intake` in the [supervisor runbook](../../../docs/person-epg/workflow/supervisor-collection.md).

**For a mixed case, preserve the resumable parent.** For example, adjudicate a duplicate candidate on a working copy while a required relation pass still needs Builder. Keep the decision and parent binding in the review directory. The workbench refuses to resume a task once an offline revision has been applied to that task. Resume the untouched original when authorized, then check the saved decision against the returned version and replay any change still applicable. If the registered task already has an offline revision and still needs model construction, use a new task from its confirmed input. [Resume rules](../../../finmy/workbench/build_tasks.py)

## Apply an offline revision

1. Map each outstanding receipt to its task, candidate or field, and the frozen passage. Check the speaker, actor, date and support affected by the decision. A retry may share the reasoning for its original proposal. Retain the link to each affected receipt.
2. For an eligible retained Context with a documented gap or a supported decision to decline additional evidence, use **检查与收尾** on a registered task ready for offline closure. In a standalone working copy, use `load_review`, `pending_items`, `support_groups` and `close_pending` with the reviewed state hash. The decision names the key, reviewer and reason, plus the specific Context ID or acknowledged support-change receipts. Reopen the successor after each applied revision. [Native closure](../../../finmy/person_epg/event/closure.py) · [Support decisions](../../../finmy/person_epg/event/closure_support.py)
3. For other reproducible changes, use an existing replay or write one for this run in the review directory. Recover a rejected candidate from its saved response where available. Label a correction derived directly from frozen material as a reviewer proposal. Apply decisions through the relevant native receivers and validators. Preserve field-level evidence, supports and disagreements, and record old-to-new IDs for changed objects. Keep the parent binding, the decisions and the replay. [Construction and acceptance of operations](../../../docs/person-epg/builder/3-construction-flow.md)
4. Rebuild affected graph objects, Phase membership, Context references and relationship endpoints. Recheck any discovery or review whose scope changed. If this requires a missing Builder pass, preserve the independently reproducible work and follow the recovery path above. Replay from the same parent and reconcile each resolved receipt with the resulting facts and graph. A successful proposal preview establishes only that proposal's acceptance.

## Verify the result and hand it on

Inspect the working run whose `state.json` selects the saved successor. Confirm body coverage, proposal dispositions, graph and fact validity, Action-to-Phase membership, applicable relation checks and the bound Gantt. Supported Gaps and recorded disagreements can remain. Once the helper verifies the draft and returns its binding, **continue content review in this task**. [Draft revision](revising-drafts.md)

If the result is still incomplete, deliver `closeout.md` with the run and version, work actually applied or prepared separately, outstanding objects and evidence, and the next action. For a Builder handoff, identify the original task and stage to resume or the specific reason a separate build is needed. Reserve collection advice and the formal review report for a verified draft.
