"""Read-only acceptance gates over a private person dataset and its real package chain."""
import json

import pytest

from test_catalog_actions import draft
from test_event_collection import setup
from test_person_review_skill import filled
from finmy.dataset import catalog_event_directory
from finmy.person_epg.person_audit import audit_person, cleanup_preview, main
from finmy.search.control import task_lock
from finmy.search.state import digest
from finmy.workbench import person_decision, review_selection
from finmy.workbench.graph_collection import reviewed_artifacts
from finmy.workbench.review_package import read_package, version_directory
from finmy.workbench.review_revision import prepare_for_owner


def snapshot(root):
    return {p.relative_to(root): digest(p.read_bytes()) for p in root.rglob('*') if p.is_file()}


@pytest.fixture
def accepted(draft):
    root, builds, task, catalog = draft
    data = reviewed_artifacts(builds.inspect(task))
    binding = data['binding']
    item, = review_selection.nominate_batch(builds, [(catalog, binding, digest(None))])
    advice = filled(binding)
    item = prepare_for_owner(root, read_package(catalog, item), advice)
    version = item['package_version']
    person_decision.decide(catalog, 'accepted', version, digest(advice), 'Owner', 'Approved synthetic graph')

    # The synthetic graph predates live search. Bind its synthetic source to a v3 receipt.
    path = catalog_event_directory(catalog)/'search'
    path.mkdir(exist_ok=True)
    for name, raw in [('builder-input.json',data['input']), ('sources.csv', b'test'), ('search-summary.md', b'test')]:
        (path/name).write_bytes(raw)
    handoff = dict(search_task_id='SEARCH-test', handoff_revision='version', selection_sha256=digest({}),
                   search_input_sha256=digest(json.loads(data['input'])))
    meta = dict(catalog=catalog, format_version=3, kind='adopted_search', collection_id='test',
                input_sample_count=len(json.loads(data['input'])['samples']), input_characters=len(data['input']),
                input_sha256=digest(json.loads(data['input'])), search_handoffs=[handoff],
                file_sha256={p.name: digest(p.read_bytes()) for p in path.iterdir()})
    raw = json.dumps(meta).encode()
    (path/'manifest.json').write_bytes(raw)
    record = root/'workbench/collections/test.json'
    record.parent.mkdir(exist_ok=True)
    record.write_text(json.dumps(dict(file_sha256={'manifest.json':digest(raw)})))
    return root, catalog, binding, handoff, version


def test_pending_is_incomplete_and_no_outputs_created(setup, capsys):
    root = setup[0]
    before = snapshot(root)
    assert main(['--person','PERSON-TEST','--dataset',str(root),'--cleanup-preview']) == 1
    report = json.loads(capsys.readouterr().out)
    assert report['name'] and report['outcomes'] == {'pending':1}
    assert not report['cleanup_preview']['entries']
    assert snapshot(root) == before


def test_official_chain_and_preview_are_read_only(accepted):
    root, catalog, binding, handoff, version = accepted
    state = root/'output/builds'/binding['build_task_id']/'state.json'
    state.write_text(json.dumps(dict(json.loads(state.read_bytes()),run_id=binding['build_task_id'])))
    before = snapshot(root)
    report = audit_person(root, 'PERSON-TEST', preview=True)
    assert report['complete'], report['records']
    assert report['records'][0]['version'] == version
    assert report['totals']['actions'] and not report['totals']['errors']
    assert report['cleanup_preview']['candidate_bytes'] > 0
    assert snapshot(root) == before
    with task_lock(root/'output/workbench/builds', binding['build_task_id']):
        entry, = cleanup_preview(root, catalog, binding, handoff)
        assert entry['disposition'] == 'retain'
    state.write_text('{}')
    assert audit_person(root, 'PERSON-TEST', preview=True)['cleanup_preview']['candidate_bytes'] == 0


@pytest.mark.parametrize('change',['search', 'graph', 'package'])
def test_missing_or_changed_files_cannot_be_counted_or_cleaned(accepted, change):
    root, catalog, binding, handoff, version = accepted
    directory = catalog_event_directory(catalog)
    paths = {'search': directory/'search/builder-input.json', 'graph': directory/'epg/epg.json',
             'package': version_directory(catalog, version)/'manifest.json'}
    paths[change].write_bytes(b'{}')
    report = audit_person(root, 'PERSON-TEST', preview=True)
    assert report['outcomes'] == {'invalid':1} and not report['complete']
    assert report['records'][0]['issue'] and 'actions' not in report['totals']
    assert not report['cleanup_preview']['entries']


def test_search_preview_respects_revision_and_symlinks(accepted):
    root, catalog, binding, handoff, version = accepted
    run = root/'output/workbench/search/SEARCH-test/runs/initial'
    run.mkdir(parents=True)
    (run/'run.json').write_text(json.dumps(dict(task=dict(catalog=catalog), status='finished',
                                                handoff_revision='version')))
    (run/'builder_input.json').write_bytes((catalog_event_directory(catalog)/'search/builder-input.json').read_bytes())
    (run/'selection.json').write_text('{}')
    def search(info):
        return next(i for i in cleanup_preview(root, catalog, binding, info) if i['kind']=='search')
    assert search(handoff)['disposition'] == 'archive_candidate'
    assert search(dict(handoff,handoff_revision='other'))['disposition'] == 'retain'
    (run/'external').symlink_to(root)
    assert search(handoff)['disposition'] == 'retain'


def test_initial_and_effective_material_views_use_bound_version(accepted, draft, monkeypatch):
    from test_person_data_page import open_people
    root, catalog, binding, handoff, version = accepted
    app = open_people(draft[1].store, monkeypatch)
    assert any(t.label == '正式版原文片段' and t.value for t in app.text_area)
    assert any('初始检索' in t.value and '后续追加 0 份' in t.value for t in app.caption)
    (version_directory(catalog, version)/'input.json').write_bytes(b'{}')
    app.run()
    assert not app.exception and any('正式版输入未通过版本核对' in t.value for t in app.warning)
    assert not any(t.label == '正式版原文片段' for t in app.text_area)


def test_dropped_planned_event_blocks_person_release(accepted):
    root, catalog, binding, handoff, version = accepted
    plan = root/'person-epg/Example Person/research-plan.md'
    plan.write_text(plan.read_text().replace('## 4.', '| OMITTED | Missing |\n\n## 4.'))
    with pytest.raises(ValueError, match='编号不一致'):
        audit_person(root, 'PERSON-TEST', preview=True)
