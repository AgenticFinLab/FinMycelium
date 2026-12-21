"""Material confirmation and native person-event drafts in the shared workbench."""
from functools import partial
import json
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from finmy.dataset import within
from finmy.model_config import (PERSON_BUILD_STAGED_EFFORT, person_build_effort_options,
                                person_build_json_mode_supported)
from finmy.person_epg.event.runtime import EventBuildConfig, workbench_event_config
from finmy.search.state import digest
from finmy.workbench.build_tasks import BuildController
from finmy.workbench.domain import encoded
from finmy.workbench.workflow import navigate
from finmy.workbench.ui import stats, status
from finmy.workbench.model_picker import model_picker


def effort_label(value):
    if value == PERSON_BUILD_STAGED_EFFORT:
        return '按阶段（正文抽取 low，后续 high）'
    return '服务端默认' if value is None else '全程 ' + value


def create_person_build(store, controller, task_id, data):
    st.subheader('构建本条人物 event')
    st.caption('检查实际交接材料和已知缺口后保存构建任务。')
    person_build_form(store, task_id, partial(BuildController(store).create_person, controller, task_id))


def person_build_form(store, task_id, save_task):
    advanced = st.expander('调整构建配置')
    with advanced:
        model = model_picker(store.settings()['model'], 'ui-person-build-model-' + task_id, purpose='build', label='构建模型')
        automatic = st.checkbox('允许按证据缺口补搜一轮', value=EventBuildConfig.automatic_search, key='gap-search-'+task_id,
            help='先核对确认正文和同次检索缓存。仍有关键缺口时调用公共检索，最多追加 8,000 字符。')
        defaults = workbench_event_config(lm_name=model or EventBuildConfig.lm_name, automatic_search=automatic)
        json_supported = person_build_json_mode_supported(model)
        api_json_mode = st.radio('模型输出模式', [False, True] if json_supported else [False],
            format_func=lambda enabled: 'API JSON 模式' if enabled else '普通（提示词约定 JSON）',
            key='person-build-json-'+task_id+'-'+model, disabled=not json_supported,
            help='API JSON 模式当前可用于 Ark Kimi K3.1 Pro。两种模式都生成 EPG JSON，并执行相同的结构与证据检查。模式保存后固定。')
        efforts = person_build_effort_options(model)
        effort = st.selectbox('构建思考档位', efforts, format_func=effort_label, disabled=len(efforts) == 1,
            key='person-build-effort-'+task_id+'-'+model,
            help='Kimi 默认在正文抽取时用 low，在行动归并、阶段组织、关系和最终定向修正时用 high。保存后档位固定。')
        calls=st.number_input('累计模型调用上限',min_value=1,value=defaults.max_calls,
            help='整个构建共用此额度，包含重试与恢复后的调用。构建完成即停止。')
        tokens=st.number_input('每次输出 token 上限',min_value=1,value=defaults.max_new_tokens,
            help='是否包含推理 token 取决于所选模型；TokenHub 思考模式需要为推理和最终答案留出额度。')
        context=st.number_input('单次模型上下文字符上限',min_value=1,value=defaults.max_context_chars,
            help='按字符计入指令、序列化记录和本次读取的原文。请在保存任务前调整。服务端还会按 token 检查模型容量。')
        batch=st.number_input('连续正文抽取批次字符数',min_value=defaults.extraction_overlap+1,value=defaults.extraction_chars)
        local_reads=st.number_input('局部读取累计次数上限',min_value=0,value=defaults.max_read_calls)
        local_chars=st.number_input('局部读取累计字符上限',min_value=1,value=defaults.max_read_chars)
        supplement=st.checkbox('逐份抽取后，用完整交接正文补读一次', value=defaults.full_corpus_supplement,
            help='新任务默认开启，可取消。补读最多调用一次模型，计入总调用上限。Kimi 分阶段模式使用 high；完整请求超出上下文上限时跳过并记录原因。')
        repair=st.checkbox('允许最多一轮最终定向修正',value=bool(defaults.final_repair_rounds))
        by_phase = st.checkbox('按 Phase 分批审查行动关系与背景', value=defaults.relation_batch_by_phase,
            key='relation-phase-'+task_id, help='每批负责本阶段的行动。可查阅其他阶段的行动和原文，并建立有据的跨阶段关系。')
        if automatic:
            st.caption('补搜共用一轮额度，最多 2 个问题、6 次渠道请求、4 个新阅读来源、12 次检索模型调用。追加正文单独计量。')
        else:
            st.caption('使用当前已确认的检索交接正文。')
    if model:
        st.write(model + ' · ' + effort_label(effort))
        st.caption(f"{'API JSON' if api_json_mode else '普通输出'} · {'全文补读一次' if supplement else '仅逐份抽取'} · "
                   f"最多 {calls} 次模型调用 · 每次最多 {tokens:,} 输出 token")
    with st.form('person-build-create-'+task_id):
        confirmed=st.checkbox('我已检查本次实际材料与缺口，确认用于这条 event 的构建')
        if st.form_submit_button('保存人物构建任务',type='primary'):
            try:
                tid=save_task(
                    dict(lm_name=model,automatic_search=automatic,api_json_mode=api_json_mode,reasoning_effort=effort,max_calls=calls,max_new_tokens=tokens,max_context_chars=context,
                         extraction_chars=batch,full_corpus_supplement=supplement,relation_batch_by_phase=by_phase,
                         max_read_calls=local_reads,max_read_chars=local_chars,final_repair_rounds=int(repair)),
                    confirmed=confirmed)
                navigate('任务',**{'task-selected':tid,'task_event_filter':''})
            except (ValueError,OSError) as exc:
                st.error(str(exc))


def person_build_panel(store, controller, row, labels):
    tid=row['id'];body=row['body'];event=body['input']['user_query']['extras']['person_event']
    st.subheader(event['event_name']+' — '+event['person_name'])
    from .build_page import build_status
    code, label = build_status(row)
    status(label, '人物 event 构建 · '+tid)
    if code == 'accepted':
        raw_label = {'partial': '部分完成', 'completed': '完整草稿'}.get(row['status'], labels[row['status']])
        st.caption(f'原始构建：{raw_label} · 最终处理：{label}')
        if st.button('查看正式成果', icon=':material/open_in_new:', key='person-filed-'+tid):
            catalog = body['catalog']
            navigate('数据集', **{'ui-dataset-kind': '人物事件', 'ui-person-data': catalog['person_id'],
                               'ui-person-story-'+catalog['person_id']: catalog['storyline_id'],
                               'open-person-event': catalog['event_id']})
    from .cost_panel import cost_panel
    from .task_cost import build_cost
    cost_panel(build_cost(store.root, row))
    st.caption(event['storyline_name']+' · '+event['event_id']+' · '+body['person_config']['lm_name'])
    st.caption('模型输出模式：' + ('API JSON 模式' if body['person_config'].get('api_json_mode', False)
                                 else '普通（提示词约定 JSON）'))
    st.caption('构建输出：' + body['artifact_directory'])
    collected_input = body.get('provenance', {}).get('collected_input')
    if collected_input:
        st.caption(f"来自已收录检索材料 · {collected_input['directory']} · 清单 {collected_input['manifest_sha256'][:12]}")
    elif body.get('search_collection'):
        st.caption('已采用检索：' + str(Path(body['catalog']['root'])/body['search_collection']['directory']))
    st.caption('构建思考档位：' + effort_label(body['person_config'].get('reasoning_effort')))
    st.caption('关系与背景审查：' + ('按 Phase 分批' if body['person_config'].get('relation_batch_by_phase') else '按上下文容量分批'))
    run=body.get('run_state',{})
    runtime=Path(body['artifact_directory'])/'state.json'
    if runtime.is_file():
        try:
            run=json.loads(runtime.read_text())
        except (OSError, ValueError):
            st.caption('运行记录正在更新，请稍后刷新。')
    stats([('起始交接字符' if body['person_config'].get('automatic_search') else '输入正文字符',
            f"{sum(len(s['content']) for s in body['input']['samples']):,}",'已确认的原文输入'),
           ('累计模型调用',len(run.get('calls',[])),f"上限 {body['person_config']['max_calls']}"),
           ('尝试次数',run.get('attempts',0),'恢复复用有效检查点')])
    if body['person_config'].get('automatic_search'):
        supplementary_panel(tid, body, run)
    if code != 'accepted' and run.get('execution_status'):
        from finmy.person_epg.progress import inspect_progress
        try:
            overview = inspect_progress(runtime.parent, run)
            groups = overview['groups']
            if run.get('consolidation_progress'):
                counts = run['consolidation_progress']
                st.caption(f"归并进度 {counts['processed']} / {counts['total']} 组")
            if row['status'] not in {'queued', 'running', 'ready'}:
                st.info(overview['guidance'])
                if overview['corrections']:
                    st.caption(f"归并纠错回执 {overview['corrections']} 次 · 有新增采纳 {overview['effective_corrections']} 次")
                if groups:
                    with st.expander(f'待核对归并组 · {len(groups)}'):
                        st.dataframe([{'归并组': g['group'], '候选数': len(g['refs']),
                            '回执数': len(g['tasks']), '最近原因': ' / '.join(i['reason'] for i in g['latest'])}
                            for g in groups], hide_index=True, width='stretch')
                        st.caption('重复提示已按原任务归组，审核时仍须逐项核销。')
        except (OSError, ValueError, KeyError, TypeError):
            st.warning('构建回执不完整或版本不一致，请先核对原生记录。')
    if run.get('calls'):
        last=run['calls'][-1]
        progress = last.get('task_id', last.get('phase', 'unknown')) + ' · ' + last['status']
        if last.get('reasoning_effort'):
            progress += ' · 思考 ' + last['reasoning_effort']
        st.caption('最近阶段：' + progress)
    supplement = run.get('corpus_supplement')
    if supplement:
        if supplement['status'] == 'processed':
            st.caption(f"全包补读 · {supplement['samples']} 份材料 · 采用 {supplement['accepted']} 项，拒收 {supplement['rejected']} 项")
        elif supplement['status'] == 'skipped':
            st.caption('全包补读已跳过，完整请求超出本次上下文上限。')
        else:
            st.caption('全包补读的响应未通过协议检查，详细记录保存在本次任务中。')
    if run.get('execution_status'):
        st.caption('执行：'+run['execution_status']+' · 结果：'+run['result_status']+' · 绘图：'+run['render_status'])
        coverage=run.get('coverage',[])
        if coverage:
            read = sum(r.get('body_status') == 'processed' for r in coverage)
            resolved = sum(r.get('proposal_status') == 'resolved' for r in coverage)
            if all('body_status' in r and 'proposal_status' in r for r in coverage):
                st.caption(f'正文已读取 {read}/{len(coverage)} 个区间 · 提案已处置 {resolved}/{len(coverage)} 个区间')
            else:
                done = sum(r['status'] == 'processed' for r in coverage)
                st.caption(f'正文区间处理 {done}/{len(coverage)}')
    if row['status']=='ready':
        allowed=st.checkbox('允许本次构建调用模型接口',key='person-allow-'+tid)
        a,b=st.columns(2)
        if a.button('开始人物构建',disabled=not allowed,type='primary',key='person-start-'+tid):
            try:
                controller.start(tid,allow_network=allowed)
                st.rerun()
            except ValueError as exc:st.error(str(exc))
        if b.button('取消构建任务',key='person-cancel-'+tid):
            controller.cancel(tid);st.rerun()
    elif row['status'] in {'running','queued'}:
        st.info('构建在后台运行；阶段结果与用量会保存在本次运行目录。')
        pause_pending = (Path(body['artifact_directory'])/'pause_requested').is_file()
        if pause_pending:
            st.info('已请求暂停；当前调用结束并保存后，不再启动下一次模型调用。请等状态变为“已暂停”再关机。')
        if st.button('暂停构建', key='person-pause-'+tid, disabled=pause_pending,
                     help='保留检查点和累计用量，不打断当前模型响应。'):
            try:
                controller.pause_person(tid);st.rerun()
            except (ValueError,OSError) as exc:st.error(str(exc))
    elif row['status']=='completed':
        if body.get('disposition') == 'discarded':
            st.info('本次草稿已舍弃；产物与运行记录保留。')
        elif code != 'accepted':
            st.success('已保存本条 event 的原生人物 JSON 草稿，待内容与证据审核。')
    elif code != 'accepted':
        if row['status']=='paused':
            st.info('已暂停；检查点和累计用量已保存，可以关闭电脑，之后恢复原任务。')
        elif row['status'] == 'partial' and run.get('execution_status') == 'finished' and body.get('graph_schema_version') == 'person-event-1.0':
            st.info('构建已结束，仍有事项待处理。请在下方「检查与收尾」核对。')
        elif run.get('reason') == 'model_context_chars':
            st.warning('当前请求或关系审查所需材料超出本任务的上下文字符预算（model_context_chars）。普通恢复只能调整累计调用次数。'
                       '请保留原构建目录和检查点。若从同一份已收录材料新建任务，可在「调整构建配置」中提高单次上限。')
        else:
            st.warning('本次尚未完整完成：'+run.get('reason',run.get('error_type',body.get('error_type',row['status']))))
        if row['status'] in {'partial','failed','interrupted','limit','paused'}:
            if body.get('graph_schema_version') != 'person-event-1.0':
                st.info('这是历史协议任务，可查看保存的产物或重新绘图；重新构建请建立新任务。')
            cap=st.number_input('恢复后的累计调用上限',min_value=body['person_config']['max_calls'],
                                value=body['person_config']['max_calls'],key='person-resume-cap-'+tid)
            st.caption('计数保留；准备恢复不会调用模型，仍需明确启动。')
            if st.button('准备恢复构建',key='person-resume-'+tid,disabled=body.get('graph_schema_version')!='person-event-1.0'):
                try:
                    controller.prepare_person_resume(tid,max_calls=cap);st.rerun()
                except (ValueError,OSError) as exc:st.error(str(exc))
    from .collection_page import graph_collection_panel, disposition_panel
    graph_collection_panel(controller, row)
    disposition_panel(controller, row)
    if code != 'accepted' and row['status'] in {'partial', 'completed'} and body.get('disposition') != 'discarded':
        from .closure_page import closure_panel
        closure_panel(controller, row)
    if run.get('output'):
        try:
            graph_path=within(body['artifact_directory'],run['output'])
            graph=json.loads(graph_path.read_text())
            current=graph.get('schema_version')=='person-event-1.0'
            if (digest(graph_path.read_bytes()) if current else digest(graph))!=run['graph_sha256']:raise ValueError('Saved graph integrity mismatch')
            st.caption('已保存的草稿：'+str(graph_path))
            if current:
                stats([('Event',1,'固定当前事项'),('Stage',len(graph['stages']),'局面阶段'),
                       ('Phase',len(graph['phases']),'行为模式'),('Action',len(graph['actions']),'有依据的主体行动')])
            else:
                stats([('Event',len(graph['event']),'固定当前事项'),('活动',len(graph['activity']),'保留原始事实与证据'),
                       ('阶段',len(graph['stage']),'按已支持的过程组织')])
            st.download_button('下载人物 event JSON',encoded(graph),tid+'-epg.json',key='person-json-'+tid)
            st.subheader('交互式人物事件图' if current else '本条 event 的 Gantt')
            if current:
                st.caption('点击行动、背景、主体或关系，查看具体字段的依据。每段引文都可回到对应来源。')
            from finmy.person_epg.rendering import read_gantt
            try:
                html = read_gantt(body['artifact_directory'], run, current_view=current)
                label = '下载交互式事件图 HTML' if current else '下载独立 Gantt HTML'
                st.download_button(label, html, tid+'-gantt.html', 'text/html',
                                   key='person-gantt-'+tid, on_click='ignore')
                if current:
                    with st.container(key='person-event-viewer'):
                        components.html(html, height=850, scrolling=False)
                else:
                    components.html(html, height=850, scrolling=True)
            except (OSError, ValueError, KeyError):
                st.info('这份 JSON 暂无可用的配套图，可从已保存的 JSON 重新绘制。')
            if st.button('从已保存 JSON 重新绘图', disabled=row['status'] in {'ready','queued','running'}, key='person-render-'+tid):
                try:
                    result = controller.render_person(tid)
                    if result['status'] == 'completed':
                        st.rerun()
                    else:
                        st.error('绘图未完成（'+result.get('error_type','unknown')+'），JSON 与模型用量保持不变。')
                except (OSError, ValueError) as exc:
                    st.error(str(exc))
            st.caption('重新绘图使用已保存的事件图和本次构建输入，可离线完成。')
            with st.expander('原生图内容与检查结果'):
                st.json(graph,expanded=False)
                checks=within(body['artifact_directory'],run['checks'])
                st.json(json.loads(checks.read_text()),expanded=False)
        except (OSError,ValueError,KeyError) as exc:st.error(str(exc))
    elif run.get('facts'):
        with st.expander('已保存事实与未完成项'):
            facts_path=within(body['artifact_directory'],run['facts'])
            if digest(facts_path.read_bytes()) == run.get('facts_sha256'):
                st.json(json.loads(facts_path.read_text()),expanded=False)
                if run.get('checks'):
                    st.json(json.loads(within(body['artifact_directory'],run['checks']).read_text()),expanded=False)
    st.caption('结构完成与内容审核分别处理；按审核记录显式收录，原始运行保留。')
    with st.expander('本次范围、输入与运行记录'):
        st.json(event,expanded=False)
        st.write('运行目录：'+body['artifact_directory'])
        st.json(run,expanded=False)
        if not body['person_config'].get('automatic_search'):
            st.download_button('下载已确认构建输入',encoded(body['input']),tid+'-input.json',key='person-input-'+tid)
        st.download_button('下载来源交接记录',encoded(body['provenance']),tid+'-provenance.json',key='person-provenance-'+tid)


def supplementary_panel(tid, body, run):
    from hashlib import sha256
    from finmy.person_epg.event.supplement_record import read_artifact
    root = Path(body['artifact_directory'])
    ledger = run.get('supplement', {})
    with st.expander('证据缺口与补充检索', expanded=bool(ledger.get('outcome'))):
        files = ledger.get('files', {})
        if 'decision' in files:
            decision = read_artifact(root, 'decision', files['decision'])
            st.write(decision['reason'])
            for question in decision['questions']:
                st.write(question['question'])
                st.caption(question['impact'])
            search = decision['search']
            st.caption(f"追加 {decision['added_chars']:,} 字符 · 渠道请求 {search['search']}/6 · "
                       f"新读来源 {search['read_sources']}/4 · 检索模型 {search['model']}/12")
            st.json(decision['checks'], expanded=False)
        elif run.get('execution_status'):
            st.write('初稿形成后核对具体证据缺口。')
        if ledger.get('comparison'):
            raw = within(root, ledger['comparison']).read_bytes()
            if sha256(raw).hexdigest() == ledger['comparison_sha256']:
                report = json.loads(raw)
                st.table([{'组件':key, '补搜前':change['before'], '同阶段复核后':change['after_evidence_review'],
                           '收尾后':change['after'], '引用补充原文的字段':len({(r['object_id'],r['field'])
                              for r in change['supplementary_support']})}
                          for key,change in report['changes'].items()])
                st.download_button('下载补搜前后对照', raw, tid+'-comparison.json', key='person-diff-'+tid)
        if run.get('execution_status') == 'finished':
            raw = (root/'input.json').read_bytes()
            if sha256(raw).hexdigest() == run['input_sha256']:
                samples = json.loads(raw)['samples']
                material_chars = sum(len(sample['content']) for sample in samples)
                st.caption(f'本图实际输入 · {len(samples)} 个正文片段 · {material_chars:,} 字符')
                st.caption('本图绑定输入 SHA-256 · '+run['input_sha256'])
                st.download_button('下载本图完整输入',raw,tid+'-input.json',key='person-input-'+tid)
