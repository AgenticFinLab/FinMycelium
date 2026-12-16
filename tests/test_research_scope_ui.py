"""Exercise the actual Markdown, workbench preview and saved task together."""

from dataset_fixture import add_targets
from test_dataset_workbench import find
from test_event_collection import finish, offline, setup
from test_person_data_page import open_people


CONFIRM = '确认本次研究范围与保存目录'
SEEDS = '已有来源 URL（每行一个）'
QUESTION = 'Who made the decision in May 1995?'
OTHER = 'https://example.org/other'


def _plan(root):
    vote = dict(id='vote', behavior='Individual vote', period='May 1995', priority='verify',
                context='Two alternatives', attribution='Chair, vote unknown',
                limits='Only the collective tally is recorded.',
                evidence=[dict(source_id='SRC01', locator='Item 3', support='Meeting date')],
                core_questions=[QUESTION], exclude='Later statements')
    statement = dict(vote, id='statement', behavior='Later statement', period='June 1995',
                     priority='priority', leads=[dict(source_id='SRC02', purpose='Check annex')],
                     core_questions=[dict(question='What did the annex say?',
                                          target=dict(url=OTHER, page=2))])
    add_targets(root, [vote, statement, dict(vote, id='other', priority='background', behavior='Other offices')])


def _open(store, monkeypatch, action='准备检索'):
    app = open_people(store, monkeypatch)
    find(app.button, action).click().run()
    assert not app.exception
    return app


def test_target_switch_and_scope_edits_clear_confirmation(setup, monkeypatch):
    root, store, controller, calls = setup
    _plan(root)
    app = _open(store, monkeypatch)
    picker = find(app.selectbox, '本次研究目标')
    assert picker.value is None and len(picker.options) == 3
    assert any('仅作背景' in c.value and 'Other offices' in c.value for c in app.caption)
    assert not any(b.label == '保存检索任务' for b in app.button)
    picker.set_value('statement').run()
    assert OTHER in find(app.text_area, SEEDS).value
    assert any('p. 2' in item.value for item in app.text)
    find(app.checkbox, CONFIRM).check().run()
    find(app.selectbox, '本次研究目标').set_value('vote').run()
    assert not find(app.checkbox, CONFIRM).value
    assert 'May 1995' == find(app.text_input, '本次研究时期').value
    assert 'Later statements' == find(app.text_area, '本次排除范围').value
    assert OTHER not in find(app.text_area, SEEDS).value
    assert any(QUESTION in item.value for item in app.text)
    assert any('collective tally' in item.value for item in app.text)
    for widget, label, value in [('text_input', '本次研究时期', '1 May 1995'),
                                 ('text_area', '本次纳入范围', 'Only the roll call'),
                                 ('text_area', SEEDS, 'https://example.org/new')]:
        find(app.checkbox, CONFIRM).check().run()
        find(getattr(app, widget), label).set_value(value).run()
        assert not find(app.checkbox, CONFIRM).value
    find(app.button, '保存检索任务').click().run()
    assert not controller.tasks() and not app.exception
    find(app.checkbox, CONFIRM).check()
    find(app.button, '保存检索任务').click().run(timeout=30)
    assert not app.exception and not app.error
    tid, = controller.tasks()
    task = controller.inspect(tid)['task']
    assert task['catalog']['target_id'] == 'vote' and task['catalog']['target_sha256']
    assert task['core_questions'] == [QUESTION] and task['research_scope']['period'] == '1 May 1995'
    assert task['seed_urls'] == ['https://example.org/new'] and not calls
    app = _open(store, monkeypatch, '重新检索')
    find(app.selectbox, '本次研究目标').set_value('statement').run()
    assert any('与最近一次检索不同' in item.value for item in app.warning)
    assert not find(app.checkbox, CONFIRM).value and not app.exception


def test_general_is_explicit_and_has_no_personal_requirements(setup, monkeypatch):
    root, store, controller, calls = setup
    _plan(root)
    app = _open(store, monkeypatch)
    find(app.selectbox, '本次研究目标').set_value('general').run()
    assert OTHER not in find(app.text_area, SEEDS).value
    find(app.checkbox, CONFIRM).check()
    find(app.button, '保存检索任务').click().run(timeout=30)
    assert not app.exception and not app.error
    tid, = controller.tasks()
    task = controller.inspect(tid)['task']
    assert not task.get('core_questions') and QUESTION not in task['query_text'] and not calls


def test_new_plan_does_not_relabel_original_collection(setup, monkeypatch):
    from finmy.workbench.build_tasks import BuildController
    from finmy.workbench.catalog_actions import confirm_search, search_collection

    root, store, controller, _ = setup
    tid, ref = finish(setup)
    confirm_search(controller, tid, expected_revision=controller.inspect(tid)['handoff_revision'],
                   confirmed=True, reviewer='Tester')
    before = search_collection(ref)
    _plan(root)
    app = open_people(store, monkeypatch)
    assert any('历史材料缺少目标确认记录' in c.value for c in app.caption)
    find(app.button, '用已收录材料创建构建').click().run()
    next(c for c in app.checkbox if '我已检查本次实际材料' in c.label).check()
    find(app.button, '保存人物构建任务').click().run(timeout=30)
    assert not app.exception and not app.error
    row, = BuildController(store).tasks()
    assert 'target_id' not in row['body']['catalog']
    assert search_collection(ref)['files'] == before['files']
