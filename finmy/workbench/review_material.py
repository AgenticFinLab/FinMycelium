"""Append reviewed samples to the effective input without rewriting a parent draft."""
from copy import deepcopy

from finmy.person_epg.event.records import validate_input
from finmy.search.state import digest


def material_delta(parent, successor, sample_reviews):
    validate_input(successor)
    registry = successor['user_query']['extras']['source_registry']
    old = parent['user_query']['extras']['source_registry']
    delta = dict(parent_input_digest=digest(parent), samples=successor['samples'][len(parent['samples']):],
                 sources={k: v for k, v in registry.items() if k not in old}, sample_reviews=sample_reviews)
    if extend_input(parent, delta) != successor:
        raise ValueError('补证只可追加正文和来源；原查询、范围、来源和样本须保持一致')
    return delta


def extend_input(parent, delta):
    if not isinstance(delta, dict) or set(delta) != {'parent_input_digest', 'samples', 'sources', 'sample_reviews'}:
        raise ValueError('补证记录字段不完整')
    if digest(parent) != delta['parent_input_digest']:
        raise ValueError('补证记录与父版本材料不符')
    samples, sources, reviews = (delta[key] for key in ('samples', 'sources', 'sample_reviews'))
    if not isinstance(samples, list) or not samples or not isinstance(sources, dict) or not isinstance(reviews, dict):
        raise ValueError('须提供新增样本、来源及逐样本核验记录')
    result = deepcopy(parent)
    registry = result['user_query']['extras']['source_registry']
    if any(not isinstance(s, dict) or not isinstance(s.get('raw_data_id'), str)
           or not isinstance(s.get('sample_id'), str) for s in samples):
        raise ValueError('补证样本缺少身份')
    if set(sources) != {s['raw_data_id'] for s in samples} - registry.keys():
        raise ValueError('新增来源须对应新增正文，且不可覆盖旧来源')
    if set(reviews) != {s['sample_id'] for s in samples} or not all(isinstance(v, str) and v.strip() for v in reviews.values()):
        raise ValueError('请逐份说明新增材料支持的修订、重复、冲突或排除理由')
    registry.update(sources)
    result['samples'].extend(samples)
    validate_input(result)
    return result


def verify_extension(payload, extension):
    """Recover the previous logical input and check the self-contained append receipt."""
    if not isinstance(extension, dict) or not isinstance(extension.get('samples'), list) or not extension['samples']:
        raise ValueError('补证记录缺少新增正文')
    parent = deepcopy(payload)
    del parent['samples'][-len(extension['samples']):]
    sources = extension.get('sources')
    if not isinstance(sources, dict):
        raise ValueError('补证记录缺少来源索引')
    registry = parent['user_query']['extras']['source_registry']
    for key in sources:
        registry.pop(key, None)
    validate_input(parent)
    if extend_input(parent, extension) != payload:
        raise ValueError('补证记录无法重建生效输入')
