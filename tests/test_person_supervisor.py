"""Exercise the supervisor entry in a private catalog with synthetic sources only."""
from dataclasses import asdict
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from test_event_collection import finish, setup, offline
from finmy.person_epg.supervisor import Supervisor
from finmy.person_epg.event.runtime import kimi_workbench_config
from finmy.search.state import SearchConfig, SearchState
from finmy.search import semantic_memory
from finmy.search.tools import ENDPOINTS, http_transport
from finmy.workbench.build_tasks import BuildController
from finmy.workbench.search_defaults import load_defaults


def supervisor(root):
    return Supervisor(root, 'PERSON-TEST', 'PERSON-EVENT-TEST')


def test_timeout_controls_reach_separate_clients(tmp_path, monkeypatch):
    cfg = SearchConfig.from_profile(allow_network=True, timeout=47, search_timeout=23)
    cfg.research_direction['embedding']['timeout'] = 7
    state = SearchState(tmp_path, 'test', task=dict(target_type='event', target_name='One', query_text='Scope'), config=cfg)
    for _,key in ENDPOINTS.values():
        monkeypatch.setenv(key,'fixture')
    with patch('requests.post') as post:
        for name in ('baidu','bocha','exa'):
            http_transport(name,{},cfg)
    assert [c.kwargs['timeout'] for c in post.call_args_list] == [23]*3
    assert semantic_memory.session(state).provider.timeout == 7 and cfg.timeout == 47


def test_plan_and_prepare_have_no_implicit_calls(setup):
    root, store, controller, calls = setup
    sup = supervisor(root)
    before = list(controller.tasks())
    plan = sup.plan()
    assert controller.tasks() == before and not calls
    with pytest.raises(ValueError):
        sup.prepare_search('outdated')
    result = sup.prepare_search(plan['scope_sha256'])
    data = controller.inspect(result['search_id'])
    assert not data['config']['allow_network']
    assert data['config'] == load_defaults(controller.root/'profile.json')
    assert result['status'] == 'ready' and not calls
    with pytest.raises(ValueError, match='已有检索'):
        sup.prepare_search(plan['scope_sha256'])
    with pytest.raises(ValueError, match='allow-network'):
        sup.search(result['search_id'])
    with pytest.raises(ValueError, match='allow-network'):
        sup.build('arbitrary')


def test_original_timeout_policy_survives_resume(tmp_path):
    from finmy.search.tools import SearchTools
    cfg = SearchConfig.from_profile(allow_network=True, timeout=47, search_timeout=23)
    cfg.research_direction['embedding']['timeout'] = 7
    old = SearchState(tmp_path, 'old', task=dict(target_type='event',target_name='One',query_text='Scope'), config=cfg)
    old.data.pop('timeout_policy')
    old.save()
    restored = SearchState(tmp_path, 'old')
    observed = []
    def transport(name, payload, config):
        observed.append(config.search_timeout)
        return {}
    SearchTools(restored, transport=transport).search('scope')
    assert observed == [47]*3 and semantic_memory.session(restored).provider.timeout == 47
    assert restored.config.search_timeout == 23
    assert restored.config.research_direction['embedding']['timeout'] == 7


def test_foreground_search_uses_native_worker(setup, monkeypatch):
    monkeypatch.setenv("ARK_API_KEY", "fixture")
    root, store, controller, calls = setup
    sup = supervisor(root)
    tid = sup.prepare_search(sup.plan()['scope_sha256'])['search_id']
    sup.searches = controller
    # Stub only the remote agent. The same configuration, locking and ledger are used.
    with patch('finmy.search.pipeline._run_search') as runner:
        sup.search(tid,allow_network=True)
    assert runner.call_count == 1 and not controller.threads and not calls


def test_previously_collected_input_can_be_used_without_retrieval(setup):
    from finmy.workbench.catalog_actions import confirm_search
    root, store, controller, calls = setup
    tid, catalog = finish(setup)
    confirm_search(controller, tid, expected_revision=controller.inspect(tid)['handoff_revision'],
                   reviewer='Reviewer', confirmed=True)
    sup = supervisor(root)
    collected = sup.plan()['collected']
    with pytest.raises(ValueError, match='已变化'):
        sup.use_collected('stale', 'Reviewed copy')
    bid = sup.use_collected(collected['manifest_sha256'], 'Reviewed copy')['build_id']
    def offline_build(body, directory):
        assert body['provenance']['supervisor_confirmation'] == 'Reviewed copy'
        assert body['input'] == json.loads(Path(collected['path']).read_bytes())
        return dict(state=dict(execution_status='paused', calls=[]), graph=None)
    assert sup.build(bid, executor=offline_build)['status'] == 'paused'
    assert calls == ['search']


def test_freeze_then_resume_direct_without_queue(setup):
    root, store, controller, calls = setup
    tid, catalog = finish(setup)
    sup = supervisor(root)
    m = sup.materials(tid)
    assert m['ready'] and m['revision'] and Path(m['input_path']).is_file()
    for revision, material in [('other',m['material_sha256']), (m['revision'],'other')]:
        with pytest.raises(ValueError,match='重新检查'):
            sup.freeze(tid,revision,material,'Checked original')
    assert not BuildController(store).tasks()
    prepared = sup.freeze(tid,m['revision'],m['material_sha256'],'Checked original')
    assert prepared['config'] == asdict(kimi_workbench_config())
    with pytest.raises(ValueError,match='已有构建'):
        sup.freeze(tid,m['revision'],m['material_sha256'],'Checked original')
    bid = prepared['build_id']
    builds = BuildController(store)
    seen = []
    def fake(body, directory):
        assert builds.inspect(bid)['status'] == 'running'
        assert body['execution_entry'] == 'supervisor'
        assert body['provenance']['supervisor_confirmation'] == 'Checked original'
        seen.append(body['resume'])
        state = dict(run_id=bid, config=body['person_config'], execution_status='paused', calls=[])
        (directory/'state.json').write_text(json.dumps(state))
        return dict(state=state,graph=None)
    with patch('subprocess.Popen',side_effect=AssertionError('No workbench worker')) as popen:
        # Version metadata uses git, which is independent of worker creation.
        with patch('finmy.workbench.build_tasks.code_version', return_value=builds.inspect(bid)['body']['code']):
            assert sup.build(bid,executor=fake)['status'] == 'paused'
            with pytest.raises(ValueError):
                sup.build(bid,executor=fake)
            assert sup.build(bid,executor=fake,resume=True)['status'] == 'paused'
    assert seen == [False,True] and calls == ['search']
    assert not popen.called
