"""One mixed PR, independent native closeout/recovery, and a separate owner decision."""
from copy import deepcopy
import csv
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from dataset_fixture import csv_file, PROGRESS_FIELDS
from test_catalog_actions import draft
from test_event_collection import setup
from test_person_event_closure import decision, make_partial
from test_person_event_contract import payload
from test_person_event_pipeline import SyntheticEventModel
from test_person_review_skill import filled, run_cli
from test_team_delivery import git

from finmy.dataset import DatasetCatalog
from finmy.person_epg.event.build import run_event
from finmy.person_epg.event.closure import close_pending, load_review
from finmy.search.state import digest
from finmy.workbench import github_delivery as github
from finmy.workbench.person_decision import decide, status
from finmy.workbench.pr_review import prepare
from finmy.workbench.review_delivery import incoming_relative
from finmy.workbench.review_intake import member_batch, member_binding
from finmy.workbench.review_package import read_package, selection_path, verify_package
from finmy.workbench.review_revision import prepare_for_owner, revised_package
from finmy.workbench.review_selection import selected_review
from finmy.workbench.store import now


def model_for(evidence):
    model = SyntheticEventModel()
    graph = json.dumps(model.graph)
    scope = evidence['user_query']['extras']['person_event']
    for section in ('person', 'storyline', 'event'):
        key = section + '_id'
        graph = graph.replace(model.graph[section][key], scope[key])
    model.graph = json.loads(graph)
    return model


def register_partials(root, builds, base, payload):
    person = root/'person-epg/Example Person'
    with (person/'events.csv').open() as stream:
        first, = csv.DictReader(stream)
    rows = [first, dict(first, event_id='EVENT-CLOSE', event_name='Closeable'),
            dict(first, event_id='EVENT-RESUME', event_name='Resumable')]
    csv_file(person/'events.csv', PROGRESS_FIELDS, rows)
    plan = person/'research-plan.md'
    text = plan.read_text()
    pos = text.index('## 5.')
    section = text[text.index('### PERSON-EVENT-TEST'):pos]
    plan.write_text(text[:pos] + ''.join(section.replace(first['event_id'], r['event_id']).replace(
        first['event_name'], r['event_name']) for r in rows[1:]) + text[pos:])
    refs = []
    for row in rows[1:]:
        ref = DatasetCatalog(root).select(row['event_id'], base['person_id'])
        task = 'PBUILD-'+row['event_id']
        run = root/'output/builds'/task
        evidence = deepcopy(payload)
        evidence['user_query']['extras']['person_event'].update(
            {k: ref[k] for k in ('person_id', 'storyline_id', 'event_id')})
        if row['event_id'] == 'EVENT-CLOSE':
            make_partial(run, evidence, model_for(evidence))
            db_status = 'partial'
        else:
            run_event(evidence, run, model=model_for(evidence), stop_after_organization=True)
            db_status = 'paused'
        (run/'debug.env').write_text('private fixture')
        (builds.root/task).mkdir(parents=True, exist_ok=True)
        body = dict(kind='person_event', catalog=ref, artifact_directory=str(run), input_hash=digest(evidence))
        with builds.store.connection() as db:
            db.execute('INSERT INTO build_tasks VALUES(?,?,?,?,?)', (task, ref['event_id'], json.dumps(body), db_status, now()))
        refs.append((ref, task))
    return refs


def review_or_fail(path, *args):
    result = run_cli(path, *args)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_mixed_pr_only_checkout_through_official_collection(draft, payload, tmp_path, monkeypatch):
    root, builds, task, base = draft
    refs = [(base, task), *register_partials(root, builds, base, payload)]
    git(root, 'init', '-b', 'main')
    git(root, 'add', 'person-epg', 'event-epg')
    git(root, 'commit', '-m', 'synthetic catalog')
    remote = tmp_path/'origin.git'
    git(tmp_path, 'init', '--bare', '-b', 'main', str(remote))
    git(root, 'remote', 'add', 'origin', str(remote))
    git(root, 'push', 'origin', 'main')
    monkeypatch.setattr(github, 'account', lambda _: dict(login='member', id=1, permission='WRITE'))
    command = github._command
    requests = []

    def simulate(args, cwd, **kwargs):
        if args[0] != 'gh':
            return command(args, cwd, **kwargs)
        branch = args[args.index('--head')+1]
        url = 'https://example.org/pr/42'
        if args[2] == 'create':
            body = Path(args[args.index('--body-file')+1]).read_text()
            assert all(bid in body for _, bid in refs)
            requests.append(branch)
            return subprocess.CompletedProcess(args, 0, url.encode())
        prs = [dict(url=url, state='OPEN', isCrossRepository=False, headRefOid=git(remote, 'rev-parse', branch))] if requests else []
        return subprocess.CompletedProcess(args, 0, json.dumps(prs).encode())

    monkeypatch.setattr(github, '_command', simulate)
    items = member_batch(builds, [(c, member_binding(builds.inspect(b)), digest(None)) for c, b in refs])
    pr = github.publish_batch(root, items)
    intake_head = git(remote, 'rev-parse', pr['branch'])
    clone = tmp_path/'supervisor'
    git(tmp_path, 'clone', '-b', pr['branch'], str(remote), str(clone))
    shutil.rmtree(root/'output')
    assert not (clone/'output').exists()
    assert prepare(clone).count('待收尾') == 2
    template = next(i for i in items if i.get('kind') != 'partial')
    draft_dir = clone/incoming_relative(clone, template)
    report = tmp_path/'primary.md'
    report.write_bytes(filled(template['binding'], advice='needs_revision'))
    review_or_fail(draft_dir, '--check-review', report, '--prepare-for-owner', clone)
    for item in (i for i in items if i.get('kind') == 'partial'):
        incoming = clone/incoming_relative(clone, item)
        source = incoming/'run'
        assert not (source/'debug.env').exists()
        assert list((source/'checkpoints').glob('*.json'))
        info = review_or_fail(source)
        assert info['result_status'] == 'partial'
        copy = tmp_path/item['binding']['build_task_id']
        shutil.copytree(source, copy)
        if item['catalog']['event_id'] == 'EVENT-CLOSE':
            current = load_review(copy)
            close_pending(copy, [decision(current)], expected_state_sha256=current['state_sha256'], reviewer='fixture')
            final = review_or_fail(copy)
            report.write_bytes(filled(final['binding']))
            review_or_fail(copy, '--check-review', report, '--archive-parent', copy, '--from-intake', incoming, '--prepare-for-owner', clone)
        else:
            assert info['requires_resume']
            note = incoming.parents[1]/'closeouts'/item['package_version']/'closeout.md'
            note.parent.mkdir(parents=True)
            note.write_text('Organization complete. Resume the relation step from the retained checkpoints.')
            # Prove this checkpoint can run on another machine with no member database.
            evidence = json.loads((copy/'input.json').read_bytes())
            model = model_for(evidence)
            state = run_event(evidence, copy, resume=True, model=model)
            assert state['result_status'] == 'draft' and model.calls
            assert not any(n.startswith('extract') for n in model.calls)
    summary = prepare(clone, stage=True)
    for outcome in ('建议收录', '建议退修', '待续建'):
        assert outcome in summary
    assert all(p.startswith('workbench/review/') for p in git(clone, 'diff', '--cached', '--name-only').splitlines())
    git(clone, 'commit', '-m', 'review original member batch')
    git(clone, 'push', 'origin', 'HEAD')
    assert github.publish_batch(root, items) == pr and requests == [pr['branch']]
    assert not git(clone, 'diff', '--name-only', intake_head, 'HEAD', '--',
                   *(incoming_relative(clone, i).as_posix() for i in items))
    # Owner merges, then the supervisor files only the authorized decisions on a fresh main.
    git(clone, 'push', 'origin', 'HEAD:main')
    owner = tmp_path/'merged'
    git(tmp_path, 'clone', str(remote), str(owner))
    for ref, _ in refs:
        catalog = dict(ref, root=str(owner))
        pending = selected_review(catalog)
        if ref['event_id'] == 'EVENT-RESUME':
            assert pending is None and status(catalog)['official'] is None
            assert list((selection_path(catalog).with_suffix('')/'closeouts').glob('*/closeout.md'))
            continue
        choice = 'accepted' if ref['event_id'] == 'EVENT-CLOSE' else 'needs_revision'
        args = (catalog, choice, pending['package_version'], pending['recommendation_sha256'], 'Owner', 'fixture decision PR 42')
        with pytest.raises(ValueError):
            decide(catalog, choice, pending['package_version'], '0'*64, 'Owner', 'fixture decision PR 42')
        assert decide(*args) == decide(*args)
        official = status(catalog, pending['package_version'])
        assert official['registry_status'] == choice and official['pending'] is None
        assert bool(official['official']['collection_receipts']) == (choice == 'accepted')
        if choice == 'accepted':
            from finmy.workbench.build_page import build_status
            item = next(i for i in items if i['catalog']['event_id'] == catalog['event_id'])
            native = owner/incoming_relative(owner, item)/'run'
            row = dict(id=item['binding']['build_task_id'], event_id=catalog['event_id'], status='partial',
                       body=dict(kind='person_event', catalog=catalog, artifact_directory=str(native)))
            assert build_status(row) == ('accepted', '修订后已收录')
            assert build_status(dict(row, id='PBUILD-unrelated'))[0] == 'partial'
            # An independently reviewed native copy can instead prove its original partial.
            from finmy.workbench.review_lineage import archive_origin, archive_origin_path
            folder = selection_path(catalog).with_suffix('')
            link = folder/'imports'/(pending['package_version']+'.json')
            imported = json.loads(link.read_bytes())
            parent = imported['parent_version']
            shutil.copytree(native, owner/'output/builds'/row['id'])
            parent_binding = json.loads((folder/parent/'manifest.json').read_bytes())['binding']
            source_link = archive_origin(catalog, parent, parent_binding, tmp_path/row['id'])
            assert source_link and source_link['partial_binding'] == item['binding']
            link.unlink()
            assert build_status(row)[0] == 'partial'
            saved = archive_origin_path(catalog, parent)
            saved.parent.mkdir()
            saved.write_text(json.dumps(source_link))
            assert build_status(row) == ('accepted', '修订后已收录')
            state = native/'state.json'
            original = state.read_bytes()
            state.write_bytes(original+b' ')
            assert build_status(row)[0] == 'partial'
            state.write_bytes(original)
    assert len(list((owner/'person-epg').rglob('epg/epg.json'))) == 1
    corrupt = next(clone.glob('workbench/review/*/*/*/intake/*/run/input.json'))
    corrupt.write_text('{}')
    with pytest.raises(ValueError, match='校验失败'):
        prepare(clone, stage=True)


def test_workbench_lists_mixed_batch_from_existing_native_state(draft, payload, monkeypatch):
    from test_person_data_page import open_people
    from finmy.workbench import batch_review_page
    root, builds, first, base = draft
    refs = [(base, first), *register_partials(root, builds, base, payload)]
    sent = []

    def submit(_, items):
        sent.extend(i['binding']['build_task_id'] for i in items)
        return dict(branch='fixture', state='OPEN', url='https://example.org/pr/42')

    monkeypatch.setattr(batch_review_page, 'publish_batch', submit)
    app = open_people(builds.store, monkeypatch)
    next(b for b in app.button if b.label == '批量送审').click().run()
    keys = [(c['person_id'], c['storyline_id'], c['event_id']) for c, _ in refs]
    next(v for v in app.multiselect if v.label == '选择送审事件').set_value(keys).run()
    labels = [option for selector in app.selectbox if selector.label.endswith('送审版本') for option in selector.options]
    assert len([x for x in labels if x.endswith('待收尾')]) == 2
    button = next(b for b in app.button if b.label == '送审并推送（3 个事件）')
    assert not button.disabled
    button.click().run()
    assert not app.error and not app.exception and set(sent) == {bid for _, bid in refs}


def test_older_open_draft_pr_uses_its_original_commit(draft):
    from finmy.workbench.review_delivery import batch_id, batch_index, delivery_files
    root, builds, bid, catalog = draft
    git(root, 'init', '-b', 'main')
    git(root, 'add', 'person-epg', 'event-epg')
    git(root, 'commit', '-m', 'catalog')
    git(root, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    items = member_batch(builds, [(catalog, member_binding(builds.inspect(bid)), digest(None))])
    git(root, 'switch', '-c', 'review/batch-'+batch_id(batch_index(items)))
    for name, raw in delivery_files(root, items).items():
        if name.startswith('workbench/review/batches/'):
            continue
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        git(root, 'add', name)
    git(root, 'commit', '-m', 'member submission before batch indexes')
    assert '待内容审核' in prepare(root)
    report = root/'review.md'
    report.write_bytes(filled(items[0]['binding']))
    review_or_fail(root/incoming_relative(root, items[0]), '--check-review', report, '--prepare-for-owner', root)
    # Two content passes create a lineage with an intermediate package that also has to travel.
    for description in ('Lee acknowledged the restriction in her personal capacity.',
                        'Lee personally received and acknowledged the restriction.'):
        item = selected_review(catalog)
        files = read_package(catalog, item)
        action = next(a for a in json.loads(files['epg.json'])['actions'] if a['action_id'] == 'ACTION-1')
        edit = dict(collection='actions', object_id='ACTION-1', field='/description', before=action['description'],
                    after=description, reason='The receipt identifies Lee in her own capacity.', evidence_ids=['EV-3'])
        _, successor = revised_package(files, dict(parent_binding=item['binding'], editor='fixture', changes=[edit]))
        prepare_for_owner(root, successor, filled(verify_package(successor)['binding']))
    assert '建议收录' in prepare(root, stage=True)
    git(root, 'commit', '-m', 'append the review')
    assert '建议收录' in prepare(root)
