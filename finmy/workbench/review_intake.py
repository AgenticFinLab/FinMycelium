"""Portable, versioned native runs for unfinished Person Event graphs."""
import json
from pathlib import Path
import re

from finmy.dataset import within
from finmy.search.state import digest
from finmy.search.summary import directory_lock
from .build_tasks import worker_lock
from .graph_collection import _identity, graph_collection, reviewed_artifacts
from .review_package import IDENTITY, selection_path
from .review_selection import nominate_batch

STOPPED = {'partial', 'paused', 'limit', 'interrupted', 'failed'}
ATTEMPT = r'attempts/[0-9]+'
REVISION = r'revisions/[A-Za-z0-9._-]+'
ARTIFACT = re.compile(rf'(?:{ATTEMPT}|{REVISION})/[A-Za-z0-9._-]+\.(?:json|html)')
CHECKPOINT = re.compile(r'checkpoints/(?:[A-Za-z0-9._-]+-[0-9a-f]{16}|final-repair-plan)\.json')
RECOVERY = re.compile(r'recoveries/[a-z0-9-]+/(?:manifest|state-before|snapshot-before|config-before)\.json')
STEP = re.compile(rf'{ATTEMPT}/steps/CALL-[0-9]+/(?:request|response|error)\.json')
PINNED = {'output': 'graph_sha256', 'facts': 'facts_sha256', 'checks': 'checks_sha256',
          'organization_snapshot': 'organization_snapshot_sha256', 'relation_discovery': 'relation_discovery_sha256',
          'review': 'review_sha256'}


def native_file(root, name):
    path = within(root, name)
    if path != root/name or not path.is_file():
        raise ValueError('运行文件缺失或路径已重定向：' + name)
    return path.read_bytes()


def has_partial_graph(header):
    if header['has_graph']:
        return True
    # A disconnected worker may have saved state before updating SQLite.
    if header['artifact_directory']:
        try:
            state = json.loads((Path(header['artifact_directory'])/'state.json').read_bytes())
            return state.get('result_status') == 'partial' and bool(state.get('output'))
        except (ValueError, OSError):
            pass
    return False


def member_binding(row):
    if row['status'] == 'completed':
        return reviewed_artifacts(row)['binding']
    body = row['body']
    if row['status'] not in STOPPED or body.get('disposition') == 'discarded' or body.get('kind') != 'person_event':
        raise ValueError('请选择已停止且已有图的人物构建')
    root = Path(body['artifact_directory']).resolve()
    raw = native_file(root, 'state.json')
    state = json.loads(raw)
    if (state['run_id'] != row['id'] or state['result_status'] != 'partial' or not state.get('output')
            or state['execution_status'] in {'running', 'ready'} and row['status'] not in {'interrupted', 'failed'}):
        raise ValueError('当前任务尚无可交接的稳定 partial 图')
    artifacts = {}
    for field in ('output', 'checks', 'facts'):
        name = state[field]
        if not ARTIFACT.fullmatch(name or ''):
            raise ValueError('原生产物路径无效')
        data = native_file(root, name)
        if digest(data) != state[PINNED[field]]:
            raise ValueError('原生图、检查或事实与状态记录不符')
        if field != 'facts':
            artifacts[field] = json.loads(data)
    _identity(body['catalog'], artifacts['output'])
    checks = artifacts['checks']
    if (checks['run_id'] != row['id'] or checks['result_status'] != 'partial'
            or digest(native_file(root, 'input.json')) != state['input_sha256']
            or any(checks[k] != state[k] for k in ('graph_sha256', 'input_sha256'))):
        raise ValueError('检查、图和冻结输入不属于同一次运行')
    return dict(event_id=row['event_id'], build_task_id=row['id'], state_sha256=digest(raw),
                graph_sha256=state['graph_sha256'], input_sha256=state['input_sha256'])


def intake_directory(root, item):
    version = item['package_version']
    if not re.fullmatch(r'[0-9a-f]{64}', version):
        raise ValueError('交接版本无效')
    return selection_path(dict(item['catalog'], root=str(root))).with_suffix('')/'intake'/version


def native_snapshot(row, catalog, binding):
    root = Path(row['body']['artifact_directory']).resolve()
    if (row['event_id'] != catalog['event_id'] or member_binding(row) != binding or graph_collection(catalog)
            or any(row['body']['catalog'].get(k) != catalog.get(k) for k in (*IDENTITY, 'root'))):
        raise ValueError('运行或事件已变化，请重新核对')
    files = {n: native_file(root, n) for n in ('state.json', 'config.json', 'input.json', 'provenance.json')}
    state = json.loads(files['state.json'])
    if json.loads(files['config.json']) != state['config'] or digest(files['provenance.json']) != state['provenance_sha256']:
        raise ValueError('原生配置或来源记录与状态不符')

    def pinned(name, sha):
        raw = native_file(root, name)
        if digest(raw) != sha:
            raise ValueError('运行回执校验失败：' + name)
        files[name] = raw

    for key, sha in PINNED.items():
        if state.get(key):
            if not ARTIFACT.fullmatch(state[key]):
                raise ValueError('运行产物路径无效')
            pinned(state[key], state[sha])
    vis = state.get('visualization') or {}
    if vis.get('status') == 'completed':
        if not ARTIFACT.fullmatch(vis['output']):
            raise ValueError('Gantt 路径无效')
        pinned(vis['output'], vis['html_sha256'])
    for key, sha in state.get('supplement', {}).get('files', {}).items():
        if not re.fullmatch('[a-z0-9-]+', key):
            raise ValueError('补搜回执名称无效')
        pinned('supplement/'+key+'.json', sha)

    # Preserve the cumulative budget of an interrupted public supplement. Raw web downloads
    # remain outside Git; the ledger identifies each source version needed for exact recovery.
    search_ledger = 'supplement/public-search/runs/initial/run.json'
    if 'decision' not in state.get('supplement', {}).get('files', {}) and (root/search_ledger).is_file():
        files[search_ledger] = native_file(root, search_ledger)

    # Native checkpoints hold accepted structured outputs; adoption receipts identify rejected candidates.
    for path in (root/'checkpoints').glob('*.json'):
        name = path.relative_to(root).as_posix()
        if CHECKPOINT.fullmatch(name):
            files[name] = native_file(root, name)
    for pattern in ('attempts/[0-9]*/*adoption.json', 'revisions/*/revision.json', 'revisions/*/parent-state.json',
                    'revisions/*/state.json', 'attempts/[0-9]*/facts.json', 'attempts/[0-9]*/epg.json',
                    'attempts/[0-9]*/checks.json', 'revisions/*/facts.json', 'revisions/*/epg.json', 'revisions/*/checks.json'):
        for path in root.glob(pattern):
            name = path.relative_to(root).as_posix()
            if ARTIFACT.fullmatch(name):
                files[name] = native_file(root, name)
    pending = {t['task_id'] for t in json.loads(files[state['checks']]).get('unresolved_tasks', [])}
    calls = {c['call_id'] for c in state['calls'] if c['status'] != 'accepted' or c['task_id'] in pending}
    for path in root.glob('attempts/[0-9]*/steps/CALL-*/response.json'):
        name = path.relative_to(root).as_posix()
        if path.parent.name in calls and STEP.fullmatch(name):
            files[name] = native_file(root, name)

    # Older compatible migrations verify every dependency pinned by their recovery ledger.
    recovery = state.get('compatible_recovery')
    if recovery:
        name = recovery['record']
        if not RECOVERY.fullmatch(name):
            raise ValueError('恢复回执路径无效')
        pinned(name, recovery['sha256'])
        for dep, sha in json.loads(files[name])['files'].items():
            if dep not in files and not any(rule.fullmatch(dep) for rule in (CHECKPOINT, RECOVERY, ARTIFACT, STEP)):
                raise ValueError('无法安全交接恢复依赖：' + dep)
            pinned(dep, sha)

    commit = (row['body'].get('code') or {}).get('commit')
    unavailable = sorted({c['task_id'] for c in state['calls'] if c.get('status') == 'accepted'
                         and 'checkpoints/' + c['task_id'] + '-' + c['dependency'][:16] + '.json' not in files})
    identity = {k: catalog[k] for k in IDENTITY}
    manifest = dict(format_version=1, kind='partial', catalog=identity, binding=binding,
                    builder_commit=commit, missing_checkpoint_tasks=unavailable,
                    files={name: digest(content) for name, content in files.items()})
    raw = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode()
    return dict(kind='partial', catalog=identity, binding=binding, package_version=digest(raw),
                material_sha256=row['body'].get('input_hash') or digest(json.loads(files['input.json'])),
                files={'manifest.json': raw, **{'run/'+n: data for n, data in files.items()}})


def closeout_lineage(intake, draft):
    """Bind an archive import to the actual member snapshot, retaining native revision receipts."""
    intake, draft = Path(intake).resolve(), Path(draft).resolve()
    manifest_raw = native_file(intake, 'manifest.json')
    manifest = json.loads(manifest_raw)
    if digest(manifest_raw) != intake.name or manifest.get('kind') != 'partial' or manifest.get('format_version') != 1:
        raise ValueError('请选择成员 PR 中按版本保存的 partial 交接目录')
    original_raw = native_file(intake/'run', 'state.json')
    original = json.loads(original_raw)
    after_raw = native_file(draft, 'state.json')
    after = json.loads(after_raw)
    binding = manifest['binding']
    if (digest(original_raw) != binding['state_sha256'] or original['result_status'] != 'partial'
            or after['result_status'] != 'draft' or after['run_id'] != original['run_id']
            or binding['build_task_id'] != original['run_id'] or binding['input_sha256'] != original['input_sha256']
            or original['input_sha256'] not in (after['input_sha256'], after.get('original_input_sha256'))):
        raise ValueError('收尾后的原生草稿与成员交接版本不符')
    for field in ('output', 'checks', 'facts'):
        name = original[field]
        if not ARTIFACT.fullmatch(name) or digest(native_file(draft, name)) != original[PINNED[field]]:
            raise ValueError('收尾副本未保留成员原始产物：'+name)
    receipts = []
    previous = {r['sha256'] for r in original.get('offline_revisions', [])}
    for revision in after.get('offline_revisions', []):
        if revision['sha256'] in previous:
            continue
        name = revision['path']
        if not ARTIFACT.fullmatch(name) or not name.endswith('/revision.json'):
            raise ValueError('原生修订回执路径无效')
        raw = native_file(draft, name)
        if digest(raw) != revision['sha256']:
            raise ValueError('原生修订回执已变化')
        receipts.append(json.loads(raw))
    return dict(version=intake.name, member_state_sha256=binding['state_sha256'],
                draft_state_sha256=digest(after_raw), member_attempts=original['attempts'],
                draft_attempts=after['attempts'], offline_revisions=receipts)


def member_batch(controller, choices):
    if not choices or len({selection_path(c) for c, _, _ in choices}) != len(choices):
        raise ValueError('每个事件请选择一个构建版本')
    partials, drafts = [], []
    for catalog, binding, expected in choices:
        if 'state_sha256' not in binding:
            drafts.append((catalog, binding, expected))
            continue
        with worker_lock(controller.root, binding['build_task_id'], blocking=False):
            row = controller.inspect(binding['build_task_id'])
            with directory_lock(Path(row['body']['artifact_directory'])):
                partials.append(native_snapshot(row, catalog, binding))
    return partials + (nominate_batch(controller, drafts) if drafts else [])
