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
