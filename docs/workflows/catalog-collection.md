# Catalog collection and withdrawal

Members confirm search material in the workbench. For person graphs, the owner decides on a reviewed version and can authorize the supervisor to file that decision. Collection uses the saved artifacts and runs offline.

## Confirm search material

To reuse a previous confirmed search on a new checkout, inspect `collected` in the [supervisor plan](../person-epg/workflow/supervisor-execution.md) and pass its manifest hash to `use-collected`. Review the final package separately for any evidence added after Search. After the authorized decisions have been filed, run the [read-only person audit](../person-epg/workflow/6-person-closeout.md) before considering local archiving.

In a catalog-linked search task, open **确认交接与收录**, check the actual handoff
and known gaps, enter the confirmer and choose **确认并收录检索材料**. No build task
is required. The event's `search/` contains:

- `builder-input.json`: exact confirmed payload, including the original passages.
- `sources.csv`: sources in that payload.
- `search-summary.md`: scope, usage and known gaps.
- `manifest.json`: search task, handoff revision, source versions and hashes.

Person input uses the same adapter as build creation. Ordinary event material
still goes through the existing evidence review before an Agent/Sparse build.
Saving a confirmed build continues to collect its actual input for compatibility.
Reassembly or rerunning search does not silently replace a collected version.
A subsequent explicit confirmation can replace it; prior task inputs remain fixed.

**材料已收录** means the current handoff has an intact catalog collection.
**已确认用于构建** identifies a handoff already bound to a saved build, even if its
catalog copy is later withdrawn. These facts do not imply graph acceptance.

## Select a person Event draft for content review

In **数据集 → 人物事件**, select the person, storyline and Event. **检索材料** shows the
collected sources, gaps, and frozen input. **用已收录材料创建构建** saves a ready
task using that exact input and receipt. The original search runtime is optional.
Older collections that contain only a source list and summary can be inspected
through their original search task.

Under **事件图**, compare completed drafts by their actual frozen input. One
search task can produce several handoff revisions. The workbench labels drafts
that use the current material and also allows an earlier version to be selected.
For a build with supplemental passages, the collected handoff identifies the original
material. The review bundle includes the complete `input.json` used for that graph,
with the additional passages and its own hash.
Choose a draft and click **将此版本送审**. **改送此版本** replaces the pending choice.
**撤回送审** returns the event to the pool of available drafts.

Open **任务中心 → 待处理** and select **图审核** to find a nominated person draft. Each person event has at most one pending version. Its shared record lives at
`workbench/review/<person_id>/<storyline_id>/<event_id>.json` and binds the build
ID to the graph, Gantt and effective input hashes. In **任务中心 → 批量送审**, select one saved partial graph or draft per event and submit them together. The supervisor works from the member PR checkout. A partial carries a versioned native run for closeout or recovery. A draft carries the effective evidence, native checks and any pre-supplement input. The supervisor returns the final version and recommendation, or a closeout note for unfinished work, on the same branch. The owner confirms the event list and merges, then the supervisor syncs main and files the authorized decisions. [Team setup](../../ENVIRONMENT.md) · [Supervisor commands](../person-epg/workflow/supervisor-collection.md)

## Discard a draft

After a build stops, **草稿采用选择 → 舍弃本次草稿** records the reason and marks
the task **已舍弃**. The execution/result status, files and usage are preserved.
**恢复待审核** reverses that selection without restarting construction. Discarded
person drafts cannot be collected or resumed until restored. Withdraw an accepted
graph first if it must then be discarded.

## Collect a reviewed person Event

1. Give Codex the selected package. It checks the draft against the effective input, applies supported corrections, regenerates the Gantt and reviews the final version. The report records the findings, remaining uncertainty and recommendation. Its header binds the event and build IDs to the graph, input and Gantt hashes. [Review Skill](../../skills/review-person-epg/SKILL.md) · [Shared report template](../../skills/review-person-epg/assets/review-template.md)
2. For a member submission, prepare the reviewed version in the original PR checkout with `--prepare-for-owner`. Codex leaves `decision: pending` with a recommendation of `accept` or `needs_revision`. Independent archives can enter the queue with a verified native parent. [Versioned corrections](../../skills/review-person-epg/references/revising-drafts.md)
3. The owner identifies the version and chooses acceptance or revision. The supervisor records that instruction using `python -m finmy.workbench.person_decision` and reads back the result. The owner can also use **负责人审核** with the prepared report or a matching upload. Both paths preserve the recommendation. Acceptance files `epg.json`, `gantt.html` and `review.md` in the event’s `epg/` and records their relative paths in `events.csv`. A return saves the feedback against the reviewed version. [Supervisor procedure](../person-epg/workflow/supervisor-collection.md)

Refresh derives **已收录** and download links from intact files, review bindings,
the current task's graph/input hashes and the matching catalog row. The same
recognition works for a correctly bound collection made outside the interface.
Other experiments for that event retain their own status. Partial output cannot
be accepted by changing a label. Revisions or regenerated HTML need a review bound
to their actual bytes. Zero structural errors is not proof of semantic correctness.

## Withdraw a collection

In the search or graph panel, enter the confirmer and reason, then explicitly
withdraw the event's current collection. It removes `search/` or `epg/` from the
formal catalog and archives the exact files under ignored
`output/collections/<operation_id>/`. Graph withdrawal clears accepted paths and
sets the event to `in_review`; source runs and prior build inputs remain intact.
Recollection uses the same confirmation/review checks.

Lightweight receipts in `workbench/collections/<operation_id>.json` record the
action, identity, file hashes, time, confirmer and reason. Source bodies are not
included in receipts. Unknown files, symlinks, modified collected artifacts and
stale versions are protected. File and registry changes roll back on write errors.
Members explicitly submit a batch from **批量送审**. The owner merges the reviewed batch. The supervisor then files the authorized decisions and commits the catalog updates.
