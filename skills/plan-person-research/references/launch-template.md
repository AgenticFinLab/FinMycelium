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

Use the two templates below for each person. Check the sibling dataset's `person-epg/people.csv` for existing names, aliases and IDs. For a registered person, use the plan path from that row. For a new person the supervisor reserves an ID and directory locally. Include those details in the assignment when dispatching parallel sessions. Give each window write access to its own directory, for example with `--add-dir "../EPG-dataset/person-epg/<person directory>"` after creating the directory.

Send the initial prompt first. After delivery, send the revision prompt in the same session. When an earlier plan or reviewed outputs exist, provide their paths so the agent can check for lost choices, including those within retained events. The second round prepares the event directories, progress CSV, source export and person README. The supervisor checks the results and registers the person and classification. For a later revision, use the revision prompt with the existing plan path.

## Initial research prompt

Replace the person and scope placeholders. The Skill defines directory creation and the shared `EPG-dataset/person-epg/` root, with a separate directory for each person. For full-life research, use `their full publicly documented life through the research date` as the research scope; use an explicit period or topic when requested.

In both prompts, use the requested behavior for `{{behavior_focus}}` or write `personal choices identifiable in public records` when open. For a simulation study include the choice, what counts as a single occasion, and any observations the user needs. An example is `decisions to change the pace of buying, one occasion per portfolio decision, with evidence of information then available and personal or joint action`. Leave general research open when no such goal was given.

```text
Follow skills/plan-person-research/SKILL.md and its template to research {{person_name}} covering {{research_scope}}. Explore the full requested scope, then investigate {{behavior_focus}}. For simulation, define each unit and evidence minimum before seeking independent episodes. Probe similar conditions with different actions and different conditions with the same action. Distinguish binding limits, uncertainty, preferences and costs. Keep relevant discoveries outside any proposed uses visible. Save the English research plan pending my confirmation.
```

Research methods, source requirements, and deliverable structure remain in [SKILL.md](../SKILL.md) and the [research plan template](../assets/research-plan-template.md). Keep the launch prompt limited to the case inputs.

## Revision prompt

Replace `{{research_plan_path}}` with the quoted path from the FinMycelium checkout, for example `"../EPG-dataset/person-epg/Warren Buffett/research-plan.md"`. The agent follows the current Skill to assess the plan and prepare its files and directories. A new session can use this prompt with access to the plan and the same settings.

```text
Re-read skills/plan-person-research/SKILL.md and its template, then review {{research_plan_path}} for {{behavior_focus}} within {{research_scope}}. Check attribution, omitted choices and comparable situations. Investigate missing alternatives and constraints. Record what you checked and what remains unknown. For simulation research run review_decisions.py with --simulation, reopen the sources, check independence and report suitability by goal separately from research coverage. Prepare the directories and files according to the skill. Save the revised plan and summarize material changes, limits on comparison and remaining questions.
```
