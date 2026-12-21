"""Trace a filed person graph back to an exact local draft or native partial."""
import json
from pathlib import Path

from finmy.dataset import component, output_directory, within
from finmy.search.state import digest
from finmy.person_epg.event.records import json_bytes
from .review_material import extend_input
from .review_intake import intake_directory, member_binding, native_file
from .review_package import IDENTITY, selection_path, version_directory
from .review_record import FIELDS


def _read_record(root, path):
    if within(root, path.relative_to(root)) != path:
        raise ValueError('版本记录路径不能重定向')
    return path.read_bytes()


def archive_origin(catalog, parent_version, parent_binding, draft):
    """Identify the original partial only when the closed native copy contains its pinned artifacts or parent state."""
    tid = parent_binding['build_task_id']
    original = output_directory(catalog['root'], 'builds', component(tid))
    if not (original/'state.json').is_file():
        return None
    before_raw = native_file(original, 'state.json')
    before = json.loads(before_raw)
    if before.get('result_status') != 'partial':
        return None
    draft = Path(draft).resolve()
    after = json.loads(native_file(draft, 'state.json'))
    if (after.get('run_id') != tid or after.get('result_status') != 'draft'
            or after.get('graph_sha256') != parent_binding['graph_sha256']
            or after.get('input_sha256') != parent_binding['input_sha256']
            or digest(native_file(draft, after['output'])) != parent_binding['graph_sha256']
            or digest(native_file(draft, 'input.json')) != parent_binding['input_sha256']
            or digest(native_file(draft, after['visualization']['output'])) != parent_binding['gantt_sha256']
            or before.get('input_sha256') not in (after['input_sha256'], after.get('original_input_sha256'))):
        return None
    row = dict(id=tid, event_id=catalog['event_id'], status='partial',
               body=dict(kind='person_event', artifact_directory=str(original), catalog=catalog))
    binding = member_binding(row)
    if binding['state_sha256'] != digest(before_raw):
        return None
    for revision in after.get('offline_revisions', []):
        if not revision.get('parent_state'):
            continue
        raw = native_file(draft, revision['path'])
        if (digest(raw) == revision['sha256'] and json.loads(raw).get('parent_state_sha256') == binding['state_sha256']
                and digest(native_file(draft, revision['parent_state'])) == binding['state_sha256']):
            break
    else:
        for field, pin in [('output', 'graph_sha256'), ('checks', 'checks_sha256'), ('facts', 'facts_sha256')]:
            path = within(draft, before[field])
            if not path.is_file() or digest(native_file(draft, before[field])) != before[pin]:
                return None
    return dict(parent_version=parent_version, parent_binding=parent_binding, partial_binding=binding)


def archive_origin_path(catalog, version):
    path = version_directory(catalog, version).parent/'build-origins'/(version+'.json')
    root = Path(catalog['root']).resolve()
    if within(root, path.relative_to(root)) != path:
        raise ValueError('原始构建记录路径不能重定向')
    return path


def _matches_partial(catalog, version, binding, local):
    root = Path(catalog['root']).resolve()
    record = archive_origin_path(catalog, version)
    if record.is_file():
        archived = json.loads(_read_record(root, record))
        if archived == dict(parent_version=version, parent_binding=binding, partial_binding=local):
            return True
    base = version_directory(catalog, version).parent
    origin = base/'imports'/(version+'.json')
    if not origin.is_file():
        return False
    source = json.loads(_read_record(root, origin))
    intake = source.get('intake') if isinstance(source, dict) else None
    if (not intake or source['package_version'] != version or source['binding'] != binding
            or intake['member_state_sha256'] != local['state_sha256']):
        return False
    path = intake_directory(root, dict(catalog=catalog, package_version=intake['version']))/'manifest.json'
    raw = _read_record(root, path)
    manifest = json.loads(raw)
    return (digest(raw) == intake['version'] and manifest.get('kind') == 'partial'
            and manifest.get('catalog') == {k: catalog[k] for k in IDENTITY} and manifest.get('binding') == local)


def reviewed_successor(row, review):
    """Follow only the accepted version's hash-bound parents, including PR and independent archive closeouts."""
    catalog = row['body']['catalog']
    local = member_binding(row)
    root = Path(catalog['root']).resolve()
    expected = {k: review[k] for k in FIELDS}
    version = review.get('package_version')
    if not version:
        # Earlier interactive owner decisions only pinned the artifact binding.
        matches = []
        for path in selection_path(catalog).with_suffix('').glob('*/manifest.json'):
            raw = _read_record(root, path)
            manifest = json.loads(raw)
            if digest(raw) == path.parent.name and isinstance(manifest, dict) and manifest.get('binding') == expected:
                matches.append(path.parent.name)
        if len(matches) != 1:
            return False
        version, = matches
    visited = set()
    while version not in visited:
        visited.add(version)
        folder = version_directory(catalog, version)
        raw = _read_record(root, folder/'manifest.json')
        manifest = json.loads(raw)
        if (digest(raw) != version or manifest['binding'] != expected
                or manifest['catalog'] != {k: catalog[k] for k in IDENTITY}
                or expected['build_task_id'] != row['id'] or expected['event_id'] != row['event_id']):
            return False
        if local == expected or ('state_sha256' in local and _matches_partial(catalog, version, expected, local)):
            return True
        pin = manifest['files'].get('revision.json')
        if not pin:
            return False
        raw = _read_record(root, folder/'revision.json')
        revision = json.loads(raw)
        if (digest(raw) != pin or revision['kind'] != 'content_review_revision' or revision['binding'] != expected):
            return False
        if revision['parent_binding']['input_sha256'] != expected['input_sha256']:
            if 'material_extension' not in revision:
                return False
            parent = version_directory(catalog, revision['parent_version'])
            original = _read_record(root, parent/'input.json')
            if digest(original) != revision['parent_binding']['input_sha256']:
                return False
            replayed = extend_input(json.loads(original), revision['material_extension'])
            effective = _read_record(root, folder/'input.json')
            if digest(effective) != expected['input_sha256'] or json_bytes(replayed) != effective:
                return False
        version, expected = revision['parent_version'], revision['parent_binding']
    return False
