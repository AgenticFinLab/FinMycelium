"""One explicitly selected person Event draft per event in the shared dataset."""
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path

from finmy.dataset import catalog_event_directory, dataset_root, within
from finmy.search.state import digest, now
from finmy.search.summary import atomic_text, directory_lock
from .graph_collection import FIELDS, _registry_text, graph_collection, parse_review, registry, reviewed_artifacts
from .records import pick, save
from .review_package import selection_path as _path, make_package, store_package, version_directory
from .review_record import decision_record

IDENTITY = ('person_id', 'storyline_id', 'event_id')


def _validate(item, catalog):
    if (not isinstance(item, dict) or not isinstance(item.get('catalog'), dict)
            or any(item['catalog'].get(k) != catalog.get(k) for k in (*IDENTITY, 'kind', 'event_dir'))
            or not isinstance(item.get('binding'), dict) or not all(item['binding'].get(k) for k in FIELDS)
            or item['binding']['event_id'] != catalog['event_id']
            or not isinstance(item.get('selected_at'), str) or not isinstance(item.get('material_sha256'), str)):
        raise ValueError('送审记录与事件或构建版本不符')
    return item


def selected_review(catalog):
    path = _path(catalog)
    if not path.exists():
        return None
    return _validate(json.loads(path.read_text(encoding='utf-8')), catalog)


def review_queue(root):
    """Shared pointers can be listed without a local search or build database."""
    base = Path(root).resolve()
    folder = within(base, 'workbench/review')
    if folder != base/'workbench/review':
        raise ValueError('送审目录不能重定向')
    items, errors = [], []
    for path in sorted(folder.glob('*/*/*.json')):
        try:
            if within(base, path.relative_to(base)) != path:
                raise ValueError('送审记录路径不能重定向')
            item = json.loads(path.read_text(encoding='utf-8'))
            catalog = {**item['catalog'], 'root': str(base)}
            if _path(catalog) != path or catalog.get('kind') != 'person_event':
                raise ValueError('送审记录与目录不符')
            _validate(item, catalog)
            if not graph_collection(catalog):
                items.append(item)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            errors.append(f'{path.relative_to(base)} · {exc}')
    return sorted(items, key=lambda item: item['selected_at'], reverse=True), errors


def select_for_review(controller, catalog, binding, *, expected_selection):
    return nominate_batch(controller, [(catalog, binding, expected_selection)])[0]


def nominate_batch(controller, choices):
    """Validate all rows before changing any event's current selection."""
    from .build_tasks import worker_lock
    if not choices or len({_path(catalog) for catalog, _, _ in choices}) != len(choices):
        raise ValueError('每个事件请选择一个构建版本')
    root = Path(dataset_root(controller.store.root)).resolve()
    rows = {}
    changes = []
    with ExitStack() as locks:
        for task_id in sorted({binding['build_task_id'] for _, binding, _ in choices}):
            locks.enter_context(worker_lock(controller.root, task_id, blocking=False))
            rows[task_id] = controller.inspect(task_id)
        for directory in sorted({Path(r['body']['artifact_directory']) for r in rows.values()}):
            locks.enter_context(directory_lock(directory))
        for parent in sorted({registry(c)[0].parent for c, _, _ in choices}):
            locks.enter_context(directory_lock(parent))
        for catalog, binding, expected in choices:
            row = rows[binding['build_task_id']]
            source = row['body']['catalog']
            if (row['event_id'] != catalog['event_id'] or Path(catalog['root']).resolve() != root
                    or catalog_event_directory(source) != catalog_event_directory(catalog)
                    or any(source.get(k) != catalog.get(k) for k in IDENTITY)):
                raise ValueError('草稿不属于本次选择的人物 event')
            artifacts = reviewed_artifacts(row)
            if artifacts['binding'] != binding:
                raise ValueError('草稿已变化，请重新查看该版本')
            if graph_collection(catalog):
                raise ValueError('本事件已有正式成果')
            previous = selected_review(catalog)
            item = dict(catalog=pick(source, ('kind', *IDENTITY, 'event_dir', 'person_name', 'storyline_name', 'event_name')),
                        binding=binding, material_sha256=row['body']['input_hash'], selected_at=now(),
                        handoff_revision=row['body'].get('provenance', {}).get('handoff_revision'))
            version, files = make_package(catalog, item, artifacts)
            if _path(catalog).with_suffix('').is_dir() and not version_directory(catalog, version).exists():
                # A template upgrade must preserve the identity of an earlier submission or return.
                legacy_version, legacy_files = make_package(catalog, item, artifacts, format_version=1)
                if version_directory(catalog, legacy_version).exists():
                    version, files = legacy_version, legacy_files
            item['package_version'] = version
            if decision_path(catalog, version).exists():
                raise ValueError('这一版本已退回修订，请选择修订后的版本')
            if previous and previous.get('package_version') == version:
                item = previous
            elif digest(previous) != expected:
                raise ValueError('送审选择已变化，请刷新后再选择')
            changes.append((catalog, previous, item, files))
        with ExitStack() as undo:
            for catalog, previous, item, files in changes:
                locks.enter_context(store_package(catalog, item['package_version'], files))
                if previous == item:
                    continue
                path = _path(catalog)
                path.parent.mkdir(parents=True, exist_ok=True)
                if previous is None:
                    undo.callback(path.unlink, missing_ok=True)
                else:
                    undo.callback(atomic_text, path, path.read_text(encoding='utf-8'))
                save(path.parent, path.name, item)
            result = [selected_review(c) for c, _, _, _ in changes]
            undo.pop_all()
        return result


def decision_path(catalog, version):
    folder = version_directory(catalog, version)
    path = folder.parent / 'decisions' / (version + '.md')
    root = Path(catalog['root']).resolve()
    if within(root, path.relative_to(root)) != path:
        raise ValueError('审核结论目录不能重定向')
    return path


def revision_feedback(catalog):
    root = Path(catalog['root']).resolve()
    folder = _path(catalog).with_suffix('') / 'decisions'
    if within(root, folder.relative_to(root)) != folder:
        raise ValueError('退修意见目录不能重定向')
    records = []
    for path in folder.glob('*.md'):
        if path != decision_path(catalog, path.stem):
            raise ValueError('退修意见路径无效')
        raw = path.read_bytes()
        meta = parse_review(raw)
        manifest = version_directory(catalog, path.stem)/'manifest.json'
        if manifest.is_symlink():
            raise ValueError('退修意见对应的清单不能重定向')
        raw_manifest = manifest.read_bytes()
        if digest(raw_manifest) != path.stem:
            raise ValueError('退修意见对应的送审版本已变化')
        record = json.loads(raw_manifest)
        if (meta['decision'] != 'needs_revision' or any(meta[k] != record['binding'][k] for k in FIELDS)
                or any(record['catalog'][k] != catalog[k] for k in IDENTITY)):
            raise ValueError('退修意见与送审版本不一致')
        records.append((meta, raw))
    return sorted(records, key=lambda pair: pair[0]['reviewed_at'], reverse=True)


def return_for_revision(catalog, item, review_bytes, *, confirmed=False):
    from .review_package import read_package
    if not confirmed:
        raise ValueError('请确认退回修订')
    meta = decision_record(review_bytes, selected=item)
    if meta['decision'] != 'needs_revision' or any(meta[k] != v for k, v in item['binding'].items()):
        raise ValueError('退修意见须绑定当前版本，并填写 decision: needs_revision')
    read_package(catalog, item)
    table = registry(catalog)[0]
    with directory_lock(table.parent):
        if selected_review(catalog) != item or graph_collection(catalog):
            raise ValueError('当前送审版本已变化，请刷新队列')
        path, original, fields, rows, entry = registry(catalog)
        if entry['status'] == 'accepted' or any(entry[k] for k in ('epg_path', 'gantt_path', 'review_path')):
            raise ValueError('事件已经登记正式成果')
        feedback = decision_path(catalog, item['package_version'])
        if feedback.exists():
            raise ValueError('该版本已有退修意见')
        feedback.parent.mkdir(parents=True, exist_ok=True)
        entry['status'] = 'needs_revision'
        with retire_selection(catalog), ExitStack() as undo:
            undo.callback(feedback.unlink, missing_ok=True)
            atomic_text(feedback, review_bytes.decode('utf-8-sig'))
            undo.callback(path.write_bytes, original)
            atomic_text(path, _registry_text(fields, rows))
            undo.pop_all()


def withdraw_selection(catalog, *, expected_selection):
    with directory_lock(registry(catalog)[0].parent):
        selected = selected_review(catalog)
        if not selected or digest(selected) != expected_selection:
            raise ValueError('送审选择已变化，请刷新后再操作')
        _path(catalog).unlink()


@contextmanager
def retire_selection(catalog, task_id=None):
    """Caller holds the registry directory lock during discard or collection."""
    selected = selected_review(catalog)
    if not selected or (task_id and selected['binding']['build_task_id'] != task_id):
        yield
        return
    path = _path(catalog)
    original = path.read_text(encoding='utf-8')
    path.unlink()
    try:
        yield
    except BaseException:
        atomic_text(path, original)
        raise
