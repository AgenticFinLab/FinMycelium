"""Ordinary EventCascade time values, exported labels and workbench preview."""

from copy import deepcopy
from datetime import datetime
from unittest.mock import patch

import pytest

from finmy.builder.agent_build.visualizer_gantt import EventCascadeGanttVisualizer
from finmy.builder.agent_build.gantt_stage_order import ordered_stage_groups
from finmy.builder.event_time import normalize_build_times, parse_event_time
from finmy.builder.sparse_build.contracts import check_temporal_scope


def field(value):
    return {"value": value, "evidence_source_contents": [], "reasons": []}


def graph(start, end):
    bounds = {"start_time": field(start), "end_time": field(end)}
    episode = {"episode_id": "E1", "name": field("Disclosure"), **deepcopy(bounds),
               "participants": [], "participant_relations": []}
    stage = {"stage_id": "S1", "name": field("Investigation"), **bounds, "episodes": [episode]}
    return {"title": field("Example"), "stages": [stage]}


@pytest.mark.parametrize(("raw", "value", "last_date"), [
    ("first quarter of 2001", "2001-Q1", "2001-03-31"),
    ("Q4 2001", "2001-Q4", "2001-12-31"),
    ("in and around February 2020", "2020-02", "2020-02-29"),
    ("2001", "2001", "2001-12-31"),
    ("June 25, 2002", "2002-06-25", "2002-06-25"),
    ("2010-07-14 (afternoon, exact time unspecified)", "2010-07-14", "2010-07-14"),
    ("2012-03T11:14:00Z", "2012-03", "2012-03-31"),
    ("1988-04-28 13:25 (Hawaii local time, UTC-10)", "1988-04-28 13:25-10:00", "1988-04-28"),
    ("1975-04-05 14:04:54 Moscow Time", "1975-04-05", "1975-04-05"),
])
def test_calendar_precision(raw, value, last_date):
    parsed = parse_event_time(field(raw))
    assert parsed.value == value
    assert parsed.last.date().isoformat() == last_date


@pytest.mark.parametrize("value", [
    "quarter ending on March 31, 2002", "fiscal year ending on 2001-12-31",
    "2001-Q1 (fiscal)", "2001-12-31 (fiscal period ending)", "unknown (prior to 2002-06-25)", "yesterday",
    "2001-Q5", "2021-02-29", "unknown", None,
])
def test_no_invented_endpoints(value):
    assert parse_event_time(value) is None


def test_normalization_preserves_source_and_unsupported_wording():
    event = graph("in and around April 2002", "fiscal year ending on 2002-12-31")
    stage = event["stages"][0]
    stage["start_time"]["evidence_source_contents"] = ["The entries were made in and around April 2002."]
    normalize_build_times("SkeletonChecker", event)
    assert stage["start_time"]["value"] == "2002-04"
    assert stage["start_time"]["evidence_source_contents"] == ["The entries were made in and around April 2002."]
    assert stage["end_time"]["value"] == "unknown"
    assert "fiscal year ending on 2002-12-31" in stage["end_time"]["reasons"][0]
    assert not stage["end_time"]["evidence_source_contents"]
    once = deepcopy(event)
    normalize_build_times("SkeletonChecker", event)
    assert event == once


def test_saved_v2_and_new_quarter_checks():
    episode = graph("2001-Q1", "2001-Q1")["stages"][0]["episodes"][0]
    transactions = [{"timestamp": field("2001-04-01")}]
    assert check_temporal_scope(episode, transactions=transactions, version=2)["items"][0]["status"] == "unchecked"
    with pytest.raises(ValueError, match="outside target bounds"):
        check_temporal_scope(episode, transactions=transactions)


def test_hour_without_minutes_is_preserved():
    parsed = parse_event_time("2001-04-01T10+05:30")
    assert parsed.label == "2001-04-01T10+05:30"
    assert parsed.first == datetime(2001, 4, 1, 4, 30)
    assert parsed.last == datetime(2001, 4, 1, 5, 29, 59, 999999)
    assert parse_event_time(parsed.value, legacy_v2=True) is None


def test_exported_chart_reads_each_bound_at_its_own_precision(tmp_path):
    event = graph("first quarter of 2001", "2001-Q2")
    stage = event["stages"][0]
    first = stage["episodes"][0]
    first["start_time"]["evidence_source_contents"] = ["The process began in the first quarter of 2001."]
    second = {**deepcopy(first), "episode_id": "E2", "name": field("Notice"),
              "start_time": field("2001-06-20T09:00:00+08:00"), "end_time": None}
    stage["episodes"] = [second, first]
    original = deepcopy(event)
    out = tmp_path / "gantt.html"
    fig = EventCascadeGanttVisualizer().plot_cascade(event, str(out))
    assert event == original
    annotations = {a.text: a.x for a in fig.layout.annotations}
    assert annotations["2001 Q1"] == datetime(2001, 1, 1)
    assert annotations["2001 Q2"].date().isoformat() == "2001-06-30"
    assert annotations["2001-06-20T09:00:00+08:00"] == datetime(2001, 6, 20, 1)
    assert "The process began in the first quarter of 2001." in out.read_text()
    assert "Unknown" in annotations


def test_quarter_only_axis_and_unknown_export(tmp_path):
    fig = EventCascadeGanttVisualizer().plot_cascade(graph("2001-Q1", "2001-Q2"), str(tmp_path / "q.html"))
    assert fig.layout.xaxis.dtick == "M3"
    assert fig.layout.xaxis.tickformat == "%Y Q%q"
    empty = EventCascadeGanttVisualizer().plot_cascade(graph("unknown", None), str(tmp_path / "u.html"))
    assert empty.layout.xaxis.showticklabels is False
    assert empty.layout.xaxis.visible is False
    assert 'id="time-window-slider"' not in (tmp_path / "u.html").read_text()
    assert any("Date unknown" in trace.name for trace in empty.data)


def test_overlapping_stages_and_undated_children_use_order_not_calendar(tmp_path):
    event = graph("2001-Q1", "2001-Q3")
    s1 = event["stages"][0]
    ep = s1["episodes"][0]
    s1["index_in_event"] = 0
    e6 = {**ep, "episode_id": "E6", "index_in_stage": 0,
          "start_time": field("fiscal year ending on 2001-12-31"), "end_time": field("unknown"),
          "participants": [{"participant_id": pid, "name": field(pid), "participant_type": field("Person")}
                           for pid in ("P1", "P2")],
          "participant_relations": [{"from_participant_id": "P1", "to_participant_id": "P2",
                                     "relation_name": field("reported to"), "relation_type": field("unspecified")}]}
    e7 = {**e6, "episode_id": "E7", "index_in_stage": 1, "participants": [], "participant_relations": []}
    s2 = {**s1, "stage_id": "S2", "index_in_event": 1, "start_time": field("2001"), "episodes": [e7, e6]}
    s10 = {**s1, "stage_id": "S10", "index_in_event": 2, "start_time": field("1999"), "episodes": []}
    event["stages"] = [s10, s2, s1]
    original = deepcopy(event)
    fig = EventCascadeGanttVisualizer().plot_cascade(event, str(tmp_path / "ordered.html"))
    assert event == original
    stages = [t for t in fig.data if t.name.startswith("Stage ")]
    assert [t.name for t in stages] == ["Stage S1", "Stage S2", "Stage S10"]
    assert all(t.xaxis == "x2" and t.y == (0,) for t in stages)
    assert all(a.base[0] + a.x[0] < b.base[0] for a, b in zip(stages, stages[1:]))
    assert "2001 Q1" in stages[0].text[0] and "2001 →" in stages[1].text[0]
    assert "E6 → E7" in stages[1].text[0]
    assert fig.layout.xaxis2.fixedrange and fig.layout.xaxis2.type == "linear"
    assert fig.layout.yaxis.domain[1] < fig.layout.yaxis2.domain[0]
    undated = [t for t in fig.data if "Date unknown" in t.name]
    assert [t.name for t in undated] == ["E6 · Date unknown", "E7 · Date unknown"]
    assert undated[0].y[0] > undated[1].y[0]
    assert all(t.base == stages[1].base and t.xaxis == "x2" for t in undated)
    assert not any(t.name == "Episodes (S2)" for t in fig.data)
    assert next(t for t in fig.data if t.name == "Participants (S2)").xaxis == "x2"
    assert next(t for t in fig.data if t.name == "reported to" and not t.showlegend).xaxis == "x2"
    assert next(t for t in fig.data if t.name == "Episodes (S1)").base == (datetime(2001, 1, 1),)


def test_legacy_numbered_ids_and_ties():
    groups = ordered_stage_groups({"stages": [
        {"stage_id": sid, "episodes": [{"episode_id": eid} for eid in ("E11", "E2")]}
        for sid in ("S10", "S2", "S1")]})
    assert [s["stage_id"] for s, _ in groups] == ["S1", "S2", "S10"]
    assert [ep["episode_id"] for ep in groups[0][1]] == ["E2", "E11"]
    episodes = [{"episode_id": eid, "index_in_stage": 0} for eid in ("first", "second")]
    assert ordered_stage_groups({"stages": [{"stage_id": "A", "episodes": episodes}]})[0][1] == episodes


def test_workbench_preview_includes_quarter_and_single_sided_row():
    from finmy.workbench.app import timeline

    event = graph("2001-Q1", "2001-Q2")
    episode = event["stages"][0]["episodes"][0]
    episode["start_time"] = field("quarter ending on March 31, 2001")
    undated = {**episode, "episode_id": "E2", "end_time": None}
    event["stages"][0]["episodes"].append(undated)
    with patch("finmy.workbench.app.st") as ui:
        timeline(event)
    fig = ui.plotly_chart.call_args.args[0]
    assert "2001 Q1 → 2001 Q2" in next(t for t in fig.data if t.name == "Stage S1").text[0]
    assert next(t for t in fig.data if t.name == "E2 · Date unknown").xaxis == "x2"
    marker = next(trace for trace in fig.data if trace.type == "scatter")
    assert marker.customdata[0] == "Unknown → 2001 Q2"
    assert marker.x[0].date().isoformat() == "2001-06-30"
