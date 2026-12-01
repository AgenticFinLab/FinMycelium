"""
Event Cascade Gantt Visualizer
==============================

This module provides the `EventCascadeGanttVisualizer` class, designed to generate high-fidelity,
interactive Gantt charts for financial event cascades. It utilizes Plotly for rendering and implements
advanced graph visualization techniques to handle complex participant relationships within temporal events.

Key Features:
-------------
1.  **Hierarchical Timeline**:
    - Stages occupy a single ordered row. Dated Episodes use the calendar.
    - Episodes with two unknown boundaries stay with their stage in index order.
    - Adaptive time scaling (handling milliseconds to years).

2.  **Participant Visualization**:
    - **Sine Wave Layout**: Uses a non-linear sine wave distribution (`y = A * sin(idx * k)`) for participant markers
      within an episode. This prevents visual collinearity (three points forming a straight line), which is crucial
      for avoiding edge overlap in dense graphs.
    - **BFS Reordering**: Reorders participants based on connectivity (BFS traversal) to minimize edge crossing length.
    - **Consistent Styling**: Assigns unique, consistent colors and shapes to participants based on their Type and ID.

3.  **Relation Visualization (Arc Diagrams)**:
    - **Arc Diagram Routing**: Implements an "Arc Diagram" style for participant relationships.
    - **Horizontal Edge Detection**: Automatically detects co-linear (horizontal) connections between participants.
    - **Layered Arcs**: Assigns different curvature heights to horizontal edges based on their span length. Short connections
      get low arcs, long connections get high arcs, creating a nested "rainbow" effect that eliminates overlaps.
    - **Multi-Edge Support**: Handles multiple relations between the same pair of entities by offsetting them slightly
      around a base curvature.
    - **Bezier Curves**: Renders all connections as Quadratic Bezier curves for smoothness.

4.  **Interactivity**:
    - **Detailed Hover Info**: Shows rich metadata for Stages, Episodes, Participants, and Relations.
    - **Dynamic Legend**: Automatically scans and generates a legend for all relation types present in the data.
    - **Custom Controls**: Injects JavaScript for "Compactness" and "Time Window" sliders in the HTML output.
"""

import os
import math
from datetime import datetime, timedelta
from html import escape
import pandas as pd
import plotly.graph_objects as go

from .gantt_stage_order import add_stage_order, boundary_hover, ordered_stage_groups


class EventCascadeGanttVisualizer:
    """
    Visualizer for Event Cascade data in a Gantt chart format.

    This class handles the parsing of hierarchical event data (Stages -> Episodes -> Participants)
    and renders a complex Gantt chart using Plotly. It includes custom logic for:
    - Participant styling (colors/markers).
    - Intelligent layout to avoid overlaps (staggering).
    - Participant grouping and relation visualization.
    """

    def __init__(self):
        """
        Initialize the visualizer with default style maps.
        Sets up color palettes, marker types, and internal tracking dictionaries.
        """
        # Distinct colors for participants (Tab20 hex codes) - copied from visualizer.py
        self.colors = [
            "#1f77b4",
            "#aec7e8",
            "#ff7f0e",
            "#ffbb78",
            "#2ca02c",
            "#98df8a",
            "#d62728",
            "#ff9896",
            "#9467bd",
            "#c5b0d5",
            "#8c564b",
            "#c49c94",
            "#e377c2",
            "#f7b6d2",
            "#7f7f7f",
            "#c7c7c7",
            "#bcbd22",
            "#dbdb8d",
            "#17becf",
            "#9edae5",
        ]
        # Plotly markers (different from Matplotlib)
        self.markers = [
            "circle",
            "square",
            "diamond",
            "cross",
            "x",
            "triangle-up",
            "triangle-down",
            "pentagon",
            "hexagon",
            "star",
            "diamond-tall",
            "diamond-wide",
            "hourglass",
            "bowtie",
        ]

        # Maps participant_id -> (color, marker)
        self.participant_style_map = {}
        # Maps participant_type -> assigned color
        self.type_color_map = {}
        # Tracks how many participants of a certain type have been seen
        self.type_participant_count = {}

        # Relation Styling
        self.relation_style_map = {}
        # Plotly dash styles corresponding to ["-", "--", "-.", ":"]
        self.dash_styles = ["solid", "dash", "dashdot", "dot"]
        self.relation_colors = [
            "#e41a1c",
            "#377eb8",
            "#4daf4a",
            "#984ea3",
            "#ff7f00",
            "#ffff33",
            "#a65628",
            "#f781bf",
            "#999999",
        ]

    def _adjust_color_lightness(self, hex_color, factor):
        """
        Adjusts the lightness of a hex color by a given factor.
        factor > 1 brightens, factor < 1 darkens.
        """
        if not isinstance(hex_color, str) or not hex_color.startswith("#"):
            return hex_color

        hex_c = hex_color.lstrip("#")
        if len(hex_c) != 6:
            return hex_color

        rgb = [int(hex_c[i : i + 2], 16) for i in (0, 2, 4)]
        new_rgb = []
        for c in rgb:
            # Simple RGB scaling
            nc = int(c * factor)
            # Clamp to 0-255
            nc = max(0, min(255, nc))
            new_rgb.append(nc)

        return "#{:02x}{:02x}{:02x}".format(*new_rgb)

    def _get_participant_style(self, p_id, p_type):
        """
        Registers a participant and assigns a consistent style (color + marker).

        Args:
            p_id (str): Unique identifier for the participant.
            p_type (str): Type of the participant (e.g., 'Person', 'Org').

        Returns:
            tuple: A tuple containing (color_hex, marker_symbol).
        """
        if p_id not in self.participant_style_map:
            # Determine color based on Type
            if p_type not in self.type_color_map:
                type_idx = len(self.type_color_map)
                self.type_color_map[p_type] = self.colors[type_idx % len(self.colors)]

            base_color = self.type_color_map[p_type]

            # Determine marker based on count within this Type
            if p_type not in self.type_participant_count:
                self.type_participant_count[p_type] = 0

            count = self.type_participant_count[p_type]
            marker = self.markers[count % len(self.markers)]

            # Diversify color lightness to distinguish individuals of same type
            # Use a prime number length for factors to maximize unique (marker, color) combinations
            # LCM(14 markers, 5 factors) = 70 unique styles
            factors = [1.0, 1.25, 0.75, 1.15, 0.85]
            factor = factors[count % len(factors)]
            final_color = self._adjust_color_lightness(base_color, factor)

            self.type_participant_count[p_type] += 1

            self.participant_style_map[p_id] = (final_color, marker)

        return self.participant_style_map[p_id]

    def _get_relation_style(self, rel_name):
        """
        Get or assign a consistent line style for a relationship type.

        Args:
            rel_name (str): The name of the relation.

        Returns:
            tuple: A tuple containing (color_hex, dash_style).
        """
        if rel_name not in self.relation_style_map:
            idx = len(self.relation_style_map)
            color = self.relation_colors[idx % len(self.relation_colors)]
            dash = self.dash_styles[idx % len(self.dash_styles)]
            self.relation_style_map[rel_name] = (color, dash)
        return self.relation_style_map[rel_name]

    def plot_cascade(self, cascade_data, output_path=None):
        """
        Generates an interactive Gantt chart from the event cascade data.

        This function orchestrates the entire visualization process:
        1.  Parses the input JSON data into a structured format suitable for plotting.
        2.  Calculates layout parameters (time ranges, staggering, marker sizes).
        3.  Plots Stages as the backbone of the chart.
        4.  Plots Episodes with detailed participant information.
        5.  Configures the interactive layout and saves the result.

        Args:
            cascade_data (dict): The event cascade JSON object containing 'stages' and 'episodes'.
            output_path (str, optional): Path to save the output HTML file.

        Returns:
            plotly.graph_objects.Figure: The generated Plotly figure object.
        """

        # Only the coordinates expand a coarse boundary to its calendar period.
        # The endpoint label and the supporting text retain their own precision.
        granularities = set()

        def boundaries(node):
            fields = {}
            hover = []
            for key, prefix in (("start_time", "Start"), ("end_time", "Finish")):
                parsed, description = boundary_hover(node.get(key), prefix)
                label = parsed.label if parsed else "Unknown"
                fields[prefix] = None
                if parsed:
                    granularities.add(parsed.precision)
                    fields[prefix] = parsed.first if prefix == "Start" else parsed.gantt_end
                fields[prefix + "Label"] = label
                fields[prefix + "Unknown"] = parsed is None
                hover.append(description)
            return fields, "<br>".join(hover)

        groups = ordered_stage_groups(cascade_data)
        if not groups:
            return None
        episode_rows = []
        for stage, episodes in groups:
            stage_id = stage["stage_id"]
            for ep in episodes:
                ep_id = ep["episode_id"]
                ep_title = ep["name"]["value"]
                ep_times, ep_time_text = boundaries(ep)
                ep_descs = ep.get("descriptions", [])

                # Format episode descriptions
                ep_desc_lines = []
                if isinstance(ep_descs, list):
                    for d in ep_descs:
                        if isinstance(d, dict) and "value" in d:
                            ep_desc_lines.append(f"- {d['value']}")
                        elif isinstance(d, str):
                            ep_desc_lines.append(f"- {d}")
                ep_desc_str = "<br>".join(ep_desc_lines) if ep_desc_lines else "None"

                participants = ep["participants"]
                parsed_parts = []
                for p in participants:
                    p_id = p["participant_id"]
                    p_name = p["name"]["value"]
                    p_type = p["participant_type"]["value"]

                    # Extract Role
                    p_role = "unknown"
                    if (
                        "base_role" in p
                        and isinstance(p["base_role"], dict)
                        and "value" in p["base_role"]
                    ):
                        p_role = p["base_role"]["value"]

                    # Extract Attributes
                    attr_lines = []
                    raw_attrs = p.get("attributes", {})
                    if isinstance(raw_attrs, dict):
                        for k, v in raw_attrs.items():
                            val = (
                                v.get("value", "unknown")
                                if isinstance(v, dict)
                                else str(v)
                            )
                            attr_lines.append(f"{k}: {val}")
                    p_attr_str = "<br>".join(attr_lines) if attr_lines else "None"

                    # Extract Actions
                    act_lines = []
                    raw_acts = p.get("actions", [])
                    if isinstance(raw_acts, list):
                        for act in raw_acts:
                            if (
                                isinstance(act, dict)
                                and "name" in act
                                and isinstance(act["name"], dict)
                                and "value" in act["name"]
                            ):
                                act_lines.append(f"- {act['name']['value']}")
                    p_act_str = "<br>".join(act_lines) if act_lines else "None"

                    parsed_parts.append(
                        {
                            "id": p_id,
                            "name": p_name,
                            "type": p_type,
                            "role": p_role,
                            "attributes": p_attr_str,
                            "actions": p_act_str,
                        }
                    )

                # Parse Relations
                parsed_rels = []
                raw_rels = ep["participant_relations"]
                for r in raw_rels:
                    src = r["from_participant_id"]
                    dst = r["to_participant_id"]

                    rel_name = r["relation_name"]["value"]
                    rel_type = r["relation_type"]["value"]

                    full_rel_name = rel_name
                    if rel_type and rel_type.lower() != "unspecified":
                        full_rel_name = f"{rel_name} ({rel_type})"

                    if src and dst:
                        parsed_rels.append(
                            {"src": src, "dst": dst, "name": full_rel_name}
                        )

                episode_rows.append(
                    {
                        **ep_times,
                        "Group": stage_id,
                        "ID": ep_id,
                        "Description": f"Episode: {ep_title}<br>{ep_time_text}<br>Descriptions:<br>{ep_desc_str}",
                        "Title": ep_title,
                        "Participants": parsed_parts,
                        "Relations": parsed_rels,
                    }
                )

        fig = go.Figure()
        dated_by_stage = {stage["stage_id"]: [] for stage, _ in groups}
        undated_by_stage = {stage["stage_id"]: [] for stage, _ in groups}
        for row in episode_rows:
            group = dated_by_stage if row["Start"] is not None or row["Finish"] is not None else undated_by_stage
            group[row["Group"]].append(row)
        dated_rows = [row for items in dated_by_stage.values() for row in items]

        max_eps_in_stage = max(map(len, dated_by_stage.values()))
        # Define vertical spacing constants
        episode_y_step = 1.8
        episode_y_base = 3.0

        # Estimate total Y range required
        est_max_y = episode_y_base
        if max_eps_in_stage > 0:
            est_max_y += (max_eps_in_stage - 1) * episode_y_step

        total_y_span = est_max_y + 2.0  # Add some margin

        # Size the calendar independently of the fixed stage row above it.
        plot_height = max(530, 150 + len(dated_rows) * 25)
        fig.update_layout(margin=dict(l=50, r=50, t=80, b=80), yaxis_anchor="x")
        calendar_height = plot_height - 160 if dated_rows else 0
        undated_anchors = add_stage_order(fig, groups, calendar_height=calendar_height, networks=True)

        # Pixels per Y unit conversion factor
        px_per_unit = plot_height / total_y_span

        # Bar height in pixels (corresponding to 0.8 data units)
        bar_height_px = 0.8 * px_per_unit

        # Adaptive Marker Size & Line Width
        # We aim to fit ~7 tiers of elements vertically within an episode bar.
        # This prevents overcrowding of markers in dense episodes.
        calc_marker_size = bar_height_px / 7.0
        adaptive_marker_size = max(1.5, min(6, calc_marker_size))
        adaptive_line_width = max(0.5, adaptive_marker_size / 3.0)

        episode_y_positions_global = []

        # Calculate global time range for the x-axis
        valid_starts = [r["Start"] for r in dated_rows if r["Start"] is not None]
        valid_ends = [r["Finish"] for r in dated_rows if r["Finish"] is not None]
        all_unknown_time = len(valid_starts) == 0 and len(valid_ends) == 0

        if valid_starts or valid_ends:
            if valid_starts:
                min_time = min(valid_starts + valid_ends)
            else:
                min_time = min(valid_ends) - pd.Timedelta(hours=1)

            # Determine max_time safely
            # 1. Use known ends
            potential_ends = list(valid_ends)

            # 2. Use starts + estimated duration (for unknown ends)
            if valid_starts:
                max_start = max(valid_starts)
                # Calculate a rough span to estimate duration
                if valid_ends:
                    current_span = max(valid_ends) - min_time
                else:
                    current_span = max_start - min_time

                if current_span.total_seconds() <= 0:
                    est_duration = pd.Timedelta(hours=1)
                else:
                    # Use 10% of span as default duration for "dangling" starts
                    est_duration = current_span * 0.1
                    # Clamp between 1 hour and 30 days
                    if est_duration < pd.Timedelta(hours=1):
                        est_duration = pd.Timedelta(hours=1)
                    if est_duration > pd.Timedelta(days=30):
                        est_duration = pd.Timedelta(days=30)

                potential_ends.append(max_start + est_duration)

            max_time = max(potential_ends)

        else:
            # Plotly requires a valid range even when the empty calendar is hidden.
            min_time = datetime(1970, 1, 1)
            max_time = min_time + timedelta(hours=1)
        span_total = max_time - min_time
        if span_total.total_seconds() <= 0:
            span_total = pd.Timedelta(hours=1)
        default_dur_sec = max(span_total.total_seconds(), 3600) / 20.0
        end_buffer = min(span_total * 0.05, pd.Timedelta(hours=1))
        ep_durations_sec = []
        for r in dated_rows:
            s = r["Start"]
            f = r["Finish"]
            if s is not None and f is not None:
                d = (f - s).total_seconds()
                ep_durations_sec.append(d if d > 0 else default_dur_sec)
            else:
                ep_durations_sec.append(default_dur_sec)
        mdur = (
            pd.Series(ep_durations_sec).median()
            if ep_durations_sec
            else default_dur_sec
        )
        ep_starts_sorted = sorted(
            [s for s in (r["Start"] for r in dated_rows) if s is not None]
        )
        gap_secs = []
        for i in range(len(ep_starts_sorted) - 1):
            g = (ep_starts_sorted[i + 1] - ep_starts_sorted[i]).total_seconds()
            if g > 0:
                gap_secs.append(g)
        mgap = pd.Series(gap_secs).median() if gap_secs else mdur
        base_sec = max(mdur, mgap)
        window_sec = base_sec * 4.0
        min_sec = max(span_total.total_seconds() * 0.06, base_sec * 2.0)
        max_sec = span_total.total_seconds() * 0.22
        if window_sec < min_sec:
            window_sec = min_sec
        if window_sec > max_sec:
            window_sec = max_sec
        slider_min_sec = max(span_total.total_seconds() * 0.01, base_sec * 0.5)
        initial_start = ep_starts_sorted[0] if ep_starts_sorted else min_time
        initial_end_candidate = initial_start + pd.Timedelta(seconds=window_sec)
        max_end_allowed = max_time + end_buffer
        initial_end = (
            initial_end_candidate
            if initial_end_candidate <= max_end_allowed
            else max_end_allowed
        )
        if initial_end == max_end_allowed:
            initial_start = initial_end - pd.Timedelta(seconds=window_sec)
            if initial_start < min_time:
                initial_start = min_time
        range_x_initial = [initial_start, initial_end]

        def dated_coords(row):
            start, end = row["Start"], row["Finish"]
            if start is None:
                # Display space for a known end with no recorded start.
                scale = max(2.0, len(row["Participants"]) * 0.9 + len(row["Relations"]) * 0.5)
                width = span_total / 20 * scale
                return end - width, width.total_seconds() * 1000
            if end is None:
                fraction = max(0.05, min(0.95, max(10, (len(row["Title"]) + 1) // 2) / 70))
                width = span_total * fraction
                return start, width.total_seconds() * 1000
            if start == end:
                width = span_total * 0.025
                return start - width / 2, width.total_seconds() * 1000
            width = (end - start).total_seconds() * 1000
            return start, width if width > 0 else default_dur_sec * 1000

        total_span_sec = span_total.total_seconds()
        global_label_positions = []
        global_axis_label_gap = pd.Timedelta(seconds=total_span_sec * 0.02)

        def get_label_y_with_overlap_check(x_val, base_y_units, step_y_units):
            current_y = base_y_units
            # Safety limit to avoid infinite loops
            for _ in range(20):
                collision = False
                for entry in global_label_positions:
                    # Check horizontal overlap
                    if abs(x_val - entry["x"]) <= global_axis_label_gap:
                        # Check vertical overlap (if current_y is close to entry['y'])
                        if abs(current_y - entry["y"]) < step_y_units * 0.9:
                            collision = True
                            break
                if not collision:
                    global_label_positions.append({"x": x_val, "y": current_y})
                    return current_y
                current_y += step_y_units
            return current_y

        # Dated episodes use the calendar. Undated networks use their parent's
        # independent ordinal slot; the same participant/edge styles apply to both.
        batches = [(sid, items, False) for sid, items in dated_by_stage.items() if items]
        batches.extend((sid, items, True) for sid, items in undated_by_stage.items() if items)
        for sid, local_eps, undated in batches:
            axes = dict(xaxis="x2", yaxis="y2") if undated else {}
            x_durs, x_starts, y_pos, texts = [], [], [], []
            bar_x_durs, bar_x_starts, bar_y_pos, bar_hovers = [], [], [], []
            inst_x_durs, inst_x_starts, inst_y_pos, inst_hovers = [], [], [], []
            axis_margin_px = 2.0

            # For participant markers
            part_xs = []
            part_ys = []
            part_colors = []
            part_symbols = []
            part_hovers = []

            # Store segments for relations: key=(color, dash, name) -> lists of x, y (with None breaks)
            relation_segments = {}

            for j, r in enumerate(local_eps):
                if undated:
                    s_val, span, y_val = undated_anchors[sid, r["ID"]]
                else:
                    s_val, dur = dated_coords(r)
                    span = timedelta(milliseconds=dur)
                    x_starts.append(s_val)
                    x_durs.append(dur)
                    y_val = episode_y_base + j * episode_y_step
                    y_pos.append(y_val)
                    episode_y_positions_global.append(y_val)
                    texts.append(r["Title"])
                    is_inst = r["Start"] is not None and r["Start"] == r["Finish"]
                    if is_inst:
                        margin_ms = max(1, round(dur * 0.08))
                        inst_x_starts.append(s_val - timedelta(milliseconds=margin_ms))
                        inst_x_durs.append(dur + 2 * margin_ms)
                        inst_y_pos.append(y_val)
                        inst_hovers.append(r["Description"])
                    else:
                        bar_x_starts.append(s_val)
                        bar_x_durs.append(dur)
                        bar_y_pos.append(y_val)
                        bar_hovers.append(r["Description"])

                # --- Participants ---
                parts = r.get("Participants", [])
                # Store local coordinates for relations within this episode
                local_p_coords = {}

                if parts:
                    num_parts = len(parts)

                    # 1. Build Adjacency Graph for Reordering
                    # ---------------------------------------
                    # To optimize the visual layout, we treat participants as nodes and relations as edges.
                    # By building an adjacency graph, we can reorder participants so that connected entities
                    # are placed closer together in the sequence. This minimizes the length of connection lines
                    # and reduces visual clutter (edge crossings).
                    rels = r.get("Relations", [])
                    adj = {p["id"]: [] for p in parts}
                    for rel in rels:
                        src = rel.get("src")
                        dst = rel.get("dst")
                        if src in adj and dst in adj:
                            adj[src].append(dst)
                            adj[dst].append(src)

                    # 2. BFS/Connected Components Reordering
                    # --------------------------------------
                    # We iterate through the participants using Breadth-First Search (BFS).
                    # This ensures that a node is immediately followed by its neighbors in the ordered list,
                    # creating clusters of interacting participants.
                    ordered_parts = []
                    visited = set()

                    # Sort parts by ID first to have deterministic starting points
                    parts_sorted_by_id = sorted(parts, key=lambda x: x["id"])

                    for p in parts_sorted_by_id:
                        if p["id"] not in visited:
                            # Start BFS for this connected component
                            queue = [p]
                            visited.add(p["id"])
                            while queue:
                                curr = queue.pop(0)
                                ordered_parts.append(curr)
                                # Add unvisited neighbors
                                # Sort neighbors to be deterministic
                                neighbors = sorted(adj.get(curr["id"], []))
                                for n_id in neighbors:
                                    if n_id not in visited:
                                        # Find the participant object
                                        n_obj = next(
                                            (x for x in parts if x["id"] == n_id), None
                                        )
                                        if n_obj:
                                            visited.add(n_id)
                                            queue.append(n_obj)

                    # 3. Layout: Sine Wave Vertical Positioning
                    # -----------------------------------------
                    # Instead of a simple linear or zig-zag layout, we use a Sine Wave function
                    # to determine the vertical offset of each participant marker.
                    #
                    # Why Sine Wave?
                    # - **Avoids Collinearity**: In a linear or grid layout, it's common for 3 points
                    #   (e.g., A, B, C) to fall on a straight line. If A connects to C, the line passes
                    #   through B, causing overlap and confusion. A sine wave with a non-integer frequency
                    #   distributes points such that they almost never align linearly.
                    # - **Organic Look**: It gives the graph a more organic "force-directed" feel within
                    #   the constraints of the Gantt time bar.

                    for p_idx, p in enumerate(ordered_parts):
                        # Horizontal: Even distribution across the episode duration
                        fraction = (p_idx + 1) / (num_parts + 1)
                        p_x = s_val + span * fraction

                        # Vertical: Sine wave based on index
                        # Formula: y = Amplitude * sin(index * frequency)
                        # - Amplitude (0.25): Keeps markers within the bar height (0.8) but distinct.
                        # - Frequency (2.3): A non-integer prime-ish number to avoid repeating patterns
                        #   for small N (e.g., preventing idx 0 and idx 3 from having same Y).
                        y_offset = 0.25 * math.sin(p_idx * 2.3)
                        p_y = y_val + y_offset

                        color, marker = self._get_participant_style(p["id"], p["type"])

                        part_xs.append(p_x)
                        part_ys.append(p_y)
                        part_colors.append(color)
                        part_symbols.append(marker)
                        hover_content = (
                            f"ID: {p['id']}<br>"
                            f"Name: {p['name']}<br>"
                            f"Type: {p['type']}<br>"
                            f"Role: {p['role']}<br>"
                            f"Attributes:<br>{p['attributes']}<br>"
                            f"Actions:<br>{p['actions']}"
                        )
                        part_hovers.append(hover_content)

                        local_p_coords[p["id"]] = (p_x, p_y)

                # --- Relations ---
                rels = r.get("Relations", [])

                # 4. Relation Grouping & Arc Diagram Routing
                # ------------------------------------------
                # This section handles the complex logic of drawing connection lines between participants.
                # Key challenges addressed:
                # - **Overlapping Lines**: Multiple relations between the same pair must be visually distinct.
                # - **Co-linear Overlaps**: Relations connecting participants on the same horizontal plane (same Y)
                #   would overlap perfectly if drawn straight. We use "Arc Diagrams" to resolve this.

                # Group relations by pair to handle multiples (avoid overlap)
                pair_groups = {}

                # Also track horizontal edges to assign different heights
                # key: y_coord (approx), value: list of (pair_key, span_length)
                horizontal_edges_by_y = {}

                for rel in rels:
                    src_id = rel.get("src")
                    dst_id = rel.get("dst")
                    if src_id in local_p_coords and dst_id in local_p_coords:
                        # Sort to group (A, B) and (B, A) together
                        # Use str() for sorting to ensure consistency across types
                        pair_key = tuple(sorted((str(src_id), str(dst_id))))
                        if pair_key not in pair_groups:
                            pair_groups[pair_key] = []
                        pair_groups[pair_key].append(rel)

                        # Check for horizontal collinearity
                        # If start Y and end Y are nearly identical, this is a horizontal edge.
                        sx, sy = local_p_coords[src_id]
                        dx, dy = local_p_coords[dst_id]
                        if abs(sy - dy) < 0.001:
                            y_key = round(sy, 4)
                            if y_key not in horizontal_edges_by_y:
                                horizontal_edges_by_y[y_key] = []
                            # Avoid duplicates for multi-edges (we assign base curve per pair)
                            # Only add if not already tracked for this pair
                            existing_pairs = [
                                x[0] for x in horizontal_edges_by_y[y_key]
                            ]
                            if pair_key not in existing_pairs:
                                horizontal_edges_by_y[y_key].append((pair_key, abs(dx - sx)))

                # Assign base curvature ranks for horizontal edges
                # Logic:
                # - Short connections get small arcs (inner).
                # - Long connections get large arcs (outer).
                # - This nesting prevents crossing.
                pair_base_curve = {}
                for y_key, edge_list in horizontal_edges_by_y.items():
                    # Sort by span length (shortest first -> inner arcs)
                    # Use pair_key as secondary sort key for determinism
                    edge_list.sort(key=lambda x: (x[1], x[0]))

                    for rank, (p_key, _) in enumerate(edge_list):
                        # Base curve starts at 0.2 and increases
                        # Rank 0 (shortest): 0.2
                        # Rank 1: 0.35, etc.
                        pair_base_curve[p_key] = 0.2 + rank * 0.15

                for pair_key, group_rels in pair_groups.items():
                    count = len(group_rels)
                    # Base step size for arc height.
                    # Increased to ensure visual separation.
                    arc_step = 0.25

                    # Get pre-calculated base curvature for horizontal edges
                    base_curvature = pair_base_curve.get(pair_key, 0.0)

                    for idx, rel in enumerate(group_rels):
                        src_id = rel.get("src")
                        dst_id = rel.get("dst")
                        sx, sy = local_p_coords[src_id]
                        dx, dy = local_p_coords[dst_id]

                        rel_name = rel.get("name", "Relation")
                        r_color, r_dash = self._get_relation_style(rel_name)
                        style_key = (r_color, r_dash, rel_name)

                        if style_key not in relation_segments:
                            relation_segments[style_key] = {
                                "x": [],
                                "y": [],
                                "text": [],
                            }

                        # Prepare hover text
                        src_obj = next((p for p in parts if p["id"] == src_id), None)
                        dst_obj = next((p for p in parts if p["id"] == dst_id), None)
                        src_name = src_obj["name"] if src_obj else src_id
                        dst_name = dst_obj["name"] if dst_obj else dst_id
                        hover_txt = f"Relation: {rel_name}<br>{src_name} -> {dst_name}"

                        # Calculate curvature
                        # If there are multiple relations between the same pair, curve them.
                        # If it's a horizontal edge, use the base curvature (Arc Diagram style)
                        if base_curvature > 0.001:
                            # Horizontal edge: always curve upwards (positive base)
                            # Distribute multiple edges around the base curve
                            if count == 1:
                                curvature = base_curvature
                            else:
                                # For multiple edges, center them around the base curve
                                # e.g. base=0.5, edges at 0.4, 0.6
                                # or simply stack them above? Let's center.
                                center_idx = idx - (count - 1) / 2.0
                                # Use a smaller step for multi-edge separation to keep them grouped
                                curvature = base_curvature + center_idx * (
                                    arc_step * 0.6
                                )
                        else:
                            # Non-horizontal (diagonal) edge
                            if count == 1:
                                curvature = 0.0
                            else:
                                # shift index to center: e.g. 0,1 -> -0.5, 0.5
                                center_idx = idx - (count - 1) / 2.0
                                # Adjust curvature based on step.
                                curvature = center_idx * arc_step

                        # Generate points (Uniform sampling for both lines and curves to ensure hover works)
                        # Quadratic Bezier (Parabolic) approximation
                        # We use 20 points to ensure the curve is smooth and hover detection works reliably
                        # across the entire length of the line.
                        num_points = 20
                        xs = []
                        ys = []

                        delta_t = dx - sx
                        delta_y = dy - sy

                        for k in range(num_points + 1):
                            t = k / num_points
                            cur_x = sx + delta_t * t
                            linear_y = sy + delta_y * t
                            # Parabolic offset
                            arc_y = curvature * 4 * t * (1 - t)
                            cur_y = linear_y + arc_y
                            xs.append(cur_x)
                            ys.append(cur_y)

                        xs.append(None)
                        ys.append(None)

                        # Create text list matching the points (including None)
                        ts = [hover_txt] * len(xs)

                        relation_segments[style_key]["x"].extend(xs)
                        relation_segments[style_key]["y"].extend(ys)
                        relation_segments[style_key]["text"].extend(ts)

            # Draw Episode Bars
            # Use fixed height 0.8 as defined in previous logic
            bar_height = 0.8

            if bar_x_durs:
                fig.add_trace(
                    go.Bar(
                        x=bar_x_durs,
                        y=bar_y_pos,
                        base=bar_x_starts,
                        orientation="h",
                        name=f"Episodes ({sid})",
                        marker=dict(
                            color="#e6f5c9",
                            line=dict(color="black", width=1),
                            opacity=0.9,
                        ),
                        hovertext=bar_hovers,
                        hoverinfo="text",
                        hovertemplate="%{hovertext}<extra></extra>",
                        text=None,
                        legendgroup=sid,
                        showlegend=False,
                        width=bar_height,
                    )
                )
            if inst_x_durs:
                fig.add_trace(
                    go.Bar(
                        x=inst_x_durs,
                        y=inst_y_pos,
                        base=inst_x_starts,
                        orientation="h",
                        name=f"Episodes ({sid})",
                        marker=dict(
                            color="rgba(0,0,0,0)", line=dict(width=0), opacity=1.0
                        ),
                        hovertext=inst_hovers,
                        hoverinfo="text",
                        hovertemplate="%{hovertext}<extra></extra>",
                        text=None,
                        legendgroup=sid,
                        showlegend=False,
                        width=bar_height,
                    )
                )

            # Draw Relations (BEFORE Participants so lines are below dots)
            for (r_color, r_dash, r_name), segs in relation_segments.items():
                fig.add_trace(
                    go.Scatter(
                        **axes,
                        x=segs["x"],
                        y=segs["y"],
                        mode="lines",
                        line=dict(
                            color=r_color, width=adaptive_line_width, dash=r_dash
                        ),
                        name=r_name,
                        legendgroup="Relations",
                        showlegend=False,  # We will add a manual legend entry later
                        text=segs["text"],
                        hoverinfo="text",
                        hovertemplate="%{text}<extra></extra>",
                    )
                )

            # Draw Participant Markers
            if part_xs:
                fig.add_trace(
                    go.Scatter(
                        **axes,
                        x=part_xs,
                        y=part_ys,
                        mode="markers",
                        marker=dict(
                            color=part_colors,
                            symbol=part_symbols,
                            size=adaptive_marker_size,
                            line=dict(
                                color="black", width=max(0.5, adaptive_line_width * 0.5)
                            ),
                        ),
                        hovertext=part_hovers,
                        hoverinfo="text",
                        name=f"Participants ({sid})",
                        legendgroup=sid,
                        showlegend=False,  # To avoid clutter, rely on hover
                    )
                )

            for j, lbl in enumerate(texts):
                start_ts = x_starts[j]
                dur_ms = x_durs[j]
                end_ts = start_ts + pd.to_timedelta(dur_ms, unit="ms")
                mid_x = start_ts + pd.to_timedelta(int(round(dur_ms / 2.0)), unit="ms")
                total_span_ms = max((max_time - min_time).total_seconds() * 1000, 1)
                bar_frac = min(max(dur_ms / total_span_ms, 0.0), 1.0)
                max_chars = max(10, int(70 * bar_frac))
                words = str(lbl).split(" ")
                lines = []
                buf = ""
                for w in words:
                    add = (buf + (" " if buf else "") + w).strip()
                    if len(add) <= max_chars:
                        buf = add
                    else:
                        if buf:
                            lines.append(buf)
                            buf = w
                        else:
                            lines.append(w[:max_chars])
                            rem = w[max_chars:]
                            while rem:
                                lines.append(rem[:max_chars])
                                rem = rem[max_chars:]
                if buf:
                    lines.append(buf)
                wrapped = "<br>".join(lines)
                top_y = y_pos[j] + (0.8 / 2.0)
                top_margin = 0.06
                line_h_base = 0.24
                lines_count = max(1, len(lines))
                block_h = line_h_base * lines_count
                y_bottom = top_y + top_margin
                safe_gap = 0.06
                min_h = 0.10
                next_bottom = None

                start_label = local_eps[j]["StartLabel"]
                end_label = local_eps[j]["FinishLabel"]

                start_unknown = (
                    local_eps[j]["StartUnknown"] and local_eps[j]["Start"] is None
                )
                start_dot_font_px = 9 if start_unknown else 11
                start_text_font_px = 9
                start_base_y = (axis_margin_px + start_dot_font_px) / px_per_unit

                # Calculate step height (dot + text + margins)
                step_px = (
                    axis_margin_px
                    + start_dot_font_px
                    + axis_margin_px
                    + start_text_font_px
                    + 8.0
                )
                step_y_units = step_px / px_per_unit

                start_y0 = get_label_y_with_overlap_check(
                    start_ts, start_base_y, step_y_units
                )
                start_text_y = (
                    start_y0 + (axis_margin_px + start_text_font_px) / px_per_unit
                )
                is_instant = (
                    local_eps[j]["Start"] is not None
                    and local_eps[j]["Finish"] is not None
                    and local_eps[j]["Start"] == local_eps[j]["Finish"]
                )
                if is_instant:
                    fig.add_shape(
                        type="line",
                        x0=mid_x,
                        x1=mid_x,
                        y0=start_y0,
                        y1=y_pos[j],
                        xref="x",
                        yref="y",
                        line=dict(color="#e6f5c9", width=1, dash="dash"),
                        layer="above",
                    )
                    fig.add_annotation(
                        x=mid_x,
                        y=start_y0,
                        text="●",
                        showarrow=False,
                        align="center",
                        yanchor="middle",
                        font=dict(size=11, color="#e6f5c9"),
                    )
                    dur_ms = x_durs[j]
                    margin_td = pd.to_timedelta(
                        int(max(1, round(dur_ms * 0.08))), unit="ms"
                    )
                    fig.add_shape(
                        type="circle",
                        x0=start_ts - margin_td,
                        x1=end_ts + margin_td,
                        y0=y_pos[j] - (0.8 / 2.0) - 0.06,
                        y1=y_pos[j] + (0.8 / 2.0) + 0.06,
                        xref="x",
                        yref="y",
                        line=dict(width=0),
                        fillcolor="rgba(230,245,201,0.6)",
                        layer="below",
                    )
                    fig.add_shape(
                        type="circle",
                        x0=start_ts - margin_td,
                        x1=end_ts + margin_td,
                        y0=y_pos[j] - (0.8 / 2.0) - 0.06,
                        y1=y_pos[j] + (0.8 / 2.0) + 0.06,
                        xref="x",
                        yref="y",
                        line=dict(color="#e6f5c9", width=1.5, dash="dash"),
                        fillcolor="rgba(0,0,0,0)",
                        layer="above",
                    )
                    fig.add_annotation(
                        x=mid_x,
                        y=start_text_y,
                        text=start_label if start_label == end_label else f"{start_label} → {end_label}",
                        showarrow=False,
                        align="center",
                        yanchor="top",
                        font=dict(size=9, color="#222222"),
                    )
                else:
                    fig.add_shape(
                        type="line",
                        x0=start_ts,
                        x1=start_ts,
                        y0=start_y0,
                        y1=y_pos[j],
                        xref="x",
                        yref="y",
                        line=dict(color="#e6f5c9", width=1, dash="dash"),
                    )
                    fig.add_annotation(
                        x=start_ts,
                        y=start_y0,
                        text=(
                            "Unknown"
                            if local_eps[j].get("StartUnknown")
                            and local_eps[j]["Start"] is None
                            else "●"
                        ),
                        showarrow=False,
                        align="center",
                        yanchor="middle",
                        font=dict(
                            size=(
                                9
                                if local_eps[j].get("StartUnknown")
                                and local_eps[j]["Start"] is None
                                else 11
                            ),
                            color="#e6f5c9",
                        ),
                    )
                    fig.add_annotation(
                        x=start_ts,
                        y=start_text_y,
                        text=(
                            "Unknown"
                            if local_eps[j].get("StartUnknown")
                            and local_eps[j]["Start"] is None
                            else start_label
                        ),
                        showarrow=False,
                        align="center",
                        yanchor="top",
                        font=dict(size=9, color="#222222"),
                    )

                # --- End Time Line & Label ---
                end_unknown = (
                    local_eps[j]["FinishUnknown"] and local_eps[j]["Finish"] is None
                )
                end_dot_font_px = 9 if end_unknown else 11
                end_text_font_px = 9
                end_base_y = (axis_margin_px + end_dot_font_px) / px_per_unit

                # Calculate step height (dot + text + margins)
                step_px = (
                    axis_margin_px
                    + end_dot_font_px
                    + axis_margin_px
                    + end_text_font_px
                    + 8.0
                )
                step_y_units = step_px / px_per_unit

                end_y0 = get_label_y_with_overlap_check(
                    end_ts, end_base_y, step_y_units
                )
                end_text_y = end_y0 + (axis_margin_px + end_text_font_px) / px_per_unit
                if not is_instant:
                    fig.add_shape(
                        type="line",
                        x0=end_ts,
                        x1=end_ts,
                        y0=end_y0,
                        y1=y_pos[j],
                        xref="x",
                        yref="y",
                        line=dict(color="#e6f5c9", width=1, dash="dash"),
                    )
                    fig.add_annotation(
                        x=end_ts,
                        y=end_y0,
                        text=(
                            "Unknown"
                            if local_eps[j].get("FinishUnknown")
                            and local_eps[j]["Finish"] is None
                            else "●"
                        ),
                        showarrow=False,
                        align="center",
                        yanchor="middle",
                        font=dict(
                            size=(
                                9
                                if local_eps[j].get("FinishUnknown")
                                and local_eps[j]["Finish"] is None
                                else 11
                            ),
                            color="#e6f5c9",
                        ),
                    )
                    fig.add_annotation(
                        x=end_ts,
                        y=end_text_y,
                        text=(
                            "Unknown"
                            if local_eps[j].get("FinishUnknown")
                            and local_eps[j]["Finish"] is None
                            else end_label
                        ),
                        showarrow=False,
                        align="center",
                        yanchor="top",
                        font=dict(size=9, color="#222222"),
                    )

                next_bottom = None
                nearest_upper = None
                for uy in episode_y_positions_global:
                    if uy > y_pos[j]:
                        if nearest_upper is None or uy < nearest_upper:
                            nearest_upper = uy

                if j + 1 < len(y_pos):
                    next_bottom = y_pos[j + 1] - (0.8 / 2.0)
                upper_bar_bottom = None
                if nearest_upper is not None:
                    upper_bar_bottom = nearest_upper - (0.8 / 2.0)
                limits = []
                if next_bottom is not None:
                    limits.append(next_bottom - safe_gap)
                if upper_bar_bottom is not None:
                    limits.append(upper_bar_bottom - safe_gap)
                    id_line_h_base = 0.24
                    upper_id_top = upper_bar_bottom - safe_gap
                    upper_id_bottom = upper_id_top - id_line_h_base
                    limits.append(upper_id_bottom - safe_gap)
                font_size = 11
                if limits:
                    limit_top = min(limits)
                    avail = limit_top - y_bottom
                    if avail <= 0:
                        y_bottom = max(top_y + 0.02, limit_top - block_h)
                        avail = limit_top - y_bottom
                    if avail < block_h:
                        line_h = max(min_h, avail / lines_count)
                        block_h = line_h * lines_count
                        if block_h - avail > 1e-9 and line_h <= min_h + 1e-9:
                            max_lines = int(avail / min_h)
                            if max_lines <= 0:
                                max_lines = 1
                            if max_lines < lines_count:
                                if max_lines == 1:
                                    lines = [lines[0] if lines else ""]
                                else:
                                    lines = lines[: max_lines - 1] + ["..."]
                                lines_count = len(lines)
                                wrapped = "<br>".join(lines)
                                block_h = line_h * lines_count
                        font_size = max(
                            9,
                            int(
                                round(
                                    11
                                    * (
                                        block_h
                                        / max(1e-9, line_h_base * max(1, lines_count))
                                    )
                                )
                            ),
                        )
                fig.add_annotation(
                    x=mid_x,
                    y=y_bottom,
                    text=wrapped,
                    showarrow=False,
                    align="center",
                    yanchor="bottom",
                    font=dict(size=font_size, color="#222222"),
                )
                bottom_y = y_pos[j] - (0.8 / 2.0) - 0.06
                fig.add_annotation(
                    x=mid_x,
                    y=bottom_y,
                    text=f"{escape(sid)} · Episode {escape(local_eps[j]['ID'])}",
                    showarrow=False,
                    align="center",
                    yanchor="top",
                    font=dict(size=11, color="#333333"),
                )

        # --- 3. Configure Layout ---
        chart_title = cascade_data["title"]["value"]
        tick_formats = {
            "year": "%Y", "quarter": "%Y Q%q", "month": "%Y-%m",
            "day": "%Y-%m-%d", "hour": "%Y-%m-%d %H",
            "minute": "%Y-%m-%d %H:%M", "second": "%Y-%m-%d %H:%M:%S",
        }
        tick_precision = next((p for p in reversed(tick_formats) if p in granularities), "minute")
        tickformat_str = tick_formats[tick_precision]

        # --- Add Legend for Participants ---
        unique_participants = {}
        for row in episode_rows:
            parts = row.get("Participants", [])
            for p in parts:
                p_id = p["id"]
                if p_id not in unique_participants:
                    unique_participants[p_id] = p

        sorted_parts = sorted(
            unique_participants.values(), key=lambda x: (x["type"], x["name"])
        )

        for p in sorted_parts:
            p_id = p["id"]
            if p_id in self.participant_style_map:
                color, marker = self.participant_style_map[p_id]
                fig.add_trace(
                    go.Scatter(
                        x=[None],
                        y=[None],
                        mode="markers",
                        marker=dict(
                            size=5,
                            color=color,
                            symbol=marker,
                            line=dict(color="black", width=0.5),
                        ),
                        name=f"{p['name']} ({p['type']})",
                        legendgroup="Participants",
                        legendrank=1000,
                        showlegend=True,
                    )
                )

        # --- Relations Legend ---
        # 5. Dynamic Legend Generation
        # ----------------------------
        # Instead of a static legend, we scan the data to find which relation types are actually present.
        # This ensures the legend is accurate and complete without showing unused types.

        # Collect all unique relations actually present in the data
        present_relations = set()
        for row in episode_rows:
            rels = row.get("Relations", [])
            for rel in rels:
                rel_name = rel.get("name")
                if rel_name:
                    present_relations.add(rel_name)

        if self.relation_style_map:
            # Add a header for relations
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line=dict(width=0),
                    name="--- Relations ---",
                    legendgroup="Relations",
                    showlegend=True,
                    legendrank=2000,
                )
            )

            # Sort relations for consistent legend order
            sorted_rel_names = sorted(present_relations)

            for rel_name in sorted_rel_names:
                # Get style if exists, otherwise generate/default
                if rel_name in self.relation_style_map:
                    r_color, r_dash = self.relation_style_map[rel_name]
                else:
                    # Fallback if not in map (should be rare if map is complete)
                    r_color, r_dash = self._get_relation_style(rel_name)

                fig.add_trace(
                    go.Scatter(
                        x=[None],
                        y=[None],
                        mode="lines",
                        line=dict(color=r_color, width=1.5, dash=r_dash),
                        name=rel_name,
                        legendgroup="Relations",
                        legendrank=2001,
                        showlegend=True,
                    )
                )

        fig.update_layout(
            title=chart_title,
            dragmode="pan",
            xaxis=dict(
                type="date",
                range=range_x_initial,
                rangeslider=dict(visible=False),
                title="Episode time",
                tickformat=tickformat_str,
                dtick="M3" if tick_precision == "quarter" else None,
                hoverformat=tickformat_str,
                showticklabels=False if all_unknown_time else True,
            ),
            yaxis=dict(
                title="Episodes (Staggered)",
                tickmode="array",
                showticklabels=False,
                showgrid=True,
                zeroline=False,
                fixedrange=False,
                range=[
                    -0.12,
                    (
                        max(episode_y_positions_global)
                        if episode_y_positions_global
                        else episode_y_base
                    )
                    + 0.8,
                ],
            ),
            barmode="overlay",
            hovermode="closest",
            plot_bgcolor="white",
            showlegend=True,
            legend=dict(
                title="Participants",
                orientation="v",
                yanchor="top",
                y=1,
                xanchor="left",
                x=1.02,
            ),
            hoverlabel=dict(
                align="left",
            ),
        )

        # --- 4. Save Output ---
        # If an output path is provided, save the figure.
        # For HTML output, we inject custom JavaScript to add interactive controls:
        # - A compactness slider to adjust the time window view.
        # - A time window slider to scroll through the timeline.
        if output_path:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            if output_path.endswith(".html"):
                html = fig.to_html(
                    full_html=True,
                    include_plotlyjs="cdn",
                    config={
                        "scrollZoom": False,
                        "doubleClick": "reset",
                        "modeBarButtonsToRemove": [
                            "zoom2d",
                            "zoomIn2d",
                            "zoomOut2d",
                            "autoScale2d",
                            "resetScale2d",
                            "lasso2d",
                            "select2d",
                        ],
                    },
                )
                if not dated_rows:
                    with open(output_path, "w", encoding="utf-8") as f:
                        f.write(html)
                    return fig
                epoch = datetime(1970, 1, 1)
                dataset_min_ms = (min_time - epoch) // timedelta(milliseconds=1)
                effective_max_right = max_time + end_buffer
                dataset_max_ms = (effective_max_right - epoch) // timedelta(milliseconds=1)
                window_ms = int(window_sec * 1000)
                min_window_ms = int(slider_min_sec * 1000)
                max_window_ms = int((dataset_max_ms - dataset_min_ms) * 1.5)
                html += f"""
<div style="margin-top:12px;padding:8px 0;border-top:1px solid #eee;">
  <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">
    <label style="font-size:12px;color:#555;">紧凑度:</label>
    <input type="range" id="compactness-slider" min="0" max="1000" step="1" value="0" style="flex:1;">
    <span id="compactness-label" style="font-size:12px;color:#555;"></span>
  </div>
  <input type="range" id="time-window-slider" min="0" max="1000" step="1" value="0" style="width:100%;">
  <div id="time-window-label" style="font-size:12px;color:#555;text-align:center;margin-top:4px;"></div>
</div>
<script>
var gd = document.querySelectorAll('.plotly-graph-div')[0];
var minMs = {dataset_min_ms};
var maxMs = {dataset_max_ms};
var winMs = {window_ms};
var minWindowMs = {min_window_ms};
var maxWindowMs = {max_window_ms};
var timePrecision = "{tick_precision}";
var slider = document.getElementById('time-window-slider');
var label = document.getElementById('time-window-label');
var compact = document.getElementById('compactness-slider');
var compactLabel = document.getElementById('compactness-label');
function z2(n) {{ return (n<10?('0'+n):String(n)); }}
function fmt(ms) {{
  var d = new Date(ms);
  var Y = d.getUTCFullYear();
  var M = z2(d.getUTCMonth()+1);
  var D = z2(d.getUTCDate());
  var h = z2(d.getUTCHours());
  var m = z2(d.getUTCMinutes());
  var s = z2(d.getUTCSeconds());
  if (timePrecision === 'year') return String(Y);
  if (timePrecision === 'quarter') return Y + ' Q' + (1 + Math.floor(d.getUTCMonth() / 3));
  if (timePrecision === 'month') return Y + '-' + M;
  if (timePrecision === 'day') return Y + '-' + M + '-' + D;
  if (timePrecision === 'hour') return Y + '-' + M + '-' + D + ' ' + h;
  if (timePrecision === 'minute') return Y + '-' + M + '-' + D + ' ' + h + ':' + m;
  return Y + '-' + M + '-' + D + ' ' + h + ':' + m + ':' + s;
}}
function fmtDuration(ms) {{
  var h = ms / 3600000.0;
  if (h >= 1) return h.toFixed(1) + 'h';
  var m = ms / 60000.0;
  if (m >= 1) return m.toFixed(0) + 'm';
  var s = ms / 1000.0;
  return s.toFixed(0) + 's';
}}
function updateCompactLabel() {{
  var frac = (winMs - minWindowMs) / Math.max(1, (maxWindowMs - minWindowMs));
  compactLabel.textContent = (Math.round(frac * 100)) + '% / ' + fmtDuration(winMs);
}}
function setRangeFromSlider() {{
  var frac = parseFloat(slider.value) / 1000.0;
  var dsSpan = maxMs - minMs;
  var startMin = minMs;
  var moveSpan = dsSpan;
  if (moveSpan < 1) moveSpan = 1;
  var startMs = Math.round(startMin + frac * moveSpan);
  var endMs = startMs + winMs;
  var r0 = new Date(startMs).toISOString();
  var r1 = new Date(endMs).toISOString();
  Plotly.relayout(gd, {{'xaxis.range': [r0, r1]}});
  label.textContent = fmt(startMs) + '  →  ' + fmt(endMs) + ' (' + fmtDuration(winMs) + ')';
}}
slider.addEventListener('input', setRangeFromSlider);
compact.addEventListener('input', function() {{
  var cfrac = parseFloat(compact.value) / 1000.0;
  winMs = Math.round(minWindowMs + cfrac * (maxWindowMs - minWindowMs));
  var r = gd.layout.xaxis && gd.layout.xaxis.range ? gd.layout.xaxis.range : null;
  var currentStart = r ? new Date(r[0]).getTime() : minMs;
  var dsSpan = maxMs - minMs;
  var startMin = minMs;
  var moveSpan = dsSpan;
  if (moveSpan < 1) moveSpan = 1;
  if (currentStart < startMin) currentStart = startMin;
  var startMax = startMin + moveSpan;
  if (currentStart > startMax) currentStart = startMax;
  var r0 = new Date(currentStart).toISOString();
  var r1 = new Date(currentStart + winMs).toISOString();
  Plotly.relayout(gd, {{'xaxis.range': [r0, r1]}});
  var frac = (currentStart - startMin) / moveSpan;
  var v = Math.max(0, Math.min(1000, Math.round(frac * 1000)));
  slider.value = String(v);
  label.textContent = fmt(currentStart) + '  →  ' + fmt(currentStart + winMs) + ' (' + fmtDuration(winMs) + ')';
  updateCompactLabel();
}});
// initialize compact slider position from current winMs
(function initControls() {{
  var fracWin = (winMs - minWindowMs) / Math.max(1, (maxWindowMs - minWindowMs));
  compact.value = String(Math.max(0, Math.min(1000, Math.round(fracWin * 1000))));
  updateCompactLabel();
}})();
gd.on('plotly_relayout', function(e) {{
  var r = gd.layout.xaxis && gd.layout.xaxis.range ? gd.layout.xaxis.range : null;
  if (!r) return;
  var r0ms = new Date(r[0]).getTime();
  var dsSpan = maxMs - minMs;
  var startMin = minMs;
  var moveSpan = dsSpan;
  if (moveSpan < 1) moveSpan = 1;
  var frac = (r0ms - startMin) / moveSpan;
  if (isFinite(frac)) {{
    var v = Math.max(0, Math.min(1000, Math.round(frac * 1000)));
    slider.value = String(v);
    var endMs = r0ms + winMs;
    label.textContent = fmt(r0ms) + '  →  ' + fmt(endMs) + ' (' + fmtDuration(winMs) + ')';
  }}
}});
</script>
"""
                with open(output_path, "w", encoding="utf-8") as f:
                    f.write(html)
            elif output_path.endswith(".png"):
                html_path = output_path.replace(".png", ".html")
                fig.write_html(html_path)
                print(f"Interactive HTML saved to {html_path}")
                try:
                    fig.write_image(output_path)
                except Exception as e:
                    print(f"Could not save static image: {e}")
            else:
                fig.write_html(output_path + ".html")

        return fig
