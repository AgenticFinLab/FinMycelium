"""Check decision gaps and field-level references through the real scope preview."""

import json

from dataset_fixture import add_goal_targets
from test_dataset_workbench import find
from test_event_collection import offline, setup
from test_research_goals import behavior, goal
from test_research_scope_ui import CONFIRM, _open
from test_simulation_review import case


def test_contrast_details_before_dispatch(setup, monkeypatch):
    root, store, controller, calls = setup
    add_goal_targets(root, [goal()], [case(), case('b', 'second', choice='decline')])
    app = _open(store, monkeypatch)
    find(app.selectbox, '本次模拟用途').set_value('join').run()
    assert not app.exception
    assert any('独立过程 2 · 对照 1' in c.value for c in app.caption)
    assert any('相似条件下选择不同' in t.value for t in app.text)
    assert any('Moving expense' in t.value for t in app.text)


def test_only_uncovered_behaviors_need_a_new_purpose(setup, monkeypatch):
    root, store, controller, calls = setup
    goals = [goal(), goal('report', behavior_types=['writing'])]
    targets = [behavior(), behavior('memo', behavior_type='writing'),
               behavior('advice', behavior_type='consultation'),
               behavior('title', behavior_type='office', priority='background')]
    add_goal_targets(root, goals, targets)
    app = _open(store, monkeypatch)
    note, = [c.value for c in app.caption if '尚无用途覆盖' in c.value]
    assert 'advice（consultation）' in note and '另拟用途' in note
    assert 'memo' not in note and 'title' not in note
    find(app.selectbox, '本次模拟用途').set_value('join').run()
    picker = find(app.selectbox, '本次研究目标')
    assert len(picker.options) == 1 and '研究候选' in picker.options[0]
    picker.set_value('accept').run()
    assert any('决策细节待查 · 可选项、约束' in c.value for c in app.caption)
    assert any('未逐项标注来源' in t.value and '本用途缺失项 · 无' in t.value for t in app.text)
    assert not app.exception and not app.error and not controller.tasks() and not calls


def test_changed_observation_sources_are_visible_even_when_the_action_is_unchanged(setup, monkeypatch):
    root, store, controller, calls = setup
    links = dict(information=['SRC01'], action=['SRC01', 'SRC02'])
    target = behavior(observation_sources=links)
    target['evidence'].append(dict(source_id='SRC02', locator='Item 2', support='Acceptance'))
    path = add_goal_targets(root, [goal()], [target])
    app = _open(store, monkeypatch)
    find(app.selectbox, '本次模拟用途').set_value('join').run()
    find(app.selectbox, '本次研究目标').set_value('accept').run()
    assert any('实际行动 · The person accepted. 〔SRC01、SRC02〕' in t.value for t in app.text)
    find(app.checkbox, CONFIRM).check()
    find(app.button, '保存检索任务').click().run(timeout=30)
    assert not app.error and not app.exception
    original = path.read_text(encoding='utf-8')
    path.write_text(original.replace(json.dumps(links), json.dumps(dict(links, action=['SRC02']))),
                    encoding='utf-8')
    app = _open(store, monkeypatch, '重新检索')
    find(app.selectbox, '本次模拟用途').set_value('join').run()
    find(app.selectbox, '本次研究目标').set_value('accept').run()
    changes, = [table.value for table in app.table if '字段' in table.value]
    assert list(changes['字段']) == ['实际行动']
    assert '〔SRC01、SRC02〕' in changes['上次'].iloc[0] and '〔SRC02〕' in changes['本次'].iloc[0]
    assert not find(app.checkbox, CONFIRM).value and not calls and not app.exception
    assert len(controller.tasks()) == 1
