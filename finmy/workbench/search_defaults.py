"""Shared search form defaults and request preview, without service initialization."""
from dataclasses import asdict
import json
from pathlib import Path

from finmy.search.state import SearchConfig, write_json
from finmy.search.protocol import request_parameters, request_record
from finmy.model_config import generation_parameters

BUDGET_FIELDS = (
    ('max_search_requests','累计搜索请求上限'),
    ('max_read_sources','不同阅读来源上限'),
    ('max_model_calls','累计模型请求上限'),
    ('max_read_chars','单次正文字符上限'),
    ('max_builder_material_chars','交付材料字符总上限'),
    ('max_model_context_chars','模型上下文字符上限'),
    ('timeout','来源抓取超时（秒）'),
    ('search_timeout','搜索渠道超时（秒）'),
)


def runtime_timeouts(data):
    config = data['config']
    if data.get('timeout_policy') != 'separate_v1':
        return [('timeout', '旧任务共用超时（秒）', config['timeout'])]
    fields = [(key, label, config[key]) for key, label in BUDGET_FIELDS if key in ('timeout','search_timeout')]
    policy = config.get('research_direction', {})
    embed = policy.get('embedding', {})
    if policy.get('enabled') and embed.get('enabled') and embed.get('provider') == 'ark':
        fields.append(('embedding_timeout', '向量请求超时（秒）', embed.get('timeout', config['timeout'])))
    return fields


def with_timeout_values(config, values):
    result = dict(values)
    if 'embedding_timeout' in result:
        direction = config['research_direction']
        result['research_direction'] = {
            **direction, 'embedding': {**direction['embedding'], 'timeout': result.pop('embedding_timeout')}}
    return result


def _workspace_preferences(path):
    path = Path(path)
    if not path.is_file():
        return {}
    saved = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(saved, dict):
        raise ValueError('Search preferences must be an object')
    # Older Settings forms wrote a full dataclass, including hidden library
    # defaults which the user could not edit. Partial profiles are explicit.
    library = asdict(SearchConfig())
    # 888b8f8 introduced search_timeout. A full pre-split form still has the
    # hidden dataclass fields. Profiles saved as explicit overrides lack them.
    if library.keys() - {'search_timeout', 'provider_backoff'} <= saved.keys():
        for key in ('research_direction', 'adaptive_reading', 'memory_mode'):
            if saved[key] == library[key]:
                saved.pop(key)
    return saved


def load_defaults(path):
    preferences = _workspace_preferences(path)
    preferences.update(allow_network=False, baidu_rewrite=False)
    return asdict(SearchConfig.from_profile(**preferences))


def with_embedding(direction, enabled, provider=None):
    embedding = {**direction.get('embedding', {}), 'enabled': enabled}
    if provider is not None and embedding.get('provider') != provider:
        if provider == 'local_qwen':
            embedding.pop('model', None)
            embedding.pop('dimensions', None)
        embedding['provider'] = provider
    return {**direction, 'embedding': embedding}


def save_preferences(path, values, *, embedding_enabled=None, embedding_provider=None, embedding_timeout=None):
    preferences = {**_workspace_preferences(path), **values}
    preferences.pop('allow_network', None)
    preferences.pop('baidu_rewrite', None)
    if embedding_enabled is not None:
        preferences['research_direction'] = with_embedding(preferences.get('research_direction', {}),
                                                          embedding_enabled, embedding_provider)
    if embedding_timeout is not None:
        preferences.setdefault('research_direction', {}).setdefault('embedding', {})['timeout'] = embedding_timeout
    SearchConfig.from_profile(**preferences, allow_network=False)
    write_json(Path(path), preferences)


def clear_search_controls(session):
    # Research scopes/drafts, historic tasks and network consent are not rewritten.
    names = {'providers','count','model','tokens','provider_backoff','embedding-timeout','embedding-provider'} | {field for field,_ in BUDGET_FIELDS}
    for key in list(session):
        if key in {'ui-search-'+name for name in names} or key.startswith(('ui-search-model-', 'ui-search-count-')):
            session.pop(key, None)


def request_preview(model, generation):
    if not model:
        return {}
    options = request_parameters(model, generation_parameters(model, generation))
    if 'max_new_tokens' in options:
        options['max_tokens'] = options.pop('max_new_tokens')
    return request_record(options)


MODEL_ASSESSMENTS = {'supported': '模型认为所查材料支持关键经过', 'low_gain': '模型预计继续检索的收益较低',
                     'insufficient': '模型认为本轮查到的材料仍有关键问题待核实'}


def finalization_label(data):
    trigger = data.get('termination_trigger') or data.get('finalization_trigger')
    return {'context_limit':'模型上下文达到上限', 'model_call_budget':'保留调用用于收尾',
            'no_reading_progress':'连续操作未增加材料或有效重点标记',
            'substantive_stall':'连续多轮未登记到新的或能加强已有事实的证据',
            'research_path_stall':'连续多次未能执行新的检索路径',
            'model_decision':'模型主动结束研究'}.get(trigger, trigger or '')
