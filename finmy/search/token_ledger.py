"""Search input accounting. Provider totals are measured, section shares estimated.

Set FINMY_SEARCH_TOKENIZER_JSON to a local tokenizer.json matching the search
model for token-weighted shares. No downloads. Otherwise use UTF-8 byte shares.
Never price a request from this breakdown or inject it into a model message.
"""
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
import json
import os


SECTIONS = {
    'task': 'task core_scope retrieval_plan retrieval_guidance',
    'tools': 'tool_constraints allowed_actions reading_policy response_schema',
    'sources': 'sources source_leads source_catalog',
    'memory': 'fact_checks memory_view context_compaction neighbors related_knowledge',
    'history': 'prior_actions search_attempts provider_observations',
    'evidence': ('read_evidence cached_evidence pending_evidence pending_evidence_count '
                 'saved_gap_evidence unclassified_ranges evidence_review semantic_gain_review'),
    'feedback': 'feedback evidence_feedback',
    'progress': ('research_progress research_workspace research_directions reading_summary '
                 'next_research_steps information_gain_guidance source_recovery strategy_notes '
                 'context_reset phase remaining finalization_reason finalization_guidance '
                 'finalization_calls_reserved'),
}
OWNER = {key: group for group, keys in SECTIONS.items() for key in keys.split()}


def _parts(wire, compact):
    """Partition the final JSON, including escaped strings, keys and delimiters."""
    comma, colon = (',', ':') if compact else (', ', ': ')
    encode = json.JSONEncoder(ensure_ascii=False, separators=(comma, colon)).encode

    def walk(value, key, group):
        if key == 'sources' and isinstance(value, list):
            yield group, '['
            for i, row in enumerate(value):
                if i:
                    yield group, comma
                yield from walk(row, 'source_row', group)
            yield group, ']'
        elif isinstance(value, dict) and key in (
                None, 'source_row', 'evidence_review', 'semantic_gain_review',
                'research_workspace', 'progress', 'substantive_gain'):
            yield group, '{'
            for i, (name, child) in enumerate(value.items()):
                owner = OWNER.get(name, group)
                if name == 'feedback' and isinstance(child, dict) and child.get('kind') == 'memory_recall':
                    owner = 'memory'
                yield owner, (comma if i else '') + encode(name) + colon
                yield from walk(child, name, owner)
            yield group, '}'
        else:
            yield group, encode(value)

    return walk(json.loads(wire), None, 'other')


@lru_cache(maxsize=1)
def _local(path):
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(path)
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


def profile(system, wire, compact):
    """Once per decision. Tokenize each whole message, never individual fields."""
    parts = list(_parts(wire, compact))
    if ''.join(text for _, text in parts) != wire:
        parts = [('other', wire)]
    chars = Counter(system=len(system))
    weights = Counter(system=len(system.encode('utf-8')))
    for section, text in parts:
        chars[section] += len(text)
        weights[section] += len(text.encode('utf-8'))
    result = dict(chars=dict(chars), method='utf8_bytes', weights=dict(weights))
    path = os.environ.get('FINMY_SEARCH_TOKENIZER_JSON')
    if path:
        try:
            tokenizer = _local(path)
            counts = Counter(system=len(tokenizer.encode(system, add_special_tokens=False).ids))
            ends = []
            for _, text in parts:
                ends.append((ends[-1] if ends else 0) + len(text))
            # Boundary-spanning tokens belong to the section where they start.
            for start, _ in tokenizer.encode(wire, add_special_tokens=False).offsets:
                counts[parts[bisect_right(ends, start)][0]] += 1
            if sum(counts.values()):
                result.update(method='local_tokens', weights=dict(counts))
        except Exception:
            # A missing optional dependency or broken file must not stop research.
            result['tokenizer_unavailable'] = True
    return result


def allocate(profile, usage):
    """Largest remainders reconcile exactly to reported input, including cache hits."""
    usage = usage if isinstance(usage, dict) else {}
    total = next((usage[k] for k in ('prompt_tokens', 'input_tokens')
                  if type(usage.get(k)) is int and usage[k] >= 0), None)
    result = dict(method=profile['method'], input_tokens=total, estimated_by_section=None)
    if total is None:
        return result
    weights = profile['weights']
    denominator = sum(weights.values())
    shares = {k:divmod(total * n, denominator) for k,n in weights.items()}
    counts = {k:q for k,(q,_) in shares.items()}
    order = sorted(shares, key=lambda k: (-shares[k][1], k))
    for key in order[:total-sum(counts.values())]:
        counts[key] += 1
    result['estimated_by_section'] = counts
    return result


def summarize(attempts, attempted_calls):
    """One entry per transport attempt. No re-counting responses or resumed actions."""
    entries = {}
    for row in attempts:
        item = row.get('token_ledger')
        if row.get('action') != 'model_attempt' or not isinstance(item, dict):
            continue
        # Never export arbitrary keys or strings from a trace into workbench records.
        if type(row.get('model_call')) is not int or item.get('method') not in ('utf8_bytes', 'local_tokens'):
            continue
        shares = item.get('estimated_by_section')
        if shares is not None and (not isinstance(shares, dict)
                or not shares.keys() <= SECTIONS.keys() | {'system', 'other'}
                or any(type(n) is not int or n < 0 for n in shares.values())
                or type(item.get('input_tokens')) is not int or sum(shares.values()) != item['input_tokens']):
            continue
        entries[row['model_call']] = item
    if not entries:
        return {}
    reported = [e for e in entries.values() if e.get('estimated_by_section') is not None]
    totals = Counter()
    for entry in reported:
        totals.update(entry['estimated_by_section'])
    return {'token_ledger': dict(attempted_calls=attempted_calls, reported_calls=len(reported),
        methods=dict(Counter(e['method'] for e in entries.values())),
        reported_input_tokens=sum(e['input_tokens'] for e in reported) if reported else None,
        estimated_by_section=dict(totals) if reported else None)}
