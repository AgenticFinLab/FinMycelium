# Two-round supplemental research

Only for an existing person after Initial Research and Revision. Each person gets a new, resumable session with GPT-6.2 Sol (`gpt-6.2-sol`), high reasoning effort and live web search. Keep the original research sessions separate. The supervisor provides the approved dataset commit and person ID and records both rounds under one assignment.

## Supervisor preparation

From the FinMycelium checkout, set `DATASET` to the local EPG-dataset top level, `BASE` to the full approved commit on its main history, `BATCH` to a new private supervisor directory outside both repositories, and `PERSON` to a registered person ID. Do not fetch additional branches. The supervisor checks current assignments and reserves the person before dispatch.

```bash
tool=skills/supplement-person-research/scripts/supplement.py
args=(--dataset "${DATASET:?}" --revision "${BASE:?}" --root "${BATCH:?}" --person "${PERSON:?}")
python3 -B "$tool" prepare "${args[@]}"
```

The helper selects one registry row and that person's four files from the approved version. It stages a working copy with the original format template, source exporter and supplement instructions. It refuses to replace an existing assignment. Keep the skill version fixed during a run. Resume the original session if interrupted.

Expose only the prepared person's workspace to the research session. Use a clean environment without repository history, other workspaces, inherited project memories or access to other local research and collaboration tools. Keep web access for public source investigation. Verify the read boundary before launch. A new working directory or a write restriction alone does not enforce read isolation. When enforcing this boundary, the supervisor runs all repository checks separately. Do not claim a blind evaluation for this workflow.

Start Codex inside the prepared workspace with the selected model and web search. A CLI invocation in an already isolated environment is

```bash
codex -m gpt-6.2-sol -c 'model_reasoning_effort="high"' --search
```

## Round 1 · Supplementary research

```text
Read assignment.json, skills/supplement-person-research/SKILL.md and its templates. Run round one only for the assigned person. Use the supplied plan as the declared baseline, investigate overlooked choices and missing matters using public originals, and preserve useful ordinary behavior and background. Save findings.md, leave the candidate files unchanged, summarize coverage and gaps, and wait for the verification prompt.
```

Inspect the findings and browsing receipts. Check that every event was considered and important assertions have locatable public evidence. Resume unfinished work before accepting round one. From the supervisor shell run `python3 -B "$tool" round1 "${args[@]}"` to validate the file inventory and record the accepted findings hash outside the worker directory. Preserve that receipt during round two.

## Round 2 · Verification and revision

Send in the same session.

```text
Re-read assignment.json, skills/supplement-person-research/SKILL.md, its templates, the assigned plan and findings.md. Run round two. Reopen decisive passages, challenge each change and record actual access under Source checks in supplement-report.md. Update only the candidate copy within the original template. Preserve existing scope and records, add supported independent events where justified, reconcile counts and directories, and regenerate sources.csv. Flag unresolved attribution and proposed window changes for supervisor review. Stop before promotion.
```

## Supervisor acceptance

Run `python3 -B "$tool" round2 "${args[@]}"`. Inspect the diff against the approved baseline and the actual web receipts. Check source meaning, personal attribution, full event coverage, no loss of useful prior material, treatment of alternative actors and whether any new matter belongs inside an existing event. Review before promoting any changes. Structural checks cannot establish that an original was read or supports a claim.

Match the private Source checks table to the actual page or document in each round by source ID and URL. Review every `source_followup` entry and any unmatched claim of reopening. Record supervisor checks separately. Keep unverified claims as leads or withdraw them. Reconcile narrative counts with the master table, handoff, CSV and directory tree. Check a changed choice for available information, real alternatives, authorizing actors and stated reasons. For any proposed scope change, keep the existing window until approved, then update the master table, activity period, related notes and CSV together and preview the resulting Search task offline.

Only transfer approved changes to the corresponding person directory. Keep both reports, private receipts and working copies outside the dataset. Reconcile concurrent edits before applying anything. Validate the adopted plan and directory tree, run the dataset's `python3 scripts/validate_tables.py` and reconcile usage under `research_supplement`. Future jobs use the normal full-event Search scope. The supplemental questions are leads and do not become mandatory checks automatically.
