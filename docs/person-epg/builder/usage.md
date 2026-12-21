# Build one person event

Use the [supervisor CLI](../workflow/supervisor-execution.md) for foreground production runs with the local task records, material checks and the same Kimi limits as the workbench. It accepts one event per command. [Audit a person's registered events](../workflow/6-person-closeout.md) after collection.

A task reconstructs one confirmed `person / storyline / event`, using
`person-event-1.0` and the [engineering contract](0-overview.md).
The ordinary AgentEventBuilder and SparseRagBuilder paths retain their own protocols.

## Workbench flow

1. Configure the local EPG-dataset path. In **数据集 → 人物事件**, choose a catalogued Event. Confirm its scope and run search, or select **用已收录材料创建构建** when a complete confirmed handoff already exists.
2. Inspect retained material, actual builder input and gaps. Under **构建本条人物 event**, choose the independent build model, output mode and limits, then confirm the material. **保存人物构建任务** freezes the task without model calls.
3. In **任务中心**, explicitly allow calls and select **开始人物构建**.
4. Inspect JSON, the interactive event graph, checks, source handoff and cumulative calls. Execution, completeness and rendering have separate statuses. A draft still requires content and evidence review.
5. Select one saved build per event in **任务中心 → 批量送审**. A batch can mix stopped partial graphs and drafts. The supervisor reviews on the original PR branch, the owner confirms the event list and merges, then the supervisor files each authorized decision on the merged dataset. [Review and collection](../workflow/4-review-and-collection.md)

Choose the model service and its console model ID separately. TokenHub uses
`lm_name="tokenhub/<console-model-id>"`, with local `HUNYUAN_API_KEY` and
`HUNYUAN_BASE_URL` (HTTPS origin or `/v1` base). Search and construction may select
different model services. TokenHub thinking models can count reasoning toward the
output limit; a truncated response remains incomplete, with reported usage retained.
Provider selection does not enable external search inside construction.

Person builders receive streaming responses for all configured model services.
Reasoning chunks keep the connection active but are not mixed into the JSON answer.
Only a normally exhausted stream with `finish_reason=stop` and a nonempty text
answer proceeds to JSON validation; interrupted, truncated, refused and tool-call
responses never create a successful response checkpoint. Reported cumulative usage
is retained once, and missing usage remains unknown. There is no automatic retry
or fallback to a second non-streaming request.

Call records retain transport phase, chunk/character counts, first-chunk and total
elapsed times, finish reason, available request/response IDs and HTTP status.
Failures also retain exception class names along the cause chain. Diagnostics
exclude raw error messages, URLs, headers, credentials and reasoning text.


The workbench exposes model, cumulative calls, per-call output tokens and context
characters, extraction batch size, local reading limits and the optional repair round.
Ark build presets are Seed 2.1 Pro, Seed Evolving, DeepSeek V4 Pro and Kimi K3.1 Pro.
A workspace without saved build settings selects `ark/kimi-k3-1-pro-261024` by default;
saved workspace preferences and existing task configurations remain authoritative.
The native `EventBuildConfig` uses the same default model. New builds review relations and Context by Phase.
Set `relation_batch_by_phase=False` to batch by capacity across Phases. Saved tasks retain their original mode.
Search presets and TokenHub choices are independent. Historical model IDs remain
usable through the custom model field. The output mode, reasoning policy and
construction limits are saved when the task is created.

**模型输出模式** defaults to **普通（提示词约定 JSON）**: each role is prompted to
return JSON, without an API `response_format` override. For Ark Kimi K3.1 Pro,
**API JSON 模式** sets `api_json_mode=True` and sends
`response_format={"type":"json_object"}` on every role call, including reading
follow-ups and repairs. This is an API format constraint, not a full graph schema
or evidence guarantee. Both modes use the same prompts, validation, budgets,
sampling and thinking settings; a rejected request does not silently fall back.
The choice is saved in task configuration, step requests, call records and
checkpoint dependencies. Historical tasks without the flag use ordinary mode.
To compare modes, create two new tasks from the same confirmed input and current
implementation, with identical model and limits; change only this option. Switching
mode requires a new task, not a resume of the other mode's checkpoints.

For new Ark and TokenHub Kimi K3.1 Pro tasks, **构建思考档位** defaults to
**按阶段（正文抽取 low，后续 high）** in the workbench and the Python entry point.

| Build stage | API `reasoning_effort` |
|---|---|
| Extract focal actions and check the same passage for explanatory circumstances | `low` |
| Read the full handoff once for missed facts and explanations across sources | `high` |
| Consolidate actions and organize Stages and Phases | `high` |
| Discover relations, assign Context and perform the final targeted repair | `high` |

Read follow-ups and corrections use the effort of their owning stage. For a
comparison run, select a fixed `low`, `high` or `max`, or select **服务端默认**
to let the provider choose. Other models use the service default.

The task configuration stores the policy (`reasoning_effort="by_stage"` for
the Kimi default). Each step request and call record stores the actual effort.
The policy is part of the checkpoint identity. Resume uses the saved policy,
including the provider default for historical tasks with a missing or null
effort. Choose a new task to change the policy. The output mode and call limits
are configured separately.

The regular Ark Kimi workbench preset is also available to Python callers as
`kimi_workbench_config()`. The lower-level `EventBuildConfig()` has smaller
limits. Both use staged Kimi reasoning, a single full-handoff pass when it
fits, review by Phase, and external gap search off.

| New task | Builder model calls | Output tokens per call | Context characters per call | Local reads / total characters |
|---|---:|---:|---:|---:|
| Ark Kimi workbench or `kimi_workbench_config()` | 200 | 65,536 | 360,000 | 60 / 160,000 |
| Ark Kimi with one external gap-search round enabled | 240 | 65,536 | 360,000 | 80 / 200,000 |
| Python `EventBuildConfig()` | 40 | 12,288 | 160,000 | 24 / 48,000 |

All three configurations use 12,000-character body ranges with 400-character overlap, up
to four local search results and 4,000 characters per local read. Returned
metadata counts toward the cumulative read budget. Each semantic task has up
to three JSON attempts, transport I/O has a 900-second timeout, and final
targeted repair has one round. Experiment-specific overrides are saved in
the run configuration.

The build stops when its work finishes. The local context budget counts characters
in the instructions, task metadata, serialized records and reading results. Relation
batches reserve at least one quarter of this budget for follow-up reads. The provider
applies its own token limit. A `model_context_chars` stop can occur before the next API
call, even when the cumulative call budget has room. For `model_calls`, raise the
cumulative allowance on the original task and resume. The context cap also controls
batching and checkpoint identity. Set it before saving a new task. For a context-limited
run, keep its original directory and check the available partial graph and checkpoints
before starting over from the same confirmed input.
The default build uses the exact confirmed handoff. Enable **允许按证据缺口补搜一轮**
in the workbench, or set `automatic_search=True` in `EventBuildConfig`, to review up
to two concrete gaps after the first graph pass. The Builder checks the confirmed
text and the cache from the same search handoff first. If more evidence is needed,
it delegates one round to public Search. The round has a separate allowance of
8,000 additional characters, six provider requests, four new sources read and
12 Search model calls. The [`event-workbench` guide](../../workflows/event-workbench.md) lists
the Ark Kimi workbench ceilings for this mode.

## Construction and recovery

New runs save `organization-snapshot.json` before the first joint relation and
Context task. Its fingerprint binds the input, facts, hierarchy and source run.
For a comparison, run the same snapshot into separate fresh directories. Each
run records its delivered evidence and per-action review in the step requests
and `relation-discovery.json`. Unresolved upstream proposals must be dealt with
before using the isolated replay command. To compare batching modes, pass a config
override with `relation_batch_by_phase` set to `false` or `true` and use the same
organization snapshot for both runs. The relation summary records the initial
and final Action content hashes and counts, and the effective Context roles per
Action after Phase inheritance. Check added and lost associations against their
original passages when comparing the results.

```bash
python -m finmy.person_epg.event.relation_experiment run "$SNAPSHOT" \
  --output output/joint --config relation-settings.json --allow-model
python -m finmy.person_epg.event.relation_experiment review output/joint \
  --output output/joint-reviewed --allow-model
```

The optional review spends at most two model calls. The first call sees the
actions and located quotations without candidate or accepted edges. The second
receives the same evidence, the independent findings, the named edge endpoints
and their Context associations. The review records proposed additions,
corrections, withdrawals and uncertainties, then applies validated changes to
a separate graph. The successor includes the frozen facts, coverage, outstanding
dispositions, graph checks and a Gantt bound to its graph hash. Follow
`state.json` to the graph and `review.json` for the parent hashes and decisions.
A partial parent can yield a comparison but requires its own outstanding work
to be resolved. A draft
still goes through the event content review. Kimi uses `high` for this
independent assessment unless the review configuration specifies an override.

```text
Freeze identity, scope, source metadata and actual input
  -> extract candidates across every handed body range
  -> optional single full-handoff supplement
  -> exact deduplication and scoped semantic consolidation where needed
  -> at most one pre-organization review for repeated, high-impact Action groups
  -> jointly organize Stage / Phase and assign each Action
  -> complete typed relations and baseline / delta Context
  -> optional evidence-gap review and public Search round
     -> if there are selected passages, read them and repeat consolidation, organization and relations
  -> assemble, check, optionally repair once -> JSON and Gantt
```

The optional `full_corpus_supplement` runs after the fresh continuous reads and
before consolidation. It sends all handed documents with an index of existing
facts in one request, within the common call and context limits. With Kimi's
staged effort it runs at high. Its receipt records the character count, accepted
or rejected proposals, or the reason it was skipped. New person Event builds enable this pass by default. Clear the checkbox in the
workbench or set `full_corpus_supplement=False` in Python to skip it. Saved tasks
use their recorded setting. Tasks predating the option keep it disabled.

Each first-pass read receives its complete body range, source metadata, and earlier
facts selected for that passage. Independent quotations and disagreements from a new
source remain eligible even when another document already established the fact.
Consolidation puts the assigned accounts and their citations together. A correction
receives the outstanding candidates, the rejection reason, and the proposed changes.
Complete prior decisions, source passages, and field-level support remain available
in the run records. If a group exhausts its JSON attempts, the Builder keeps the
original candidates and their citations for review and can continue with later
groups. The outstanding decision is recorded in the checks and yields a partial result.

The full-handoff pass rereads existing material. The separate `automatic_search`
option can append new passages. When that happens, the run retains the parent input
and pins the complete successor in `input.json`. Review and collection use the
successor hash. If only existing passages are reread, the input hash stays the same.
For observed costs and evidence gains, see the [Goldman Sachs experiment](../experiments/person-builder-supplemental-search.md).

Four semantic roles propose scoped records or operations. The program assigns IDs,
locates quotes, checks references and applies independent valid groups. Rejected
neighbors remain in step responses and pending reports. Models can read upstream
records and frozen sample ranges; later roles can retrieve local snippets. They
cannot modify input, write files or perform external search. Local retrieval does
not replace initial continuous body extraction.

Calls are durably reserved before submission. Format retries, tool follow-up calls,
repair and resumed calls share the cumulative limit. Missing usage stays unknown;
no unsupported monetary cost is reported. Transport failures do not automatically
refund or repeat calls.

**准备恢复构建** may raise the cumulative call ceiling. Used calls and per-task format
attempts remain. Response checkpoints require matching input, implementation,
prompt, semantic configuration and upstream dependencies. Corrupt responses are
rejected. Preparation and startup reject a changed workbench implementation before
queuing a worker. Changed input or code requires a new run. Previous attempts remain
available, and restarting does not renew the final repair allowance.

The backend also contains narrowly scoped, explicit migrations for record-reading
and relation-task repairs. These require verified predecessor code and artifact
hashes, preserve prior attempts and record the migration before ordinary resume.
They are not a general code-mismatch bypass or a workbench control for arbitrary
budget changes; unsupported changes still require a new task.

For a run stopped by output truncation, an explicit backend `output-limit-v1`
preparation may increase only `max_new_tokens` for the verified preceding
implementation. It retains original state/configuration, requests, checkpoints and
usage; an offline replay must reach the same unfinished step with identical adopted
facts and graph before publication. It does not start a worker. After preparation,
the ordinary resume/start controls apply. This does not change global defaults or
permit input, model, prompt or other budget changes.

While a person build is queued or running, **暂停构建** requests a stop between
model calls. The current response, validation and checkpoint publication finish;
no next request, format retry or local-reading follow-up is submitted after the
pause boundary. Wait for **已暂停** before shutting down. If the last required call
finishes the build, it may complete normally instead. A transport failure remains
a failure rather than being hidden as a pause. **准备恢复构建** followed by an explicit
start reuses valid checkpoints and retains cumulative usage. Closing the interface
alone does not pause its independent worker.

Unprocessed body ranges, unassigned actions and failed required work produce a
partial result. Legal unknowns, gaps and explicit conflicts may remain in a
structurally complete draft. Quote matching proves location, not semantic entailment.
Checks explicitly list what was not evaluated.

## Files and direct use

Workbench artifacts use the configured dataset's ignored `output/builds/`.
Its SQLite and search originals live in `output/workbench/`; portable task and
execution records are exported to `workbench/` for Git review (see
[workbench storage](../../workflows/event-workbench.md#storage-provenance-and-export)).
Direct Python calls default to FinMycelium's ignored `output/builds/`:

```text
<output_root>/builds/<run_id>/
  input.json
  config.json
  provenance.json
  state.json
  checkpoints/
  attempts/0001/
    facts.json
    epg.json          # when a graph exists, including a marked partial graph
    checks.json
    gantt.html
    steps/
```

When the user confirms the material and saves a workbench build task, its fixed
search record is collected into the catalog event's `search/` (`search-summary.md`,
`sources.csv`, `manifest.json`, `builder-input.json`). The input JSON preserves the exact
confirmed payload, including text and person/source metadata, with hashes in the manifest.
Runtime output remains in the paths above.
After content and evidence review, collect final `epg.json`, `gantt.html`, and
`review.md` under the event's `epg/`, then update accepted paths in `events.csv`.
Saving or executing a build does not perform graph acceptance.

The workbench also retains its task snapshot. Provenance preserves supplied search
handoff records, source versions and hashes alongside exact input and sample hashes.
Acquisition, handed ranges and processed ranges are distinct: obtaining a source
does not mean its full text was read. Originals remain in search storage.

```python
import json
from pathlib import Path
from dotenv import load_dotenv
from finmy.person_epg.build import run_event
from finmy.person_epg.event.runtime import kimi_workbench_config

load_dotenv('.env', override=False)
payload = json.loads(Path('confirmed-input.json').read_text())
state = run_event(payload, config=kimi_workbench_config(), allow_network=True)
```

An explicit directory may be supplied. Use the same directory and `resume=True`
to recover it. Without an injected offline model, execution requires
`allow_network=True`; saving a task grants no such permission.

A build saves its run artifacts. Members can submit stopped partial graphs and complete drafts together in one workbench batch. Codex checks each selected version against its evidence and recommends acceptance or revision. The owner decides per event and can authorize the supervisor to file and verify that decision. [Review workflow](../workflow/4-review-and-collection.md)

## Gantt and historical graphs

Native builds save a standalone scrollable event graph in `gantt.html`.
Each Phase shows its Actions, their Context and their evidence. The workbench
preview and download use the same HTML. Instructions for following a relation,
checking a quotation and exporting a graph are in the
[interactive viewer guide](../visualization/usage.md).

JSON, checks and HTML bind to the same exact graph-file bytes. **从已保存 JSON
重新绘图** regenerates the view locally. Changed HTML gets a separate file in
the run. Existing attempts and reviews retain their original HTML. The graph,
model-call history and build status are preserved.

Historical `person-epg-3.0` graphs retain their validator, hash interpretation and
renderer. They are not silently converted. Their checkpoints cannot resume in the
new protocol; rebuilding creates a new task from confirmed original input. The
separately named legacy builder entry supports offline regression of historical assets.

## Offline verification

Using the project environment from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest -q -p no:cacheprovider \
  tests/test_person_event_contract.py tests/test_person_event_runtime.py \
  tests/test_person_event_adoption.py tests/test_person_event_pipeline.py \
  tests/test_person_event_rendering.py tests/test_person_event_build.py \
  tests/test_person_event_gantt.py tests/test_search_build_contract.py
```

Tests use the authored design example, synthetic responses and temporary directories.
They verify contracts, ownership, quote alignment, partial adoption, limits, recovery
and artifact correspondence without real search or model calls. They do not establish
real-case content quality, coverage or cost.

## Collection decisions

Search material can be confirmed and collected independently of build creation.
Stopped drafts can be discarded or restored; reviewed person Event graphs can be
explicitly collected and withdrawn with version-bound records. See
[Catalog collection and withdrawal](../../workflows/catalog-collection.md). Runtime status and
content acceptance remain separate.
