"""Version-bound recovery before Builder adoption. No transport is started here."""
from copy import deepcopy
from dataclasses import replace
import json
import re
import tempfile
import uuid

from .control import task_lock, task_path
from .handoff import assemble_sources
from .receipt import cumulative_usage, make_receipt, parent_chain
from .review import record_checks
from .sources import SourceStore
from .state import LimitReached, SearchState, digest, now


def binding(tid, data):
    """A preview pins the task, actual handoff, and amount spent, even when no samples fit."""
    return dict(task=tid, revision=data.get('handoff_revision'), status=data['status'],
                scope_sha256=digest(data['task']['research_scope']), task_sha256=digest(data['task']),
                input_sha256=digest(data['builder_input']), selection_sha256=digest(data['selection']),
                complete_sha256=digest(data['complete_material']), usage=deepcopy(data['usage']),
                config_sha256=digest(data['config']),
                evidence_sha256=digest({key:data.get(key) for key in
                    ('sources','scope_contract','priority_passages','fact_checks','read_sources','cache')}))


def verify_parent(root, tid, data, expected):
    parent = binding(tid, data)
    if (not expected or digest(parent) != expected or data.get('build_disposition') == 'excluded'
            or data['status'] not in {'finished', 'insufficient', 'failed', 'limit'}):
        raise ValueError('需要当前已停止检索的原始交接指纹，请重新检查 materials')
    if (parent['task_sha256'] != data['input_sha256']
            or parent['scope_sha256'] != data['task']['scope_confirmation']['scope_sha256']):
        raise ValueError('原检索范围或任务指纹已变化')
    revision = parent['revision']
    if revision:
        if not revision.isalnum():
            raise ValueError('无效交接版本')
        frozen = task_path(root, tid)/'runs/initial/handoffs'/revision
        for key in ('builder_input', 'selection', 'complete_material'):
            file = frozen/(key+'.json')
            if file.is_file() or data[key] is not None:
                if not file.is_file() or json.loads(file.read_bytes()) != data[key]:
                    raise ValueError('原交接版本与当前材料不一致')
    elif data['selection'] is not None or data['builder_input'] is not None:
        raise ValueError('交接版本缺失')
    return parent


def _reuse(child, previous):
    """Only immutable source files share storage. All mutable ledgers are independent."""
    store = SourceStore(previous)
    for sid, row in previous.data['sources'].items():
        for version in row.get('versions', []):
            if not re.fullmatch('[a-f0-9]{24}', sid) or not re.fullmatch('[a-f0-9]{64}', version):
                raise ValueError('来源标识或版本不合法')
            path = previous.root/'sources'/sid/version
            if any((path/key).resolve() != (path/key).absolute() for key in ('parsed.json','raw')):
                raise ValueError('原文目录不能重定向')
            store.document(sid, version)
            dest = child.root/'sources'/sid/version
            dest.mkdir(parents=True)
            for key in ('raw','parsed.json'):
                (dest/key).hardlink_to(path/key)
    for key in ('sources','read_sources','cache','priority_passages','fact_checks'):
        if key in previous.data:
            child.data[key] = deepcopy(previous.data[key])
    # A legacy parent may have no core questions. Keep its ledger and add missing questions.
    from .scope import initialize
    initialize(child)
    child.save()


def _recheck(child, parent, review):
    """A reviewer must independently supply a verbatim passage for each required judgment."""
    requirements = child.data['scope_contract']['requirements']
    if (not isinstance(review, dict) or review.get('parent_sha256') != digest(parent)
            or not isinstance(review.get('assessments'), dict)):
        raise ValueError('补核清单必须绑定本次父版本指纹')
    required = {r['requirement_id']:r['question'] for r in requirements if r['required']}
    if required.keys() != review['assessments'].keys():
        raise ValueError('请分别核对每个核心问题')
    checks = []
    for key, question in required.items():
        item = review['assessments'][key]
        if (not isinstance(item, dict) or not isinstance(item.get('detail'), str) or not item['detail'].strip()
                or not isinstance(item.get('evidence'), list) or not item['evidence']):
            raise ValueError('每项核心判断需要说明和可定位的引证')
        refs = []
        for ref in item['evidence']:
            if not isinstance(ref,dict) or set(ref) != {'source_id','version','block','start','end','quote'}:
                raise ValueError('请提供完整的来源版本、块、起止位置与原文')
            sid, ver = ref['source_id'], ref['version']
            src = child.data['sources'].get(sid)
            if not src or not ver or ver != src.get('version'):
                raise ValueError('补核来源版本不一致')
            doc = SourceStore(child).document(sid, ver)
            b, a, z = (ref[k] for k in ('block','start','end'))
            if (not all(type(i) is int for i in (b,a,z)) or not 0 <= b < len(doc['blocks'])
                    or not 0 <= a < z <= len(doc['blocks'][b]['text'])
                    or ref['quote'] != doc['blocks'][b]['text'][a:z] or not ref['quote'].strip()):
                raise ValueError('补核引文与缓存原文不一致')
            try:
                child.reading(sid)
            except LimitReached as exc:
                raise ValueError('补核超过原阅读来源上限，请先核对已读来源') from exc
            src.setdefault('read_ranges', []).append(dict(version=ver,block=b,start=a,end=z))
            refs.append({k:v for k,v in ref.items() if k != 'quote'})
        checks.append(dict(question=question, status='supported', evidence=refs, detail=item['detail'],
                           source_ids=list(dict.fromkeys(r['source_id'] for r in refs))))
    # Do not let a renamed older assessment silently override its reviewed replacement.
    child.data['fact_checks'] = [c for c in child.data['fact_checks']
        if not set(required.values()).intersection([c['question'], *c.get('replaces', [])])]
    record_checks(child, checks, mark_support=True)
    if child.data['evidence_feedback']['fact_checks']['rejected']:
        raise ValueError('补核引证未通过原文检查')
    ids = list(dict.fromkeys(s for c in checks for s in c['source_ids']))
    ids.extend(sid for sid, row in child.data['sources'].items() if sid not in ids and
               any(r['version'] == row.get('version') for r in row.get('read_ranges', [])))
    payload = assemble_sources(child, ids, reason='supported', gaps=review.get('gaps', []))
    selection = json.loads((child.run_dir/'selection.json').read_bytes())
    if not make_receipt(child, selection, payload):
        raise ValueError('缺少可核验的补核交接')
    child.data.update(status='finished', stop_reason=selection['reason'], completed_at=now())
    child.save()


def successor(controller, tid, expected, task, config, *, note, review=None, changed_scope=False,
              model_ceiling=None, search_ceiling=None):
    """Stage a complete child under the task lock. Failure leaves no half-created task."""
    if not note.strip():
        raise ValueError('需要说明补核依据或本次定向补搜的缺口')
    root = controller.root
    with task_lock(root, tid):
        data = controller.inspect(tid)
        parent = verify_parent(root, tid, data, expected)
        for other in controller.tasks():
            if other != tid:
                run = json.loads((root/other/'runs/initial/run.json').read_bytes())
                prev = run['task'].get('supersedes_search') or {}
                if prev.get('task') == tid and run.get('build_disposition') != 'excluded':
                    raise ValueError('已有后继，请检查 ' + other)
        ancestors = parent_chain(data['task'])
        if any('usage' not in link for link in ancestors):
            raise ValueError('旧版父任务缺少用量，请先核对累计额度')
        task.update(supersedes_search=parent, search_ancestors=ancestors,
                    recovery=dict(kind='recheck' if review is not None else 'supplement',
                                  note=note.strip(), scope_changed=changed_scope))
        if not changed_scope and data['task'].get('core_questions'):
            task['core_questions'] = data['task']['core_questions']
        previous = SearchState(root, tid)
        if not changed_scope and data['mode'] == 'agent':
            # An unrelated workstation preference change cannot change the provider list,
            # selected embedding service or limits of a same-scope follow-up.
            config = previous.config
        limits = data['task'].get('lineage_limits') or dict(model=previous.config.max_model_calls,
                                                              search=previous.config.max_search_requests)
        spent = cumulative_usage(data['usage'], ancestors)
        limits = dict(model=limits['model'] if model_ceiling is None else model_ceiling,
                      search=limits['search'] if search_ceiling is None else search_ceiling)
        task['lineage_limits'] = limits
        if review is None:
            remaining = {k:limits[k] - spent[k] for k in ('model','search')}
            if min(remaining.values()) <= 0:
                raise ValueError('剩余额度不足，如已获准请显式提高累计上限')
            config = replace(config, max_model_calls=remaining['model'], max_search_requests=remaining['search'])
            task['query_text'] += '\n\nTargeted follow-up within the confirmed scope. Verify this gap: ' + note.strip()
        else:
            if changed_scope:
                raise ValueError('离线补核须沿用原范围')
            gaps = review.get('gaps') if isinstance(review,dict) else None
            if not isinstance(gaps, list) or not all(isinstance(g,str) and g.strip() for g in gaps):
                raise ValueError('补核缺口必须逐条列出')
            task['recovery']['review_sha256'] = digest(review)
            config = replace(config, max_read_sources=previous.config.max_read_sources,
                             max_builder_material_chars=previous.config.max_builder_material_chars)
        child_id = uuid.uuid4().hex
        with tempfile.TemporaryDirectory(dir=root) as temp:
            child = SearchState(temp, child_id, task=task, config=replace(config, allow_network=False))
            if not changed_scope:
                _reuse(child, previous)
            if review is not None:
                _recheck(child, parent, review)
            child.trace(dict(action='supervised_recovery', parent=parent, kind=task['recovery']['kind']))
            child.root.rename(root/child_id)
    if review is not None:
        controller.save_summary(child_id)
    else:
        controller._sync_records(child_id)
    return child_id
