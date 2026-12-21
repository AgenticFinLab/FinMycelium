"""Chinese labels for the same cost breakdown used by portable task records."""
from decimal import Decimal

import streamlit as st


LABELS = {'reported': '服务商回报', 'estimated': '估算', 'unknown': '待计价'}


def money(currency, low, high):
    prefix = {'USD': 'US$', 'CNY': '¥'}.get(currency, currency + ' ')
    def display(value):
        value = Decimal(value)
        if 0 < value < Decimal('0.000001'):
            return '<' + prefix + '0.000001'
        return prefix + (f'{value:,.6f}'.rstrip('0').rstrip('.') or '0')
    return display(low) if Decimal(low) == Decimal(high) else display(low) + '–' + display(high)


def cost_label(cost):
    if cost['status'] == 'pending':
        return '运行后统计'
    sections = []
    totals = cost['totals']
    if totals['reported'] and totals['estimated']:
        title = '已计价（含估算）' if cost['unpriced'] else '合计（含估算）'
        sections.append(title + ' ' + ' + '.join(money(c, **v) for c, v in sorted(totals['combined'].items())))
    else:
        for basis in ('reported', 'estimated'):
            group = totals[basis]
            if group:
                sections.append(LABELS[basis] + ' ' + ' + '.join(money(c, **v) for c, v in sorted(group.items())))
    if cost['unpriced']:
        sections.append(f"待计价 {cost['unpriced']} 项")
    return ' · '.join(sections) or '尚无外部调用'


def usage_label(line):
    fields = [('输入', 'input_tokens'), ('缓存', 'cached_tokens'), ('输出', 'output_tokens')]
    return ' · '.join(f"{title} {line[key]:,}" for title, key in fields if line.get(key) is not None) or '—'


def cost_panel(cost):
    with st.expander('任务费用 · ' + cost_label(cost)):
        if cost['lines']:
            if cost['totals']['reported'] and cost['totals']['estimated']:
                for basis in ('reported', 'estimated'):
                    subtotal = ' + '.join(money(c, **v) for c, v in sorted(cost['totals'][basis].items()))
                    st.caption(LABELS[basis] + '小计 ' + subtotal)
            st.dataframe([{'阶段': row['stage'], '服务': row['service'], '口径': LABELS[row['basis']],
                           '笔数': row['count'], '金额': money(row['currency'], row['low'], row['high'])
                            if row['basis'] != 'unknown' else '待计价', '说明': row['note'] or '—',
                           '用量（token）': usage_label(row),
                           '价目或回执说明': row['source'] or None} for row in cost['lines']],
                         column_config={'价目或回执说明': st.column_config.LinkColumn(display_text='查看来源')},
                         hide_index=True, width='stretch')
            st.caption(f"参考价版本 {cost['price_date']}。区间反映缓存命中量或计费时段的不确定性。"
                       "金额按原币种汇总，账户折扣、套餐及最终扣款以服务商账单为准。")
        elif cost['status'] == 'pending':
            st.caption('运行结束或暂停后可查看已记录的费用。')
        else:
            st.caption('当前任务记录中没有外部服务调用。')
