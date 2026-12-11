"""Read-only event progress and shared navigation for the workbench."""
from finmy.workbench.domain import digest

STEPS = ["确认范围", "检索资料", "检查材料", "构建草稿", "审核修订", "收录导出"]


SEARCH_STATUS = {'ready': '待启动', 'running': '运行中', 'paused': '已暂停',
                 'finished': '待检查材料', 'handoff_gaps': '检索已结束 · 有缺口待核对',
                 'empty_handoff': '检索已结束 · 无可交接正文', 'missing_handoff': '交接记录待核对',
                 'limit': '达到运行上限', 'failed': '运行失败', 'excluded': '不参与构建',
                 'confirmed': '已确认用于构建', 'collected': '材料已收录'}


def search_run_status(data):
    """Display the saved handoff and its assessment independently of the runner's stop code."""
    raw = data['status']
    if raw not in {'finished', 'insufficient'}:
        return raw
    payload = data.get('builder_input')
    if not isinstance(payload, dict) or not isinstance(payload.get('samples'), list):
        return 'missing_handoff'
    if not any(isinstance(s, dict) and isinstance(s.get('content'), str) and s['content'].strip()
               for s in payload['samples']):
        return 'empty_handoff'
    selection = data.get('selection') or {}
    if selection.get('reason', data.get('stop_reason')) == 'insufficient' or selection.get('delivery_issues'):
        return 'handoff_gaps'
    coverage = selection.get('scope_coverage')
    if coverage is not None:
        return 'finished' if coverage.get('ready') else 'handoff_gaps'
    personal = selection.get('person_evidence') or {}
    if (personal.get('status') in {'limited', 'unattempted'} or any(
            c.get('status') in {'missing', 'planned', 'conflicting'} for c in selection.get('fact_checks', []))):
        return 'handoff_gaps'
    return 'finished'


def search_status_code(data, confirmed_builds=()):
    from finmy.workbench.material_status import disposition
    decision = disposition(data, confirmed_builds)
    if decision == 'excluded' or (decision in {'confirmed', 'collected'} and data['status'] not in {'ready', 'running', 'paused'}):
        return decision
    return search_run_status(data)


def search_status_label(data, confirmed_builds=()):
    code = search_status_code(data, confirmed_builds)
    return SEARCH_STATUS.get(code, code)


def event_searches(store, controller, event_id):
    records = []
    for tid in controller.tasks():
        data = controller.inspect(tid)
        if data["task"].get("event_id") == event_id:
            records.append((tid, data))
    return records


def progress(store, event_id, controller=None):
    """Approvals and executions are separate; current input wins over old graphs."""
    if store.decision(event_id, "scope") != "approved":
        return 0, "待确认范围", "确认范围"
    bundle = store.input_bundle(event_id)
    if not bundle["samples"]:
        runs = event_searches(store, controller, event_id) if controller else []
        if any(controller.active(tid) for tid, _ in runs):
            return 1, "检索中", "查看任务"
        runs = [(tid, d) for tid, d in runs if d.get("build_disposition") != "excluded"]
        if any(d.get("builder_input", {}).get("samples") for _, d in runs if d.get("builder_input")):
            return 2, "待检查检索材料", "查看任务"
        return 1, "待检索／补充资料", "开始检索"
    if store.decision(event_id, "evidence") != "approved":
        return 2, "待检查材料", "检查材料"
    from finmy.workbench.build_tasks import BuildController
    builds = BuildController(store)
    for run in builds.tasks(event_id):
        current = builds.reconcile(run["id"])
        if current["status"] in {"queued", "running"} and builds.current(current):
            return 3, "构建中", "查看构建任务"
    graphs = store.graphs(event_id)
    if not graphs or graphs[0]["input_hash"] != digest(bundle):
        return 3, "待构建" if not graphs else "输入已更新，待重新构建", "创建构建任务"
    decision = store.decision(event_id, "graph")
    if decision == "approved":
        return 5, "已收录", "收录导出"
    return 4, "需修订" if decision in {"returned", "issue"} else "待审核图", "审核修订"


def navigate(page, **values):
    import streamlit as st
    if page == '任务':
        if values.get('task-selected'):
            values.setdefault('ui-task-view', '运行记录')
        values.setdefault('task-detail-id', values.get('task-selected'))
        values.setdefault('task-tool', None)
    if page == '数据集':
        values.setdefault('dataset-local', False)
        values.setdefault('return-to-review', False)
    # Apply widget values before rendering the destination, even within the same page.
    st.session_state['navigate_to'] = page
    st.session_state['navigation-values'] = values
    st.rerun()


def open_local_event(event_id, section, *, from_review=False, **values):
    navigate('数据集', detail_id=event_id, **{'dataset-local': True, 'ui-dataset-kind': '普通事件',
             'data-action': None, 'ui-event-section-'+event_id: section, 'return-to-review': from_review}, **values)


def current_page(state):
    page = state.pop('navigate_to', None) or state.get('navigation') or '数据集'
    # Streamlit preserves active sessions across an upgrade.
    if page in ('人物', '数据'):
        state['ui-dataset-kind'] = '人物事件' if page == '人物' else '普通事件'
        state['dataset-local'] = page == '数据'
        page = '数据集'
    elif page in ('检索', '待审'):
        state['task-detail-id'] = None
        state['task-tool'] = 'search' if page == '检索' else None
        state['ui-task-view'] = '运行记录' if page == '检索' else '待处理'
        page = '任务'
    state.update(state.pop('navigation-values', {}))
    state['navigation'] = page
    return page
