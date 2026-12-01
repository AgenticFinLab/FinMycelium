"""The ordinal stage row shared by the ordinary event Gantt and its preview."""

import re
from html import escape
from textwrap import wrap

import plotly.graph_objects as go

from finmy.builder.event_time import parse_event_time


def _by_index(nodes, field, id_field):
    # When an older group has no indexes at all, numbered S/E identifiers still
    # provide an order. Arbitrary identifiers and tied indexes retain source order.
    if not any(type(node.get(field)) is int and node[field] >= 0 for node in nodes):
        prefix = "S" if id_field == "stage_id" else "E"
        if all(re.fullmatch(prefix + r"\d+", node[id_field], re.I) for node in nodes):
            return sorted(nodes, key=lambda node: int(node[id_field][1:]))

    def position(item):
        original, node = item
        index = node.get(field)
        return index if type(index) is int and index >= 0 else original

    return [node for _, node in sorted(enumerate(nodes), key=position)]


def ordered_stage_groups(graph):
    return [
        (stage, _by_index(stage["episodes"], "index_in_stage", "episode_id"))
        for stage in _by_index(graph["stages"], "index_in_event", "stage_id")
    ]


def _value(field):
    return str((field.get("value") if isinstance(field, dict) else field) or "")


def boundary_hover(field, name):
    bound = parse_event_time(field)
    label = bound.label if bound else "Unknown"
    wording = []
    raw = _value(field)
    if raw and raw.lower() != "unknown" and (not bound or raw != bound.value):
        wording.append(raw)
    quotes = field.get("evidence_source_contents") if isinstance(field, dict) else None
    if isinstance(quotes, list):
        wording.extend(q for q in quotes if isinstance(q, str) and q)
    excerpts = " · ".join(escape(item) for item in dict.fromkeys(wording))
    line = f"{name}: {escape(label)}"
    return bound, f"{line}<br>{excerpts}" if excerpts else line


def _card_text(node, heading, *, episode_ids=None):
    title = _value(node.get("name"))
    hover = [f"<b>{escape(heading)}</b>", escape(title)]
    dates = []
    for key, name in (("start_time", "Start"), ("end_time", "End")):
        bound, detail = boundary_hover(node.get(key), name)
        dates.append(bound.label if bound else "Unknown")
        hover.append(detail)
    sequence = " → ".join(episode_ids or ())
    if sequence:
        hover.append("Episodes: " + escape(sequence))
    hover.extend(escape(_value(desc)) for desc in node.get("descriptions") or [])
    lines = [f"<b>{escape(heading)}</b>"]
    if episode_ids is not None:
        start, end = dates
        period = start if start == end else f"{start} → {end}"
        if period == "Unknown":
            period = "Date unknown"
        lines[0] += " · " + escape(period)
    lines.extend(escape(line) for line in wrap(title, width=35, max_lines=2, placeholder="…"))
    if sequence:
        lines.extend(escape(line) for line in wrap(sequence, width=38, max_lines=1, placeholder="…"))
    return "<br>".join(lines), "<br>".join(hover)


def add_stage_order(fig, groups, *, calendar_height, networks=False):
    """Draw fixed stage slots and return unitless positions for undated episode networks."""
    groups_with_unknown = []
    for stage, episodes in groups:
        unknown = [ep for ep in episodes if not any(parse_event_time(ep.get(key)) for key in ("start_time", "end_time"))]
        groups_with_unknown.append((stage, episodes, unknown))

    anchors = {}
    # Leave room beneath each undated label for its participant and relation glyphs.
    row_step = 1.65 if networks else 1.15
    max_unknown = max((len(unknown) for _, _, unknown in groups_with_unknown), default=0)
    order_height = 92 + max_unknown * (76 if networks else 54)
    gap = 24 if calendar_height else 0
    plot_height = order_height + gap + calendar_height

    def card(column, y, text, hover, sid, label, color, height):
        fig.add_trace(go.Bar(
            xaxis="x2", yaxis="y2", orientation="h", base=[column + 0.025], x=[0.95], y=[y],
            width=height, marker=dict(color=color, line=dict(color="#8c9baa", width=0.8)),
            name=label, legendgroup=sid, showlegend=False,
            text=[text], texttemplate="%{text}", textposition="inside", textangle=0, insidetextanchor="middle",
            constraintext="inside", insidetextfont=dict(color="#172d3c", size=12),
            hovertext=[hover], hovertemplate="%{hovertext}<extra></extra>",
        ))

    for col, (stage, episodes, unknown) in enumerate(groups_with_unknown):
        sid = stage["stage_id"]
        label = f"Stage {sid}"
        title, hover = _card_text(stage, label, episode_ids=[ep["episode_id"] for ep in episodes])
        card(col, 0, title, hover, sid, label, "#c6e2f0", 1.38)
        for rank, ep in enumerate(unknown):
            eid = ep["episode_id"]
            label = f"{eid} · Date unknown"
            y = -(rank + 1) * row_step
            title, hover = _card_text(ep, label)
            card(col, y, title, hover, sid, label, "#e6f5c9", 0.95)
            anchors[sid, eid] = (col + 0.065, 0.87, y - 0.77)

    lower = -max_unknown * row_step - (1.13 if networks and max_unknown else 0.62)
    fig.update_layout(
        xaxis2=dict(type="linear", anchor="y2", range=[0, len(groups)], visible=False, fixedrange=True),
        yaxis2=dict(type="linear", anchor="x2", range=[lower, 1.14],
                    domain=[(calendar_height + gap) / plot_height, 1], visible=False, fixedrange=True),
        height=plot_height + fig.layout.margin.t + fig.layout.margin.b,
    )
    if calendar_height:
        fig.update_layout(yaxis_domain=[0, calendar_height / plot_height])
    else:
        fig.update_layout(xaxis_visible=False, yaxis_visible=False)
    fig.add_annotation(x=0, xref="paper", xanchor="left", y=0.96, yref="y2",
                       text="Stage order", showarrow=False, font=dict(size=13, color="#284757"))
    return anchors
