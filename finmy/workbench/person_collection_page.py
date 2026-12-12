"""Read the checked-in search handoff, accepted graph and review for one event."""
import csv
from html import escape
import io
import json

import streamlit as st
import streamlit.components.v1 as components

from .records import public_url
from .search_evidence import show_published, show_gaps
from .review_package import accepted_package
from .review_record import review_parts
from .ui import local_timestamp


def _sources(material):
    rows = csv.DictReader(io.StringIO(material['files']['sources.csv'].decode('utf-8-sig')))
    sources = {}
    for row in rows:
        sid = row['source_id'] or row['url'] or row['input_sample_id']
        entry = sources.setdefault(sid, {'title': row['title'], 'url': public_url(row['url']),
                                         'date': row['published_at'], 'samples': []})
        if row['input_sample_id'] not in entry['samples']:
            entry['samples'].append(row['input_sample_id'])
    return sources


def _downloads(files, prefix):
    with st.container(horizontal=True):
        for name, raw in files.items():
            st.download_button(name, raw, name, key=prefix+'-'+name, on_click='ignore')


def _search_details(material, sources):
    manifest = material['manifest']
    key = material['sha256']
    scope = manifest.get('research_scope') or {}
    with st.expander('检索范围与已知缺口'):
        for field, label in [('period', '时期'), ('include', '纳入范围'), ('exclude', '排除范围')]:
            if scope.get(field):
                st.write(f"**{label}**　{scope[field]}")
        handoffs = manifest.get('search_handoffs', [])
        gaps = dict.fromkeys(gap for run in handoffs for gap in run.get('gaps', []))
        if gaps:
            show_gaps(gaps)
        else:
            st.caption('交接记录未列出缺口。')
        if manifest.get('confirmation', {}).get('note'):
            st.text(manifest['confirmation']['note'])
        for run in handoffs:
            if 'builder-input.json' in material['files']:
                show_published(run, json.loads(material['files']['builder-input.json']))
            st.caption(f"检索任务 {run['search_task_id']} · 交接版本 {run['handoff_revision']}")

    if sources:
        st.caption('选中来源行可查看对应的冻结文本。')
        choices = list(sources)
        table = st.dataframe(
            [{'来源': item['title'] or item['url'] or sid, '原始链接': item['url'],
              '发布日期': item['date'], '材料数': len(item['samples'])} for sid, item in sources.items()],
            hide_index=True, width='stretch', height=min(280, 38*len(sources)+42),
            column_config={'来源': st.column_config.TextColumn(width='large'),
                           '原始链接': st.column_config.LinkColumn(display_text='打开原文')},
            on_select='rerun', selection_mode='single-row', key='frozen-sources-'+key)
        sid = choices[table.selection.rows[0]] if table.selection.rows else choices[0]
        source = sources[sid]
        st.write(source['title'] or source['url'] or sid)
        if 'builder-input.json' in material['files']:
            samples = {s['sample_id']: s['content'] for s in json.loads(material['files']['builder-input.json'])['samples']}
            ids = source['samples']
            sample = st.selectbox('冻结材料片段', ids, key='source-samples-'+key+sid) if len(ids) > 1 else ids[0]
            if sample in samples:
                st.text_area('交给 Builder 的文本', samples[sample], height=245, disabled=True,
                             key='frozen-passage-'+key+sample)
    if 'builder-input.json' not in material['files']:
        st.caption('这份历史交接只保存了检索汇总和来源清单。')
    with st.expander('下载检索交接文件'):
        _downloads(material['files'], 'collected-material-'+key)


def _official_graph(accepted):
    # Display the archived layout and evidence inspector in an isolated browsing context.
    # The build-time badge describes the draft; the verified decision supplies the display status.
    html = accepted['files']['gantt.html'].decode('utf-8-sig').replace(
        '<span>Draft · content review pending</span>', '<span>Accepted</span>', 1)
    frame = ('<style>html,body,iframe{margin:0;width:100%;height:100%;border:0;display:block}</style>'
             '<iframe title="已收录的交互式人物事件图" sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" '
             'referrerpolicy="no-referrer" srcdoc="'+escape(html, quote=True)+'"></iframe>')
    with st.container(key='person-event-viewer'):
        components.html(frame, height=850, scrolling=False)


def _effective_input(catalog, accepted, material):
    version = accepted['review'].get('package_version')
    if not version:
        st.caption('历史收录未绑定审核包，请从正式图的引文核查证据。')
        return
    try:
        _, files, manifest = accepted_package(catalog, accepted)
        payload = json.loads(files['input.json'])
        samples = payload['samples']
        registry = payload['user_query']['extras']['source_registry']
        revision = json.loads(files.get('revision.json', b'{}'))
    except (OSError, KeyError, ValueError, TypeError):
        st.warning('正式版输入未通过版本核对，请检查已收录审核包。下方仅列初始 Search 交接。')
        return
    st.markdown('**正式图使用的材料**')
    st.caption(f"审核包 {version[:12]} · 输入 {manifest['binding']['input_sha256'][:12]} · "
               f"{len(samples)} 份材料 · {sum(len(s['content']) for s in samples):,} 字符")
    if material and 'builder-input.json' in material['files']:
        initial = json.loads(material['files']['builder-input.json'])['samples']
        if initial == samples[:len(initial)]:
            st.caption(f'初始检索 {len(initial)} 份 · 后续追加 {len(samples)-len(initial)} 份')
        else:
            st.warning('初始检索与生效输入有差异，请核对版本映射。')
    if samples:
        def title(index):
            sample = samples[index]
            entry = registry.get(sample['raw_data_id'], {})
            return f"{sample['sample_id']} · {entry.get('title') or sample['raw_data_id']}"
        i = st.selectbox('生效原文', list(range(len(samples))), format_func=title, key='accepted-'+version)
        st.text_area('正式版原文片段', samples[i]['content'], disabled=True, height=205,
                     key='accepted-text-'+version+'-'+str(i))
    with st.expander('版本与修订'):
        if revision:
            st.caption(f"直接父版本 {revision['parent_version']} · 本次修改 {len(revision['changes'])} 项")
        _downloads({k: files[k] for k in ('input.json', 'base-input.json', 'revision.json') if k in files},
                   'accepted-input-'+version)


def collected_event_details(material, accepted, *, material_error='', catalog=None):
    graph = json.loads(accepted['files']['epg.json'])
    sources = _sources(material) if material else {}
    if graph['event'].get('summary'):
        st.write(graph['event']['summary'])
    if material:
        m = material['manifest']
        st.write(f"**冻结检索材料**　{len(sources)} 个来源 · {m['input_sample_count']} 份材料 · "
                 f"{m['input_characters']:,} 字符")
    st.write(f"**正式事件图**　{len(graph['stages'])} 个 Stage · {len(graph['phases'])} 个 Phase · "
             f"{len(graph['actions'])} 个 Action · {len(graph['relations'])} 条关系 · {len(graph['evidence'])} 条证据")
    chart, evidence, review = st.tabs(['正式事件图', '检索材料', '审核记录'], default='正式事件图')
    with chart:
        st.caption('点选 Action 可查看该行动的证据和来源。')
        _official_graph(accepted)
        _downloads({n: accepted['files'][n] for n in ('epg.json', 'gantt.html')}, 'person-result')
    with evidence:
        if catalog:
            _effective_input(catalog, accepted, material)
        if material:
            st.markdown('**初始检索交接**')
            _search_details(material, sources)
        elif material_error:
            st.warning(material_error)
        else:
            st.info('该事件尚无单独收录的检索交接。')
    with review:
        meta = accepted['review']
        st.write('**正式决定**　已收录')
        if meta.get('decided_at'):
            who = ' · 确认人 '+meta['decided_by'] if meta.get('decided_by') else ''
            st.caption(f"收录时间（北京时间） {local_timestamp(meta['decided_at'])}{who}")
        st.caption(f"审核人 {meta['reviewer']} · 审核时间 {meta['reviewed_at']} · 构建任务 {meta['build_task_id']}")
        _, body = review_parts(accepted['files']['review.md'])
        st.markdown(body)
        _downloads({'review.md': accepted['files']['review.md']}, 'person-result')
