"""Replay evidence-grounded edits to a complete draft and stage advice for its owner."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import json
from pathlib import Path
import re

from finmy.dataset import DatasetCatalog, within
from finmy.person_epg.event.graph_html import render_graph_html
from finmy.person_epg.event.records import index_records, json_bytes, source_records
from finmy.person_epg.event.schema import COLLECTION_IDS
from finmy.person_epg.event.semantic_review import validate_reason
from finmy.person_epg.event.validation import check_graph
from finmy.search.state import digest, now
from finmy.search.summary import atomic_text, directory_lock
from .catalog_actions import folder_files
from .graph_collection import graph_collection, registry
from .records import pick, save
from .review_package import (ARTIFACTS, IDENTITY, PACKAGE_FILES, make_package, read_package,
                             selection_path, store_package, verify_package, version_directory)
from .review_material import extend_input
from .review_record import FIELDS, check_recommendation, decision_record
from .review_selection import decision_path, revision_feedback, selected_review


def _apply_change(graph, change):
    collection, object_id, field = (change[key] for key in ('collection', 'object_id', 'field'))
    before, after = change['before'], change['after']
    if collection not in {'event', 'entities', 'stages', 'phases', 'actions', 'relations', 'contexts', 'evidence'}:
        raise ValueError('修订须保留冻结目录和来源身份')
    records = index_records(graph)[collection]
    record = records.get(object_id)
    id_field = COLLECTION_IDS.get(collection, 'event_id')
    if before == after:
        raise ValueError('修订需要具体的前后差异')
    if field == '':
        if collection == 'event' or record != before or (before is not None and after is not None):
            raise ValueError('增删记录必须与父版本相符，现有记录按字段修订')
        if after is None:
            graph[collection].remove(record)
        elif isinstance(after, dict) and after.get(id_field) == object_id:
            graph[collection].append(deepcopy(after))
        else:
            raise ValueError('新增对象的 ID 不一致')
        return
    if not isinstance(field, str) or not re.fullmatch(r'/[a-z_]+', field) or record is None:
        raise ValueError('字段修订需要已有对象及其顶层字段路径')
    key = field[1:]
    if (key == id_field or (collection == 'event' and key in {'scope', 'name', 'person_id', 'storyline_id'})
            or record.get(key) != before):
        raise ValueError('修订与父版本字段或冻结范围不符')
    if after is None and key not in record:
        raise ValueError('待删除的字段不存在')
    if after is None:
        del record[key]
    else:
        record[key] = deepcopy(after)


def revised_package(parent_files, plan):
    parent = verify_package(parent_files)
    binding = parent['binding']
    if (not isinstance(plan, dict) or plan.get('parent_binding') != binding
            or not isinstance(plan.get('changes'), list) or not plan['changes']
            or not isinstance(plan.get('editor'), str) or not plan['editor'].strip()):
        raise ValueError('修订意见须绑定完整父版本，并提供修订人和逐项修改')
    graph = json.loads(parent_files['epg.json'])
    payload = json.loads(parent_files['input.json'])
    raw_input = parent_files['input.json']
    if 'material_extension' in plan:
        payload = extend_input(payload, plan['material_extension'])
        raw_input = json_bytes(payload)
        known_sources = {source['source_id'] for source in graph['sources']}
        graph['sources'].extend(source for source in source_records(payload) if source['source_id'] not in known_sources)
    original = index_records(graph)
    located = {eid for eid, e in original['evidence'].items() if e['location_status'] == 'matched'}
    for change in plan['changes']:
        if not isinstance(change, dict) or not {'collection', 'object_id', 'field', 'before', 'after', 'reason', 'evidence_ids'} <= change.keys():
            raise ValueError('每条修订须写明对象、字段、新旧内容、理由和原文证据')
        _apply_change(graph, change)
    if all(graph[k] == v for k, v in json.loads(parent_files['epg.json']).items() if k != 'sources'):
        raise ValueError('修订后的图与原图相同')
    checked = check_graph(graph, payload)
    if not checked['valid'] or not graph['actions']:
        errors = [str(issue['code']) for issue in checked['issues'] if issue['severity'] == 'error']
        raise ValueError('修订后的草稿未通过原生检查：' + ', '.join(dict.fromkeys(errors)))
    current = index_records(graph)
    located.update(eid for eid, e in current['evidence'].items() if e['location_status'] == 'matched')
    for change in plan['changes']:
        validate_reason(change, located)
    mappings = plan.get('id_mappings', [])
    if not isinstance(mappings, list):
        raise ValueError('ID 映射须为清单')
    for mapping in mappings:
        coll = mapping['collection']
        if (not mapping['old_ids'] or not mapping['new_ids'] or coll not in original
                or not set(mapping['old_ids']) <= original[coll].keys()
                or not set(mapping['new_ids']) <= current[coll].keys()):
            raise ValueError('修订 ID 映射与前后版本不符')
    graph_bytes = json_bytes(graph)
    graph_sha = digest(graph_bytes)
    html = render_graph_html(graph, graph_sha256=graph_sha, result_status='draft', payload=payload).encode()
    updated = dict(binding, input_sha256=digest(raw_input), graph_sha256=graph_sha, gantt_sha256=digest(html))
    receipt = dict(kind='content_review_revision', parent_version=digest(parent_files['manifest.json']),
                   parent_binding=binding, binding=updated, editor=plan['editor'],
                   changes=plan['changes'], id_mappings=mappings)
    if 'material_extension' in plan:
        receipt['material_extension'] = plan['material_extension']
    if 'revision_session' in plan:
        receipt['revision_session'] = plan['revision_session']
    revision = json_bytes(receipt)
    checks = dict(run_id=binding['build_task_id'], result_status='draft', review_required=True,
                  graph_sha256=graph_sha, input_sha256=updated['input_sha256'], summary=checked['summary'],
                  issues=checked['issues'], unresolved_tasks=[], revision_sha256=digest(revision),
                  parent_checks_sha256=digest(parent_files['checks.json']))
    artifacts = dict(epg=graph_bytes, gantt=html, input=raw_input, checks=json_bytes(checks),
                     revision=revision)
    if 'base-input.json' in parent_files:
        artifacts['base_input'] = parent_files['base-input.json']
    elif 'material_extension' in plan:
        artifacts['base_input'] = parent_files['input.json']
    version, files = make_package(parent['catalog'], dict(parent, binding=updated), artifacts)
    verify_package(files, version=version)
    return version, files


def recommendation_path(catalog, version, report_sha):
    folder = version_directory(catalog, version)
    if not isinstance(report_sha, str) or not re.fullmatch('[a-f0-9]{64}', report_sha):
        raise ValueError('审核建议指纹无效')
    path = folder.parent / 'recommendations' / version / (report_sha + '.md')
    root = Path(catalog['root']).resolve()
    if within(root, path.relative_to(root)) != path:
        raise ValueError('审核建议路径不能重定向')
    return path


def saved_recommendation(catalog, item):
    sha = item.get('recommendation_sha256')
    if sha is None:
        return None
    raw = recommendation_path(catalog, item['package_version'], sha).read_bytes()
    if digest(raw) != sha:
        raise ValueError('已准备的审核建议发生变化')
    check_recommendation(raw, item['binding'])
    return raw


def _from_native_copy(catalog, files, manifest):
    selected = selected_review(catalog)
    receipt = json.loads(files['revision.json']) if 'revision.json' in files else None
    if not selected:
        raise ValueError('本机构建需要对应的送审版本，退修请使用原送审包')
    submitted = read_package(catalog, selected)
    if selected['binding'] == manifest['binding']:
        registered = submitted
        if receipt:
            recorded = json.loads(submitted.get('revision.json', b'{}'))
            fields = ('parent_binding', 'changes', 'editor', 'id_mappings', 'material_extension', 'revision_session')
            if any(recorded.get(k) != receipt.get(k) for k in fields):
                raise ValueError('已选草稿与本机修订记录不同')
    elif receipt and selected['binding'] == receipt['parent_binding']:
        _, registered = revised_package(submitted, receipt)
    else:
        raise ValueError('本机构建与当前送审版本不符')
    if any(registered[name] != files[name] for name in ('epg.json', 'gantt.html', 'input.json')):
        raise ValueError('本地修订无法在当前送审材料上复现')
    return registered


def _archive_packages(catalog, parent_files, files):
    parent = verify_package(parent_files)
    reviewed = verify_package(files)
    if (parent['catalog']['event_dir'] is not None or parent['catalog'] != reviewed['catalog']
            or 'revision.json' in parent_files):
        raise ValueError('归档入口需要同一事件经核验的原生 draft 父版本和对应审核包')
    source_parent = digest(parent_files['manifest.json'])
    receipt = json.loads(files['revision.json']) if 'revision.json' in files else None
    replay = revised_package(parent_files, receipt)[1] if receipt else parent_files
    if replay != files:
        raise ValueError('归档最终包无法从指定原生父版本和修订记录完整复现')
    artifacts = {key: parent_files[name] for name, key in ARTIFACTS.items()}
    if 'base-input.json' in parent_files:
        artifacts['base_input'] = parent_files['base-input.json']
    base_version, base_files = make_package(catalog, parent, artifacts)
    candidate = revised_package(base_files, receipt)[1] if receipt else base_files
    if any(candidate[n] != files[n] for n in ('epg.json', 'gantt.html', 'input.json')):
        raise ValueError('登记后的归档候选与已审核的图、Gantt 或输入不一致')
    origin = dict(source_parent_version=source_parent, source_version=digest(files['manifest.json']),
                  parent_version=base_version, package_version=digest(candidate['manifest.json']),
                  binding=reviewed['binding'])
    return base_files, candidate, origin


@contextmanager
def _record_bytes(path, raw):
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError('已有记录与本次内容不一致：' + path.name)
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, raw.decode('utf-8'))
    try:
        yield
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def prepare_for_owner(root, files, raw, *, archive_parent=None, intake=None, archive_run=None):
    """Stage the reviewed candidate and its advice, preserving any existing decision."""
    manifest = verify_package(files)
    check_recommendation(raw, manifest['binding'])
    catalog = DatasetCatalog(root).select(manifest['catalog']['event_id'], manifest['catalog']['person_id'])
    origin = None
    if archive_parent is not None:
        archive_parent, files, origin = _archive_packages(catalog, archive_parent, files)
        if intake is not None:
            origin['intake'] = intake
        manifest = verify_package(files)
    elif manifest['catalog']['event_dir'] is None:
        files = _from_native_copy(catalog, files, manifest)
        manifest = verify_package(files)
    if manifest['catalog'] != {key: catalog[key] for key in IDENTITY}:
        raise ValueError('请使用本事件在数据集中的原送审包')
    version = digest(files['manifest.json'])
    receipt = json.loads(files['revision.json']) if 'revision.json' in files else None
    path = selection_path(catalog)
    with directory_lock(registry(catalog)[0].parent), ExitStack() as stored:
        if graph_collection(catalog) or decision_path(catalog, version).exists():
            raise ValueError('该事件已收录或该版本已退修')
        selected = selected_review(catalog)
        if origin:
            returned = revision_feedback(catalog)
            if any(all(meta[k] == manifest['binding'][k] for k in FIELDS) for meta, _ in returned):
                raise ValueError('此归档图已被退修，请使用对应的退修版本继续')
            if selected and selected['package_version'] not in (origin['parent_version'], version):
                raise ValueError('事件已有其他待审版本，已保留原选择')
            stored.enter_context(store_package(catalog, origin['parent_version'], archive_parent))
        if selected and selected.get('package_version') == version:
            if read_package(catalog, selected) != files:
                raise ValueError('待审核文件与选中版本不符')
            item = dict(selected)
        else:
            if not receipt and not origin:
                raise ValueError('请先在工作台选定此完整草稿')
            if receipt:
                parent = receipt['parent_version']
                if selected and selected.get('package_version') != parent:
                    raise ValueError('待审版本已经变化，请依据当前版本重审')
                returned_path = decision_path(catalog, parent)
                if not selected and not origin and not returned_path.is_file():
                    raise ValueError('父版本须为当前送审版本或已有负责人退修记录')
                original = folder_files(version_directory(catalog, parent), PACKAGE_FILES)
                previous = verify_package(original, version=parent)
                if not selected and returned_path.is_file():
                    returned_meta = decision_record(returned_path.read_bytes())
                    if returned_meta['decision'] != 'needs_revision' or any(returned_meta[k] != previous['binding'][k] for k in FIELDS):
                        raise ValueError('原退修意见与该版本不符')
                if previous['catalog'] != manifest['catalog'] or revised_package(original, receipt) != (version, files):
                    raise ValueError('修订无法按原送审包的冻结材料和修改记录复现')
            item = dict(catalog=pick(catalog, (*IDENTITY, 'person_name', 'storyline_name', 'event_name')), binding=manifest['binding'],
                        material_sha256=manifest['material_sha256'], handoff_revision=manifest['handoff_revision'],
                        selected_at=now(),
                        package_version=version)
        sha = digest(raw)
        advice = recommendation_path(catalog, version, sha)
        stored.enter_context(store_package(catalog, version, files))
        if origin:
            origin_path = path.with_suffix('') / 'imports' / (version + '.json')
            if within(catalog['root'], origin_path.relative_to(catalog['root'])) != origin_path:
                raise ValueError('归档版本记录路径不能重定向')
            stored.enter_context(_record_bytes(origin_path, json_bytes(origin)))
            if archive_run is not None and intake is None:
                from .review_lineage import archive_origin, archive_origin_path
                parent_binding = json.loads(archive_parent['manifest.json'])['binding']
                # The independent archive is already verified. Only connect a local run when its own files verify too.
                try:
                    link = archive_origin(catalog, origin['parent_version'], parent_binding, archive_run)
                except (ValueError, OSError, KeyError, TypeError):
                    link = None
                if link:
                    link_path = archive_origin_path(catalog, origin['parent_version'])
                    stored.enter_context(_record_bytes(link_path, json_bytes(link)))
        stored.enter_context(_record_bytes(advice, raw))
        item['recommendation_sha256'] = sha
        save(path.parent, path.name, item)
        return selected_review(catalog)
