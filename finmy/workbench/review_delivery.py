"""Get the exact shareable files for selected events without using the Git index."""
import json
from pathlib import Path

from finmy.dataset import component, within
from finmy.search.state import digest
from .review_intake import intake_directory
from .catalog_actions import search_collection
from .graph_collection import graph_collection
from .records import find_build_record
from .review_package import IDENTITY, read_package, selection_path, version_directory
from .review_selection import selected_review
from .review_revision import recommendation_path, saved_recommendation


def delivery_files(root, items):
    root = Path(root).resolve()
    if not items or len({tuple(item['catalog'][k] for k in IDENTITY) for item in items}) != len(items):
        raise ValueError('请选择不同事件的送审版本')
    files = {}

    def include(path, raw=None):
        relative = path.relative_to(root)
        if within(root, relative) != path or any(p.lower() == '.git' for p in relative.parts):
            raise ValueError('送审文件路径无效')
        value = path.read_bytes() if raw is None else raw
        name = relative.as_posix()
        if name in files and files[name] != value:
            raise ValueError('同一批次引用了互相冲突的记录')
        files[name] = value

    def build_record(task_id, catalog, material):
        record = find_build_record(root, task_id)
        if record is not None:
            raw = record.read_bytes()
            data = json.loads(raw)
            if data.get('input_sha256') != material or any(data['catalog'].get(k) != catalog[k] for k in IDENTITY):
                raise ValueError('共享构建记录与送审事件不符')
            include(record, raw)
            include(record.with_name('summary.json'))

    searches = {}
    for item in items:
        catalog = dict(item['catalog'], root=str(root))
        pointer = selection_path(catalog)
        if item.get('kind') == 'partial':
            folder = intake_directory(root, item)
            if graph_collection(catalog) or digest(item['files']['manifest.json']) != item['package_version']:
                raise ValueError('部分图交接版本已变化或已收录')
            for name, raw in item['files'].items():
                include(folder/name, raw)
        else:
            if selected_review(catalog) != item or graph_collection(catalog):
                raise ValueError('送审版本已变化或已正式收录')
            folder = version_directory(catalog, item['package_version'])
            for name, raw in read_package(catalog, item).items():
                include(folder/name, raw)
            if item.get('recommendation_sha256'):
                include(recommendation_path(catalog, item['package_version'], item['recommendation_sha256']),
                        saved_recommendation(catalog, item))
            # Serialize the validated snapshot, independent of later edits to the pointer.
            include(pointer, (json.dumps(item, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode())
        build_record(item['binding']['build_task_id'], catalog, item['material_sha256'])
        adopted = search_collection(catalog)
        if not adopted or adopted['manifest']['input_sha256'] != item['material_sha256']:
            continue
        manifest = adopted['manifest']
        for name, raw in adopted['files'].items():
            include(adopted['directory']/name, raw)
        if manifest.get('collection_id'):
            include(root/'workbench/collections'/(component(manifest['collection_id'])+'.json'))
        elif manifest.get('build_task_id'):
            build_record(manifest['build_task_id'], catalog, item['material_sha256'])
        for handoff in manifest['search_handoffs']:
            searches[handoff['search_task_id']] = (catalog, handoff['handoff_revision'])

    if searches:
        suffixes = {part for tid in searches for part in (tid, tid[:12])}
        tails = tuple('_'+part for part in suffixes)
        for path in (root/'workbench/search').glob('*/task.json'):
            if path.parent.name not in suffixes and not path.parent.name.endswith(tails):
                continue
            if within(root, path.relative_to(root)) != path:
                raise ValueError('共享检索记录不能重定向')
            raw_task = path.read_bytes()
            data = json.loads(raw_task)
            target = searches.get(data.get('task_id'))
            if target and all(data.get('catalog', {}).get(k) == target[0][k] for k in IDENTITY):
                summary = path.with_name('summary.json')
                if within(root, summary.relative_to(root)) != summary:
                    raise ValueError('共享检索摘要不能重定向')
                raw_summary = summary.read_bytes()
                if json.loads(raw_summary).get('handoff_revision') == target[1]:
                    include(path, raw_task)
                    include(summary, raw_summary)
                    include(path.with_name('sources.csv'))
    index = batch_index(items)
    batch = batch_id(index)
    include(root/'workbench/review/batches'/(batch+'.json'), packaged_json(index))
    return files


def packaged_json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode()


def batch_index(items):
    return sorted((dict(kind=item.get('kind', 'draft'), catalog={k: item['catalog'][k] for k in IDENTITY},
                        binding=item['binding'], package_version=item['package_version']) for item in items),
                  key=lambda entry: entry['package_version'])


def batch_id(index):
    # Preserve the original batch identity of already published draft-only PRs.
    return digest(sorted(item['package_version'] for item in index))[:24]


def incoming_relative(root, item):
    folder = (intake_directory(root, item) if item.get('kind') == 'partial'
              else version_directory(dict(item['catalog'], root=str(root)), item['package_version']))
    return folder.relative_to(root)
