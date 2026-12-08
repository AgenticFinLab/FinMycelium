# Person research prompts and session settings

## Session settings

Use the following project baseline for person research:

| Setting          | Value                     |
| ---------------- | ------------------------- |
| Model            | GPT-6.2 Sol (`gpt-6.2-sol`) |
| Reasoning effort | High (`high`)           |
| Web search       | Live search enabled       |

Select the model and effort in the Codex window, or start a research session from the FinMycelium checkout with the command below. FinMycelium Search and Builder keep their own task settings.

```bash
codex -m gpt-6.2-sol -c 'model_reasoning_effort="high"' --search
```

For a person selected from `EPG-dataset/person-epg/plan-person.csv`, copy that row’s `initial_prompt` and `revision_prompt`. They use the templates below and a plan path relative to the FinMycelium checkout. Start with the sibling EPG-dataset checkout writable, for example by adding `--add-dir ../EPG-dataset` to the command above when running it from FinMycelium.

For a new task, send the initial prompt, then the revision prompt after delivery. Revision covers self-review, catalog filtering, final numbering for a new catalog, a directory for every retained event, the progress CSV, the generated source CSV, and the README entry. It can proceed without feedback from another window. This completes the normal planning cycle; retain open questions for event-level work. Use the same revision prompt for later updates when needed.

## Initial research prompt

Replace the person and scope placeholders. The Skill defines directory creation and the shared `EPG-dataset/person-epg/` root, with a separate directory for each person. For full-life research, use `their full publicly documented life through the research date` as the research scope; use an explicit period or topic when requested.

```text
Follow skills/plan-person-research/SKILL.md and its template to conduct research on {{person_name}} covering {{research_scope}}. Complete the research and save the English research plan according to the skill, pending my confirmation.
```

Research methods, source requirements, and deliverable structure remain in [SKILL.md](../SKILL.md) and the [research plan template](../assets/research-plan-template.md). Keep the launch prompt limited to the case inputs.

## Revision prompt

Replace the plan path. The agent follows the current Skill to assess the plan and prepare its files and directories. A new session can use this prompt with access to the plan and the same settings.

```text
Re-read skills/plan-person-research/SKILL.md and its template, then review {{research_plan_path}} and revise where needed. After review, create the directories that are ready according to the skill and update the directory tree. Save the plan and summarize changes, created directories, and remaining questions.
```
