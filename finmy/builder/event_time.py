"""Calendar values carried by ordinary EventCascade time fields."""

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache


BOUNDARY_INSTRUCTIONS = (
    "For start_time and end_time, put the supported calendar position in value: "
    "YYYY, YYYY-Q1 through YYYY-Q4 (calendar quarters), YYYY-MM, YYYY-MM-DD, "
    "or an ISO date-time at the source precision, retaining any explicit offset. "
    "For example, 'in and around April 2002' gives 2002-04. Keep the exact source "
    "wording in evidence_source_contents and explain approximations or anchored "
    "inferences in reasons. Set each unsupported boundary independently to unknown. "
    "A fiscal period end or publication date alone does not date a filing or action."
)

_QUARTERS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_CALENDAR = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
_CLOCK = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}(?::(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.\d+)?)?)?"
    r"(?:Z|[+-]\d{2}:\d{2})?"
)
_MONTH_QUALIFIER = r"^(?:early|mid|late|end of|beginning of)\s+"


@dataclass(frozen=True)
class EventTime:
    value: str
    precision: str
    first: datetime
    last: datetime

    @property
    def label(self):
        return self.value.replace("-Q", " Q") if self.precision == "quarter" else self.value

    @property
    def gantt_end(self):
        # Keep the historical same-day marker for exact dates. Coarse end
        # values extend to the end of their period at Plotly's ms resolution.
        if self.precision in {"year", "quarter", "month"}:
            return self.last.replace(microsecond=999000)
        return self.first


def _period(value, precision, year, first_month, last_month, day=None):
    first = datetime(year, first_month, day or 1)
    last_day = day or calendar.monthrange(year, last_month)[1]
    last = datetime.combine(datetime(year, last_month, last_day).date(), time.max)
    return EventTime(value, precision, first, last)


def _legacy_iso(text):
    """Retain the supported part of an older, annotated ISO expression."""
    text = re.sub(r"(?<=\d) UTC$", "Z", text)
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)
    base, _, note = text.partition(" (")
    if note.endswith(")") and (_CLOCK.fullmatch(base) or _CALENDAR.fullmatch(base)):
        offset = re.search(r"\bUTC([+-])(\d{1,2})(?::(\d{2}))?\)$", note)
        if offset and _CLOCK.fullmatch(base) and not re.search(r"(Z|[+-]\d{2}:\d{2})$", base):
            return f"{base}{offset[1]}{int(offset[2]):02}:{offset[3] or '00'}"
        timing_note = re.match(
            r"(?:estimated|approximate|exact (?:date|time)|morning|afternoon|evening|post-dusk|shortly after \d+)\b",
            note, re.I,
        )
        if timing_note or re.fullmatch(r"[A-Za-z ]+ time\)", note, re.I):
            return base
    # Some drafts give a calendar month and a clock, with no day to put it on.
    month = re.fullmatch(r"(\d{4}-\d{2})T\d{2}:\d{2}(?::\d{2})?Z?", text)
    if month:
        return month[1]
    # A clock followed by an unqualified zone name still gives a local date.
    # Keep the original wording rather than assigning a guessed UTC offset.
    local = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2})[T ]\d{2}:\d{2}(?::\d{2})? (?:[A-Z]{2,5}|[A-Za-z]+ [Tt]ime)", text
    )
    return local[1] if local else text


@lru_cache(maxsize=2048)
def _parse(text, legacy_v2):
    # Historical v2 Sparse manifests are replayed against the original set of
    # recognized spellings; a previously unchecked scope must stay unchecked.
    if not legacy_v2:
        text = _legacy_iso(text)
        text = re.sub(r"^(?:in (?:and|or) around|around|approximately|circa)\s+", "", text, flags=re.I)
        word = re.fullmatch(r"(first|second|third|fourth) quarter (?:of )?(\d{4})", text, re.I)
        number = re.fullmatch(r"Q([1-4]) (?:of )?(\d{4})", text, re.I)
        if word:
            text = f"{word[2]}-Q{_QUARTERS[word[1].lower()]}"
        elif number:
            text = f"{number[2]}-Q{number[1]}"
        quarter = re.fullmatch(r"(\d{4})[- ]?Q([1-4])", text, re.I)
        if quarter:
            year, q = map(int, quarter.groups())
            return _period(f"{year:04}-Q{q}", "quarter", year, q * 3 - 2, q * 3)

    match = _CALENDAR.fullmatch(text)
    if match:
        year, month, day = (int(part) if part is not None else None for part in match.groups())
        if not legacy_v2 and (month == 0 or day == 0):
            return None
        precision = "day" if day else "month" if month else "year"
        return _period(text, precision, year, month or 1, month or 12, day)
    clock = _CLOCK.fullmatch(text)
    if clock and (not legacy_v2 or clock["minute"]):
        point = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if point.tzinfo:
            point = point.astimezone(timezone.utc).replace(tzinfo=None)
        precision = "second" if clock["second"] else "minute" if clock["minute"] else "hour"
        last = point
        if not legacy_v2 and precision in {"hour", "minute"}:
            step = timedelta(hours=1) if precision == "hour" else timedelta(minutes=1)
            last = point + (step - timedelta(microseconds=1))
        return EventTime(text, precision, point, last)

    # Recognize only complete English calendar expressions. A reporting-period
    # sentence may contain a date that does not locate the activity at all.
    month_text = re.sub(_MONTH_QUALIFIER, "", text, flags=re.I)
    if not legacy_v2 and not re.fullmatch(r"(?:[A-Za-z]+ (?:\d{1,2}, )?|\d{1,2} [A-Za-z]+ )\d{4}", month_text):
        return None
    for fmt in ("%B %Y", "%b %Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            point = datetime.strptime(month_text, fmt)
        except ValueError:
            continue
        if "%d" in fmt:
            return _period(point.date().isoformat(), "day", point.year, point.month, point.month, point.day)
        return _period(f"{point.year:04}-{point.month:02}", "month", point.year, point.month, point.month)
    return None


def parse_event_time(field, *, legacy_v2=False):
    value = field.get("value") if isinstance(field, dict) else field
    if not isinstance(value, str):
        return None
    try:
        return _parse(value.strip(), legacy_v2)
    except (ValueError, OverflowError):
        # Impossible dates and offsets cannot place a boundary on the timeline.
        return None


def normalize_build_times(role, result):
    """Normalize newly generated boundaries before saving the role result."""
    if role not in {"SkeletonReconstructor", "SkeletonChecker", "EpisodeReconstructor"}:
        return

    def visit(node):
        if not isinstance(node, dict):
            return
        for key in ("start_time", "end_time"):
            field = node.get(key)
            if not isinstance(field, dict) or not isinstance(field.get("value"), str):
                continue
            raw = field["value"]
            parsed = parse_event_time(raw)
            value = parsed.value if parsed else "unknown"
            if raw != value:
                # Keep the model's original wording separate from verbatim source evidence.
                reasons = field.setdefault("reasons", [])
                if isinstance(reasons, list):
                    reasons.append(f"Original time expression: {raw}")
                field["value"] = value
        for key in ("stages", "episodes"):
            if isinstance(node.get(key), list):
                for child in node[key]:
                    visit(child)

    visit(result)
