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
PACKAGE_FILES = {*ARTIFACTS, 'manifest.json', 'review.md', 'base-input.json', 'revision.json'}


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


def make_package(catalog, item, artifacts, *, format_version=2):
    files = {name: artifacts[key] for name, key in ARTIFACTS.items()}
    files['review.md'] = template_for_binding(item['binding'], format_version=format_version).encode()
    if 'base_input' in artifacts:
        files['base-input.json'] = artifacts['base_input']
    if 'revision' in artifacts:
        files['revision.json'] = artifacts['revision']
    manifest = dict(format_version=format_version, catalog={k: catalog[k] for k in IDENTITY},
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


def accepted_package(catalog, official):
    """Read evidence only from the version named by the accepted decision."""
    meta = official['review']
    version = meta.get('package_version')
    folder = version_directory(catalog, version)
    files = folder_files(folder, PACKAGE_FILES)
    manifest = verify_package(files, version=version)
    if (manifest['catalog'] != {k: catalog[k] for k in IDENTITY}
            or any(meta.get(k) != manifest['binding'][k] for k in FIELDS)
            or any(official['files'][k] != files[k] for k in ('epg.json', 'gantt.html'))):
        raise ValueError('正式成果与审核包不一致')
    return folder, files, manifest


def verify_package(files, *, version=None):
    """Verify a portable workbench package, including an exported ZIP, without a database."""
    from finmy.person_epg.event.validation import check_graph
    required = {*ARTIFACTS, 'manifest.json', 'review.md'}
    if (not required <= files.keys() <= PACKAGE_FILES
            or (version is not None and digest(files['manifest.json']) != version)):
        raise ValueError('送审包缺少文件或清单版本不符')
    manifest = json.loads(files['manifest.json'])
    expected = {name: digest(raw) for name, raw in files.items() if name != 'manifest.json'}
    if not isinstance(manifest, dict) or manifest.get('format_version') not in (1, 2) or manifest.get('files') != expected:
        raise ValueError('送审包文件与清单不一致')
    binding = manifest.get('binding')
    catalog = manifest.get('catalog')
    if (not isinstance(binding, dict) or set(binding) != set(FIELDS) or not all(isinstance(v, str) and v for v in binding.values())
            or not isinstance(catalog, dict) or set(catalog) != set(IDENTITY) or catalog['kind'] != 'person_event'
            or binding['event_id'] != catalog['event_id']
            or files['review.md'] != template_for_binding(binding, format_version=manifest['format_version']).encode()):
        raise ValueError('送审包与事件或送审记录不一致')
    pairs = {'epg.json': 'graph_sha256', 'input.json': 'input_sha256', 'gantt.html': 'gantt_sha256'}
    if any(expected[name] != binding[k] for name, k in pairs.items()):
        raise ValueError('图、输入或 Gantt 与所选版本不一致')
    graph, payload, report = (json.loads(files[n]) for n in ('epg.json', 'input.json', 'checks.json'))
    base = json.loads(files['base-input.json']) if 'base-input.json' in files else payload
    if not all(isinstance(value, dict) for value in (graph, base, payload, report)):
        raise ValueError('送审文件须包含有效的 JSON 对象')
    _identity(catalog, graph)
    if (digest(base) != manifest.get('material_sha256') or binding['graph_sha256'].encode() not in files['gantt.html']
            or report.get('graph_sha256') != binding['graph_sha256']
            or report.get('input_sha256') != binding['input_sha256'] or report.get('summary', {}).get('errors') != 0
            or report.get('result_status', 'draft') != 'draft' or report.get('unresolved_tasks')
            or not check_graph(graph, payload)['valid']):
        raise ValueError('送审包的冻结材料、图、Gantt 或结构检查未通过核验')
    if 'revision.json' in files:
        receipt = json.loads(files['revision.json'])
        if (not isinstance(receipt, dict) or receipt.get('binding') != binding or not receipt.get('changes')
                or receipt.get('kind') != 'content_review_revision'
                or report.get('revision_sha256') != expected['revision.json']):
            raise ValueError('审核修订记录与草稿不一致')
        if 'revision_session' in receipt:
            session = receipt['revision_session']
            keys = {'profile', 'model', 'reasoning_effort', 'session_id'}
            if (not isinstance(session, dict) or set(session) != keys
                    or not isinstance(session['profile'], str) or not session['profile'].strip()
                    or any(v is not None and (not isinstance(v, str) or not v.strip()) for v in session.values())):
                raise ValueError('修订窗口记录须包含项目配置名、实际模型、推理档位和会话 ID；未知值使用 null')
        previous = receipt.get('parent_binding', {})
        extended = 'material_extension' in receipt
        if (not isinstance(previous, dict) or set(previous) != set(FIELDS)
                or extended != (previous['input_sha256'] != binding['input_sha256'])):
            raise ValueError('变更冻结材料需要补证记录')
        if extended:
            from .review_material import verify_extension
            if 'base-input.json' not in files:
                raise ValueError('补证后须保留原始交接输入')
            verify_extension(payload, receipt['material_extension'])
    return manifest


def read_package(catalog, item):
    """Also bind the portable artifacts to the selected version in this checkout."""
    version = item.get('package_version')
    folder = version_directory(catalog, version)
    files = folder_files(folder, PACKAGE_FILES)
    manifest = verify_package(files, version=version)
    if (manifest['catalog'] != {k: catalog[k] for k in IDENTITY}
            or any(manifest.get(k) != item.get(k) for k in ('binding', 'handoff_revision', 'material_sha256'))):
        raise ValueError('送审包与事件或送审记录不一致')
    current = DatasetCatalog(catalog['root']).select(catalog['event_id'], catalog['person_id'])
    if any(current[k] != catalog[k] for k in IDENTITY):
        raise ValueError('事件或目录身份已变化')
    return files
