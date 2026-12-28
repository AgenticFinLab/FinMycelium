"""Size accounting and deterministic compaction of the model-facing state view."""
from copy import deepcopy
import json


def context_sizes(context, serialize, *, state=None, system=None):
    serialized = serialize(context)
    sizes = dict(total_chars=len(serialized), components={
        k: len(json.dumps(v, ensure_ascii=False)) for k, v in context.items()})
    if system is not None:
        from .token_ledger import profile
        sizes['token_profile'] = profile(system, serialized,
            compact='memory_view' in context or 'context_compaction' in context)
    if state is not None:
        from .memory_trace import report
        sizes['memory_trace'] = report(state, context, serialized)
    if 'context_compaction' in context:
        sizes['compaction'] = {k: v for k, v in context['context_compaction'].items() if k != 'note'}
    if 'memory_view' in context:
        sizes['memory'] = {k:v for k,v in context['memory_view'].items() if k != 'instruction'}
    return sizes


def _passage_groups(source):
    """Share annotations without merging ranges, claims, roles or source versions."""
    groups = {}
    for mark in source.pop('priority_passages', []):
        annotation = {k: v for k, v in mark.items() if k not in {'block', 'start', 'end'}}
        for key in ('source_id', 'version'):
            if annotation.get(key) == source.get(key):
                annotation.pop(key, None)  # Inherited from the enclosing source.
        key = json.dumps(annotation, ensure_ascii=False, sort_keys=True)
        group = groups.setdefault(key, dict(annotation, locations=[]))
        group['locations'].append({k: mark[k] for k in ('block', 'start', 'end')})
    if groups:
        source['saved_passage_groups'] = list(groups.values())


def compact_context(context, serialize, *, system_chars, max_chars, reserve_chars=0):
    """Compact before excerpt allocation, at 75% of the existing character ceiling.

    The persistent state is authoritative. This projection never edits it, hides a
    source/question, summarizes factual prose, or records text as read. Recompute
    on each decision (including resume) so new statuses cannot become stale notes.
    reserve_chars accounts for the upcoming shared excerpt/review allowance.
    """
    before = system_chars + len(serialize(context))
    if before + reserve_chars < max_chars * .75 or 'context_compaction' in context:
        return context
    compact = deepcopy(context)
    for source in compact.get('sources', []):
        progress = source.get('read_progress')
        if isinstance(progress, dict):
            # Ranked IDs/scores are implementation diagnostics. Keep candidate
            # locations, cursor, query, match status and all navigation hints.
            progress.pop('ranking', None)
            if progress.get('version') == source.get('version'):
                progress.pop('version', None)
        acquisition = source.get('acquisition')
        if isinstance(acquisition, dict):
            for key in ('started_at', 'duration_seconds', 'raw_sha256', 'artifact', 'previous_version'):
                acquisition.pop(key, None)
            if acquisition.get('navigation') == source.get('navigation'):
                acquisition.pop('navigation', None)
        # Keep both discovery clues whenever their contents differ.
        for lead in source.get('leads', []):
            if lead.get('summary') == lead.get('snippet'):
                lead.pop('summary', None)
        _passage_groups(source)
    compact['context_compaction'] = dict(
        strategy='lossless_annotations_and_diagnostic_clearing',
        before_chars=before, after_chars=0, saved_chars=0,
        note='Full records remain persisted. All sources and fact checks remain visible. '
             'Saved passage groups inherit source_id/version from their source; each '
             'location retains the shared annotations. They are already selected, '
             'not newly shown originals. Omitted ranking diagnostics are not evidence.')
    # Include this report and JSON encoding in the measured request size.
    report = compact['context_compaction']
    for _ in range(8):
        after = system_chars + len(serialize(compact))
        if after == report['after_chars']:
            break
        report.update(after_chars=after, saved_chars=before-after)
    return compact if report['saved_chars'] > 0 else context
