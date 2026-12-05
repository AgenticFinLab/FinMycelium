"""Two independent checkouts and a real bare Git remote. GitHub responses are simulated."""
import csv
import json
from pathlib import Path
import subprocess

import pytest
from dotenv import dotenv_values

from dataset_fixture import csv_file, PROGRESS_FIELDS
from test_catalog_actions import approved, draft, make_draft
from test_event_collection import setup
from finmy.dataset import DatasetCatalog
from finmy.search.state import digest
from finmy.workbench import github_delivery as github, github_sync
from finmy.workbench.graph_collection import collect_package, graph_collection, reviewed_artifacts
from finmy.workbench.review_package import read_package, version_directory
from finmy.workbench.review_selection import (decision_path, nominate_batch, return_for_revision,
                                               review_queue, revision_feedback, selected_review)
from finmy.workbench.team_settings import save_service_key


def git(root, *args):
    return subprocess.check_output(['git', '-c', 'user.name=Offline Tester', '-c', 'user.email=test@example.org',
                                    *args], cwd=root, stderr=subprocess.PIPE).decode().strip()


def second_event(root, builds):
    person = root/'person-epg/Example Person'
    with (person/'events.csv').open() as stream:
        first, = csv.DictReader(stream)
    second = dict(first, event_id='PERSON-EVENT-TWO', event_name='Another appointment')
    csv_file(person/'events.csv', PROGRESS_FIELDS, [first, second])
    plan = person/'research-plan.md'
    text = plan.read_text()
    a = text.index('### PERSON-EVENT-TEST')
    b = text.index('## 5.', a)
    plan.write_text(text[:b] + text[a:b].replace(first['event_id'], second['event_id']).replace(
        first['event_name'], second['event_name']) + text[b:])
    catalog = DatasetCatalog(root).select(second['event_id'], second['person_id'])
    return make_draft(root, builds.store, catalog, 'PBUILD-offline-two')


def test_batch_push_retry_receive_and_decide_independently(draft, tmp_path, monkeypatch):
    root, builds, first, ref = draft
    _, _, second, ref2 = second_event(root, builds)
    git(root, 'init', '-b', 'main')
    git(root, 'add', 'person-epg', 'event-epg')
    git(root, 'commit', '-m', 'initial synthetic catalog')
    remote = tmp_path/'remote.git'
    git(tmp_path, 'init', '--bare', '-b', 'main', str(remote))
    git(root, 'remote', 'add', 'origin', str(remote))
    git(root, 'push', 'origin', 'main')
    owner = tmp_path/'owner'
    git(tmp_path, 'clone', str(remote), str(owner))
    (root/'todo.md').write_text('local work in progress')
    git(root, 'add', 'todo.md')
    baseline = git(root, 'rev-parse', 'HEAD')
    choices = [(c, reviewed_artifacts(builds.inspect(t))['binding'], digest(None))
               for c, t in ((ref, first), (ref2, second))]
    with pytest.raises(ValueError, match='草稿已变化'):
        nominate_batch(builds, [choices[0], (ref2, dict(choices[1][1], input_sha256='0'*64), digest(None))])
    assert not selected_review(ref) and not selected_review(ref2)
    items = nominate_batch(builds, choices)
    assert selected_review(ref) == items[0] and selected_review(ref2) == items[1]
    monkeypatch.setattr(github, 'account', lambda _: dict(login='test-member', id=1234, permission='WRITE'))
    original = github._command
    published, requests = [], []

    def simulate_gh(args, cwd, **kwargs):
        if args[0] == 'git':
            return original(args, cwd, **kwargs)
        assert args[:2] == ['gh', 'pr'] and github.REPOSITORY in args
        if args[2] == 'list':
            return subprocess.CompletedProcess(args, 0, json.dumps(published).encode())
        branch = args[args.index('--head')+1]
        requests.append(branch)
        if len(requests) == 1:
            raise ValueError('offline connection loss after push')
        url = 'https://github.com/AgenticFinLab/EPG-dataset/pull/42'
        assert first in Path(args[args.index('--body-file')+1]).read_text()
        published.append(dict(url=url, state='OPEN', headRefOid=git(remote, 'rev-parse', branch),
                              isCrossRepository=False))
        return subprocess.CompletedProcess(args, 0, url.encode())

    monkeypatch.setattr(github, '_command', simulate_gh)
    with pytest.raises(ValueError, match='connection loss'):
        github.publish_batch(root, items)
    branch, = requests
    uploaded = git(remote, 'rev-parse', branch)
    assert git(remote, 'rev-parse', 'main') == baseline
    result = github.publish_batch(root, items)
    assert result == github.publish_batch(root, list(reversed(items)))
    assert requests == [branch, branch] and git(remote, 'rev-parse', branch) == uploaded
    assert git(root, 'symbolic-ref', '--short', 'HEAD') == 'main' and git(root, 'rev-parse', 'HEAD') == baseline
    assert git(root, 'diff', '--cached', '--name-only') == 'todo.md'
    submitted = git(remote, 'diff', '--name-only', baseline, uploaded).splitlines()
    records = [p for p in submitted if not p.startswith('workbench/review/')]
    assert all(p.startswith('workbench/build/') and p.split('/')[-1] in {'task.json', 'summary.json'}
               and any(t in p.split('/')[2] for t in (first, second)) for p in records)
    assert len(records) == 4
    assert sum(p.endswith('/manifest.json') for p in submitted) == 2
    git(owner, 'fetch', 'origin')
    git(owner, 'merge', '--ff-only', 'origin/'+branch)
    git(owner, 'push', 'origin', 'main')
    monkeypatch.setattr(github_sync, 'check_remote', lambda _: None)
    local_input = version_directory(ref, items[0]['package_version'])/'input.json'
    original_input = local_input.read_bytes()
    local_input.write_bytes(original_input+b'local edit')
    with pytest.raises(ValueError, match='本地修改'):
        github_sync.sync_main(root)
    assert git(root, 'rev-parse', 'HEAD') == baseline and git(root, 'diff', '--cached', '--name-only') == 'todo.md'
    assert local_input.read_bytes() == original_input+b'local edit'
    local_input.write_bytes(original_input)
    assert github_sync.sync_main(root) == uploaded
    assert git(root, 'diff', '--cached', '--name-only') == 'todo.md'
    assert not (owner/'output').exists()
    queue, errors = review_queue(owner)
    assert not errors and len(queue) == 2
    other1, other2 = (dict(i['catalog'], root=str(owner)) for i in items)
    review = approved(builds, first)
    folder = version_directory(other1, items[0]['package_version'])
    raw = (folder/'input.json').read_bytes()
    (folder/'input.json').write_bytes(raw+b' ')
    with pytest.raises(ValueError, match='不一致'):
        collect_package(other1, items[0], review, confirmed=True)
    assert not graph_collection(other1) and len(review_queue(owner)[0]) == 2
    (folder/'input.json').write_bytes(raw)
    collect_package(other1, items[0], review, confirmed=True)
    assert graph_collection(other1)['review']['build_task_id'] == first
    assert review_queue(owner) == ([items[1]], [])
    feedback = approved(builds, second).replace(b'decision: accepted', b'decision: needs_revision')
    return_for_revision(other2, items[1], feedback, confirmed=True)
    assert decision_path(other2, items[1]['package_version']).read_bytes() == feedback
    assert revision_feedback(other2)[0][1] == feedback
    assert read_package(other2, items[1])['input.json'] and not graph_collection(other2)
    assert review_queue(owner) == ([], [])
    assert [e['status'] for e in DatasetCatalog(owner).events(ref['person_id'])] == ['accepted', 'needs_revision']


def test_remote_and_credential_boundaries(tmp_path):
    git(tmp_path, 'init', '-b', 'main')
    git(tmp_path, 'remote', 'add', 'origin', 'https://github.com/AgenticFinLab/EPG-dataset.git')
    github.check_remote(tmp_path)
    for target in ('DISABLED', 'git@github.com:AgenticFinLab/FinMycelium.git'):
        git(tmp_path, 'remote', 'set-url', '--push', 'origin', target)
        with pytest.raises(ValueError, match='origin'):
            github.check_remote(tmp_path)
    example = tmp_path/'.env.example'
    example.write_text('# personal settings\nARK_API_KEY =\nCUSTOM=preserve\n')
    save_service_key(tmp_path, 'ARK_API_KEY', 'fake-offline-key')
    save_service_key(tmp_path, 'EXA_API_KEY', 'test-exa')
    target = tmp_path/'.env'
    assert dotenv_values(target) == {'ARK_API_KEY': 'fake-offline-key', 'CUSTOM': 'preserve', 'EXA_API_KEY': 'test-exa'}
    assert target.stat().st_mode & 0o777 == 0o600 and '# personal settings' in target.read_text()
    assert 'fake-offline-key' not in example.read_text()
    before = target.read_bytes()
    for key, value in [('GITHUB_TOKEN', 'example'), ('ARK_API_KEY', 'first\nsecond')]:
        with pytest.raises(ValueError):
            save_service_key(tmp_path, key, value)
    assert target.read_bytes() == before


def test_member_batches_two_versions_from_the_workbench(draft, monkeypatch):
    from test_person_data_page import open_people
    from finmy.workbench import batch_review_page

    root, builds, first, ref = draft
    _, _, second, ref2 = second_event(root, builds)
    sent = []
    def publish(dataset, items):
        assert Path(dataset) == root
        sent.extend(i['binding']['build_task_id'] for i in items)
        return dict(url='https://github.com/AgenticFinLab/EPG-dataset/pull/42', state='OPEN', branch='review/offline')
    monkeypatch.setattr(batch_review_page, 'publish_batch', publish)
    app = open_people(builds.store, monkeypatch)
    next(b for b in app.button if b.label == '批量送审').click().run()
    key = lambda c: (c['person_id'], c['storyline_id'], c['event_id'])
    next(v for v in app.multiselect if v.label == '选择送审事件').set_value([key(ref), key(ref2)]).run()
    button = next(b for b in app.button if b.label == '送审并推送（2 个事件）')
    assert not button.disabled and not sent
    button.click().run()
    assert not app.exception and not app.error and set(sent) == {first, second}
    assert any(v.label == '打开送审 PR' for v in app.get('link_button'))


def test_supplemented_build_shares_original_and_effective_input(draft, setup):
    from test_event_collection import finish
    from finmy.workbench.catalog_actions import confirm_search, search_collection
    from finmy.workbench.review_delivery import delivery_files
    from finmy.person_epg.event.records import json_bytes
    root, builds, bid, ref = draft
    row = builds.inspect(bid)
    directory = Path(row['body']['artifact_directory'])
    effective = (directory/'input.json').read_bytes()
    _, _, search, _ = setup
    search_id, catalog = finish(setup)
    receipt = confirm_search(search, search_id, expected_revision=search.inspect(search_id)['handoff_revision'],
                             reviewer='Offline tester', confirmed=True)
    original_search = search_collection(catalog)
    base = json.loads(original_search['files']['builder-input.json'])
    raw = json_bytes(base)
    (directory/'supplement').mkdir()
    (directory/'supplement/base-input.json').write_bytes(raw)
    state_file = directory/'state.json'
    state = json.loads(state_file.read_bytes())
    state.update(original_input_sha256=digest(raw), supplement={'files': {'effective-input': digest(effective)}})
    state_file.write_bytes(json_bytes(state))
    body = dict(row['body'], input=base, input_hash=digest(base))
    builds.save(bid, 'completed', body)
    binding = reviewed_artifacts(builds.inspect(bid))['binding']
    item, = nominate_batch(builds, [(ref, binding, digest(None))])
    files = read_package(ref, item)
    assert files['base-input.json'] == raw and files['input.json'] == effective
    assert binding['input_sha256'] == digest(effective)
    submitted = delivery_files(root, [item])
    assert submitted[catalog['event_dir']+'/search/builder-input.json'] == original_search['files']['builder-input.json']
    assert 'workbench/collections/'+receipt['action_id']+'.json' in submitted
    assert any(path.startswith('workbench/search/') and path.endswith('/sources.csv') for path in submitted)
    assert not any(path.startswith('output/') for path in submitted)


def test_key_rotation_after_search_preserves_shell_overrides_and_reaches_build(tmp_path, monkeypatch):
    import os
    from unittest.mock import patch
    from finmy import local_environment
    monkeypatch.setattr(local_environment, '_loaded', {})
    with patch.dict(os.environ):
        os.environ.pop('ARK_API_KEY', None)
        path = tmp_path/'.env'
        save_service_key(tmp_path, 'ARK_API_KEY', 'test-first')
        local_environment.load_search_environment(path)
        assert os.environ['ARK_API_KEY'] == 'test-first' and not local_environment.shell_override(path, 'ARK_API_KEY')
        save_service_key(tmp_path, 'ARK_API_KEY', 'test-second')
        assert os.environ['ARK_API_KEY'] == local_environment.build_environment(path)['ARK_API_KEY'] == 'test-second'
        path.write_text('ARK_API_KEY=test-manual\n')
        assert local_environment.build_environment(path)['ARK_API_KEY'] == 'test-manual'
        for external in ('test-shell', ''):
            os.environ['ARK_API_KEY'] = external
            assert local_environment.shell_override(path, 'ARK_API_KEY')
            local_environment.load_search_environment(path)
            assert os.environ['ARK_API_KEY'] == local_environment.build_environment(path)['ARK_API_KEY'] == external
