"""Inspect one native build or portable review package and bind a working review."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
from zipfile import BadZipFile, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from finmy.dataset import within
from finmy.person_epg.event.closure import load_review, pending_items
from finmy.person_epg.event.closure_support import support_groups
from finmy.person_epg.event.validation import check_graph
from finmy.person_epg.rendering import read_gantt
from finmy.person_epg.progress import inspect_progress
from finmy.search.state import digest
from finmy.search.summary import directory_lock
from finmy.workbench.catalog_actions import folder_files, replace_folder
from finmy.workbench.review_package import PACKAGE_FILES, make_package, verify_package
from finmy.workbench.review_record import check_recommendation, template_for_binding
from finmy.workbench.review_revision import prepare_for_owner, revised_package


def inspect_run(directory):
    raw_state = (directory / 'state.json').read_bytes()
    state = json.loads(raw_state)
    result = state.get('result_status')
    info = dict(run_id=state.get('run_id'), execution_status=state['execution_status'], result_status=result,
                render_status=state.get('render_status'), reason=state.get('reason'), state_sha256=digest(raw_state),
                graph=state.get('output'), facts=state.get('facts'), checks=state.get('checks'),
                offline_revision_count=len(state.get('offline_revisions') or []))
    info['triage'] = inspect_progress(directory, state, detail=True)
    if 'coverage' in state:
        info['coverage'] = {
            field: dict(Counter(row.get(field, 'unknown') for row in state['coverage']))
            for field in ('body_status', 'proposal_status')
        }
    if state['execution_status'] != 'finished' and result == 'partial' and state.get('output'):
        # The saved graph is inspectable even when the next native step still needs execution.
        for field, sha in (('output', 'graph_sha256'), ('facts', 'facts_sha256'), ('checks', 'checks_sha256')):
            if digest(within(directory, state[field]).read_bytes()) != state[sha]:
                raise ValueError('中断运行的图、事实或检查已变化')
        checks = json.loads(within(directory, state['checks']).read_bytes())
        if (digest((directory/'input.json').read_bytes()) != state['input_sha256']
                or any(checks[k] != state[k] for k in ('graph_sha256', 'input_sha256'))
                or checks['run_id'] != state['run_id']):
            raise ValueError('中断运行的输入、图与检查记录不一致')
        info.update(input_sha256=state['input_sha256'], open_tasks=checks.get('unresolved_tasks', []),
                    unresolved_tasks=len(checks.get('unresolved_tasks', [])),
                    requires_resume=info['triage']['next_step'] not in ('closeout', 'evidence'))
    if state['execution_status'] != 'finished' or result not in ('draft', 'partial'):
        return info
    # The Builder can finish with facts and receipts before it has any focal Action to graph.
    if result == 'partial' and not state.get('output') and not state.get('graph_sha256'):
        return info
    review = load_review(directory)
    state = review['state']
    report = review['checks']
    if info['state_sha256'] != review['state_sha256'] or result != report['result_status']:
        raise ValueError('运行、检查或读取期间的构建状态不一致')
    info.update(input_sha256=state['input_sha256'], unresolved_tasks=len(report['unresolved_tasks']))
    discovery = review.get('discovery')
    if result == 'partial':
        if discovery is not None:
            info['incomplete_relation_action_ids'] = discovery['incomplete_action_ids']
        if 'semantic_review' in review:
            info['relation_review_complete'] = review['semantic_review']['complete']
        items = pending_items(review)
        groups = support_groups(review, items)
        info['pending_records'] = len(items)
        info['open_tasks'] = [dict(task=task['task_id'], role=task['role'], pending=len(task['report']['pending']),
                                   rejected=len(task['report']['rejected'])) for task in report['unresolved_tasks']]
        info['actionable'] = [
            dict(outcome='retained_context_with_gap', key=item['key'], task=item['task_id'],
                 context_ids=item['context_ids'], evidence_ids=item['pending']['evidence_ids'],
                 reason=item['pending']['reason']) for item in items if item['eligible']
        ] + [
            dict(outcome='decline_support_change', key=group['key'], ref=group['ref'],
                 retained_id=group['retained_id'], tasks=[entry['item']['task_id'] for entry in group['members']],
                 reported_keys=[entry['item']['key'] for entry in group['members'] if entry.get('reported')])
            for group in groups
        ]
        return info
    coverage = state['coverage']
    graph = review['graph']
    if (report['summary']['errors'] or report['unresolved_tasks'] or review['facts']['pending'] or not coverage
            or any(row.get('body_status') != 'processed' or row.get('proposal_status') != 'resolved' for row in coverage)
            or not graph['actions'] or not check_graph(graph, review['payload'])['valid']
            or not check_graph(review['facts'], review['payload'])['valid']
            or (discovery is not None and (discovery['incomplete_action_ids'] or
                set(discovery['completed_action_ids']) != {action['action_id'] for action in graph['actions']}))
            or not review.get('semantic_review', {}).get('complete', True)):
        raise ValueError('草稿的原生检查或待办尚未完成')
    html = read_gantt(directory, state)
    if state['graph_sha256'] not in html:
        raise ValueError('Gantt 与所审图不符')
    if state.get('original_input_sha256'):
        base = within(directory, 'supplement/base-input.json').read_bytes()
        if (digest(base) != state['original_input_sha256']
                or state['supplement']['files']['effective-input'] != state['input_sha256']):
            raise ValueError('追加前输入与生效材料不一致')
    info['binding'] = dict(event_id=graph['event']['event_id'], build_task_id=state['run_id'],
                           input_sha256=state['input_sha256'], graph_sha256=state['graph_sha256'],
                           gantt_sha256=state['visualization']['html_sha256'])
    return info


def portable_files(path):
    version = None
    if path.is_dir():
        files = folder_files(path, PACKAGE_FILES)
        if re.fullmatch('[a-f0-9]{64}', path.name):
            version = path.name
    else:
        with ZipFile(path) as archive:
            entries = archive.namelist()
            if len(set(entries)) != len(entries) or set(entries) - PACKAGE_FILES:
                raise ValueError('审核 ZIP 的文件名重复或与工作台格式不一致')
            files = {name: archive.read(name) for name in entries}
    if 'manifest.json' not in files:
        raise ValueError('需要带清单和原生检查的审核包，请从当前工作台重新下载或指定构建目录')
    verify_package(files, version=version)
    return files


def native_files(path, info):
    state = json.loads((path / 'state.json').read_bytes())
    binding = info['binding']
    artifacts = {k: within(path, state[field]).read_bytes() for k, field in [('epg', 'output'), ('checks', 'checks')]}
    artifacts.update(input=(path / 'input.json').read_bytes(),
                     gantt=within(path, state['visualization']['output']).read_bytes())
    if state.get('original_input_sha256'):
        artifacts['base_input'] = within(path, 'supplement/base-input.json').read_bytes()
    graph = json.loads(artifacts['epg'])
    catalog = dict(kind='person_event', event_dir=None, **{k+'_id': graph[k][k+'_id'] for k in ('person', 'storyline', 'event')})
    item = dict(binding=binding, handoff_revision=None, material_sha256=digest(json.loads(artifacts.get('base_input', artifacts['input']))))
    _, files = make_package(catalog, item, artifacts)
    verify_package(files)
    return files


def save_successor(base, version, files):
    base.mkdir(parents=True, exist_ok=True)
    target = base / version
    with directory_lock(base):
        if target.exists():
            if folder_files(target, PACKAGE_FILES) != files:
                raise ValueError('已有修订目录的内容不一致')
        else:
            with replace_folder(target, files):
                pass
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='native run, package directory or workbench ZIP')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--template', type=Path, help='create a bound review in a new working file')
    action.add_argument('--check-review', type=Path, help='check the completed recommendation against this draft')
    action.add_argument('--apply-repairs', type=Path, help='apply a version-bound JSON edit ledger and rerender the draft')
    parser.add_argument('--supplement-input', type=Path, help='append-only frozen successor input; ledger must include sample_reviews')
    parser.add_argument('--output', type=Path, help='working directory for immutable successor versions')
    parser.add_argument('--prepare-for-owner', type=Path, help='with --check-review, stage pending advice in a local dataset checkout')
    parser.add_argument('--archive-parent', type=Path, help='with --prepare-for-owner, verify an independent native draft and replay its reviewed version into the catalog')
    parser.add_argument('--from-intake', type=Path, help='bind a PR partial intake directory to its native draft successor')
    args = parser.parse_args()
    if args.supplement_input and not args.apply_repairs:
        parser.error('--supplement-input requires --apply-repairs')
    if args.from_intake and not args.archive_parent:
        parser.error('--from-intake requires --archive-parent')
    if bool(args.output) != bool(args.apply_repairs) or (args.prepare_for_owner and not args.check_review):
        parser.error('--apply-repairs requires --output, and --prepare-for-owner requires --check-review')
    if args.archive_parent and not args.prepare_for_owner:
        parser.error('--archive-parent requires --prepare-for-owner')
    try:
        source = args.source.resolve(strict=True)
        native = source.is_dir() and (source / 'state.json').is_file()
        files = None if native else portable_files(source)
        info = inspect_run(source) if native else dict(result_status='draft', package_version=digest(files['manifest.json']),
                                                       binding=json.loads(files['manifest.json'])['binding'])
        if args.template or args.check_review or args.apply_repairs:
            if 'binding' not in info:
                raise ValueError('报告和草稿修订需要经校验的完整 draft。请先核对原生状态与尚未完成的构建工作')
            if args.template:
                if source.is_dir() and args.template.resolve().is_relative_to(source):
                    raise ValueError('请把审核工作副本写在原始构建或送审包目录之外')
                with args.template.open('x', encoding='utf-8') as output:
                    output.write(template_for_binding(info['binding']))
            elif args.apply_repairs:
                if source.is_dir() and args.output.resolve().is_relative_to(source):
                    raise ValueError('请在父版本目录之外保存后继修订')
                files = files or native_files(source, info)
                plan = json.loads(args.apply_repairs.read_bytes())
                if args.supplement_input:
                    from finmy.workbench.review_material import material_delta
                    if not isinstance(plan, dict) or 'material_extension' in plan:
                        raise ValueError('请仅指定一份补证输入')
                    plan['material_extension'] = material_delta(json.loads(files['input.json']),
                        json.loads(args.supplement_input.read_bytes()), plan.pop('sample_reviews', None))
                version, successor = revised_package(files, plan)
                folder = save_successor(args.output.resolve(), version, successor)
                info = dict(result_status='draft', successor=str(folder), package_version=version,
                            binding=json.loads(successor['manifest.json'])['binding'])
            else:
                raw = args.check_review.read_bytes()
                meta = check_recommendation(raw, info['binding'])
                info.update(recommendation=meta['recommendation'], decision=meta['decision'])
                if args.prepare_for_owner:
                    files = files or native_files(source, info)
                    parent_files = None
                    if args.archive_parent:
                        parent_path = args.archive_parent.resolve(strict=True)
                        parent = inspect_run(parent_path)
                        if 'binding' not in parent:
                            raise ValueError('请指定经过原生核验的完整归档 draft 父版本')
                        parent_files = native_files(parent_path, parent)
                    intake = None
                    if args.from_intake:
                        from finmy.workbench.review_intake import closeout_lineage
                        intake = closeout_lineage(args.from_intake, parent_path)
                    item = prepare_for_owner(args.prepare_for_owner, files, raw, archive_parent=parent_files,
                                             intake=intake, archive_run=args.archive_parent)
                    info.update(prepared_version=item['package_version'], recommendation_sha256=item['recommendation_sha256'])
        print(json.dumps(info, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
