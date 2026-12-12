"""Inspect a checked-out member PR and stage its version-bound review results."""
import argparse
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

from finmy.dataset import DatasetCatalog, within
from finmy.search.state import digest
from finmy.search.summary import atomic_text
from .catalog_actions import folder_files
from .github_delivery import _command, _git
from .review_delivery import batch_id, batch_index, incoming_relative
from .review_intake import native_file
from .review_package import IDENTITY, PACKAGE_FILES, read_package, selection_path, verify_package, version_directory
from .review_record import check_recommendation
from .review_revision import recommendation_path, revised_package, saved_recommendation
from .review_selection import selected_review


def _index(root, batch):
    index = Path('workbench/review/batches')/(batch+'.json')
    if (root/index).exists():
        entries = json.loads(native_file(root, index.as_posix()))
    else:
        # Existing draft-only PRs predate the index. Read the member's first commit
        # so later review revisions do not become the apparent submission.
        commits = _git(root, 'rev-list', '--first-parent', '--reverse', 'origin/main..HEAD').splitlines()
        if not commits:
            raise ValueError('找不到成员原始交接提交')
        first = commits[0]
        names = _git(root, 'diff', '--name-only', first+'^', first, '--', 'workbench/review').splitlines()
        entries = batch_index([json.loads(_git(root, 'show', first+':'+n)) for n in names
                               if re.fullmatch(r'workbench/review/[^/]+/[^/]+/[^/]+\.json', n)])
    if (not isinstance(entries, list) or not entries or batch_id(entries) != batch
            or len({e['catalog']['event_id'] for e in entries}) != len(entries)):
        raise ValueError('成员批次、版本或事件清单不一致')
    return entries


def _package(folder, entry):
    files = folder_files(folder, PACKAGE_FILES)
    manifest = verify_package(files, version=folder.name)
    if manifest['catalog'] != entry['catalog'] or manifest['binding'] != entry['binding']:
        raise ValueError('成员交接图与批次记录不符')
    return files


def _check_intake(folder, entry):
    raw = native_file(folder, 'manifest.json')
    manifest = json.loads(raw)
    if (digest(raw) != entry['package_version'] or manifest.get('format_version') != 1
            or manifest['kind'] != 'partial' or manifest['binding'] != entry['binding']
            or manifest['catalog'] != entry['catalog']):
        raise ValueError('原生交接清单与批次版本不符')
    run = folder/'run'
    if set(manifest['files']) != {p.relative_to(run).as_posix() for p in run.rglob('*') if p.is_file() or p.is_symlink()}:
        raise ValueError('原生交接的文件清单已变化')
    for name, sha in manifest['files'].items():
        if digest(native_file(run, name)) != sha:
            raise ValueError('原生交接文件校验失败：' + name)


def _link(summary, label, target):
    return f'[{label}]({quote(os.path.relpath(target, summary.parent))})'


def _linked_native_build(root, catalog, entry, build_id):
    if entry['kind'] != 'partial':
        return False
    for path in (selection_path(catalog).with_suffix('')/'imports').glob('*.json'):
        imported = json.loads(native_file(root, path.relative_to(root).as_posix()))
        intake = imported.get('intake') or {}
        link = intake.get('native_successor') or {}
        if (intake.get('version') == entry['package_version'] and link.get('member_binding') == entry['binding']
                and link.get('draft_binding', {}).get('build_task_id') == build_id):
            return True
    return False


def _check_native_successor(root, entry, record, base_files):
    """Verify the registered native parent against the original partial, across native task IDs."""
    intake = record['intake']
    link = intake.get('native_successor') or {}
    native = verify_package(base_files)
    original = root/incoming_relative(root, entry)/'run'
    state_raw = native_file(original, 'state.json')
    state = json.loads(state_raw)
    old_input = native_file(original, 'input.json')
    old_graph = native_file(original, state['output'])
    previous, current = json.loads(old_input), json.loads(base_files['input.json'])
    scope = json.loads(old_graph)['event']['scope']
    if (link.get('member_binding') != entry['binding'] or link.get('draft_binding') != native['binding']
            or not link.get('object_mapping') or not re.fullmatch(r'[0-9a-f]{64}', intake.get('draft_state_sha256', ''))
            or native['catalog'] != entry['catalog'] or digest(state_raw) != entry['binding']['state_sha256']
            or digest(old_input) != entry['binding']['input_sha256'] or digest(old_graph) != entry['binding']['graph_sha256']
            or scope != json.loads(base_files['epg.json'])['event']['scope']
            or previous['user_query']['extras']['person_event'] != current['user_query']['extras']['person_event']
            or current['samples'][:len(previous['samples'])] != previous['samples']):
        raise ValueError('续建草稿无法核对原成员的构建、事件范围、输入或对象映射')


def _stage_chain(root, catalog, entry, folder, files, paths, *, linked=False):
    """Retain each intermediate revision so a clean checkout can replay the selected version."""
    partial = entry['kind'] == 'partial'
    build_id = json.loads(files['manifest.json'])['binding']['build_task_id'] if linked else entry['binding']['build_task_id']
    seen = set()
    while folder.name not in seen:
        seen.add(folder.name)
        paths.update(folder/name for name in files)
        if not partial and folder.name == entry['package_version']:
            return
        revision = json.loads(files['revision.json']) if 'revision.json' in files else None
        origin = selection_path(catalog).with_suffix('')/'imports'/(folder.name+'.json')
        registered = partial and origin.exists()
        if registered:
            record = json.loads(native_file(root, origin.relative_to(root).as_posix()))
            manifest = json.loads(files['manifest.json'])
            if (record['binding'] != manifest['binding'] or record['package_version'] != folder.name
                    or record['parent_version'] != (revision['parent_version'] if revision else folder.name)
                    or record.get('intake', {}).get('version') != entry['package_version']
                    or record['intake']['member_state_sha256'] != entry['binding']['state_sha256']):
                raise ValueError('归档父版本与成员交接或最终审核包不符')
            paths.add(origin)
            if not revision:
                if linked:
                    _check_native_successor(root, entry, record, files)
                return
        if not revision:
            break
        parent = version_directory(catalog, revision['parent_version'])
        parent_files = folder_files(parent, PACKAGE_FILES)
        manifest = verify_package(parent_files, version=parent.name)
        if (manifest['catalog'] != entry['catalog'] or manifest['binding']['build_task_id'] != build_id
                or revised_package(parent_files, revision) != (folder.name, files)):
            raise ValueError('内容修订无法从其登记父版本复演')
        folder, files = parent, parent_files
        if registered:
            if linked:
                _check_native_successor(root, entry, record, files)
            paths.update(folder/name for name in files)
            return
    raise ValueError('最终审核包无法追溯到成员的原始交接版本')


def prepare(root, *, stage=False):
    root = Path(root).resolve()
    if Path(_git(root, 'rev-parse', '--show-toplevel')).resolve() != root:
        raise ValueError('请选择检出的数据集仓库根目录')
    branch = _git(root, 'branch', '--show-current')
    match = re.fullmatch('review/batch-([0-9a-f]{24})', branch)
    if not match:
        raise ValueError('请先在独立的 EPG-dataset 检出中切换到原成员 PR 分支')
    batch = match[1]
    summary = root/'workbench/review/batches'/(batch+'.md')
    entries = _index(root, batch)
    paths = {summary}
    lines = ['# 批量送审结果', '', '| 事件 | 成员交接 | 主管建议 | 最终包版本 | 报告或收尾记录 |',
             '| --- | --- | --- | --- | --- |']
    for entry in entries:
        ids = entry['catalog']
        catalog = DatasetCatalog(root).select(ids['event_id'], ids['person_id'])
        if ids != {k: catalog[k] for k in IDENTITY}:
            raise ValueError('事件与本检出中的目录身份不符')
        pointer = selection_path(catalog)
        incoming = root/incoming_relative(root, entry)
        partial = entry['kind'] == 'partial'
        if partial:
            _check_intake(incoming, entry)
        elif entry['kind'] == 'draft':
            _package(incoming, entry)
        else:
            raise ValueError('交接类型无效')
        closeout = pointer.with_suffix('')/'closeouts'/entry['package_version']/'closeout.md'
        docs = []
        if closeout.exists():
            if not native_file(root, closeout.relative_to(root).as_posix()).strip():
                raise ValueError('收尾记录为空')
            docs.append(_link(summary, 'closeout.md', closeout))
            paths.add(closeout)
        outcome = ('待续建' if docs else '待收尾') if partial else '待内容审核'
        version = '—'
        item = selected_review(catalog)
        reviewed = item and item.get('recommendation_sha256')
        same_build = reviewed and item['binding']['build_task_id'] == entry['binding']['build_task_id']
        linked = reviewed and not same_build and _linked_native_build(root, catalog, entry, item['binding']['build_task_id'])
        if same_build or linked:
            files = read_package(catalog, item)
            folder = version_directory(catalog, item['package_version'])
            ancestry = {item['binding']['input_sha256']}
            if 'base-input.json' in files:
                ancestry.add(digest(files['base-input.json']))
            if not linked and entry['binding']['input_sha256'] not in ancestry:
                raise ValueError('最终输入不能追溯到成员送审输入')
            _stage_chain(root, catalog, entry, folder, files, paths, linked=linked)
            review = saved_recommendation(catalog, item)
            advice = check_recommendation(review, item['binding'])
            report = recommendation_path(catalog, folder.name, item['recommendation_sha256'])
            outcome = '建议收录' if advice['recommendation'] == 'accept' else '建议退修'
            docs.append(_link(summary, 'review.md', report))
            version = _link(summary, folder.name, folder/'manifest.json')
            paths.update((pointer, report))
        initial = _link(summary, f"{entry['kind']} · {entry['binding']['build_task_id']}", incoming/'manifest.json')
        lines.append(f"| {ids['event_id']} | {initial} | {outcome} | {version} | {' · '.join(docs) or '—'} |")
    text = '\n'.join(lines)+'\n'
    if stage:
        if within(root, summary.relative_to(root)) != summary:
            raise ValueError('清单路径不能重定向')
        allowed = {p.relative_to(root).as_posix() for p in paths}
        staged = _command(['git', 'diff', '--cached', '--name-only', '-z'], root).stdout.decode().split('\0')
        if set(filter(None, staged)) - allowed:
            raise ValueError('本检出已有其他暂存文件，请使用独立 PR 检出')
        summary.parent.mkdir(parents=True, exist_ok=True)
        atomic_text(summary, text)
        _command(['git', 'add', '--pathspec-from-file=-', '--pathspec-file-nul'], root,
                 data=b''.join(n.encode()+b'\0' for n in sorted(allowed)))
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--stage', action='store_true', help='write the batch summary and stage its verified files')
    args = parser.parse_args()
    try:
        print(prepare(args.dataset, stage=args.stage), end='')
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.exit(1, str(exc)+'\n')


if __name__ == '__main__':
    main()
