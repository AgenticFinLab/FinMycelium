# Semantic redundancy and additional sources

Semantic comparison remains in the single Search Agent loop. The embedding
threshold, budget, and substantive-stall threshold are unchanged. An exact
copy with identical knowledge wording can be recognized locally; overlapping
original ranges, near-copies, and matching generated details only trigger the
existing Semantic Review. Previously selected text is not proof that a gain
has already been credited.

A model can propose `kind: redundant` with an existing `duplicate_of` gain ID
in `information_gain`. This is a proposal, not a confirmed equivalent claim.
A nonexact proposal is reviewed through the existing pending comparison
records. In a Semantic Review, use `verdict: redundant`, `duplicate_of` equal
to a shown related gain ID, and a reason explaining the common proposition.
The controller checks both source versions and coordinates and requires both
original texts to have been offered in that review. When the earlier original
is absent or the target is unknown, use `unresolved` (a review status, not a
new gain kind). No substantive credit is awarded. Source-only proposals may
be corrected to new/context by selecting the original in the same response.
The existing one-credit-per-located-span and stable review IDs remain.

Semantic judgments remain fallible model judgments. Distinguish scheduled
versus completed actions, actors, conditions, quantities, dates and attribution.
There is no numerical, lexical-anchor, or paragraph-qualifier equality gate
on a reviewed semantic relation. `new`, `strengthening`, `context`, and
`redundant` keep their prior meanings.

Additional-source links are recorded in `substantive_progress.additional_sources`
with the target gain ID, both source coordinates, review reason, and match
method. `complete_material.json` freezes these links and source metadata;
`selection.json` includes `additional_sources`, indicating whether the
representative and additional original were actually delivered. The emergency
handoff preserves the same sidecar. Gain recall may expose source references.
Links never delete marks, replace citations, or count as substantive gain.
An optional `whole_span_redundant: true` on an existing redundant review records
that the complete candidate original, including attribution and necessary context,
is covered by the representative and provides no independent evidence. New
semantic-coverage handoffs may omit that exact marked span if the representative
is actually delivered and the span is not protected. Proposition-level links alone
are insufficient. Historical handoffs retain their frozen allocation rules.
Grep, BM25, research scheduling and gain accounting are unchanged. No extra
standalone model or Judge is invoked; normal pending reviews can still consume
ordinary decision rounds within the same limits.

Regression tests supply offline verdicts. They verify actual-versus-planned
comparisons, missing originals, exact copies, invalid targets, and preservation
of mixed evidence; they do not measure real model equivalence accuracy.
