"""Offline simulation-goal selection in the actual person event form."""

from dataset_fixture import add_goal_targets
from test_dataset_workbench import find
from test_event_collection import offline, setup
from test_research_scope_ui import CONFIRM, SEEDS, OTHER, _open


def _plan(root):
    vote = dict(id='vote', behavior='Individual vote', period='May 1995', priority='priority',
                context='Two alternatives', attribution='Named voter', limits='Reasons unknown.',
                evidence=[dict(source_id='SRC01', locator='Item 3', support='Named vote')],
                core_questions=['Which option did the voter support?'], behavior_type='voting',
                situation_id='board-meeting',
                observation=dict(information='Agenda', alternatives='A or B', constraints=None,
                                 action='Supported A', rationale=None))
    statement = dict(vote, id='memo', behavior='Later statement', behavior_type='writing',
                     evidence=[dict(source_id='SRC02', locator='Page 1', support='Authorship')],
                     core_questions=['What did the voter report later?'],
                     observation=dict(vote['observation'], action='Explained the vote'))
    goal = dict(id='roll-call', choice='Which option?', unit='One ballot', behavior_types=['voting'],
                required=['action'])
    goals = [goal, dict(goal, id='reasons', choice='Why vote this way?', required=['action', 'rationale']),
             dict(goal, id='hiring', choice='Who to hire?', behavior_types=['hiring'])]
    add_goal_targets(root, goals, [vote, statement, dict(vote, id='title', priority='background')])


def test_change_goal_for_same_target_requires_new_selection_and_confirmation(setup, monkeypatch):
    root, store, controller, calls = setup
    _plan(root)
    app = _open(store, monkeypatch)
    goal = find(app.selectbox, '本次模拟用途')
    assert goal.value is None and not any(b.label == '保存检索任务' for b in app.button)
    goal.set_value('roll-call').run()
    assert any('研究候选 1' in c.value for c in app.caption)
    assert any('另题保留' in c.value and 'Later statement' in c.value for c in app.caption)
    assert any('仅作背景' in c.value and 'title' in c.value for c in app.caption)
    target = find(app.selectbox, '本次研究目标')
    assert target.value is None and len(target.options) == 1 and '研究候选' in target.options[0]
    target.set_value('vote').run()
    assert any('实际行动 · Supported A' in t.value and '本人陈述的理由 · 未知' in t.value for t in app.text)
    find(app.text_area, SEEDS).set_value('https://example.org/custom').run()
    find(app.checkbox, CONFIRM).check().run()
    find(app.selectbox, '本次模拟用途').set_value('reasons').run()
    target = find(app.selectbox, '本次研究目标')
    assert target.value is None and '待补证' in target.options[0]
    assert any('仅待补证 1' in c.value for c in app.caption)
    target.set_value('vote').run()
    assert any('缺失项 · 本人陈述的理由' in t.value for t in app.text)
    assert find(app.text_area, SEEDS).value == 'https://example.org/appointment'
    assert not find(app.checkbox, CONFIRM).value
    find(app.checkbox, CONFIRM).check()
    find(app.button, '保存检索任务').click().run(timeout=30)
    assert not app.exception and not app.error
    tid, = controller.tasks()
    task = controller.inspect(tid)['task']
    assert task['catalog']['goal_id'] == 'reasons' and task['catalog']['target_id'] == 'vote'
    assert task['catalog']['simulation_route']['route'] == 'verify'
    assert OTHER not in task['seed_urls'] and not calls
    app = _open(store, monkeypatch, '重新检索')
    find(app.selectbox, '本次模拟用途').set_value('roll-call').run()
    find(app.selectbox, '本次研究目标').set_value('vote').run()
    assert any('与最近一次检索不同' in item.value for item in app.warning)
    assert any('模拟用途' in table.value['字段'].values for table in app.table if '字段' in table.value)
    assert not app.exception and not find(app.checkbox, CONFIRM).value


def test_no_matching_behavior_does_not_auto_select_general(setup, monkeypatch):
    root, store, controller, calls = setup
    _plan(root)
    app = _open(store, monkeypatch)
    find(app.selectbox, '本次模拟用途').set_value('hiring').run()
    assert any('没有可派发' in item.value for item in app.info)
    assert not any(b.label == '保存检索任务' for b in app.button)
    find(app.selectbox, '本次模拟用途').set_value('general').run()
    find(app.checkbox, CONFIRM).check()
    find(app.button, '保存检索任务').click().run(timeout=30)
    assert not app.exception and not app.error
    tid, = controller.tasks()
    task = controller.inspect(tid)['task']
    assert task['catalog']['target_id'] == 'general' and 'goal_id' not in task['catalog']
    assert 'core_questions' not in task and not calls
