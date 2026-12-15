"""Search preparation and review in the existing local workbench."""
import json
from dataclasses import asdict
from pathlib import Path

import streamlit as st
from finmy.workbench.model_picker import model_picker
from finmy.workbench.search_settings import research_policy_panel

from finmy.search.control import SearchController
from finmy.search.state import SearchConfig, SearchState, digest
from finmy.search.sources import SourceStore
from finmy.workbench.domain import display_name
from finmy.workbench.search_defaults import BUDGET_FIELDS, MODEL_ASSESSMENTS, load_defaults, request_preview, finalization_label, runtime_timeouts, with_timeout_values
from finmy.workbench.workflow import navigate, open_local_event, SEARCH_STATUS as STATUS, search_run_status, search_status_label
from finmy.workbench.search_process import render_process, PROVIDERS
from finmy.workbench.ui import heading, status as show_status, stats, empty
from finmy.workbench.search_history import budget_policy_label, experiment_runs
from finmy.workbench.material_status import confirmed_builds, saved_confirmations
from .cost_panel import cost_panel
from .research_scope import choose_target, show_changes, show_target
from .task_cost import search_cost
from .search_evidence import show_core, show_gaps, show_presentation


@st.cache_resource
def get_controller(root):
    return SearchController(root, env_file=Path(__file__).resolve().parents[2]/'.env')


def task_panel(controller, task_id, store, read_only=False, data=None):
    data = {**(data or controller.inspect(task_id)), "task_id": task_id}
    active = controller.active(task_id)
    st.subheader(data['task']['target_name'])
    catalog = data['task'].get('catalog')
    if catalog:
        st.caption(f"目录 event：{catalog['event_id']} · {catalog['event_dir']}")
        if catalog['kind'] == 'person_event':
            show_target(data['task'])
            st.info('人物任务固定当前 event；检查实际材料后，可保存独立的原生人物构建任务。')
        summary_panel(controller, task_id, data, active=active, read_only=read_only)
    adopted = confirmed_builds(task_id, data, saved_confirmations(store.root))
    show_status(search_status_label(data, adopted), '检索 · ' + task_id[:12])
    cost_panel(search_cost(controller.root / task_id / 'runs/initial', data, active=active))
    if adopted:
        st.caption('当前交接版本已确认用于构建：' + '、'.join(adopted))
    excluded = data.get('build_disposition') == 'excluded'
    if not read_only:
        label = ('恢复参与构建' if adopted else '恢复为待检查') if excluded else '不参与构建'
        if st.button(label, key='build-disposition-'+task_id, disabled=active,
                     help='保留材料与用量；不撤销已有构建或已纳入的资料，可随时恢复。'):
            try:
                controller.set_build_disposition(task_id, 'pending' if excluded else 'excluded')
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))
    if excluded:
        run_status = search_run_status(data)
        st.caption('已标记不参与构建，保留结果供查看与下载。检索运行状态：' + STATUS.get(run_status, run_status))
        read_only = True
    if catalog:
        from .collection_page import search_collection_panel
        search_collection_panel(controller, task_id, data, active=active, read_only=read_only)
    providers = ' / '.join(PROVIDERS.get(p, p) for p in data['config']['providers'])
    st.caption(providers + ' · ' + ('简单搜索' if data.get('mode') == 'simple' else data['config'].get('lm_name') or '未设置模型'))
    ended = data['status'] in {'finished', 'insufficient'}
    if not read_only and not ended:
        if not data['config']['allow_network']:
            st.caption('此任务尚未允许外部调用，可在概览的“调整运行上限”中开启。')
        with st.container(horizontal=True, vertical_alignment='center'):
            if active:
                if st.button('暂停', key='pause-'+task_id):
                    controller.pause(task_id)
                    st.info('已请求暂停；当前请求结束后保存状态。')
            else:
                if st.button('开始／继续', key='start-'+task_id, type='primary', disabled=data['status']=='failed'):
                    try:
                        controller.start(task_id)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
                if st.button('重试', key='retry-'+task_id, disabled=data['status']!='failed',
                             help='继续失败的原任务，保留已有材料和累计用量。'):
                    try:
                        controller.start(task_id)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
    sources = data['sources']
    complete = data.get('complete_material')
    selection = data.get('selection')
    samples = (data.get('builder_input') or {}).get('samples', [])
    stats([
        ('候选来源', len(sources), '去重 URL'),
        ('已保存正文', sum(bool(s.get('version')) for s in sources.values()), '包含部分正文'),
        ('完整材料来源', len(complete['selected']) if complete else '—', '预算裁减前的选择' if complete else '当前记录未生成完整材料'),
        ('实际交接来源', len({s['raw_data_id'] for s in samples}) if selection else '—', '本次 Builder 输入'),
    ])
    overview, materials, process = st.tabs(['概览', '资料与交接', '运行记录'], default='资料与交接' if selection else '概览')
    with overview:
        st.markdown('**研究要求**')
        st.write(data['task']['query_text'])
        if data.get('stop_reason'):
            reasons={'fixed_queries_completed':'固定查询已完成', 'user_pause':'手动暂停', 'checkpoint':'到达检查点',
                     'model_context_limit':'上下文达到长度上限', 'model_limit':'达到模型调用上限',
                     'configuration_error':'接口鉴权或配置有误，修正后可重试',
                     'embedding_unavailable':'Embedding 连接失败，已重试两次并保存进度；点击“开始／继续”恢复',
                     'repeated_invalid_action':'连续执行错误，任务已停止', **MODEL_ASSESSMENTS}
            label = '模型材料判断：' if data['stop_reason'] in MODEL_ASSESSMENTS else '停止原因：'
            st.caption(label + reasons.get(data['stop_reason'], data['stop_reason']))
            if finalization_label(data):
                st.caption('程序收尾原因：' + finalization_label(data))
            if data['stop_reason']=='configuration_error':
                st.error((data.get('feedback') or {}).get('hint', '请检查接口配置后重试。'))
        st.markdown('**累计用量 / 上限**')
        stats([('搜索请求', f"{data['usage']['search']} / {data['config']['max_search_requests']}", '按每家服务计数'),
               ('阅读来源', f"{len(data['read_sources'])} / {data['config']['max_read_sources']}", '不同来源'),
               ('模型请求', f"{data['usage']['model']} / {data['config']['max_model_calls']}", '搜索侧模型')])
        st.caption('上限使用率不代表检索完成度；重试会保留已有材料和累计用量。')
        with st.expander('范围、模型与原始配置'):
            st.json({'task_id':task_id, 'task':data['task'], 'config':data['config']}, expanded=False)
        if not read_only:
            with st.expander('调整运行上限'):
                with st.form('limits-'+task_id):
                    values = {}
                    cols = st.columns(2)
                    fields = [(k, label, data['config'][k]) for k, label in BUDGET_FIELDS
                              if k in ('max_search_requests','max_read_sources','max_model_calls','max_model_context_chars')]
                    for i,(field,label,value) in enumerate(fields + runtime_timeouts(data)):
                        values[field] = cols[i%2].number_input(label, min_value=1, value=value, key=task_id+field)
                    st.caption('网络超时按单次请求生效。部分正文补抓最多 20 秒，模型流另有超时。')
                    enabled = st.checkbox('允许此任务调用外部接口', value=data['config']['allow_network'], key='enabled-'+task_id)
                    if st.form_submit_button('保存运行上限', disabled=active):
                        try:
                            controller.configure(task_id, with_timeout_values(data['config'], {**values,'allow_network':enabled}))
                            st.success('配置已修订，累计调用次数保留。')
                        except ValueError as exc:
                            st.error(str(exc))
    with materials:
        material_panel(controller, task_id, store, data, active, read_only=read_only)
    with process:
        render_process(controller, task_id, data, read_only=read_only)


def summary_panel(controller, task_id, data, *, active, read_only):
    summary = data.get('summary', {})
    with st.expander('数据集检索汇总', expanded=summary.get('status') == 'failed'):
        if summary.get('status') == 'saved':
            st.success('检索汇总已自动保存到 output')
            st.code(summary['path'], language=None)
        elif summary.get('status') == 'failed':
            st.warning('检索结果已保存，汇总未写入 output：' + summary.get('error', '未知原因'))
        else:
            st.caption('检索结束后自动保存到 EPG-dataset/output/search/ 下本 event 的汇总；不自动启动构建。')
        # Show this task's local report, even if a later task updated the catalog summary.
        local = controller.root / task_id / 'runs/initial/search-summary.md'
        if local.is_file():
            report = local.read_text(encoding='utf-8')
            st.markdown(report)
            st.download_button('下载本次检索汇总', report, file_name='search-summary.md', mime='text/markdown', key='summary-download-'+task_id)
        if not read_only and not active and data['status'] in {'finished','insufficient','limit','failed'}:
            if st.button('重新保存汇总', key='summary-retry-'+task_id):
                try:
                    controller.save_summary(task_id)
                    st.rerun()
                except (ValueError, OSError) as exc:
                    st.error(str(exc))


def material_panel(controller, task_id, store, data, active, read_only=False):
    from finmy.search.handoff import presentation_counts
    selection = data.get('selection')
    if selection:
        show_presentation(presentation_counts(selection))
        st.caption(f"实际交接 {selection['material_chars']:,} / {selection['max_material_chars']:,} 字符 · " + ("完整材料保留预算遗漏的原文" if data.get("complete_material") else "原始正文保存在来源记录中"))
        checks = selection.get('fact_checks', [])
        gaps = selection.get('gaps', [])
        with st.expander('本轮材料覆盖与待核对事项'):
            coverage = selection.get('scope_coverage')
            if coverage:
                required = [r for r in coverage['requirements'] if r.get('required', True)]
                supported_core = sum(r['status'] == 'supported' for r in required)
                st.write(f'有交接原文支持的核心问题：{supported_core} / {len(required)}')
                from finmy.search.receipt import locate
                try:
                    local = SearchState(controller.root, task_id)
                    rows = locate(local, selection, data['builder_input'], coverage)
                    show_core(rows, data['builder_input'])
                except (KeyError, IndexError, ValueError, OSError, TypeError):
                    st.warning('无法在本机复核原始坐标，请检查冻结版本与收录回执。')
            if checks:
                supported = sum(c['status'] == 'supported' for c in checks)
                st.write(f'交接包中有支持记录的事项 {supported} / {len(checks)} 项。此判断限于本次核对过的事项和材料。')
                states = {'planned': '待查', 'missing': '尚缺依据', 'conflicting': '来源有分歧'}
                for check in checks:
                    if check['status'] in states:
                        st.write(f"{states[check['status']]} · {check['question']}")
                        st.caption(check.get('detail', ''))
            else:
                st.caption('本次没有逐项核对记录，覆盖程度需结合交接正文判断。')
            personal = selection.get('person_evidence') or {}
            if personal.get('status') in {'limited', 'unattempted'} and personal.get('detail'):
                st.write('人物参与的依据')
                st.caption(personal['detail'])
        if not read_only and data['task'].get('event_id') and st.button('纳入事件待审资料',disabled=active,key='adopt-'+task_id,type='primary',icon=':material/fact_check:'):
            from finmy.workbench.search_bridge import adopt_sources
            try:
                added=adopt_sources(controller,task_id,store)
                open_local_event(data['task']['event_id'], '资料与输入', notice=f'新增 {added} 份待审资料，请在资料与输入页签检查并确认。')
            except ValueError as exc:st.error(str(exc))

    sources=data['sources']
    if not sources:st.info('尚未取得来源。')
    else:
        st.dataframe([{'标题':s['title'],'URL':s['url'],'状态':{'success':'已获取','partial':'部分正文','unread':'未读取','empty':'无正文','fetch_failed':'获取失败','parser_failed':'解析失败'}.get(s['status'],s['status']),
                       '发现记录':len(s['discoveries'])} for s in sources.values()],hide_index=True,width='stretch')
        with st.expander('查看原文与出处'):
            sid=st.selectbox('来源',list(sources),format_func=lambda k:sources[k]['title'] or sources[k]['url'],key='source-'+task_id)
            entry=sources[sid]
            st.text(entry['url'])
            if entry.get('version'):
                try:
                    doc=SourceStore(SearchState(controller.root,task_id)).document(sid)
                    st.caption('来源版本：'+doc['version'])
                    st.text_area('已保存原文','\n\n'.join(b['text'] for b in doc['blocks']),height=220,disabled=True,key='text-'+task_id+sid)
                except ValueError as exc:st.error(str(exc))
            else:st.caption('该来源尚无可用正文。')
    source_assembly_preview(controller, task_id, data, active, read_only=read_only)
    complete=data.get('complete_material')
    if complete:
        from finmy.search.handoff import materialize_complete
        st.caption(f"完整交接材料：{len(complete['selected'])} 份来源 · {complete['material_chars']} 字符；本次输入的遗漏仍保留在完整材料中。")
        try:
            full=materialize_complete(SearchState(controller.root,task_id),complete)
            st.download_button('下载完整交接正文',json.dumps(full,ensure_ascii=False,indent=2),file_name=task_id+'-complete-material.json',mime='application/json',key='complete-download-'+str(controller.root/task_id))
        except ValueError as exc:
            st.error(str(exc))
    selection=data['selection']
    if selection:
        st.caption('本次交接策略：' + budget_policy_label(selection))
        if selection.get('mode') == 'sources' and not selection['omitted']:
            st.caption('所选完整材料已全部放入预算，本次未裁减正文。')
        show_gaps(selection['gaps'])
        unit = '份来源' if selection.get('mode') == 'sources' else '段'
        st.caption(f"采用 {len(selection['selected'])} {unit} · 遗漏记录 {len(selection['omitted'])} 项 · {selection['material_chars']} 字符")
        st.download_button('下载 Builder 输入',json.dumps(data['builder_input'],ensure_ascii=False,indent=2),
                           file_name=task_id+'-builder-input.json',mime='application/json',key='download-'+task_id)
        if data['task'].get('catalog', {}).get('kind') == 'person_event':
            if not read_only:
                from finmy.workbench.person_build_page import create_person_build
                create_person_build(store, controller, task_id, data)
        else:
            st.caption('当前保存的交接版本。纳入事件后，在资料页确认实际输入，再创建构建任务。')
        if not read_only:
            with st.expander('调整本次输入长度并重新组装'):
                length=st.number_input('本次 Builder 输入字符上限',min_value=1,value=selection['max_material_chars'],key='length-'+task_id)
                if st.button('重新组装',disabled=active,key='assemble-'+task_id):
                    controller.reassemble(task_id,length)
                    st.rerun()
        with st.expander('筛选与遗漏记录'):st.json(selection)


def source_assembly_preview(controller, task_id, data, active, read_only=False):
    from finmy.search.handoff import prepare_complete_sources, derive_input
    candidates = [sid for sid, entry in data['sources'].items() if any(
        r['version'] == entry.get('version') and r['end'] > r['start'] for r in entry.get('read_ranges', []))]
    if not candidates:
        return
    key = str(controller.root / task_id)
    with st.expander('高级：人工选择来源与组装预览'):
        st.caption('先完整组织所选来源正文，再生成本次预算输入。能够放入预算时保留全文；超出预算时为各来源分配基础配额并共享剩余空间，保留原文段落并记录遗漏。预览不会改写已保存材料。')
        with st.form('source-package-'+key):
            kept = st.multiselect('保留来源', candidates, default=candidates,
                                   format_func=lambda sid:data['sources'][sid]['title'] or data['sources'][sid]['url'])
            limit = st.number_input('预览输入字符上限', min_value=1, value=data['config']['max_builder_material_chars'])
            if st.form_submit_button('组装预览', disabled=active):
                try:
                    state = SearchState(controller.root, task_id)
                    full, complete = prepare_complete_sources(state, kept, reason='manual_preview',
                        gaps=['人工选择来源的离线组装预览；尚未进行语义完整性验收'])
                    payload, record = derive_input(state, complete, max_chars=limit)
                    st.session_state['complete-package-result-'+key] = (payload, record, full, complete)
                except ValueError as exc:
                    st.error(str(exc))
        result = st.session_state.get('complete-package-result-'+key)
        if result:
            payload, record, full, complete = result
            st.markdown('**完整交接材料**')
            st.caption(f"{len(full['samples'])} 份来源 · {complete['material_chars']} 字符；仅清理和去重，未按输入预算裁减。")
            st.download_button('下载完整交接正文',json.dumps(full,ensure_ascii=False,indent=2),file_name=task_id+'-complete-preview.json',mime='application/json',key='complete-preview-download-'+key)
            st.markdown('**本次 Builder 输入**')
            st.caption(f"上次组装结果：{len(payload['samples'])} 份来源 · {record['material_chars']} 字符。修改选择后请重新组装。")
            if record['omitted']:
                st.warning(f"有 {len(record['omitted'])} 份来源的全部或部分正文未纳入本次输入；有正文的预算遗漏仍在完整材料中，请检查清单。")
            adopted = {item['source_id']:item for item in record['selected']}
            omitted = {item['source_id'] for item in record['omitted']}
            duplicate = {item['source_id'] for item in record['duplicates']}
            st.dataframe([{'来源':data['sources'][sid]['title'] or data['sources'][sid]['url'],
                           '保留情况':('部分段落' if sid in omitted else '全部已获取正文') if sid in adopted else ('重复来源复用' if sid in duplicate else '未纳入'),
                           '交接字符':adopted.get(sid,{}).get('material_chars',0)}
                          for sid in record['source_ids']],hide_index=True,width='stretch')
            if payload['samples'] and not read_only:
                if st.button('保存预览为当前交接版本', disabled=active, key='save-preview-'+key):
                    from finmy.workbench.search_bridge import save_preview
                    try:
                        save_preview(controller, task_id, complete, record['max_material_chars'])
                        st.session_state.pop('complete-package-result-'+key, None)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
            if payload['samples']:
                st.download_button('下载本次组装输入', json.dumps(payload,ensure_ascii=False,indent=2),file_name=task_id+'-source-package.json',mime='application/json',key='source-package-download-'+key)
            st.download_button('下载来源与遗漏清单', json.dumps(record,ensure_ascii=False,indent=2),file_name=task_id+'-source-selection.json',mime='application/json',key='source-selection-download-'+key)
            with st.expander('核对保留与遗漏'):
                st.json(record)


def search_page(store):
    title, auxiliary = st.columns([4, 1], vertical_alignment='center')
    with title:
        heading('独立与批量检索', '输入独立研究问题，或选择已确认范围的本机普通事件。')
    with auxiliary:
        with st.popover('辅助工具', icon=':material/history:'):
            show_history = st.checkbox('历史实验回看（只读）', key='ui-search-history')
    if show_history:
        st.subheader('历史实验回看')
        st.caption('读取本机已有记录，不启动调用或改写实验文件。')
        records = experiment_runs(Path(__file__).resolve().parents[2])
        if not records:
            empty('暂无本地实验记录', '日常检索任务请在任务中心查看。')
            return
        index = st.selectbox('选择实验',range(len(records)),format_func=lambda i:records[i]['label'])
        record = records[index]
        task_panel(get_controller(str(record['root'])),record['task_id'],store,read_only=True)
        return
    search_form(store)


def search_form(store, catalog=None, previous_task=''):
    root = store.root/'search'
    controller = get_controller(str(root))
    profile = root/'profile.json'
    defaults = load_defaults(profile)
    if catalog:
        chosen = []
        event_id = ''
        case_key = 'ui-search-catalog-' + digest([catalog['snapshot_sha256'], previous_task])[:16] + '-'
        if catalog.get('research_targets'):
            try:
                catalog = choose_target(catalog, case_key+'target')
            except (OSError, ValueError) as exc:
                st.error(str(exc))
                return
            if catalog is None:
                return
            case_key += digest([catalog.get('goal_id'), catalog['target_id']])[:16] + '-'
        elif catalog['kind'] == 'person_event':
            st.caption('个人行为目标未评估，沿用通用事件研究。')
        event = {'description':catalog['description'], 'keywords':catalog['key_words'], 'source_hints':catalog['seed_urls']}
    else:
        selected_ids = st.session_state.pop('search_event_ids', None)
        if selected_ids is not None or st.session_state.get('ui-search-origin') == '普通事件主表':
            st.session_state['ui-search-origin'] = '本机普通事件'
        origin = st.radio('任务来源', ['独立研究', '本机普通事件'], horizontal=True, key='ui-search-origin')
        chosen = []
        events = {}
        if origin == '本机普通事件':
            events = {e['event_id']: e for e in store.events()}
            if selected_ids is not None:
                st.session_state['ui-search-events'] = [eid for eid in selected_ids if eid in events]
            chosen = st.multiselect('选择本机事件（可批量）', list(events),
                format_func=lambda k: display_name(events[k]), key='ui-search-events', placeholder='选择一个或多个事件')
            if not chosen:
                st.caption('选择事件后可保存检索任务。可在「数据集 → 普通事件 → 本机事件记录」中维护事件并确认范围。')
                return
        event_id = chosen[0] if chosen else ''
        event = events.get(event_id, {})
        case_key = 'ui-search-draft-' + digest(chosen)[:16] + '-'
    config_key = case_key + digest(defaults)[:12] + '-'
    is_batch = len(chosen)>1
    left, right = st.columns([7, 3])
    with left:
        fields = st.container(border=True, key="search-fields")
        advanced = st.expander('调整配置')
        with fields:
            st.subheader('研究对象与范围')
            if is_batch:
                st.info(f'已选择 {len(chosen)} 个事件，各自采用主表中的名称、研究要求与范围。')
            if catalog:
                from finmy.dataset import search_task, target_digest
                period = st.text_input('本次研究时期',catalog['period'],key=case_key+'period')
                scope_include = st.text_area('本次纳入范围',catalog['scope_include'],key=case_key+'include')
                scope_exclude = st.text_area('本次排除范围',catalog['scope_exclude'],key=case_key+'exclude')
                st.caption('修改仅用于本次任务。活动时期不会自动变成资料发表日期筛选。')
                query = ''
                if scope_include.strip() and catalog['description'].strip():
                    try:
                        preview = search_task(catalog,period=period,include=scope_include,exclude=scope_exclude)
                    except ValueError as exc:
                        st.error(str(exc))
                        return
                    query = preview['query_text']
                    if catalog.get('research_targets'):
                        show_target(preview)
                        st.caption(f"保存目录 · {catalog['event_dir']}")
                        if previous_task:
                            show_changes(root, previous_task, preview)
                with st.expander('实际搜索要求预览'):
                    st.text(query or '请补齐研究范围与主表中的事件说明。')
            elif is_batch:
                kind, name, query = 'event', '', ''
                st.write('、'.join(display_name(events[eid]) for eid in chosen))
            else:
                kind = st.selectbox('对象类型',['event','person','company'],format_func=lambda k:{'event':'事件','person':'人物','company':'公司'}[k],key=case_key+'kind',disabled=is_batch)
                name = st.text_input('研究对象',display_name(event) if event else '',key=case_key+'name',disabled=is_batch)
                query = st.text_area('研究要求',event.get('description',''),height=140,key=case_key+'query',disabled=is_batch,placeholder='描述需要查明的行动、参与者、交易和时间范围。')
        with advanced:
            mode = st.selectbox('检索模式',['agent','simple'],format_func=lambda k:'增强搜索' if k=='agent' else '简单搜索（固定查询）',key=config_key+'mode')
            providers = st.multiselect('搜索服务',['baidu','bocha','exa'],default=defaults['providers'],format_func=lambda p:PROVIDERS[p]+' Search' if p=='exa' else PROVIDERS[p]+' Web Search',key=config_key+'providers')
            limits = defaults['max_results']
            count = dict(limits) if isinstance(limits, dict) else {p: limits for p in PROVIDERS}
            for provider in providers:
                count[provider] = st.number_input(PROVIDERS[provider]+' 每次查询结果上限', min_value=1, max_value=50,
                    value=count.get(provider, SearchConfig().results_for(provider)), key=config_key+'count-'+provider)
            st.caption('结果条数与 API 请求次数分别计数；三家均启用时，每组新查询计 3 次请求。')
            if event and not is_batch and not catalog:
                st.caption(f"事件覆盖：{event.get('coverage_start') or '未限定'} → {event.get('coverage_end') or '未限定'} · 资料发表时间可另行设置")
        with advanced:
            keywords = st.text_area('关键词（每行一项）','\n'.join(event.get('keywords',[])),key=case_key+'keywords') if catalog else st.text_input('关键词（逗号分隔）',','.join(event.get('keywords',[])),key=case_key+'keywords',disabled=is_batch)
            seeds = st.text_area('已有来源 URL（每行一个）','\n'.join(x for x in event.get('source_hints',[]) if x.startswith(('https://','http://'))),key=case_key+'seeds',disabled=is_batch)
            fixed = st.text_area('简单搜索查询（每行一条；留空使用对象名称与关键词）',key=case_key+'fixed',disabled=is_batch) if mode == 'simple' else ''
            include = st.text_input('限定站点（逗号分隔）',','.join(defaults['include_domains']),key=config_key+'include')
            exclude = st.text_input('排除站点（逗号分隔）',','.join(defaults['exclude_domains']),key=config_key+'exclude')
            a,b = st.columns(2)
            start = a.text_input('资料发表开始日期',defaults['publication_start'] or '',placeholder='YYYY-MM-DD',key=config_key+'start')
            end = b.text_input('资料发表结束日期',defaults['publication_end'] or '',placeholder='YYYY-MM-DD',key=config_key+'end')
            st.caption('留空可纳入事后报道和总结；与事件发生时间不同。')
        with advanced:
            lm_name = model_picker(defaults.get('lm_name') or '', config_key+'model', purpose='search', label='搜索模型')
            options = {'provider_backoff': st.checkbox('连续连接失败时允许单个渠道短暂退避',
                value=defaults['provider_backoff'], key=config_key+'provider_backoff',
                help='仅在其他渠道有结果且连续三次连接失败时生效。最多跳过一轮，下一轮恢复探测。')}
            cols = st.columns(2)
            for i,(field,label) in enumerate(BUDGET_FIELDS):
                options[field] = cols[i%2].number_input(label,min_value=1,value=defaults[field],key=config_key+field)
            output_tokens = st.number_input('模型单次输出 token 上限',min_value=1,value=defaults['generation_config'].get('max_tokens',SearchConfig().generation_config['max_tokens']),key=config_key+'tokens')
            generation = {**defaults['generation_config'], 'max_tokens':output_tokens}
            st.caption('模型与构建侧独立；简单搜索不调用模型。默认 Ark DeepSeek 的输出上限包含思考与答案。')
            if mode != 'simple':
                with st.popover('模型预设请求参数'):
                    try:
                        st.json(request_preview(lm_name, generation))
                    except ValueError as exc:
                        st.caption(str(exc))
    with right:
        with st.container(border=True, key="search-summary"):
            st.subheader('本次检索' if catalog else '本次任务')
            if not catalog:
                st.write(f"**{len(chosen) or 1}** 个独立检索任务")
            st.caption(' / '.join(PROVIDERS[p] for p in providers) or '请选择搜索服务')
            st.markdown('**实际交付预算**')
            st.write(f"{options['max_builder_material_chars']:,} 字符 / 事件")
            st.caption(f"累计搜索 {options['max_search_requests']} 次 · 阅读 {options['max_read_sources']} 个来源")
            if mode != 'simple':
                reader = 'BM25' if defaults['retrieval'].get('mode') == 'bm25' else '主题阅读'
                st.caption(f"搜索模型：{lm_name or '未设置'} · 正文阅读：{reader}")
                options['research_direction'] = research_policy_panel(defaults, key=config_key+'embedding')
            enabled = st.checkbox('允许启动后调用外部搜索与模型',value=False,key=config_key+'allow')
            confirmed = False
            if catalog:
                confirmation_key = case_key+'confirmed'
                if catalog.get('research_targets') and query:
                    confirmation_key += digest([target_digest(preview), preview['research_scope'], query,
                                                keywords, seeds, fixed])
                confirmed = st.checkbox('确认本次研究范围与保存目录', value=False, key=confirmation_key,
                                        disabled=bool(catalog.get('research_targets') and not query))
            st.caption('保存任务不会发起调用；明确启动后才运行。')
            save = st.button('保存检索任务',type='secondary' if catalog else 'primary',icon=':material/add:',width='stretch')
            start_search = st.button('确认并开始搜索',type='primary',icon=':material/play_arrow:',width='stretch') if catalog else False
            if save or start_search:
                try:
                    config=SearchConfig(**{**defaults,**options,'providers':providers,'max_results':count,
                        'lm_name':lm_name or None,'generation_config':generation,
                        'allow_network':enabled,
                        'include_domains':[s.strip() for s in include.split(',') if s.strip()],
                        'exclude_domains':[s.strip() for s in exclude.split(',') if s.strip()],
                        'publication_start':start or None,'publication_end':end or None})
                    if catalog:
                        from finmy.workbench.search_bridge import create_catalog_search
                        if start_search and not enabled:
                            raise ValueError('请先允许调用外部搜索与模型；也可仅保存任务')
                        tids = [create_catalog_search(store,controller,catalog,config,mode,
                            period=period,include=scope_include,exclude=scope_exclude,confirmed=confirmed,
                            keywords=[s.strip() for s in keywords.splitlines() if s.strip()],
                            seeds=[s.strip() for s in seeds.splitlines() if s.strip()],
                            queries=[s.strip() for s in fixed.splitlines() if s.strip()])]
                    else:
                        task=dict(target_type=kind,target_name=name,query_text=query,
                                  key_words=[s.strip() for s in keywords.split(',') if s.strip()],
                                  seed_urls=[s.strip() for s in seeds.splitlines() if s.strip()])
                        if fixed.strip():task['search_queries']=[s.strip() for s in fixed.splitlines() if s.strip()]
                        for key in ('coverage_start','coverage_end','scope_include','scope_exclude','aliases'):
                            if event.get(key):task[key]=event[key]
                        if event_id:task['event_id']=event_id
                        if chosen:
                            for eid in chosen:
                                if store.decision(eid, 'scope') != 'approved':
                                    raise ValueError(display_name(events[eid]) + '：请先在「本机事件记录」确认研究范围')
                        tids = []
                        for eid in chosen or [None]:
                            current = dict(task)
                            if len(chosen) > 1:
                                e = events[eid]
                                current = dict(target_type='event', target_name=display_name(e), query_text=e['description'],
                                               key_words=e['keywords'], seed_urls=[u for u in e['source_hints'] if u.startswith(('https://','http://'))])
                                for key in ('coverage_start','coverage_end','scope_include','scope_exclude','aliases'):
                                    if e.get(key): current[key] = e[key]
                            if eid:
                                current['event_id'] = eid
                                current['scope_hash'] = store.target(eid, 'scope')
                            tids.append(controller.create(current, config, mode))
                    tid = tids[0]
                    st.session_state['search-selected']=tid
                    message = f'已创建 {len(tids)} 个检索任务；点击开始后才发起调用。'
                    if start_search:
                        try:
                            controller.start(tid)
                            message = '任务已保存并开始搜索。'
                        except (ValueError,OSError) as exc:
                            message = '任务已保存，启动未完成：' + str(exc)
                    navigate('任务', **{'task-selected':tid, 'task_event_filter':'', 'notice':message})
                except (ValueError,TypeError) as exc:st.error(str(exc))
