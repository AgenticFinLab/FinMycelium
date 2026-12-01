"""Versioned construction checks and lossless prompt projections."""

import copy

from finmy.builder.event_time import parse_event_time
from .validation import scalar


CONSTRUCTION_CONTRACT_VERSION = 3
ROLE_RESULTS = {
    "participants": "Results of ParticipantReconstructor",
    "transactions": "Results of TransactionReconstructor",
}
EPISODE_SCOPE_FIELDS = ("episode_id", "name", "index_in_stage", "start_time", "end_time")
UNKNOWN = {None, "", "unknown", "unspecified", "null", "none", "n/a"}


def compact_values(value):
    """Project verified-field values, retaining all facts, order and identifiers."""
    if isinstance(value, dict):
        if isinstance(value.get("value"), str):
            return value["value"]
        return {key: compact_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [compact_values(item) for item in value]
    return copy.deepcopy(value)


def episode_scope(episode):
    return compact_values({key: episode[key] for key in EPISODE_SCOPE_FIELDS if key in episode})


def stage_scope(stage):
    return {**compact_values({key: stage[key] for key in
                             ("stage_id", "name", "index_in_event", "start_time", "end_time")
                             if key in stage}),
            "episodes": [episode_scope(ep) for ep in stage.get("episodes", [])]}


def _identity_value(value):
    value = scalar(value)
    return " ".join(value.split()).casefold() if isinstance(value, str) else None


def participant_registry(results):
    """Keep canonical ID/name/type bindings; roles may vary between episodes."""
    registry = {}
    for result in results:
        for participant in result.get("ParticipantReconstructor", {}).get("participants", []):
            identifier = participant["participant_id"]
            entry = registry.setdefault(identifier, {"participant_id": identifier})
            for key in ("name", "participant_type"):
                candidate = scalar(participant.get(key))
                if _identity_value(entry.get(key)) in UNKNOWN:
                    entry[key] = candidate
                elif _identity_value(candidate) != _identity_value(entry[key]):
                    raise ValueError(f"Participant identity drift: {identifier}.{key}; reuse canonical binding")
            entry["base_role"] = scalar(participant.get("base_role"))
            entry["attributes"] = compact_values(participant.get("attributes", {}))
    return list(registry.values())


def validate_participant_identity(participants, previous_results):
    return participant_registry([*previous_results, {"ParticipantReconstructor": {"participants": participants}}])


def validate_episode_reuse(payload, target):
    for key, placeholder in ROLE_RESULTS.items():
        if payload.get(key) != placeholder:
            raise ValueError(f"episode.{key}: must equal {placeholder!r}; arrays belong to the preceding role")
    for key in EPISODE_SCOPE_FIELDS:
        if scalar(payload.get(key)) != scalar(target.get(key)):
            raise ValueError(f"Episode scope drift: {key} must match the checked skeleton")


def date_interval(value, *, version=CONSTRUCTION_CONTRACT_VERSION):
    parsed = parse_event_time(value, legacy_v2=version == 2)
    return (parsed.first, parsed.last) if parsed else None


def check_temporal_scope(target, *, participants=(), transactions=(), version=CONSTRUCTION_CONTRACT_VERSION):
    start = date_interval(target.get("start_time"), version=version)
    end = date_interval(target.get("end_time"), version=version)
    lower, upper = start[0] if start else None, end[1] if end else None
    if lower and upper and lower > upper:
        raise ValueError("Episode scope: start_time is later than end_time")
    checks = []
    items = [(f"participants[{pi}].actions[{ai}]", action)
             for pi, participant in enumerate(participants)
             for ai, action in enumerate(participant.get("actions", []))]
    items += [(f"transactions[{ti}]", transaction) for ti, transaction in enumerate(transactions)]
    for path, item in items:
        stamp = scalar(item.get("timestamp"))
        interval = date_interval(stamp, version=version)
        status = "unchecked"
        if interval and (lower or upper):
            if (lower and interval[1] < lower) or (upper and interval[0] > upper):
                raise ValueError(f"Episode scope: {path}.timestamp {stamp!r} is outside target bounds")
            status = "overlaps_known_bounds"
        checks.append({"path": path, "timestamp": stamp, "status": status})
    return {"scope": episode_scope(target), "start_checked": lower is not None,
            "end_checked": upper is not None, "items": checks}


def construction_report(cascade, *, version=CONSTRUCTION_CONTRACT_VERSION):
    results, episodes, seen_actions, duplicates = [], [], {}, []
    for si, stage in enumerate(cascade["stages"]):
        for ei, episode in enumerate(stage["episodes"]):
            locator = {"stage_index": si, "episode_index": ei, "stage_id": stage["stage_id"],
                       "episode_id": episode["episode_id"]}
            participants = episode["participants"]
            results.append({"ParticipantReconstructor": {"participants": participants}})
            episodes.append({"locator": locator, "participant_ids": [p["participant_id"] for p in participants],
                             **check_temporal_scope(episode, participants=participants,
                                                    transactions=episode["transactions"], version=version)})
            for participant in participants:
                for action in participant.get("actions", []):
                    key = (participant["participant_id"], scalar(action.get("name")), scalar(action.get("timestamp")))
                    if key in seen_actions:
                        duplicates.append({"participant_id": key[0], "name": key[1], "timestamp": key[2],
                                           "previous": seen_actions[key], "current": locator})
                    seen_actions[key] = locator
    return {"contract_version": version,
            "identity_map": participant_registry(results), "episodes": episodes,
            "repeated_action_candidates": duplicates, "semantic_support_checked": False,
            "time_policy": "Reject only provably disjoint intervals; unknown/unparsed dates remain unchecked."}
