"""Render a small coverage summary from either local or published evidence."""
import streamlit as st


def show_presentation(counts):
    labels = {'unpresented': '已返回未展示', 'undecided': '已展示待取舍', 'unclassified': '待分类',
              'deferred': '已延后分类', 'semantic_pending': '待语义比对'}
    rows = [f"{label} {counts[key]['count']:,} 段（{counts[key]['characters']:,} 字符）"
            for key, label in labels.items() if key in counts]
    if rows:
        st.caption('交接时的阅读与分类记录 · ' + ' · '.join(rows))
        if counts.get('deferred', {}).get('count'):
            st.caption('延后分类的原文仍可入选。请结合核心引证判断材料是否充分。')


def split_gaps(gaps):
    groups = {'待核事实': [], '来源获取与恢复': [], '阅读与选材记录': []}
    for gap in dict.fromkeys(gaps):
        if gap.startswith(('Tool-returned original not presented:', 'Some saved text is outside',
                           'Marked evidence was omitted', 'No marked evidence fits')):
            key = '阅读与选材记录'
        elif gap.startswith(('Source recovery ', 'Source lead ', 'Fetch failed')):
            key = '来源获取与恢复'
        else:
            key = '待核事实'
        groups[key].append(gap)
    return groups


def show_gaps(gaps):
    for title, notes in split_gaps(gaps).items():
        if not notes:
            continue
        if title == '待核事实':
            st.markdown('**待核事实**')
            for note in notes:
                st.text('简单搜索尚未评估过程证据覆盖，请检查所收集材料。'
                        if note == 'Simple search has no semantic coverage assessment' else note)
        else:
            with st.expander(f'{title} · {len(notes)}'):
                st.text('\n\n'.join(notes))


def show_core(rows, payload):
    samples = {s['sample_id']:s['content'] for s in payload['samples']}
    for row in rows:
        st.text(row['question'])
        if row['status'] != 'supported':
            st.warning('仍缺交付原文')
        st.caption(row['detail'])
        for ref in row['evidence']:
            x, y, sid = ref['sample_start'], ref['sample_end'], ref['sample_id']
            status = '部分正文，核对上下文' if ref['status']=='partial' else '已取得正文'
            st.caption(f"{status} · {sid} [{x}, {y}) · 原文块 {ref['block']} [{ref['start']}, {ref['end']})")
            st.text(samples[sid][x:y])


def show_published(handoff, payload):
    review = handoff.get('core_review')
    if review:
        show_presentation(review.get('presentation', {}))
        show_core(review['core'], payload)
        total = review['cumulative_usage']
        if review['parents'] and total:
            st.caption(f"含 {len(review['parents'])} 个父任务 · 模型 {total['model']} 次 · 渠道 {total['search']} 次")
        elif review['parents']:
            st.caption('部分父任务用量缺失，无法给出完整合计。')
    else:
        st.caption('旧版交接没有随包保存核心判断，请结合正文及审核记录核对。')
