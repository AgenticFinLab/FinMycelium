"""The bound review form, the Codex recommendation and the owner's separate decision."""
from datetime import datetime, timezone
from pathlib import Path
import re

import yaml

from finmy.search.state import digest
from .store import identifier


FIELDS = ('event_id', 'build_task_id', 'graph_sha256', 'input_sha256', 'gantt_sha256')
# Wheels install the Skill asset as workbench package data. A checkout uses the Skill directory directly.
TEMPLATE = Path(__file__).with_name('review_assets') / 'review-template.md'
if not TEMPLATE.is_file():
    TEMPLATE = Path(__file__).resolve().parents[2] / 'skills/review-person-epg/assets/review-template.md'
_LEGACY_BODY = (
    '\n# Content and evidence review\n\n'
    'Review subject attribution, actions, time and phases, relationships, and supporting evidence.\n'
    'Record findings, remaining uncertainties and the acceptance conclusion here.\n'
)


def review_parts(raw):
    text = raw.decode('utf-8-sig') if isinstance(raw, bytes) else raw
    match = re.fullmatch(r'---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n(.*)', text, re.S)
    if not match:
        raise ValueError('review.md 需要模板中的 YAML 元信息及审核正文')
    header, body = match.groups()
    try:
        node = yaml.compose(header)
        if not isinstance(node, yaml.MappingNode):
            raise ValueError()
        keys = [key.value for key, _ in node.value]
        if len(keys) != len(set(keys)):
            raise ValueError()
        meta = yaml.load(header, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, TypeError, ValueError) as exc:
        raise ValueError('审核元信息格式无效或字段重复') from exc
    return meta, body


def _render(meta, body):
    return '---\n' + yaml.safe_dump(meta, sort_keys=False) + '---\n' + body


def template_for_binding(binding, *, format_version=2):
    if format_version == 1:
        meta = dict({key: binding[key] for key in FIELDS}, decision='pending', reviewer='', reviewed_at='')
        return _render(meta, _LEGACY_BODY)
    if format_version != 2:
        raise ValueError('未知的审核模板版本')
    meta, body = review_parts(TEMPLATE.read_text(encoding='utf-8'))
    meta.update({key: binding[key] for key in FIELDS})
    return _render(meta, body)


def parse_review(raw):
    meta, body = review_parts(raw)
    if not all(isinstance(meta.get(k), str) and meta[k].strip() for k in (*FIELDS, 'reviewer', 'reviewed_at', 'decision')):
        raise ValueError('请填写审核人、时间、结论及完整版本绑定')
    if not all(re.fullmatch(r'[a-f0-9]{64}', meta[k]) for k in ('graph_sha256', 'input_sha256', 'gantt_sha256')):
        raise ValueError('审核哈希无效')
    if not body.strip():
        raise ValueError('请保留内容与证据审核结论，不能只提供元信息')
    return meta


def check_recommendation(raw, binding):
    meta = parse_review(raw)
    different = [key for key in FIELDS if meta[key] != binding[key]]
    if different:
        raise ValueError('审核建议对应另一版本，以下绑定不符：' + ', '.join(different))
    if meta['decision'] != 'pending' or meta.get('recommendation') not in ('accept', 'needs_revision'):
        raise ValueError('请保留 decision: pending，并填写收录或退修建议')
    if any(meta.get(key) for key in ('decided_by', 'decided_at', 'executed_by', 'authorization', 'collection_id')):
        raise ValueError('正式决定由负责人确认后填写')
    try:
        reviewed_at = datetime.fromisoformat(meta['reviewed_at'])
    except ValueError:
        reviewed_at = None
    if reviewed_at is None or reviewed_at.utcoffset() is None:
        raise ValueError('审核时间需要使用带时区的 ISO 8601 日期和时间')
    _, body = review_parts(raw)
    _, form = review_parts(TEMPLATE.read_text(encoding='utf-8'))
    sections = re.split(r'^## ([^\r\n]+)\r?$', re.sub(r'<!--.*?-->', '', body, flags=re.S), flags=re.M)
    for heading in re.findall(r'^## (.+)$', form, re.M):
        content = [value for title, value in zip(sections[1::2], sections[2::2]) if title == heading]
        if len(content) != 1 or not content[0].strip():
            raise ValueError('审核建议缺少已填写的章节：' + heading)
    return meta


def decision_record(raw, *, selected=None):
    meta = parse_review(raw)
    if meta.get('executed_by') == 'supervisor-codex' and meta.get('recommendation') not in ('accept', 'needs_revision'):
        raise ValueError('主管代办须保留对应版本的审核建议')
    if meta['decision'] != 'pending' and meta.get('recommendation') in ('accept', 'needs_revision'):
        if 'executed_by' in meta:
            if (meta['executed_by'] != 'supervisor-codex' or not meta.get('decided_by', '').strip()
                    or not meta.get('authorization', '').strip() or not meta.get('decided_at')
                    or not all(re.fullmatch('[a-f0-9]{64}', meta.get(k, ''))
                               for k in ('package_version', 'recommendation_sha256'))):
                raise ValueError('主管代办须记录负责人的决定、执行人、授权依据及所选版本')
            if meta['decision'] == 'accepted' and not re.fullmatch('COLL-[a-f0-9]{12}', meta.get('collection_id', '')):
                raise ValueError('主管收录须绑定可回读的收录回执')
            if selected is not None and any(meta[k] != selected.get(k) for k in ('package_version', 'recommendation_sha256')):
                raise ValueError('主管决定与当前送审版本或建议不符')
        elif meta.get('decided_by') != 'workbench-owner' or not meta.get('decided_at'):
            raise ValueError('有 Codex 建议的正式决定需要负责人确认')
    return meta


def owner_decision(raw, binding, decision, *, owner=None, authorization=None, version=None):
    """Produce the official copy only when the owner chooses an outcome."""
    if decision not in ('accepted', 'needs_revision'):
        raise ValueError('请由负责人选择正式收录或退修')
    meta = check_recommendation(raw, binding)
    _, body = review_parts(raw)
    meta.update(decision=decision, decided_by='workbench-owner',
                decided_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
    if any(value is not None for value in (owner, authorization, version)):
        if not all(isinstance(value, str) and value.strip() for value in (owner, authorization, version)):
            raise ValueError('请提供负责人、授权依据及待审版本')
        meta.update(decided_by=owner.strip(), executed_by='supervisor-codex', authorization=authorization.strip(),
                    package_version=version, recommendation_sha256=digest(raw))
        if decision == 'accepted':
            meta['collection_id'] = identifier('COLL-')
    result = _render(meta, body).encode('utf-8')
    decision_record(result)
    return result
