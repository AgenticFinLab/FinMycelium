---
name: plan-person-research
description: Research a person's public life or a defined scope using a personal agent's own web search and browsing tools. Discover and organize storylines and events, then deliver a sourced Markdown research plan. Use for planning or revising person EPG research before construction, without launching FinMycelium search or Builder tasks.
---

# Plan person research

Actively research public sources to turn the user's objective into a plan that can be discussed, confirmed, and executed one event at a time. Use this same skill and template for every person; express case differences in the inputs and deliverables.

Codex or another personal agent executes this skill with its own search, page-opening, and document-reading capabilities. Do not use FinMycelium's Baidu, Bocha, Exa, or person-planning APIs for this discovery step. The project pipeline receives the confirmed plan and subsequently acquires evidence and constructs the selected event.

For initial research or a revision, use the [prompt templates and session settings](references/launch-template.md). Keep case inputs in the prompt and shared research guidance in this skill.

## Language policy

- Write the research plan in English by default, including storyline and event names, scope descriptions, research questions, explanations, and status labels. A non-English conversation does not by itself change the deliverable language; follow an explicit user request for a different output language.
- Use an established English form of a person's name when available, while retaining the original name and relevant aliases. Do not invent an official English name.
- Preserve evidence quotations and source titles in their original language. If an English translation or explanation is useful, label it separately and keep the original; a translation must not replace the cited evidence.
- Preserve established IDs, URLs, and source locators exactly; finalize initial event IDs as described below. Search and read in languages appropriate to the sources; English output does not imply English-only research.

## Terminology and research units

Use the hierarchy `person → storyline → event` consistently:

| Level | Meaning |
| --- | --- |
| person | The individual being researched; retain their identity, aliases, and existing person_id. |
| storyline | A thematic thread in the person's experiences, grouping events with a shared activity direction or subject. It organizes and aggregates events; it is not itself the construction unit. |
| event | A concrete process centered on an identifiable matter, object, or objective, with an explainable scope. It is the unit for independent search, construction, review, and JSON/Gantt output. |

For example, an illustrative hierarchy is `Warren Buffett → Investment and capital allocation → Occidental Petroleum investment process`. This explains the naming levels; actual candidates still require source research. A storyline is a grouping, while an event is a concrete research matter.

Events in a storyline need not form a causal chain or occupy a continuous period. A storyline may initially contain only one discovered event; do not invent others to fill the catalog. An event may span years, contain multiple stages and actions, or remain ongoing. It does not require a known ending and is not synonymous with a single action.

Use three boundary checks:

- **Concrete matter:** Can the event be described as a specific undertaking or process? Sharing a person, company, or year is not enough to combine independent matters.
- **Process continuity:** Negotiation, agreement, execution, and later adjustments may belong to the same matter. Separate reports or years do not automatically create separate events; independent projects involving the same company do not automatically form one event.
- **Independent scope:** Can a downstream task state what to investigate, the relevant period, and adjacent matters excluded? A topic such as all of a person's investments is usually a storyline-level scope; a single agreement signing may be an action within an event. Judge the actual research subject rather than applying these examples mechanically.

Do not split or merge events merely because of duration or document volume. A long event may initially be researched within an explicit period, retaining its relationship to the full matter instead of inventing a separate event for each task window. For initial delivery, choose a defensible scope or omit a matter whose boundary remains unusable; changes to confirmed scopes still require user confirmation.

This step establishes the research catalog and its boundaries. Do not invent the event's stages, actions, transactions, or graph relations in advance.

## Inputs and deliverables

The only required input is enough information to identify the person; a formal ID is not required to begin. Research objectives, time or topic limits, existing master tables or plans, and reference materials are optional inputs. Read them when supplied. Clarify ambiguity when it would materially change the subject or scope, rather than requiring a lengthy intake form.

Check `EPG-dataset/person-epg/people.csv` for the requested person by ID, name and aliases. For an existing person, retain the registered ID and resolve `research_plan` relative to `person-epg/`. Use that path even if the directory differs from the display name. For a new person, use the supervisor's reserved ID and directory when supplied. Reuse the assignment on resumption. Treat suggested events and URLs as leads to verify. A person's classification does not restrict discovery.

If only a name is supplied, explore the person's publicly documented life and report the coverage actually achieved. Seek meaningful experiences and continuing processes rather than an inventory of everyday activities. Do not automatically restrict research to finance or impose predefined storylines. Follow explicit topic or period limits when supplied. Separate activity dates from publication dates: later retrospectives, interviews, and summaries are valid sources, with their retrospective nature identified; they do not automatically extend the activity scope.

Discover candidate storylines and events during initial research; the user need not provide them beforehand. When revising a confirmed plan, preserve stable IDs and confirmation states, distinguish additions from proposed boundary changes, and explain those changes. Keep the research plan focused on the current person, objective, scope, and findings. Do not create a separate intake report or require confirmation after every research step.

Use the [research plan template](assets/research-plan-template.md) for the main deliverable: person and scope, a storyline table, an event master table with individual descriptions, sources, gaps, and matters awaiting confirmation. Deliver the plan pending event selection and scope confirmation by default. A planning draft is not a final graph artifact.

Use `EPG-dataset/person-epg/` as the common root for all person research directories. Within the actual EPG-dataset checkout, create or reuse `<person_directory>/` and save `research-plan.md` there. Reuse an existing directory for the same person; name a new one with the person's established English name when available. For example, Warren Buffett's plan belongs at `EPG-dataset/person-epg/Warren Buffett/research-plan.md`. Create missing root and person directories as part of saving the deliverable. Preserve confirmed decisions and stable IDs when revising; do not create a second EPG-dataset inside FinMycelium.

Name storyline and event directories exactly as `storyline_name` and `event_name` in `events.csv`, without ID prefixes. Keep IDs in the catalog, plan, and directory-tree comments. Use distinct, filesystem-safe names within each parent; when renaming, update the plan, CSV, directories, and affected path references together.

Save the plan even when event selection is pending. Keep source downloads, caches, and logs in ignored working directories. Initially show a proposed storyline/event directory tree. After revision self-review, retain only events meeting step 3's planning conditions and create a directory for every retained event, preserving existing contents. Show the resulting directory tree in the plan. This preparation needs no separate directory approval; task confirmation and graph construction remain later steps.

At the same time, prepare `events.csv` from the [progress CSV template](assets/event-progress-template.csv), with one row per catalog event, and a short `README.md` from the [person entry template](assets/person-readme-template.md). Take IDs, names, storyline membership, and periods from the plan. New, unstarted rows use `planned`; unassigned owners and unavailable artifact paths stay blank.

After saving or updating the Source index, run `python <skill_directory>/scripts/export_sources.py <person_directory>/research-plan.md` to generate the adjacent `sources.csv`. Use the [export helper](scripts/export_sources.py); it runs offline with the Python standard library. The plan remains the sole source of truth: regenerate this CSV instead of editing it, and link it from the person README. It exports `source_id`, `title`, `url`, `publication_info`, `reading_note`, and `support_note`; publication information stays combined exactly as written in the index, without guessing a date or publisher. `--check` verifies that the export is current without writing files.

Use the CSV as the maintained progress index, with README navigation and any summaries based on it; detailed execution history belongs in run records. Reconcile updates by event ID, retaining actual progress, ownership, and artifact references. Explain catalog changes that affect those records. Progress states are `planned`, `in_progress`, `in_review`, `needs_revision`, and `accepted`; `accepted` denotes content/evidence approval and collection of the final JSON, Gantt, and review record. Artifact paths are relative to the person's directory and use `<storyline>/<event>/epg/` for reviewed JSON, Gantt and review records. The later workbench step maintains adopted search records under the event's `search/`; planning does not create those artifact files.

## Web research method

These are research responsibilities, not a fixed number of search rounds or a rigid sequence. Adapt queries and reading depth to the subject, available material, and user constraints.

### 1. Establish the person's research context

Resolve the name, aliases, important roles, and relevant organizations to avoid identity confusion. Use sourced biographical overviews, official disclosures, public interviews, historical records, and reliable reporting to understand significant experiences and changes within the requested scope.

In round one, identify recurring choices within each role, when the relevant names and roles applied, and which records identify individual participants. Summarize the behavior of interest and identity clues in section 1. Where the user has no preferred behavior, let the sources guide discovery.

For simulation research, first specify the choice to study and what counts as one occasion to choose. For example, setting a purchase pace, changing a risk stance and explaining results to clients call for different evidence. Record one or more proposed goals in section 1 using the template's `person-goals-v1` block. Give each goal the behavior types that answer it and the observations needed to compare cases. Include the action itself. Set those requirements from the research question before inspecting which cases would qualify. A goal may have no matching cases.

Choose `required` to reflect the comparison. Studying which feasible option a person selected under a binding limit calls for alternatives and constraints. Studying the person's stated reasons also calls for rationale. Do not relax a goal to admit available cases. Keep any newly discovered purpose as a separate proposal in section 5 until the owner adopts it.

Build an understanding of the subject before choosing categories. Do not impose a fixed biography outline and then search for material to fill every category. Model knowledge can help generate queries, but is not a source that has been checked.

### 2. Discover concrete events

Look for experiences with a continuing object, objective, or identifiable boundary, such as a particular investment, project, tenure, collaboration, charitable arrangement, or dispute. Record the person's actual connection to each matter instead of attributing every organizational action to the individual.

First explore the requested scope across periods and roles, including ordinary work and unsuccessful outcomes. Preserve well-supported behaviors outside the initial goals with their actual type. Then look for contrasts within comparable roles. Did the person respond differently under similar conditions, or make the same choice under different limits? Look for dissent, refusals, waiting, reversals and losses. Establish that the person could act and deliberately refrained before recording inaction. Several reports of one choice count once.

For an existing catalog, check earlier plans, reviews and recorded actions for personal choices worth retaining. A matching event title can hide a lost decision within it. Consult source indexes across events for leads, especially long interviews covering several periods. Reopen the relevant passage and cite it under the behavior it supports. A saved URL, earlier summary or graph label alone cannot establish the claim.

Follow names, organizations, projects, dates, agreements, and reporting leads found in the material. Seek sources covering different periods or perspectives. Read relevant page or document content; search titles and snippets are discovery leads, not automatically sufficient evidence.

When adding sources, consider biographies, biographical case studies, and extended interviews that clarify the person's role or the course of an event. Prefer freely downloadable full texts when available. Index the edition consulted once. Cite the passage and its contribution using the source ID in the shared event description or the relevant target only.

An annual report, a meeting, or a shared date does not automatically make unrelated matters one event. Conversely, a continuing matter mentioned across years or multiple sources should not become duplicate events. If a meeting's own process is the research subject, assess its boundary as a candidate in its own right.

### 3. Assess candidate relevance and boundaries

For each event proposed for the plan, explain what it concerns, how the person participated or is connected, its approximate period, what belongs within its scope, which adjacent matters should remain separate, and what further research needs to establish.

Find traceable sources for these judgments. Investigate important or disputed attributions and scope decisions further. Prefer more direct material where possible, and do not count syndicated copies as independent corroboration. Judge the strength and relevance of support rather than imposing a fixed number of sources. One clear, direct source may suffice for planning; multiple syndicated articles may still leave attribution unresolved.

Distinguish observable actions, participants' public statements, media reporting, and research inferences. Do not treat a public statement as proof of private motivation or infer causation from chronology alone. Retain the date precision supported by the sources.

A candidate is ready to propose for user confirmation when:

- Read source material supports the existence of the concrete matter, beyond model memory or search titles.
- The person's connection is explainable and supported, distinguishing personal participation, role or responsibility, public statements, and organizational actions.
- The research scope is explainable: the matter, approximate period, main questions, and distinction from adjacent events.

Use `Public-source support` for candidates meeting these planning conditions. During initial research, `To verify` may mark unresolved existence, personal connection, or scope. By the end of revision, resolve the issue, narrow the event to a supported and usable scope, or omit it from the event table, event descriptions, CSV, and directory tree. If useful, briefly state the exclusion and its reason in coverage notes; do not create a deferred-task queue. Missing detailed actions, exact dates, or transaction terms can remain downstream research questions without preventing a supported planning candidate. This step does not need to acquire all evidence required by the Builder; source support is separate from user confirmation and graph acceptance.

#### Assess each proposed personal behavior separately

Ask what the person did, if anything, at a particular point. A decision and a later explanation of its results are separate targets within the same event, directory and progress row. Assess each independently of the event's `Public-source support`. For simulation goals use one `person-targets-v2` block under Further research. For behavior research without a simulation goal, use `person-targets-v1`. Existing v1 events retain their attribution assessment and have no assessment of goal fit.

For each target identify the decision window. Use these questions to guide reading where relevant.

- What information reached the person before the choice? Date any later recollection separately. Keep subsequent outcomes out of that information.
- What could the person actually do? Check competing proposals, rejected terms, drafts or minutes. Separate feasible alternatives from hypothetical opposites and options already ruled out.
- What limited the choice? Look for a dated mandate, approval requirement, deadline or resource limit that applied to this person. Separate a binding constraint from a preference or an explanation offered later.
- What tradeoff did the person describe? Compare the account with those of other participants. If feedback led to a reassessment, document what was learned and when. Give a later independent choice its own situation within the same matter.

Leave private motives, unsupported options and causal links open. Do not turn planning judgments into action sequences, rewards or training labels.

Locate the narrowest fact each read passage supports, even if only contextual. Identify other possible actors and what evidence could distinguish their roles. Keep unexamined sources as leads. Record conflicting readings with locators, what could change the recommendation, and what would remain unknown if the lead fails.

| Recommendation | Basis and next step |
| --- | --- |
| `priority` | A specific passage identifies the person acting alone or jointly on this target. Verify the circumstances and basis for the choice. |
| `verify` | Attribution is open. A particular passage, participant or archive could distinguish competing accounts. Ask which role, if any, the person had. |
| `background` | Only a title, an institutional outcome or a different behavior is supported, with no concrete way to resolve attribution. Retain the event and revisit the target if new material appears. |

Keep older events without a block unassessed. Do not infer targets from existing prose or change progress on account of a recommendation.

#### Check the fit of a target to each simulation goal

In round one, classify the behavior being investigated, even when the actor remains uncertain. For each v2 target record the information available to the person, documented alternatives, constraints, the person's action and any reasons the person stated. Tie each entry to a read passage in that target's evidence. Use JSON `null` for an unknown. A public price may be known to the researcher while the person's knowledge of it remains unknown. Preserve the date and retrospective character of later explanations. Never enter another actor's decision, a fund's result or an inferred motive as the person's action or reason.

Use `observation_sources` to connect supported fields to their evidence IDs. Check the locator and claim for each field. Keep common questions in `core_questions`. Put additional probes that matter only for one matching goal in `questions_by_goal`. Ask what a specific record could establish, allowing for evidence that someone else acted. The template shows both optional fields. Older plans need no automatic conversion.

In round two, first review attribution. Then apply the following rules in order for each goal. Keep the evidence recommendation unchanged when switching goals.

| Condition | Research route |
| --- | --- |
| Evidence recommendation is `background` | `background` · Preserve the context. Do not dispatch this target. |
| The target's `behavior_type` is outside the goal's `behavior_types` | `other` · Retain it for a different question. |
| Evidence recommendation is `verify` or any observation required by the goal is unknown | `verify` · Address the gap in the common or goal-specific questions. Identify a record that could resolve it and the limit if unavailable. |
| Matching `priority` target with the required observations documented | `candidate` · Propose the case for verification. Check the attribution, time and source support before drawing conclusions. |

An explicit vote against a motion or a documented refusal can be a choice. Evidence that someone else alone had authority can resolve the attribution question. Keep that finding separate from evidence that the focal person chose to abstain. Neither a filled field nor a candidate route establishes a training example.

### 4. Organize storylines and resolve duplication or overlap

Group the discovered events into storylines, explaining what each grouping covers and how it differs from the others. Revisit candidate groupings when new evidence changes the picture. Do not prescribe a fixed number of groups or invent matters to make the structure symmetrical.

Keep different years, reports, and phases of the same event together when appropriate. Similar names alone do not justify merging, and related matters need not be the same event. Assign each event one primary storyline in the master table. Describe connections across groups separately and choose a clear primary membership before delivery rather than duplicating the event.

If a confirmed plan needs a rename, split, or merge, propose the change and its reason explicitly. Do not silently replace stable IDs or expand a confirmed task's scope.

### Compare decisions during discovery

For simulation work, set the unit and minimum evidence for each purpose before looking for contrasts. Keep the broad discovery pass. Then take a sourced personal choice as an anchor for each goal. If none exists, first look for a named action, including a recorded dissent or explicit decision to wait. Do not infer inaction from silence.

1. Hold role, authority, behavior and unit fixed. Search other dates and archives for a similar opportunity where the person chose differently. Use alternative verbs such as declined, delayed or reversed and look beyond prominent successes.
2. Search for the same response under different conditions. Reopen the underlying record for both sides. Check what the actor knew, could do and actually chose at each decision time. A public recommendation and an executed trade have different units.
3. Record the two probes, sources checked, accepted or rejected IDs and reasons in section 5. Stop when both directions have been checked and remaining leads repeat the same episode or have no accessible primary evidence. Report an unresolved gap when the research budget ends. Preserve failed probes without inventing a pair.

Use the [template annotations](assets/research-plan-template.md) for each supported choice. A binding limit must apply to the actor at decision time and narrow a named option. A due diligence deadline need not limit position size. Distinguish missing knowledge, stated preferences and costs of acting. A fee incurred only after signing needs evidence it was known beforehand to explain signing. Leave unsupported fields unknown. Never infer personal preferences from returns or an institutional outcome.

### 5. Review the plan and decide when to stop

In round two, use the [offline review](scripts/review_decisions.py) to inspect a simulation plan before handoff. Run from the FinMycelium checkout with the saved Markdown path. Add `--baseline-plan` when an earlier plan with comparable IDs is available. Use `--json` for structured output. No CSV or live task is needed.

```bash
python skills/plan-person-research/scripts/review_decisions.py "PLAN" --simulation --baseline-plan "OLD_PLAN"
```

The report flags gaps and possible omissions. Check them against the sources. Neither field counts nor references establish evidence quality, comparable conditions or training eligibility.

For each goal report the person's research coverage, screened situations, independent episodes, proposed contrasts and remaining confounds. Revisit role, chronology, omitted alternatives and repeated accounts before retaining a contrast. State what can be simulated and what cannot yet be inferred. For uncovered behaviors propose a separate question and unit only where useful. Keep proposed purposes pending confirmation. Never relax requirements after seeing the counts.

Make one substantive review across four areas.

- Check the **catalog and boundaries** for splits, duplicates and omitted choices, including actions inside retained events and targets outside every goal. Restore supported in-scope findings or explain consequential omissions in section 5. Preserve confirmed records. Check for a terminology mismatch before proposing a new goal. Never recast a different behavior just to obtain a match.
- **Sources and personal connection:** In round two, set aside titles, group outcomes, returns and later evaluations. Which passage still identifies the person performing each proposed behavior? Check another plausible actor. Separate chairing, a named vote and the majority decision, or proposing, authorizing, instructing and executing a trade. Preserve explicit joint decisions, delegation, dissent and evidence of nonparticipation. A recollection can support an earlier choice. Keep later knowledge out of the earlier context. Revise each recommendation accordingly.
- **Coverage and omissions:** In section 5 list comparable event IDs by storyline. For each simulation goal group targets by `situation_id` across the person's entire plan. Reuse one ID when different sources, descriptions or events refer to the same occasion to choose. Separate distinct choices within an event. Count a situation with a candidate once in `candidate_situations`. Count a situation with a verification target and no candidate once in `verify_situations`. Keep each target's route and gaps visible. Describe the circumstances that actually differ. Preserve single cases and flag unsupported comparisons. Follow up on missing situations within this review. Keep communications separate from the decisions they describe. Avoid ranking people by fame, assets, source volume or returns.
- **Delivery consistency:** Check that the master table, event descriptions, IDs, and source references agree, and that supported findings, research leads, and decisions awaiting confirmation are distinguishable. Cite each main source beside the finding it supports. Keep shared leads in the event description and exclusive leads in the corresponding target. Remove unrelated sources from the event row.

Check that the identity table’s `Name and aliases` includes a user-supplied or documented Chinese name. If neither the user nor the existing sources provide one, look for established usage in a reliable Chinese-language source that identifies the same person. Cite published usage in the relevant research text or section 5. If the search is inconclusive, keep the verified names.

Prioritize follow-up by what could change an attribution or comparison. For important gaps, especially missing alternatives and constraints, seek a specific record or another participant's account during this review. If unavailable, try a credible alternative where feasible. Record what was checked, what it established and what remains unknown. For example, if minutes list two proposals but omit eligibility rules, check the charter in force on the meeting date. If the charter is unavailable, leave the eligibility constraint unknown and ask which rule governed that vote.

In section 5, state for each requested purpose which choices can be compared, which lack comparable conditions or reliable evidence, and which missing record would most change that assessment. Flag dependence on a single episode, institution or retrospective account. A plan can be ready for further research with no supported comparison.

Distinguish topics not yet searched, searches with no results, access failures, insufficient public evidence, and conflicting sources. Failure to find material does not establish that an event did not occur. A research plan does not claim exhaustive knowledge of a person's life.

Stop research and deliver the plan for confirmation when the recommended events meet the planning-readiness conditions in step 3, overall coverage has been reviewed, and important gaps have been investigated or their unresolved status and reasons are stated. At final delivery, remaining event questions concern evidence details within usable scopes; unresolved planning leads belong only in brief coverage notes. Do not impose a universal event count or search indefinitely.

Respect the user's time and tool limits. If these limits or insufficient material prevent completion, deliver partial findings with the completed scope, unfinished work, and limitations identified; do not present a partial investigation as a completed coverage review.

## Revising an existing plan

Use this same skill and template for initial research and revisions. For a revision, re-read the current skill, template, and existing plan. Make one consolidated self-review across the four areas in step 5, identifying issues yourself even when no external review feedback is supplied. Retain useful findings and confirmed decisions.

Assess review feedback against the sources, scope, and planning-readiness conditions above; reviewer suggestions are not automatically required changes. Correct demonstrated factual, identity, citation, and handoff inconsistencies. Treat alternative groupings, event splits, or additions as research judgments, explaining material choices rather than requiring a particular catalog.

Use targeted follow-up and recheck affected content. The default planning cycle ends after initial research, one revision self-review, and directory preparation. Deliver the reviewed plan as the current research plan, retaining open questions for later event-level research. The goal is a usable research handoff; resolving every uncertainty about the person's life is not required. Do not automatically add another review or polishing round. Later updates should respond to user requests, significant new evidence, or concrete problems affecting use.

Finish revision by filtering the catalog using step 3 and finalizing initial event IDs. Match every retained event to its description, `events.csv` row, and directory. For each event ID, compare the ID and full name on its `Primary storyline` line with the section 2 catalog and the CSV row. Do not carry unresolved planning candidates into the final event catalog or add another review round. Detailed evidence gaps within usable scopes can remain for downstream search. Summarize material changes, prepared directories, and remaining questions; no content change is required when none is justified. Keep proposed changes pending confirmation while preserving earlier confirmations as described below.

## Markdown deliverable requirements

Present the current research findings, scope, coverage cutoff, and substantive uncertainties concisely. Keep editing history in Git and delivery summaries, with adopted input snapshots in task records. Explain prior decisions only when they help the reader understand the current scope or an unresolved choice.

Follow the shared template, with detail proportional to the research subject:

- Person identity, research objective, overall scope, existing IDs, and the research coverage cutoff.
- A storyline catalog and an event master table containing retained events, with consistent names, periods, and primary memberships.
- Each event's cited overview, connection to the person, explicit research scope, further questions, search leads, and unresolved matters.
- Clickable sources and concise locators explaining what each source supports. Do not fabricate page visits, quotations, publication dates, or verification results.
- Actual research coverage, duplication or overlap decisions, and matters requiring user confirmation.

The final event catalog contains planning-ready events with `Public-source support`. This does not mean the user has selected or confirmed them, that construction evidence is complete, or that a graph has passed review.

The master table is an index; each event description follows the template's four core sections: Event overview, Connection to the person, Research scope, and Further research. Keep source-supported findings separate from proposed scope and unanswered questions. Use the shared source IDs beside factual statements and preserve useful findings already obtained; planning need not withhold known facts merely because detailed evidence acquisition happens later. Do not turn the overview into a speculative stage/action structure or treat it as a substitute for construction evidence.

State whether a selected period covers the whole event or only part of it. Ask specific follow-up questions without presupposing unverified actions or causes. Reuse the common person identity and source index, keeping event references consistent with the master table. Avoid independently maintaining the same catalog in multiple files. Include a compact `person → storyline → event` directory tree derived from the final catalog, with matching names, IDs, and primary memberships. Tree entries show names and ID comments only, without repeated source-support or existence statuses. Every retained event has a prepared directory; creation does not imply task confirmation. An additional overview diagram is optional.

## Stable identifiers and catalog mapping

Look up person identities in the current `EPG-dataset/person-epg/people.csv` and reuse registered IDs. Keep graph-internal IDs and any authorized identity migration mappings in task or catalog records; they are not research findings.

For newly registered entries, use:

| Object | ID convention |
| --- | --- |
| person | The dataset's person-registration convention, currently `PERSON-0001`, `PERSON-0002`, and so on. |
| storyline | `<person_id>-S0001`, with a sequence allocated within that person. |
| event | `<person_id>-E0001`, with a separate sequence allocated within that person. |

Before allocating a person ID, check the registry, existing plans and the supervisor's active local reservations. For parallel work, the supervisor reserves distinct IDs and directories before launch and keeps the assignment list outside the shared dataset. Each research window writes only within its assigned person directory. Leave shared registration to the supervisor. A new person does not need a separate planning number.

For a new catalog, use provisional event IDs during research, then number the retained events consecutively from `<person_id>-E0001` through the final event count after revision. Number across the person, not separately within each storyline. Update the plan, cross-references, CSV, and tree together.

Once a catalog has been delivered and adopted, preserve its IDs; later regrouping, retries, or model changes do not renumber existing events. Do not overwrite IDs referenced by confirmed tasks or outputs to close a gap. An explicitly authorized reorganization retains an old-to-new mapping in local or task records, outside the research narrative. Store storyline membership separately from event identity.

Keep the following responsibilities distinct:

- **Research plan:** Candidate storylines and events, scopes, supporting sources, research questions, and confirmation records.
- **`EPG-dataset/person-epg/people.csv`:** The sole person registry. Record the person's ID, name, aliases, domain, subdomain, coverage, plan path, status and owner. Leave `notes` blank unless a lasting person-specific detail needs explaining.
- **Each person's `events.csv`:** One row per event for execution status, owner and accepted JSON/Gantt/review paths. Use `notes` only for an event-specific blocker or handoff detail. Derive person-level progress from the event statuses.
- **Each person's `sources.csv`:** Generated tabular export of the plan's Source index; event-to-source references remain in the plan.
- **Root and person `README.md` files:** Navigation to the registries, research plans, and collected outputs.
- **Task records:** Actual IDs, the adopted plan snapshot, inputs, configuration, outputs, and costs.

After both rounds, verify the plan, event rows and directories, current source export, person README and workbench event selection. For an unregistered person use a temporary catalog for this offline check. Hand the supervisor the person ID, relative plan path, aliases, actual coverage and one proposed `domain` and `subdomain` pair from the Classification section of `person-epg/README.md`. Choose the pair using the person's sustained professional responsibilities. Keep the labels in the registry only.

After verification, the supervisor registers the person in `people.csv`, sets `planned` for a new entry and updates the navigation in `person-epg/README.md`. From the dataset root run `python3 scripts/validate_tables.py` and read the person and events back through the catalog. Record batch usage in `person-epg-metrics/`. On retry preserve the existing row, ownership, progress, confirmed event scopes and artifact paths.

Carry names, memberships, and scope from the adopted plan into the catalogs; update execution and artifact status from actual work. Avoid separately maintaining full research descriptions in each location. Update navigation links when an authorized registration changes; avoid manually duplicating CSV progress data in Markdown. Creating directories and saving the research plan does not register its candidate events, migrate existing assets, or imply graph acceptance.

## Confirmation and handoff

Present the main storylines and events, significant uncertainties, and suggested research priorities. Priorities are recommendations, not a substitute for user confirmation. Focus user confirmation on the catalog, material boundaries, and priority tasks. Carry out routine searching, reading, and fact checking without per-step approval; seek clarification promptly when identity ambiguity or a material scope change would alter the research task.

The owner may confirm individual events or a batch. For each v2 event choose a goal and one target routed to `candidate` or `verify` under that goal. For v1 choose one `priority` or `verify` target. General event research remains available without a goal. Record only actual decisions in section 7, including the event, goal and target IDs when applicable, agreed boundaries, required questions and basis. Report unresolved gaps without substituting another target. Reconfirm changes to the goal, target or scope and preserve earlier decisions. Reconstruct historical decisions only from attributable records. Leave unrecorded choices, dates or approvals unspecified. Use `events.csv` for current progress and ownership. Confirmation does not establish personal attribution or graph acceptance.

Each downstream task retains the plan content and confirmed scope actually used in its run record, so later plan edits do not change ongoing work. Record agreed scope changes against the affected task. Git references or content hashes can support this traceability.

After confirmation, hand off one event's `person_id / storyline_id / event_id`, names, cited overview, scope and personal connection. For a personal target include its required questions, evidence limits and listed sources. For v2 include the selected goal, unit of comparison, behavior type, situation, observations and unresolved requirements. Confirm the common questions plus only the selected goal's additional questions. General research uses the shared questions and leads. Keep other goals and targets in the plan. FinMycelium then performs formal search, input assembly, and construction for that task. Planning summaries and reference links do not replace actual construction evidence.

This skill delivers the research plan, prepared directories, event progress CSV, generated source CSV, and README entry after self-review, and the confirmed task description when available. Graph construction, final content review, and formal artifact collection belong to subsequent workflow steps. The project's integration layer handles field and interface mappings.

## Package resources and helper code

Keep research guidance and decision rules in this file and the shared output format in the template. If repeated formatting, ID-reference, or handoff checks later justify code, add it under this skill's `scripts/`. Put substantial supporting methodological guidance in `references/` when needed.

When maintaining the skill, test a change to the shared format against the plan that exposed the issue and, when available, a reviewed plan for another person. Compare the affected fields and citation placement. If the change affects the workbench handoff, verify offline that it reads the intended event and scope. Use the next new person to check that the convention generalizes. Each person’s sources determine their storylines and event count.

Helper scripts should solve concrete repeated tasks, not turn research into a hidden model API call. Keep the research instructions within this package. Executing this skill does not depend on FinMycelium's automatic planning or construction programs.
