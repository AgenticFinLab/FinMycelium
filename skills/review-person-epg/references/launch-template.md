# Person Event review prompts and session settings

| Setting | Project baseline |
| --- | --- |
| Executor | Codex |
| Model | GPT-6.2 Sol (`gpt-6.2-sol`) |
| Reasoning effort | High (`high`) |
| Evidence for the verdict | Frozen effective input for the selected build |

Select the model and reasoning effort in the Codex window, or start from the FinMycelium checkout with the following command.

```bash
codex -m gpt-6.2-sol -c 'model_reasoning_effort="high"'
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
