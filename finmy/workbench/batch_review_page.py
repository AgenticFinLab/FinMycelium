"""Select local builds by event, then publish one review PR for the selected batch."""
import streamlit as st

from finmy.dataset import DatasetCatalog, dataset_root
from finmy.search.state import digest
from .build_tasks import BuildController
from .github_delivery import REPOSITORY, publish_batch
from .review_intake import STOPPED, has_partial_graph, member_batch, member_binding
from .review_selection import selected_review


def batch_review_panel(store):
    root = dataset_root(store.root)
    if not root:
        st.info('请先在设置中选择 EPG-dataset。')
        return
    catalog = DatasetCatalog(root)
    controller = BuildController(store)
    people = {p['person_id']: p['name'] for p in catalog.people()}
    left, right = st.columns(2)
    person = left.selectbox('按人物筛选', ['', *people], format_func=lambda key: people.get(key, '全部人物'), key='batch-person')
    events, versions = {}, {}
    statuses = {}
    for pid in ([person] if person else people):
        runs = controller.person_task_headers(catalog.root, pid)
        for run in runs:
            if run['disposition'] != 'discarded' and (run['status'] == 'completed' or
                    (run['status'] in STOPPED and has_partial_graph(run))):
                statuses[run['id']] = run['status']
                versions.setdefault((pid, run['storyline_id'], run['event_id']), []).append(run['id'])
        for row in catalog.events(pid):
            key = (pid, row['storyline_id'], row['event_id'])
            if row['status'] != 'accepted' and key in versions:
                events[key] = row
    stories = {k[:2]: row['storyline_name'] for k, row in events.items()}
    story = right.selectbox('按故事线筛选', [None, *stories], format_func=lambda key: stories.get(key, '全部故事线'))
    available = [key for key in events if not story or key[:2] == story]
    if not available:
        st.info('当前筛选下没有可送审的已保存图。')
        return
    selected = st.multiselect('选择送审事件', available, format_func=lambda k: f"{people[k[0]]} · {events[k]['event_name']} · {k[2]}",
                              key='batch-events-'+digest([root, person, story])[:16])
    choices = []
    for key in selected:
        ref = catalog.select(key[2], key[0])
        current = selected_review(ref)
        bids = versions[key]
        current_id = current['binding']['build_task_id'] if current else None
        initial = bids.index(current_id) if current_id in bids else (0 if len(bids) == 1 else None)
        bid = st.selectbox(events[key]['event_name']+' · 送审版本', bids, index=initial,
                           format_func=lambda bid: bid + (' · 待内容审核' if statuses[bid] == 'completed' else ' · 待收尾'),
                           placeholder='请选择本次构建版本', key='batch-build-'+digest([root, key])[:16])
        if bid:
            try:
                binding = member_binding(controller.inspect(bid))
                caption = f"图 {binding['graph_sha256'][:12]} · 生效输入 {binding['input_sha256'][:12]}"
                if current and 'state_sha256' not in binding and current['binding'] != binding:
                    caption += ' · 将替换当前待审版本 '+current_id
                st.caption(caption)
                choices.append((ref, binding, digest(current)))
            except (ValueError, OSError, KeyError) as exc:
                st.warning(str(exc))
    if choices and len(choices) == len(selected):
        with st.expander('本次提交文件'):
            if st.button('准备本地审核包并查看清单'):
                from .review_delivery import delivery_files
                try:
                    items = member_batch(controller, choices)
                    paths = delivery_files(root, items)
                    st.caption(f'{len(paths)} 个文件 · {sum(map(len, paths.values())) / (1024**2):.2f} MiB')
                    st.code('\n'.join(sorted(paths)), language=None)
                except (ValueError, OSError, KeyError) as exc:
                    st.error(str(exc))
    st.caption(REPOSITORY+' · 每次送审共用一个 PR，逐事件审核收录。')
    if st.button(f'送审并推送（{len(selected)} 个事件）', type='primary',
                 disabled=not selected or len(choices) != len(selected)):
        try:
            with st.spinner('正在核验文件并提交送审批次…'):
                items = member_batch(controller, choices)
                result = publish_batch(root, items)
            st.session_state['team-last-pr-'+str(root)] = result
        except (ValueError, OSError, KeyError) as exc:
            st.error(str(exc))
    if result := st.session_state.get('team-last-pr-'+str(root)):
        st.write('最近一次送审 · '+('已合并到待审队列' if result['state'] == 'MERGED' else '已交接，主管可在此 PR 审核'))
        st.link_button('打开送审 PR', result['url'])
