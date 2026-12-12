# Revising a draft from review findings

Take ownership of corrections that the frozen input supports. This applies to your own findings, a previous reviewer's report and the owner's formal return. Read each finding against the current graph and original passage before accepting it. Record the disposition of each finding, including a reason when the requested change is contradicted by the source.

1. Work outside the submission. Get its five binding fields from `review_event.py`. For a shared review, start from the selected version directory or downloaded ZIP. For an owner's return, use the exact version named by the decision under `workbench/review/<person>/<storyline>/<event>/decisions/`. A local native draft can be revised offline with the same procedure.
2. Author a JSON edit ledger on the frozen material. Set `parent_binding` to the exact binding object. Provide `editor` and one entry in `changes` per changed field. Use a stable collection and object ID, a top-level field path, the exact previous and proposed values, the located evidence IDs and your reason. Change dependent supports, links, summaries, Phase memberships and uncertainties together. Use a whole `/time` or `/support` value for a structured field. To add or remove a whole record, use an empty field and `null` on the absent side. For splits and merges, include `id_mappings` with the collection, `old_ids` and `new_ids`. A binding change or a different old value requires rereading the current draft.

   The following is one illustrative entry under `changes`. Substitute actual IDs, the field's original value, and the corrected wording and evidence from the event.

   ```json
   {
     "collection": "actions",
     "object_id": "ACT-example",
     "field": "/description",
     "before": "The director issued the restriction.",
     "after": "The director acknowledged receipt of the restriction.",
     "evidence_ids": ["EVD-acknowledgement"],
     "reason": "The signed minutes name the office as issuer and the director as recipient."
   }
   ```

3. Apply the ledger. The command checks the complete graph against the same effective input, regenerates the Gantt, records the changed fields and parent binding, and saves a successor under its manifest hash. The source and earlier working versions remain available. If the native check identifies a broken reference or unsupported representation, resolve its cause and rerun the command.

   ```bash
   python skills/review-person-epg/scripts/review_event.py "$source" --apply-repairs "$work/repairs.json" --output "$work/versions"
   ```

4. Inspect the successor printed by the command. Review changed fields, adjacent objects and claims that depended on the original wording. Reread the frozen sources for omissions and contrary evidence, then reassess the entire conclusion. If further repairs are supported, extend the ledger against the same submitted parent, retain the intermediate versions, and repeat. Write and self-review the final `review.md` against the **last** successor. Give the owner the changes, the remaining limits and the recommendation for this version.

   ```bash
   python skills/review-person-epg/scripts/review_event.py "$final_version" --template "$work/review.md"
   ```

5. For a shared review, prepare the recommendation and candidate in the owner's local EPG-dataset checkout. The tool replays the edits against the submitted parent before selecting the successor. For an unchanged draft, use the original version as the source. The workbench and the supervisor’s status command show the prepared recommendation.

   ```bash
   python skills/review-person-epg/scripts/review_event.py "$final_version" --check-review "$work/review.md" --prepare-for-owner "$dataset_checkout"
   ```

   For a native run, the tool can match its binding to a selected workbench submission and replay the ledger there. For an independent trial, deliver the working draft and checked report. When the owner wants that candidate prepared locally, supply its verified native draft as `--archive-parent`. The [supervisor runbook](../../../docs/person-epg/workflow/supervisor-collection.md) documents the import, decision and verification commands. When working from a formal return, start with the returned version's package. Preserve earlier reports and the formal return.

If a missing fact can be represented faithfully with a scoped Gap or competing accounts, make that repair and continue. If the frozen input cannot support a material correction, record exactly what is missing and why it affects the verdict. A change of research scope or frozen material requires its own version. Reserve formal acceptance and return for the owner.

For a member PR, prepare the version in the PR checkout. A draft derived from a member partial also needs the version directory passed via `--from-intake` alongside its verified native `--archive-parent`. Stage the version, review and batch summary on the original branch. The owner confirms and merges before formal collection. [Supervisor runbook](../../../docs/person-epg/workflow/supervisor-collection.md)

## Extending a reviewed draft with new evidence

Use the selected or returned **version directory** as the parent. A native verified draft or portable package also works for a local trial. An interrupted partial with missing construction steps still follows [partial closeout](partial-closeout.md). This workflow starts from the existing graph and produces a new offline review package; it makes zero Builder calls.

Start from the gap named in the previous review. Read the original passages already on hand before retrieving more. Seek documents or interviews that can establish the disputed actor, action and date. For each added sample, retain the URL, title, retrieval date, page or text range, sample hash and available original-file hash in a source manifest. Record the extraction method and any access limitation. For material prepared in an earlier window, retain its source manifest and original preparer attribution. The current window records its own selection, revisions and review. Include the preparation window’s profile, actual model, effort and session ID in the material manifest when freezing the evidence, even when no graph changes follow. If the available sources still leave the decisive claim open, report the specific gap and the sources checked; a useful handoff can retain the current graph version.

In a new event ledger, set `editor` to the actual editor and include a `revision_session` object. The project label is `gpt6.2-sol-high`; the Codex model ID is `gpt-6.2-sol` and the reasoning setting is `high`. Fill `model` and `reasoning_effort` from the executing session and `session_id` from its thread ID if available. Use JSON null for unavailable session details. Replays preserve these fields as supplied by the original editor. Historical receipts remain replayable.

```json
{"profile": "gpt6.2-sol-high", "model": "gpt-6.2-sol", "reasoning_effort": "high", "session_id": null}
```

1. Preserve the parent package. Copy its effective `input.json` to a work file. Append original passages to `samples` using fresh sample IDs. Add only the corresponding new records to `user_query.extras.source_registry`. Further excerpts from an existing source may reuse its source ID. Preserve the query, scope, prior samples (including their order), and prior registry metadata. Put reviewer instructions in the ledger or working notes.
2. Read each added passage alongside the affected old graph objects. Prepare the usual parent-bound edit ledger. Add a top-level `sample_reviews` map keyed by **every added sample ID**, explaining what it supports, contradicts, duplicates, or leaves unresolved. For a new claim add located Evidence records and update the actual field supports. Use exact quotes and offsets (the native `ground_quote` helper can locate them). Check dependent actor roles, opportunities versus completed acts, time precision, gaps, relations and phase boundaries. Reassess coverage even where old objects are retained.
3. Apply the edits and new material together. The command checks the append-only input, validates the graph against its effective sources, rerenders the Gantt and saves the version. The package retains the original handoff and a replayable receipt with the material delta and edit ledger.

   ```bash
   python skills/review-person-epg/scripts/review_event.py "$parent" \
     --apply-repairs "$work/repairs.json" --supplement-input "$work/input.json" \
     --output "$work/versions"
   ```

4. Replay from the same parent using the **printed successor directory**, in a separate output directory. The manifest hash and all files must match. The receipt already contains the added passages. A second supplement uses the latest effective input as its parent and retains the earliest handoff.

   ```bash
   python skills/review-person-epg/scripts/review_event.py "$parent" \
     --apply-repairs "$successor/revision.json" --output "$work/replayed"
   diff -qr "$successor" "$work/replayed/$(basename "$successor")"
   ```

5. Inspect both the added content and the unchanged graph under the new evidence, complete the newly bound review, and return the version, source manifest, revision receipt, replay result and report to the supervisor. The supervisor verifies the handoff and uses the owner-preparation step above for a shared event. A technical replay does not establish collection readiness. Record unresolved implementation steps or material gaps in the recommendation. Use a new full Builder run when a broad change of scope or a missing native construction stage calls for it.
