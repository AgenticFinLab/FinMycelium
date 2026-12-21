"""Inspect a local candidate or record the dataset owner's version-specific instruction."""
import argparse
import json
from pathlib import Path
import re

from finmy.dataset import DatasetCatalog, catalog_event_directory, within
from finmy.search.state import digest
from finmy.search.summary import directory_lock
from .catalog_actions import folder_files
from .graph_collection import collect_package, graph_collection, registry
from .review_package import PACKAGE_FILES, read_package, selection_path, verify_package, version_directory
from .review_record import FIELDS, check_recommendation, decision_record, owner_decision
from .review_revision import saved_recommendation
from .review_selection import decision_path, return_for_revision, selected_review


def _official(catalog, version=None):
    """Read the filed decision and, for a collection, verify the actual registered files."""
    root = Path(catalog['root'])
    returned = decision_path(catalog, version) if version else None
    receipts = []
    if returned and returned.exists():
        path = returned
    else:
        accepted = graph_collection(catalog)
        if accepted is None:
            return None
        path = catalog_event_directory(catalog) / 'epg' / 'review.md'
    raw = path.read_bytes()
    meta = decision_record(raw)
    if version and path != returned and meta.get('package_version') != version:
        # Older workbench reports store the binding without the package ID.
        directory = version_directory(catalog, version)
        if meta.get('package_version') or not directory.is_dir():
            return None
        binding = verify_package(folder_files(directory, PACKAGE_FILES), version=version)['binding']
        if any(meta[k] != binding[k] for k in FIELDS):
            return None
    if returned and path == returned and (meta['decision'] != 'needs_revision' or meta['event_id'] != catalog['event_id']):
        raise ValueError('退修记录与事件或决定不符')
    if meta.get('executed_by') == 'supervisor-codex':
        ver = meta['package_version']
        manifest = verify_package(folder_files(version_directory(catalog, ver), PACKAGE_FILES), version=ver)
        if any(meta[k] != manifest['binding'][k] for k in FIELDS) or (returned == path and ver != version):
            raise ValueError('正式决定与保存的送审版本不一致')
        advice = saved_recommendation(catalog, dict(meta, binding=manifest['binding']))
        if check_recommendation(advice, manifest['binding'])['recommendation'] != meta['recommendation']:
            raise ValueError('正式决定与原审核建议不一致')
        if meta['decision'] == 'accepted':
            relative = Path('workbench/collections') / (meta['collection_id'] + '.json')
            receipt = json.loads(within(root, relative).read_bytes())
            hashes = {name: digest(content) for name, content in accepted['files'].items()}
            if (receipt['action_id'] != meta['collection_id'] or receipt['file_sha256'] != hashes
                    or receipt['package_version'] != ver or receipt['reviewer'] != meta['decided_by']
                    or receipt['catalog']['event_id'] != catalog['event_id']
                    or receipt['recommendation_sha256'] != meta['recommendation_sha256']
                    or receipt['authorization'] != meta['authorization'] or receipt['executed_by'] != meta['executed_by']):
                raise ValueError('收录回执与正式决定不一致')
            receipts.append(str(relative))
    keys = (*FIELDS, 'decision', 'recommendation', 'package_version', 'recommendation_sha256',
            'decided_by', 'executed_by', 'authorization', 'decided_at')
    return {**{k: meta[k] for k in keys if k in meta}, 'path': str(path.relative_to(root)),
            'file_sha256': digest(raw), 'collection_receipts': sorted(receipts)}


def status(catalog, version=None):
    with directory_lock(registry(catalog)[0].parent):
        row = registry(catalog)[-1]
        item = selected_review(catalog)
        pending = None
        if item:
            read_package(catalog, item)
            raw = saved_recommendation(catalog, item)
            pending = dict(version=item['package_version'], binding=item['binding'],
                           recommendation_sha256=item.get('recommendation_sha256'),
                           recommendation=check_recommendation(raw, item['binding'])['recommendation'] if raw else None)
        returned_dir = selection_path(catalog).with_suffix('') / 'decisions'
        returned = sorted(p.stem for p in returned_dir.glob('*.md') if p == decision_path(catalog, p.stem))
        if version is None and row['status'] == 'needs_revision' and len(returned) == 1:
            version = returned[0]
        return dict(event_id=catalog['event_id'], registry_status=row['status'], pending=pending,
                    returned_versions=returned, official=_official(catalog, version))


def decide(catalog, decision, version, advice_sha, owner, authorization):
    version_directory(catalog, version)
    if (decision not in ('accepted', 'needs_revision') or not re.fullmatch('[a-f0-9]{64}', advice_sha)
            or not owner.strip() or not authorization.strip()):
        raise ValueError('需要明确的决定、版本、审核建议指纹、负责人和授权依据')
    expected = dict(decision=decision, package_version=version, recommendation_sha256=advice_sha,
                    decided_by=owner.strip(), executed_by='supervisor-codex', authorization=authorization.strip())

    def filed():
        record = _official(catalog, version)
        if record and any(record.get(k) != v for k, v in expected.items()):
            raise ValueError('已有其他正式决定，已保留原记录')
        return record

    lock = registry(catalog)[0].parent
    with directory_lock(lock):
        previous = filed()
        if previous:
            return previous
        item = selected_review(catalog)
        if not item or item.get('package_version') != version or item.get('recommendation_sha256') != advice_sha:
            raise ValueError('当前待审版本或报告与指定指纹不符，请核对 status')
        read_package(catalog, item)
        raw = saved_recommendation(catalog, item)
        official = owner_decision(raw, item['binding'], decision, owner=owner, authorization=authorization, version=version)

    # Both entry points recheck the selected item under the catalog's write lock.
    action = collect_package if decision == 'accepted' else return_for_revision
    try:
        action(catalog, item, official, confirmed=True)
    except ValueError:
        with directory_lock(lock):
            previous = filed()
            if previous:
                return previous
        raise
    with directory_lock(lock):
        result = filed()
        if result is None:
            raise ValueError('未能回读刚登记的正式决定')
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'accept', 'return'))
    parser.add_argument('--dataset', required=True, type=Path)
    parser.add_argument('--person', required=True)
    parser.add_argument('--event', required=True)
    parser.add_argument('--version', help='full dataset package version shown by status')
    parser.add_argument('--report-sha256', help='fingerprint of the prepared review')
    parser.add_argument('--owner', help='person authorizing the decision')
    parser.add_argument('--authorization', help='owner instruction or a durable decision reference')
    args = parser.parse_args()
    try:
        catalog = DatasetCatalog(args.dataset).select(args.event, args.person)
        if args.action == 'status':
            result = status(catalog, args.version)
        else:
            if not all((args.version, args.report_sha256, args.owner, args.authorization)):
                parser.error('accept/return require --version, --report-sha256, --owner and --authorization')
            decision = 'accepted' if args.action == 'accept' else 'needs_revision'
            result = decide(catalog, decision, args.version, args.report_sha256, args.owner, args.authorization)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
