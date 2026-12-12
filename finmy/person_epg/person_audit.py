"""Read-only, offline acceptance checks for one person's registered events."""
import argparse
from collections import Counter, defaultdict
import csv
import fcntl
import json
from pathlib import Path

from finmy.dataset import (DatasetCatalog, catalog_event_directory, component, section,
                           table_rows, within)
from finmy.search.state import digest
from finmy.workbench import pr_review
from finmy.workbench.catalog_actions import folder_files, search_collection
from finmy.workbench.graph_collection import graph_collection
from finmy.workbench.person_decision import status
from finmy.workbench.review_package import (IDENTITY, PACKAGE_FILES, accepted_package, verify_package,
                                            version_directory)
from finmy.workbench.review_revision import revised_package
from .event.graph_html import render_graph_html
from .event.validation import check_graph


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _plan(root, person, rows):
    path = within(root/'person-epg', person['research_plan'])
    text = path.read_text(encoding='utf-8-sig')
    def items(pattern):
        return list(table_rows(section(text, 2, pattern)))[1:]
    stories = items(r'2\.\s*storyline catalog')
    events = items(r'3\.\s*event master table')
    sources = items(r'6\.\s*source index')
    for label, master, column in [('storyline', stories, 'storyline_id'), ('event', events, 'event_id')]:
        ids = [r[0] for r in master]
        require(len(set(ids)) == len(ids) and set(ids) == {r[column] for r in rows},
                '研究计划与事件表的编号不一致 · ' + label)
    mapping = {r['event_id']: r['storyline_id'] for r in rows}
    if events and len(events[0]) >= 3:
        require(all(r[1] == mapping[r[0]] for r in events), '计划中的事件归属与目录不一致')
    ids = [s[0] for s in sources]
    require(ids and len(set(ids)) == len(ids), '研究来源索引缺失或重复')
    export = path.with_name('sources.csv')
    if export.exists() or any(len(s) >= 5 for s in sources):
        require(export.is_file() and not export.is_symlink(), '缺少研究来源导出')
        with export.open(encoding='utf-8-sig', newline='') as stream:
            records = list(csv.DictReader(stream))
        require([r['source_id'] for r in records] == ids and all(
            r['url'] and r['url'] in s[1] for r, s in zip(records, sources)), '研究来源导出与计划不一致')
    return dict(plan_sha256=digest(path.read_bytes()), sources=len(ids), export_checked=export.exists())


def _replay(catalog, version, current):
    versions = []
    extensions = 0
    while version not in versions:
        versions.append(version)
        manifest = verify_package(current, version=version)
        require(manifest['catalog'] == {k: catalog[k] for k in IDENTITY}, '审核版本指向其他事件目录')
        if 'revision.json' not in current:
            return versions, extensions
        delta = json.loads(current['revision.json'])
        parent = delta['parent_version']
        prior = folder_files(version_directory(catalog, parent), PACKAGE_FILES)
        require(revised_package(prior, delta) == (version, current), '修订后继无法逐文件复演')
        extensions += int('material_extension' in delta)
        current, version = prior, parent
    raise ValueError('修订版本出现循环')


def _member_origin(root, catalog, entries, folder, files, bid):
    """Only consider an intake belonging to this chain, not a withdrawn earlier submission."""
    for entry in entries:
        same = entry['binding']['build_task_id'] == bid
        linked = not same and pr_review._linked_native_build(root, catalog, entry, bid)
        if not (same or linked):
            continue
        intake = root/pr_review.incoming_relative(root, entry)
        if entry['kind'] == 'partial':
            pr_review._check_intake(intake, entry)
        else:
            pr_review._package(intake, entry)
        if same:
            require(entry['binding']['input_sha256'] in {
                digest(files[k]) for k in ('input.json','base-input.json') if k in files}, '成员交接输入未保留')
        pr_review._stage_chain(root, catalog, entry, folder, files, set(), linked=linked)
        return 'native_successor' if linked else 'member'
    require(not (folder.parent/'intake').exists(), '无法核实本次收录与原成员交接的关系')
    return 'local'


def _accepted(catalog, entries):
    root = Path(catalog['root'])
    official = graph_collection(catalog)
    require(official, '主表已收录但正式图缺失')
    meta = official['review']
    version = meta.get('package_version')
    require(version, '缺少已绑定的审核版本，需单独检查旧版收录')
    state = status(catalog, version)
    require(state['registry_status'] == 'accepted' and not state['pending']
            and state['official'] and state['official']['decision'] == 'accepted'
            and state['official']['collection_receipts'], '正式决定或收录回执不完整')
    folder, files, manifest = accepted_package(catalog, official)
    versions, extensions = _replay(catalog, version, files)
    origin = _member_origin(root, catalog, entries, folder, files, meta['build_task_id'])
    search = search_collection(catalog)
    require(search and 'builder-input.json' in search['files'], '缺少正式检索输入')
    initial = json.loads(search['files']['builder-input.json'])
    payload = json.loads(files['input.json'])
    source = search['manifest']
    require(source['input_sha256'] == digest(initial) and initial['samples']
            and len(source['search_handoffs']) == 1, '检索交接版本不一致')
    handoff = source['search_handoffs'][0]
    require(not manifest.get('handoff_revision') or manifest['handoff_revision'] == handoff['handoff_revision'],
            '审核包未对应本次检索交接')
    require(initial['user_query']['extras']['person_event'] == payload['user_query']['extras']['person_event']
            and payload['samples'][:len(initial['samples'])] == initial['samples'], '原始范围或原文发生变化')
    if manifest['material_sha256'] != digest(initial):
        require(origin == 'native_successor', '缺少初始输入到原生后继的版本映射')
    graph = json.loads(files['epg.json'])
    check = check_graph(graph, payload)
    require(check['valid'], '原生图检查未通过')
    samples = {v['sample_id']: v['content'] for v in payload['samples']}
    for e in graph['evidence']:
        lo, hi = e.get('start'), e.get('end')
        require(e['location_status'] == 'matched' and type(lo) is int and type(hi) is int
                and 0 <= lo < hi <= len(samples[e['sample_id']])
                and samples[e['sample_id']][lo:hi] == e['quote'], '有引文无法逐字定位')
    rendered = render_graph_html(graph, graph_sha256=digest(files['epg.json']),
                                 result_status='draft', payload=payload)
    require(rendered.encode() == files['gantt.html'], '当前代码重绘的 Gantt 与收录版不同')
    counts = {k: len(graph[k]) for k in ('actions','contexts','relations','stages','phases','sources','evidence')}
    counts.update(initial_samples=len(initial['samples']), effective_samples=len(payload['samples']),
                  unknown_times=sum(a['time']['kind'] == 'unknown' for a in graph['actions']),
                  revisions=len(versions)-1, material_extensions=extensions,
                  errors=check['summary']['errors'], warnings=check['summary']['warnings'],
                  info=sum(item['severity'] == 'info' for item in check['issues']))
    record = dict(version=version, build_id=meta['build_task_id'], source_build_id=source.get('build_task_id'),
                  input_sha256=meta['input_sha256'], graph_sha256=meta['graph_sha256'],
                  initial_sha256=source['input_sha256'], revision_chain=versions,
                  time_kinds=dict(Counter(a['time']['kind'] for a in graph['actions'])),
                  relation_types=dict(Counter(r['type'] for r in graph['relations'])),
                  origin=origin, counts=counts, recommendation=meta['recommendation'], decided_by=meta['decided_by'],
                  search_id=handoff['search_task_id'])
    # search_collection verified this receipt against the shared initial samples.
    if 'core_review' in handoff:
        review = handoff['core_review']
        record['search_review'] = dict(questions=len(review['core']),
            citations=sum(len(c['evidence']) for c in review['core']),
            parents=len(review['parents']), cumulative_usage=review['cumulative_usage'])
    return record, graph, meta, handoff


def _busy(path):
    if not path.is_file():
        return False
    with path.open('rb') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def cleanup_preview(root, catalog, meta, handoff):
    """Inventory only exact matching local runs. The command cannot remove files."""
    result = []
    bid = component(meta['build_task_id'])
    sid = component(handoff['search_task_id'])
    for kind, path, lock in (
        ('build',root/'output/builds'/bid,root/'output/workbench/builds'/bid/'.writer.lock'),
        ('search',root/'output/workbench/search'/sid,root/'output/workbench/search'/sid/'.writer.lock')):
        if not path.exists() and not path.is_symlink():
            continue
        info = dict(kind=kind, path=path.relative_to(root).as_posix(), disposition='retain')
        result.append(info)
        try:
            require(path.resolve() == path and lock.resolve() == lock and not _busy(lock), '运行中或路径已重定向')
            require(not any(f.is_symlink() for f in path.rglob('*')), '含重定向文件')
            if kind == 'build':
                state = json.loads((path/'state.json').read_bytes())
                require(state['run_id'] == bid and state['execution_status'] == 'finished'
                        and state['result_status'] == 'draft' and state['graph_sha256'] == meta['graph_sha256']
                        and state['input_sha256'] == meta['input_sha256']
                        and digest((path/'input.json').read_bytes()) == meta['input_sha256']
                        and digest(within(path, state['output']).read_bytes()) == meta['graph_sha256'],
                        '非同版已完成草稿，保留后继或恢复材料')
            else:
                run = path/'runs/initial'
                data = json.loads((run/'run.json').read_bytes())
                require(data['status'] == 'finished' and data['handoff_revision'] == handoff['handoff_revision']
                        and all(data['task']['catalog'][k] == catalog[k] for k in IDENTITY)
                        and digest(json.loads((run/'builder_input.json').read_bytes())) == handoff['search_input_sha256']
                        and digest(json.loads((run/'selection.json').read_bytes())) == handoff['selection_sha256'],
                        '检索版本未确认或仍可恢复')
            info.update(disposition='archive_candidate', bytes=sum(
                f.stat().st_size for f in path.rglob('*') if f.is_file()), reason='已收录同版，归档前仍须检查原件与其他任务依赖')
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
            info['reason'] = str(exc)
    return result


def audit_person(dataset, person, *, preview=False):
    catalog = DatasetCatalog(dataset)
    rows = catalog.events(person)
    require(rows, '人物目录没有事件')
    profile = next(p for p in catalog.people() if p['person_id'] == person)
    root = catalog.root
    plan = _plan(root, profile, rows)
    batches = defaultdict(list)
    for path in sorted((root/'workbench/review/batches').glob('*.json')):
        for record in pr_review._index(root, path.stem):
            if record['catalog']['person_id'] == person:
                batches[record['catalog']['event_id']].append(record)
    results, clean, totals = [], [], Counter()
    urls, quotes = defaultdict(set), defaultdict(set)
    times, relations = Counter(), Counter()
    stories = defaultdict(Counter)
    for row in rows:
        eid = row['event_id']
        story = row['storyline_id']
        result = dict(event=eid, name=row['event_name'], storyline=story,
                      registry=row.get('status'), owner=row.get('owner'), outcome='pending')
        results.append(result)
        try:
            selected = catalog.select(eid, person)
            if row['status'] == 'accepted':
                checked, graph, meta, source = _accepted(selected, batches[eid])
                sources = {s['source_id']: s.get('url') for s in graph['sources']}
                for url in filter(None, sources.values()):
                    urls[url].add(eid)
                for item in graph['evidence']:
                    url = sources.get(item['source_id'])
                    if url:
                        quotes[digest([url, item['quote']])].add(eid)
                result.update(checked, outcome='verified')
                totals.update(checked['counts'])
                times.update(checked['time_kinds'])
                relations.update(checked['relation_types'])
                if preview:
                    clean.extend(dict(event=eid, **i) for i in cleanup_preview(root, selected, meta, source))
            elif (any(row.get(k) for k in ('epg_path','review_path','gantt_path'))
                  or graph_collection(selected)):
                raise ValueError('存在正式成果但主表未登记为收录')
            else:
                state = status(selected)
                result.update(pending_version=(state['pending'] or {}).get('version'),
                              returned_versions=state['returned_versions'])
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OSError) as exc:
            result.update(outcome='invalid', issue=str(exc))
        stories[story][result['outcome']] += 1
    counts = Counter(r['outcome'] for r in results)
    report = dict(person=person, name=profile['name'], research=plan,
                  complete=counts['verified'] == len(rows), events=len(rows), outcomes=dict(counts),
                  action_time_kinds=dict(times), relation_types=dict(relations),
                  shared_urls=sum(len(eids) > 1 for eids in urls.values()),
                  shared_quotes=[dict(sha256=k, events=sorted(v)) for k,v in sorted(quotes.items()) if len(v)>1],
                  storylines={k: dict(v) for k,v in stories.items()}, totals=dict(totals, unique_urls=len(urls)),
                  records=results)
    if preview:
        report['cleanup_preview'] = dict(read_only=True, entries=clean,
            candidate_bytes=sum(i.get('bytes',0) for i in clean if i['disposition']=='archive_candidate'))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--person', required=True)
    parser.add_argument('--cleanup-preview', action='store_true')
    args = parser.parse_args(argv)
    try:
        report = audit_person(args.dataset, args.person, preview=args.cleanup_preview)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
        parser.exit(2, f'{exc}\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
