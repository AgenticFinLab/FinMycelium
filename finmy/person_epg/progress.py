"""Read-only next-step guidance. Never grants permission or changes draft status."""
import json
from pathlib import Path

from finmy.dataset import within
from .event.consolidation_review import grouped_receipts
from .event.records import index_records, sha256


def pinned(directory, state, field, digest):
    raw = within(directory, state[field]).read_bytes()
    if sha256(raw) != state[digest]:
        raise ValueError('运行记录的校验值已变化 · ' + field)
    return json.loads(raw)


def inspect_progress(directory, state=None, *, detail=False):
    root = Path(directory)
    if state is None:
        state = json.loads((root / 'state.json').read_bytes())
    calls = state.get('calls', [])
    latest = calls[-1].get('task_id', '') if calls else ''
    previous = next((c.get('task_id') for c in reversed(calls) if c.get('status') == 'accepted'), None)
    info = dict(run_id=state.get('run_id'), execution=state.get('execution_status'),
                result=state.get('result_status'), calls=len(calls), limit=state.get('config', {}).get('max_calls'),
                last_task=latest, last_response=previous, progress=state.get('consolidation_progress'),
                pre_organization=state.get('consolidation_review', {}).get('status'),
                groups=[], unresolved_rows=0, corrections=0, effective_corrections=0)
    def route(code, label):
        return dict(info, next_step=code, guidance=label)
    if info['execution'] in ('running', 'ready'):
        return route('wait', '等待运行停止并保存检查点')
    if not state.get('checks'):
        return route('resume', '尚无检查结果，先检查执行中断原因和原检查点')
    checks = pinned(root, state, 'checks', 'checks_sha256')
    if (checks.get('run_id') != state.get('run_id') or checks.get('input_sha256') != state.get('input_sha256')
            or checks.get('graph_sha256') != state.get('graph_sha256')):
        raise ValueError('检查与运行版本不一致')
    tasks = checks.get('unresolved_tasks', [])
    groups = grouped_receipts(tasks)
    info.update(unresolved_rows=len(tasks), groups=groups)
    indexes = index_records(pinned(root, state, 'facts', 'facts_sha256')) if detail and groups else {}
    # A legacy intake can lack per-step receipts. Leave unknown counts explicit.
    adoption = within(root, state['checks']).with_name('adoption.json')
    if adoption.is_file() and not adoption.is_symlink():
        receipts = json.loads(adoption.read_bytes())
        corrected = [t for t in receipts if t.get('role') == 'consolidation' and '.correct.' in t['task_id']]
        info.update(corrections=len(corrected),
                    effective_corrections=sum(bool(t['report'].get('accepted_items')) for t in corrected))
        for group in groups:
            group['accepted'] = [i for t in receipts if t['task_id'].split('.correct.')[0] == group['group']
                                 for i in t['report'].get('accepted_items', [])]
    else:
        info.update(corrections=None, effective_corrections=None)
    if indexes:
        for group in groups:
            evidence = set()
            for ref in group['refs']:
                if not all(isinstance(ref.get(k), str) for k in ('collection', 'object_id')):
                    continue
                item = indexes.get(ref.get('collection'), {}).get(ref.get('object_id'), {})
                evidence.update(eid for s in item.get('support', []) for eid in s['evidence_ids'])
            group['locations'] = [{k: indexes['evidence'][eid].get(k)
                                   for k in ('evidence_id', 'sample_id', 'start', 'end', 'location_status')}
                                  for eid in sorted(evidence) if eid in indexes['evidence']]
    coverage = state.get('coverage', [])
    if not coverage or any(b.get('body_status', b.get('status')) != 'processed' for b in coverage):
        return route('resume', '尚有正文区间未处理，检查抽取回执并从原任务续建')
    if not state.get('output'):
        return route('evidence', '核对人物行动原文和抽取结果，必要时另建补证后继')
    graph = pinned(root, state, 'output', 'graph_sha256')
    if not graph.get('actions') or not graph.get('phases') or not graph.get('stages'):
        return route('resume', '缺少完整的组织结果，核对最近的原生检查点并续建')
    if state.get('relation_discovery'):
        discovery = pinned(root, state, 'relation_discovery', 'relation_discovery_sha256')
        missing = set(a['action_id'] for a in graph['actions']) - set(discovery['completed_action_ids'])
        if missing or discovery['incomplete_action_ids']:
            return route('resume', '关系发现尚未覆盖全部行动，按受影响的关系批次续建')
    elif info['result'] != 'draft':
        return route('inspect', '缺少关系发现回执，先核实旧版本的工作覆盖')
    if info['execution'] != 'finished' and not latest.startswith(('repair.', 'revised.repair.')):
        return route('resume', '核对失败步骤和未完成范围，保留检查点与累计用量')
    if info['result'] == 'draft' and not tasks and not checks['summary']['errors']:
        return route('review', '提交同版草稿，进行内容和证据审核')
    if any(i['code'] == 'SUPPORT_UNLOCATED' for t in tasks for r in t['report']['rejected']
           for i in r.get('issues', [])):
        return route('evidence', '先定位原文，无法支持核心事实时按同一范围追加补证')
    return route('closeout', '核对未决事项，在副本中离线收尾并复演，成稿后再做内容审核')
