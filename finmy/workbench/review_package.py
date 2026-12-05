"""Immutable review files shared through the dataset, including the effective evidence."""
from contextlib import nullcontext
import json
import re
from pathlib import Path

from finmy.dataset import DatasetCatalog, component, within
from finmy.search.state import digest
from .catalog_actions import folder_files, replace_folder
from .graph_collection import FIELDS, _identity, template_for_binding

ARTIFACTS = {'epg.json': 'epg', 'gantt.html': 'gantt', 'input.json': 'input', 'checks.json': 'checks'}
IDENTITY = ('kind', 'person_id', 'storyline_id', 'event_id', 'event_dir')


def selection_path(catalog):
    root = Path(catalog['root']).resolve()
    person, story, event = (component(catalog[k]) for k in ('person_id', 'storyline_id', 'event_id'))
    rel = Path('workbench', 'review', person, story, event + '.json')
    if within(root, rel) != root / rel:
        raise ValueError('送审记录路径不能重定向')
    return root / rel


def version_directory(catalog, version):
    if not isinstance(version, str) or not re.fullmatch('[a-f0-9]{64}', version):
        raise ValueError('送审包版本无效')
    root = Path(catalog['root']).resolve()
    directory = selection_path(catalog).with_suffix('') / version
    if within(root, directory.relative_to(root)) != directory:
        raise ValueError('送审包目录不能重定向')
    return directory


def make_package(catalog, item, artifacts):
    files = {name: artifacts[key] for name, key in ARTIFACTS.items()}
    files['review.md'] = template_for_binding(item['binding']).encode()
    if 'base_input' in artifacts:
        files['base-input.json'] = artifacts['base_input']
    manifest = dict(format_version=1, catalog={k: catalog[k] for k in IDENTITY},
                    binding=item['binding'], handoff_revision=item['handoff_revision'],
                    material_sha256=item['material_sha256'],
                    files={name: digest(raw) for name, raw in files.items()})
    files['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    return digest(files['manifest.json']), files


def store_package(catalog, version, files):
    folder = version_directory(catalog, version)
    if folder.exists():
        if folder_files(folder, files) != files:
            raise ValueError('已有送审包与原版本不一致')
        return nullcontext()
    return replace_folder(folder, files)


def read_package(catalog, item):
    """Verify the selected version even in a checkout with no build database."""
    from finmy.person_epg.event.validation import check_graph
    version = item.get('package_version')
    folder = version_directory(catalog, version)
    files = folder_files(folder, {*ARTIFACTS, 'base-input.json', 'manifest.json', 'review.md'})
    required = {*ARTIFACTS, 'manifest.json', 'review.md'}
    if not required <= files.keys() or digest(files['manifest.json']) != version:
        raise ValueError('送审包缺少文件或清单版本不符')
    manifest = json.loads(files['manifest.json'])
    expected = {name: digest(raw) for name, raw in files.items() if name != 'manifest.json'}
    binding = item['binding']
    if (not isinstance(manifest, dict) or not isinstance(binding, dict) or manifest.get('format_version') != 1 or manifest.get('files') != expected
            or manifest.get('catalog') != {k: catalog[k] for k in IDENTITY}
            or any(manifest.get(k) != item.get(k) for k in ('binding', 'handoff_revision', 'material_sha256'))
            or set(binding) != set(FIELDS) or binding['event_id'] != catalog['event_id']
            or files['review.md'] != template_for_binding(binding).encode()):
        raise ValueError('送审包与事件或送审记录不一致')
    current = DatasetCatalog(catalog['root']).select(catalog['event_id'], catalog['person_id'])
    if any(current[k] != catalog[k] for k in IDENTITY):
        raise ValueError('事件或目录身份已变化')
    pairs = {'epg.json': 'graph_sha256', 'input.json': 'input_sha256', 'gantt.html': 'gantt_sha256'}
    if any(expected[name] != binding[k] for name, k in pairs.items()):
        raise ValueError('图、输入或 Gantt 与所选版本不一致')
    graph, payload, report = (json.loads(files[n]) for n in ('epg.json', 'input.json', 'checks.json'))
    base = json.loads(files['base-input.json']) if 'base-input.json' in files else payload
    if not all(isinstance(value, dict) for value in (graph, base, payload, report)):
        raise ValueError('送审文件须包含有效的 JSON 对象')
    _identity(catalog, graph)
    if (digest(base) != item['material_sha256'] or binding['graph_sha256'].encode() not in files['gantt.html']
            or report.get('graph_sha256') != binding['graph_sha256']
            or report.get('input_sha256') != binding['input_sha256'] or report.get('summary', {}).get('errors') != 0
            or not check_graph(graph, payload)['valid']):
        raise ValueError('送审包的冻结材料、图、Gantt 或结构检查未通过核验')
    return files
