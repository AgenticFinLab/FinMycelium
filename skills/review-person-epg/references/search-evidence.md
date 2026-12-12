# Search evidence before and after a build

## Before Builder handoff

Use this route only for a supervisor assignment to recheck one Search. Confirm the event, scope, exact `parent_sha256` and handoff revision from the provided `materials` output. Work offline in the assigned ignored directory. Preserve the original run.

Read the selected input and original blocks. Check the event itself and the focal person's own action or statement separately. Prefer the original statement when a second-hand account and the statement are both available. Identify the speaker, time, and any conditions in the surrounding paragraphs or table headings. A partial source can support a specific claim. Flag truncated qualifications. A collective “we”, a board title or an organization's total alone cannot establish individual execution or an individual amount.

Use `materials.presentation` to locate possible omissions via `selection_path`. Unpresented passages still need inspection. Deferred classification preserves the original mark. Check the actual delivered text before judging coverage. For migrated OCR citations marked `needs_review`, check page context, negations and repeated passages against the original document.

If any required question lacks support, return the question, inspected locations and next targeted lead to the supervisor. When all are supported, save a local JSON file with these fields.

| Field | Content |
| --- | --- |
| `parent_sha256` | Exact preview fingerprint |
| `assessments` | Object keyed by every required `requirement_id` from `materials.requirements` |
| `assessments[id].detail` | Specific supported claim, actor, limitations and source quality |
| `assessments[id].evidence` | Nonempty list of objects with exactly `source_id`, `version`, `block`, `start`, `end`, `quote` |
| `gaps` | Remaining non-core uncertainties, one string per item. Use an empty list only after checking them |

For each citation, copy the exact substring from `sources_path/<source_id>/<version>/parsed.json` at `blocks[block].text[start:end]` with zero-based character indices and an exclusive end. Use the current frozen source version. Cite the answer in a transcript, preserving the question where it controls meaning. The same passage can support two individually reasoned assessments. Keep the local file out of Git. Report its path, parent fingerprint and any reservations. The supervisor runs the recheck and reviews the new material. Do not start Build or record a collection verdict.

## During graph review

Read `search/manifest.json` when available. The `core_review` in a handoff locates initial claims in `search/builder-input.json` using `sample_id`, `sample_start` and `sample_end`. Compare those claims with the frozen effective input of the reviewed graph, including later additions. Use the effective input for the verdict. If a legacy handoff lacks a portable assessment, state that limit and inspect the available originals. Separate missing facts from operational delays and unpresented intervals. Trace revisions through the reviewed package.
