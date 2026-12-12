# Person Event review prompts and session settings

| Setting | Project baseline |
| --- | --- |
| Project profile | `gpt6.2-sol-high` |
| Executor | Codex |
| Model | GPT-6.2 Sol (`gpt-6.2-sol`) |
| Reasoning effort | High (`high`) |
| Evidence for the verdict | Frozen effective input for the selected build |

Select the model and reasoning effort in the Codex window, or start from the FinMycelium checkout with the following command.

```bash
codex -m gpt-6.2-sol -c 'model_reasoning_effort="high"'
```

For a supervisor-launched window, choose a launcher that sets both parameters explicitly. Inside the new or resumed review turn, from the same checkout, run:

```bash
python3 skills/review-person-epg/scripts/check_review_session.py
```

On success, record its model, effort, thread and turn ID alongside the review handoff. If the local session log is unavailable, verify both settings from the active turn's runtime metadata. If they differ or cannot be verified, continue any independent native Builder work and move the content review to a verified High turn. Preserve the earlier editor and reviewer settings when reusing existing artifacts.

### Supplement and revise one event

The supervisor fills in the event ID, exact parent version or native binding, previous review, inputs already acquired (or “none”), and a fresh working directory. Start one new window from the checkout containing the supplement workflow. Keep this assignment in the same window through handoff.

```text
Follow skills/review-person-epg/SKILL.md for {{event_id}}. Use parent {{parent_path_and_version}}, prior review {{review_path}}, and existing material {{material_path_or_none}}. Work in {{event_work_directory}}. Verify the parent, investigate the cited gaps, and use public original sources to supplement the evidence where needed. Record provenance and your actual session settings. Revise the existing graph, replay the receipt independently, and self-review the exact successor. Return the parent and successor hashes, paths to the evidence and review, recommendation, and remaining gaps to the supervisor. Keep shared repository and collection decisions with the supervisor.
```

### Review a member batch PR

```text
Follow skills/review-person-epg/SKILL.md and the supervisor collection runbook for AgenticFinLab/EPG-dataset PR #{{number}}. Check out its head in {{pr_dataset_checkout}} and work in {{independent_review_directory}}. Use the files in that PR. Review each original version separately. For a partial, preserve the native input, work on a copy, close supported items offline, and identify or resume the necessary Builder step within the authorized scope. Review verified drafts against the frozen evidence, apply supported corrections, and self-check each final review.md. Prepare the exact reviewed versions and recommendations, or a closeout.md for events needing further work. Commit and push the event summary and review files to this same PR branch. Give me the head commit and the event list. I will confirm the outcomes and merge. Formal collection follows my version-specific decision on the merged dataset.
```

### Review a partial build or a draft

```text
Follow skills/review-person-epg/SKILL.md for {{native_run_or_review_package}}. Work in {{review_directory}}. For a partial, complete the supported offline work and identify any required Builder step and its usable checkpoints. Use existing authorization for new Builder calls or give me the specific handoff. On a verified draft, go straight to content review, make and verify the supported repairs, then self-review review.md. Prepare the final version and recommendation in {{local_dataset_checkout_if_shared}}. I will make the formal decision.
```

### Revisit a review

```text
Re-read skills/review-person-epg/SKILL.md and {{review_path}} against {{native_run_or_review_package}}. Verify and implement the evidence-supported corrections in {{feedback_if_any}}, rerender and review the successor, and prepare its report for my decision. Explain any material point the frozen sources still cannot settle.
```

The initial request includes self-review of the completed [review.md template](../assets/review-template.md). The second prompt is available when feedback, corrected material or a new version warrants another pass.

### Ask the supervisor to record my decision

Use this separately when the owner has chosen an outcome for a particular reviewed version.

```text
Record my decision to {{accept_or_return}} {{event_id}}, reviewed version {{version_or_unambiguous_candidate}}, in {{local_dataset_checkout}}. Use the supervisor collection runbook. Record {{owner_and_decision_reference_or_instruction}}, verify the filed result, and give me the version, decision and record paths. Git publication scope: {{local_only_or_authorized_sync}}.
```

For an independent archive, identify its verified native draft, final package and filled report. The [supervisor runbook](../../../docs/person-epg/workflow/supervisor-collection.md) gives the commands for both entry points.

## Recheck a Search before Build

Use the same project profile and session settings. The supervisor supplies the saved `materials` output and a private working directory.

```text
Follow skills/review-person-epg/SKILL.md and references/search-evidence.md for a pre-build Search recheck of {{event_id}}. Read the materials preview at {{preview_path}} for parent {{parent_sha256}}. Work offline in {{review_directory}}. Verify each required claim in its original context. If every core question has direct support, save the bound assessment JSON and list residual gaps. Otherwise identify what is missing and propose a targeted follow-up. Preserve the parent and return your findings to the supervisor without starting Search, Build or collection.
```
