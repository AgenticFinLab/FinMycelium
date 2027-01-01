"""Search-only request policy and unambiguous single-action JSON decoding."""

import json
import re
from copy import deepcopy

from finmy.model_config import model_name

from .prompt import SYSTEM_PROMPT

# Verified TokenHub DeepSeek presets. The JSON-mode guide recommends disabled
# thinking. This policy is local to search; Builder parameters are independent.
# https://cloud.tencent.com/document/product/1823/132248
JSON_MODE_MODELS = {
    'tokenhub/deepseek/deepseek-flash',
    'tokenhub/deepseek-v4-pro-202606',
}


# Search-agent policy; GLM Flash always thinks and has no verified JSON mode.
# https://docs.volcengine.com/docs/ark/deep-thinking
ARK_SEARCH_THINKING_EFFORTS = {
    'ark/deepseek-v4-1-flash-261017': 'high',
    'ark/glm-5-3-flash-260828': 'low',
}


def request_parameters(lm_name, parameters):
    result = deepcopy(parameters)
    name = model_name(lm_name)
    if name in JSON_MODE_MODELS or name in ARK_SEARCH_THINKING_EFFORTS:
        extra = result.get('extra_body', {})
        if not isinstance(extra, dict):
            raise ValueError('extra_body must be an object')
        # extra_body is merged last by the SDK. Remove conflicting spellings
        # before applying the search protocol, without mutating saved settings.
        for key in ('response_format', 'thinking', 'enable_thinking', 'thinking_budget', 'reasoning_effort'):
            result.pop(key, None)
            extra.pop(key, None)
        if name in ARK_SEARCH_THINKING_EFFORTS:
            extra['thinking'] = {'type': 'enabled'}
            result['reasoning_effort'] = ARK_SEARCH_THINKING_EFFORTS[name]
            if name == 'ark/deepseek-v4-1-flash-261017':
                result['response_format'] = {'type': 'json_object'}
                # Model policy ran before this search override. An inherited
                # disabled-thinking setting may have selected top_p=1 there.
                result['top_p'] = 0.95
        else:
            result['response_format'] = {'type': 'json_object'}
            extra['thinking'] = {'type': 'disabled'}
        result['extra_body'] = extra
    return result


def request_record(parameters):
    """Only execution controls, never keys, endpoint overrides or headers."""
    extra = parameters.get('extra_body')
    effective = {**parameters, **(extra if isinstance(extra, dict) else {})}
    fields = (
        'max_tokens',
        'max_completion_tokens',
        'temperature',
        'top_p',
        'response_format',
        'thinking',
        'enable_thinking',
        'reasoning_effort',
    )
    return {key: deepcopy(effective[key]) for key in fields if key in effective}


class InvalidActionOutput(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidActionOutput('Duplicate JSON keys are not allowed')
        result[key] = value
    return result


def _invalid_constant(value):
    raise InvalidActionOutput('Action JSON must not contain NaN or Infinity')


def parse_action(raw):
    """Never pick a JSON prefix or translate model-specific tool markup."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        raise InvalidActionOutput('Empty action response; return one JSON object with an action')
    text = raw.strip()
    if text.startswith('```'):
        fenced = re.fullmatch(r'\x60{3}(?:json)?[ \t]*\r?\n(.*?)\r?\n\x60{3}', text, re.S | re.I)
        if not fenced:
            raise InvalidActionOutput('Return one JSON object, optionally inside a single JSON code fence')
        text = fenced[1].strip()
    try:
        action = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    except json.JSONDecodeError as exc:
        raise InvalidActionOutput(
            'No action was executed. Return only ONE next action as a JSON object, then stop '
            'and wait for tool feedback; no sequence, commentary or XML/DSML.'
        ) from exc
    if not isinstance(action, dict):
        raise InvalidActionOutput('Action must be one JSON object, not an array or scalar')
    return action


def normalize_read_cursor(state, action):
    """Repair only unambiguous cursor placement before choosing or executing a read."""
    if not ({'block', 'offset'} & action.keys() or 'location' in action):
        return action
    action = dict(action)
    location = action.get('location', {})
    if not isinstance(location, dict):
        raise ValueError('Reading location must be an object')
    location = dict(location)
    moved = []
    for key in ('block', 'offset'):
        if key in action:
            value = action.pop(key)
            if type(value) is not int or value < 0:
                raise ValueError('Reading cursor must use nonnegative integers')
            if key in location and (type(location[key]) is not int or location[key] != value):
                raise ValueError('Conflicting reading cursor fields; use location only')
            location[key] = value
            moved.append(key)
    if set(location) - {'block', 'offset'} or any(type(v) is not int or v < 0 for v in location.values()):
        raise ValueError('Reading cursor must use nonnegative block/offset integers')
    if moved and 'block' not in location:
        raise ValueError('Position reading requires a block; copy read_location')
    if not location:
        return action
    empty_query = isinstance(action.get('query'), str) and not action['query'].strip()
    if empty_query:
        action.pop('query')
    if action.get('query') is not None:
        raise ValueError(
            'Choose query OR location; omit block/offset for keyword reading, or omit query for position reading'
        )
    action['location'] = location
    if moved or empty_query:
        state.trace(
            dict(
                action='action_normalized',
                operation='read_source',
                source=action.get('source'),
                moved_fields=moved,
                removed_empty_query=empty_query,
                location=location,
            )
        )
    return action


def model_messages(context):
    return [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': model_context(context)}]


def model_context(context):
    """Stable task/catalog prefix; mutable reading state follows without copied titles."""
    fixed = {k: context[k] for k in ('task', 'retrieval_plan', 'tool_constraints') if k in context}
    if 'memory_view' in context:
        # A tiered source index is already a compact catalog; do not duplicate it.
        # Keep recent operations, evidence review, feedback and decisions
        # after the source and fact indices, including during finalization.
        ordered = {**fixed, **context}
        for key in (
            'information_gain_guidance',
            'source_leads',
            'sources',
            'fact_checks',
            'memory_view',
            'search_attempts',
            'prior_actions',
            'provider_observations',
            'evidence_review',
            'cached_evidence',
            'saved_gap_evidence',
            'pending_evidence',
            'pending_evidence_count',
            'semantic_gain_review',
            'feedback',
            'evidence_feedback',
            'reading_summary',
            'core_scope',
            'next_research_steps',
            'source_recovery',
            'strategy_notes',
            'context_reset',
            'research_directions',
            'research_progress',
            'research_workspace',
            'phase',
            'finalization_reason',
            'finalization_guidance',
            'allowed_actions',
            'finalization_calls_reserved',
            'remaining',
        ):
            if key in ordered:
                ordered[key] = ordered.pop(key)
        return json.dumps(ordered, ensure_ascii=False, separators=(',', ':'))
    fixed['source_catalog'] = [
        {k: s[k] for k in ('source_id', 'url', 'title')} for s in context.get('sources', [])
    ]
    current = {k: v for k, v in context.items() if k not in fixed}
    if 'sources' in context:
        current['sources'] = [
            {k: v for k, v in s.items() if k not in {'url', 'title'}} for s in context['sources']
        ]
    return json.dumps(
        dict(**fixed, **current),
        ensure_ascii=False,
        separators=(',', ':') if 'context_compaction' in context else None,
    )
