# {{person_name}}: Research plan

> Use this shared structure with detail appropriate to the person and available research. Replace placeholders and remove authoring instructions before delivery. Present current findings, keeping editing history in Git and the delivery summary. Write in English by default, retaining original names, source titles, and quotations as needed. Record source support separately from user confirmation; pending or partial confirmation applies to the relevant events and scopes.

Save this plan as `EPG-dataset/person-epg/<person_directory>/research-plan.md`, creating the root and person directory if needed according to the Skill. Write catalog IDs as plain text without backticks. In each event description, follow the primary storyline ID with the full storyline name from section 2.

## 1. person and research scope

Use the six fields below in order, without source IDs in the table. Cite evidence for biographical details in the relevant research sections. If the person ID is provisional, mention that in the delivery summary.

| Field | Content |
| --- | --- |
| person_id | {{Registered or provisional person ID as a plain identifier}} |
| Name and aliases | {{Original name, established English name when available, Chinese name when documented or supplied by the user, other relevant aliases and any necessary identity distinctions}} |
| Research objective | {{Experiences of interest, observable choices by role and the records that identify the person}} |
| Coverage | {{Full life history / period / topic and research coverage cutoff; retain supported date precision}} |
| Scope notes | {{When relevant roles and aliases applied, inclusion criteria, necessary background and exclusions}} |
| Confirmation status | {{Pending confirmation, or a brief summary of partial/full confirmation referring to section 7}} |

For simulation research place one `person-goals-v1` block after the table. Replace this fictional example with the person's ID and requested goals. Omit it for open research. Define each choice, what counts as one occasion, the accepted behavior types and the minimum observations to investigate. Include `action` in every `required` list. Decide what else the specific question requires before assessing cases. Use unique goal IDs and the same identifier rules as for target IDs below. Put proposed additional uses in section 5.

```person-goals-v1
{
  "person_id": "PERSON-9999",
  "goals": [
    {
      "id": "roll-call",
      "choice": "Which credit limit did the member support?",
      "unit": "One vote by a named member on a specific motion",
      "behavior_types": ["credit-limit-vote"],
      "required": ["alternatives", "action"]
    },
    {
      "id": "vote-reason",
      "choice": "What reason did the member give for choosing a limit under the applicable rules?",
      "unit": "One vote by a named member on a specific motion",
      "behavior_types": ["credit-limit-vote"],
      "required": ["alternatives", "constraints", "action", "rationale"]
    }
  ]
}
```

## 2. storyline catalog

Group events by a shared activity direction or subject; a storyline is an organizing thread, not an individual construction task. Reuse registered storyline IDs; newly registered storylines use `<person_id>-S0001` and subsequent sequence values. Mark temporary references explicitly.

| storyline_id | Name | Meaning and boundary |
| --- | --- | --- |
| {{ID}} | {{A meaningful English name}} | {{Matters included and distinctions from other storylines}} |

## 3. event master table

| event_id | storyline_id | Event name | Relevant period | Scope overview | Support status | Main sources |
| --- | --- | --- | --- | --- | --- | --- |
| {{ID}} | {{Primary storyline ID}} | {{Specific continuing matter, named in English}} | {{Precision supported by the sources}} | {{What can be researched independently}} | {{Public-source support / To verify}} | {{Source IDs}} |

For a new catalog, finalize consecutive event IDs from `<person_id>-E0001` after revision filtering, independent of storyline membership; preserve established IDs when updating an adopted catalog. Keep all references consistent. `To verify` may appear in an initial draft. Final delivery includes only events with `Public-source support`, an explainable personal connection, and a usable scope. Resolve, narrow, or omit other candidates during revision. Missing fine-grained evidence details may remain research questions. Source support does not record user confirmation or graph acceptance. Execution progress, ownership, and collected artifact paths are maintained in the person's `events.csv`; detailed run records stay with the task.

### Directory layout

Use `storyline_name` and `event_name` from `events.csv` exactly as directory names; place IDs in the tree comments, not in directory names. Label an unprepared initial tree as proposed once above the tree. After revision, the tree shows the actual directories for every retained event, together with the README and progress CSV. Tree comments contain IDs only; omit source-support and existence statuses. Omitted candidates have no entries in the final tree. Directory preparation and task confirmation remain separate.

```text
EPG-dataset/person-epg/
└── {{person_directory}}/
    ├── README.md
    ├── events.csv
    ├── sources.csv
    ├── research-plan.md
    └── {{storyline_name}}/  # {{storyline_id}}
        └── {{event_name}}/  # {{event_id}}
```

## 4. event research descriptions

Repeat the following block for each candidate. Keep it concise, with detail proportional to the matter. Reuse the plan's person identity, source index, and the event master table's support status; do not maintain a second catalog here. Unknowns should be explained rather than filled with invented facts.

### {{event_id}} · {{event_name}}

**Primary storyline:** {{storyline_id}} · {{storyline_name}}

#### Event overview

{{Briefly explain the concrete matter using what the read sources establish. Include relevant background, major developments, or the latest documented state when they help explain the process. Cite source IDs beside the statements they support. Do not force a trigger, causal explanation, or resolution when unknown.}}

#### Connection to the person

{{Explain the person's supported role or connection, citing sources. Distinguish personal actions, formal responsibilities, attributed statements, and actions by an organization or other participants. If only an organizational connection is established, say so; do not infer personal decisions or motives from the person's title. Note material attribution uncertainty.}}

#### Research scope

- **Activity period:** {{The event's known or approximate period, with supported date precision; identify ongoing or unknown endpoints. If this task covers only part of a longer event, distinguish the selected window from the full event and explain the selection. A publication date or the last source found is not automatically an event boundary; later retrospective sources remain eligible.}}
- **Included:** {{The concrete matters and necessary context to investigate within this event. Make the scope usable for subsequent search without prescribing the graph's stages or actions.}}
- **Excluded and related events:** {{Material adjacent matters outside this task, and related event IDs when already available. Explain relevant overlap or the reason for separation without duplicating an event under another storyline. If no material boundary issue has been identified, say so briefly.}}

#### Further research

Keep event-wide questions and leads in prose. Place questions and sources specific to a single target only in that target. For each assessed event use **one** of the following blocks. Replace all fictional details, including event and source IDs, and delete the unused example. Omit both for unassessed events.

Use `person-targets-v2` with the goals in section 1. Give each behavior an accurate `behavior_type` even when no goal matches it. Fit depends on an exact match to a listed type. Reuse the same `situation_id` across events for one occasion to choose. Both identifiers follow the target ID format.

Supply all five observation keys. Record only information available to the person at the time, feasible options, applicable limits, personal or joint action and reasons the person gave. Identify later recollections. Use JSON `null` for each unknown. Investigate material gaps in the revision and address unresolved requirements in the questions.

```person-targets-v2
{
  "event_id": "PERSON-9999-E0001",
  "targets": [
    {
      "id": "vote",
      "behavior_type": "credit-limit-vote",
      "situation_id": "may-2020-credit-limit",
      "observation": {
        "information": null,
        "alternatives": "Members could retain or raise the limit.",
        "constraints": null,
        "action": null,
        "rationale": null
      },
      "observation_sources": {
        "alternatives": ["SRC-01"]
      },
      "behavior": "Alex Lee's individual vote on the proposed credit limit",
      "period": "May 2020 meeting",
      "context": "The committee considered a credit limit increase.",
      "attribution": "Lee chaired the meeting. The committee approved the increase.",
      "limits": "The summary omits individual votes. A signed roll call could establish dissent or support.",
      "priority": "verify",
      "evidence": [
        {"source_id": "SRC-01", "locator": "Item 4, paragraph 2", "support": "The chair, alternatives and collective result."}
      ],
      "core_questions": [
        "What record establishes whether Alex Lee voted in May 2020 and which option, if any, Lee supported?"
      ],
      "questions_by_goal": {
        "vote-reason": [
          "Which limits, if any, did the rules in force that May impose on Lee's options?",
          "Do the minutes or a statement by Lee give a reason for the position taken?"
        ]
      },
      "leads": [
        {"source_id": "SRC-02", "purpose": "Check the meeting annex for a signed roll call."}
      ]
    }
  ]
}
```

Alternatively use `person-targets-v1` for behavior research where fit to a simulation goal has yet to be assessed.

```person-targets-v1
{
  "event_id": "PERSON-9999-E0001",
  "targets": [
    {
      "id": "vote",
      "behavior": "Alex Lee's individual vote on the proposed credit limit",
      "period": "May 2020 meeting",
      "context": "Members could retain or raise the limit. Lee's reasons are unknown.",
      "attribution": "Lee chaired the meeting. The committee approved the increase.",
      "limits": "The summary omits individual votes. A signed roll call could establish dissent or support.",
      "priority": "verify",
      "evidence": [
        {"source_id": "SRC-01", "locator": "Item 4, paragraph 2", "support": "The chair, alternatives and collective result."}
      ],
      "core_questions": [
        "What record establishes whether Alex Lee voted in May 2020 and which option, if any, Lee supported?"
      ],
      "leads": [
        {"source_id": "SRC-02", "purpose": "Check the meeting annex for a signed roll call."}
      ]
    }
  ]
}
```

- Match `event_id` to this heading. Give each target a stable, unique local `id` matching `[a-z][a-z0-9_-]{0,47}`. Reserve `general` for event research. Use `priority`, `verify` or `background` as defined in the Skill.
- Supply every field shown except optional `leads` and the two optional v2 fields below. Only `background` may omit `core_questions`. Include at least one read passage in `evidence` with its precise locator and narrow support. List all sources needed for this target in its `evidence` or `leads`, including relevant shared sources. Register each ID once in section 6. Keep publication dates separate from `period` and later outcomes out of `context`.
- For v2, use `observation_sources` to map each known field to a nonempty list of distinct `source_id` values from this target's read `evidence`. Partial mappings leave other fields without a specific source link. Omit keys for unknowns and never cite unread leads here.
- For selectable v2 targets, `questions_by_goal` maps a matching goal ID to a nonempty list of additional questions in the same format as `core_questions`. Keep at least one shared question. Selecting a goal appends only its own questions to the common list. In the example both uses require the individual vote. Only `vote-reason` also asks about limits and reasons.
- Omit either optional mapping when it has no entries.
- Ask each required question independently, allowing the possibility that another person acted. Use distinct plain strings. Only when checking a specified original itself, use an object with `question` and `target`. Its `target.url` must match a section 6 link for this target's evidence or leads. An optional `target.page` must be a positive integer. Keep all other URLs in section 6.
- Optional `include` and `exclude` strings override the default inclusion (`behavior`) and exclusion (the event's exclusions) for that target. Do not add other fields.

- **Questions:** {{Specific unresolved process questions grounded in the overview or scope. Phrase them without assuming unverified actions, motives, or causal relations occurred. Explain what remains to be established; do not impose a fixed number or repeat questions already answered without a reason for further verification.}}
- **Search leads:** {{Relevant names, aliases, organizations, documents, or source IDs, with a brief indication of what they may clarify. For a long work, give the source ID and the chapter, named section, or page range actually read for this event. Distinguish read sources from unvisited leads in the shared source index. Query suggestions are optional; do not invent document titles or links.}}
- **Open issues and decisions:** {{Material conflicts, evidence limitations, or grouping/scope choices still requiring confirmation. Distinguish these from ordinary details for later search; refer to an existing question instead of repeating it. If none is identified, state that briefly.}}

Supported process facts may appear in the overview. Do not generate a completed EPG, preassign stages, or fabricate action, transaction, or relation structures. Reference the shared source index in section 6 rather than creating a separate bibliography for each event.

### Optional simulation annotations

On each goal, `required` governs research. The separate screen checks those fields plus information, alternatives, constraints and action. If a hard limit is irrelevant to the defined question, explain why before discovery and set `simulation_required` explicitly, e.g. `["information","alternatives","action"]` for a goal with no additional requirements. Include all research requirements.

Example additional keys on one priority target with SRC01 in its read evidence. Assume the offer explicitly ruled out deferral, both responses were available and the person accepted. Fill the corresponding observation text and links. Replace example details with verified material and omit unsupported annotations.

```json
{
  "observation_sources": {"information":["SRC01"],"alternatives":["SRC01"],"constraints":["SRC01"],"action":["SRC01"]},
  "factors": {
    "binding":{"actor":"Applicant","period":"Before Friday's reply","effect":"The offer excluded a deferred start."},
    "uncertainty":[{"detail":"Future assignment unknown","source_ids":["SRC01"]}],
    "preference":[{"detail":"Applicant stated a preference for field work","source_ids":["SRC01"]}],
    "cost":[{"detail":"Moving expense if accepted","source_ids":["SRC01"]}]
  },
  "comparison":{"episode":"offer-2012","role":"applicant","setting":"fixed-start","choice":"accept","basis":"Separate offer dated May 2012. The applicant could decline or accept before Friday and accepted on Thursday."}
}
```

With factors present, only a sourced binding limit belongs in observation.constraints. Otherwise use null and omit its source link. Old unclassified text requires review. Use stable lowercase slugs for episode, role, setting and choice. Reuse the episode across stages of one process even across events. Reuse situation_id for accounts of the very same choice. Explain independence and timing in basis. Document the shared category definitions so codes have consistent meanings.

## 5. Coverage and matters awaiting confirmation

For each goal record the anchor, both comparison probes and sources, rejected duplicates, research count, screened situations, episodes, contrasts, confounds and a bounded suitability judgment. List worthwhile uncovered behaviors with proposed units separately.

{{Briefly explain why the plan is ready for confirmation or why this is a partial delivery. State material limitations and unfinished work; a partial investigation must not be presented as exhaustive coverage.}}

- Periods, topics, and source types actually researched: {{Briefly describe the work completed, including the coverage review actually performed}}.
- Comparable choices by storyline: {{Independent event IDs, what is comparable, limits on generalizing from single cases, weakest roles or periods and records needed}}.
- Coverage by simulation goal, if applicable: {{List distinct situation IDs across events with at least one research candidate, then those with verification questions only. Count a situation with both kinds of targets once as a candidate and retain all verification questions. Identify events still unassessed and explain how the circumstances differ.}}
- {{For each requested use, identify supported comparisons and their limits. Look for different responses to similar circumstances and similar responses under different constraints. Give the record checked for each material gap, its result and any remaining uncertainty. State when comparison is unsupported.}}
- {{Identify valuable behaviors outside existing goals and any proposed use for them. Note important choices missed or narrowed relative to earlier plans and reviews, including those within retained events. Explain the evidence or access limits.}}
- Underexplored areas, access failures, or conflicts: {{Distinguish not searched, no results, inaccessible sources, and insufficient evidence}}.
- Material exclusions, if useful: {{Briefly name omitted matters and why they could not form usable events; no event IDs or pending-task list are needed}}.
- Groupings, event boundaries, or plan changes requiring user confirmation: {{List material choices affecting subsequent tasks}}.
- Suggested events to research first: {{Optional, with a concise reason}}.

## 6. Source index

| Source ID | Original title and link | Publisher and publication date | Actual reading and locator | Supported judgment |
| --- | --- | --- | --- | --- |
| SRC-01 | {{Original-language title and a clickable source-page or document link; a separately labeled English gloss is optional}} | {{State unknown when unavailable}} | {{Body read or selected passages read. Give a section, page, or paragraph when available. Label printed or PDF page numbers when they differ.}} | {{Related event or person identity and what the source supports}} |
| SRC-02 | {{Linked title of a lead, if any}} | {{Publication details if known}} | {{Unvisited, snippet only, or access restricted}} | {{What remains to be checked}} |

Generate the adjacent `sources.csv` from this table using the Skill’s export helper after updates; edit the index here rather than maintaining a second source list.

Keep quotations accurate, in their original language, proportionate, and compliant with source-use limits. Label any English translation separately and retain the original quotation. Mark discovery-only sources explicitly; do not describe a search snippet as a full document you have read.

## 7. Handoff after confirmation

If no events have been confirmed, state Pending confirmation and the pending decisions; omit the empty confirmation table. Otherwise, record the actual decisions below. A decision may cover several event IDs together. Do not invent a confirmer, confirmation date, or formal ID, or treat confirmation of selected events as confirmation of the whole catalog.

| Confirmed event ID | Goal ID and unit | Target ID or general | Confirmed scope | Confirmation basis |
| --- | --- | --- | --- | --- |
| {{One event per row}} | {{Selected goal and unit for v2 targets only}} | {{Explicitly selected target ID or general. Leave historical omissions unspecified}} | {{Route and evidence gaps where assessed, activity window, inclusions, exclusions and agreed questions}} | {{Actual user decision or supplied approval record, with date or reference when available}} |

Unconfirmed events remain pending and do not block tasks for the confirmed subset. Keep the event master table's source-support status separate from this record. Preserve the confirmed scopes and decision basis.

Keep the adopted plan content and confirmed scope in each task's run record; subsequent plan edits do not automatically change that task.

Each handoff references the same event's `person_id / storyline_id / event_id`, names, cited overview, scope, connection to the person, research questions, and source leads from above, including any material unresolved issue. For v2 record confirmation of the shared questions and the chosen goal's additional questions together. Avoid creating another independently maintained catalog. Runtime models, search providers, and construction budgets are selected in the subsequent task configuration.

Use the adopted plan to populate catalog identity and scope fields. Event progress and accepted artifact paths belong in the person's `events.csv`; actual inputs, configuration, outputs, and costs belong in task records. Preserve existing registrations and graph-internal identifiers through explicit mappings rather than rewriting old assets.
