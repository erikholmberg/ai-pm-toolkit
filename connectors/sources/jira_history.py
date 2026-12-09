#!/usr/bin/env python3
"""
jira history — replay issue changelogs into sprint, burndown and transition rows.

The `issues` dataset is a snapshot: what each ticket looks like now. Three of
the delivery questions a PM actually asks are about what it looked like *then*
— what was in the sprint on day one, what was still open on day six, how long
a ticket sat in review. Jira answers none of them from current field values;
the answers are in each issue's changelog.

Everything here is a pure function over the JSON Jira already returns for
`search?expand=changelog`, so it runs identically against the API and the
fixture and needs no extra requests per sprint or per board.

Three replay rules carry the weight, and each replaces a shortcut that returns
a plausible wrong number:

1. **Sprint membership is a timeline, not a field.** An issue's sprint field
   lists every sprint it is associated with today. "Committed" means it was in
   the sprint when the sprint *started*, so an issue added on day four counts
   toward scope added, not commitment — reading the field alone would put it
   in both. Membership at any instant is rebuilt from the `Sprint` changelog.

2. **"Done in the sprint" is status at the close, not a resolution date.**
   An issue reopened after the sprint has no resolution date any more, and one
   resolved before the sprint began was never the sprint's work. Completed
   points are issues that were not done at the start and were done at the end,
   judged by Jira's own status *categories* (teams rename statuses constantly).

3. **Points are today's estimate.** The changelog records estimate changes but
   replaying them per day is a different order of cost; an issue re-estimated
   mid-sprint is counted at its current value throughout. Recorded as a
   warning whenever any estimate changed, so the caveat travels with the file.

Requirements:
    None (stdlib only).
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

__all__ = [
    "parse_ts",
    "sprint_objects",
    "IssueHistory",
    "build_histories",
    "collect_sprints",
    "sprint_rows",
    "burndown_rows",
    "transition_rows",
    "pick_sprint",
]


# --------------------------------------------------------------------------
# Timestamps
# --------------------------------------------------------------------------

_TS_FORMATS = (
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d",
)


def parse_ts(raw: Any) -> Optional[datetime]:
    """Jira timestamp -> aware datetime, or None.

    Jira emits "2026-01-23T14:45:00.000-0500" from the platform API and
    "...Z" from the Agile API; the legacy sprint blob uses "-05:00". Naive
    values are taken as UTC so every comparison below is between aware times.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text in ("<null>", "null"):
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+0000"
    if len(text) > 6 and text[-3] == ":" and text[-6] in "+-":
        text = text[:-3] + text[-2:]
    for fmt in _TS_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _iso(moment: Optional[datetime]) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S%z") if moment else ""


# --------------------------------------------------------------------------
# Sprint field shapes
# --------------------------------------------------------------------------


def sprint_objects(value: Any) -> List[Dict[str, Any]]:
    """Normalize a sprint field value to a list of dicts.

    Modern Jira returns objects. Older Greenhopper returns one serialized blob
    per sprint — "...Sprint@1a2b[id=41,state=CLOSED,name=Sprint 41,
    startDate=...,completeDate=<null>]" — and both still turn up, sometimes in
    the same result set.
    """
    if not value:
        return []
    out = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            data = item
        else:
            body = re.search(r"\[(.*)\]\s*$", str(item), re.S)
            if not body:
                continue
            # Split on ",key=" so a comma inside a sprint name survives.
            data = dict(
                part.split("=", 1)
                for part in re.split(r",(?=[A-Za-z]+=)", body.group(1))
                if "=" in part
            )
        sprint_id = str(data.get("id", "")).strip()
        if not sprint_id:
            continue
        out.append(
            {
                "id": sprint_id,
                "name": str(data.get("name", "") or sprint_id).strip(),
                "state": str(data.get("state", "") or "").strip().lower(),
                "start": parse_ts(data.get("startDate")),
                "end": parse_ts(data.get("endDate")),
                "complete": parse_ts(data.get("completeDate")),
            }
        )
    return out


def _id_set(raw: Any) -> Set[str]:
    """Sprint ids from a changelog `from`/`to` cell ("41, 42" or "")."""
    return {part.strip() for part in str(raw or "").split(",") if part.strip()}


# --------------------------------------------------------------------------
# Per-issue history
# --------------------------------------------------------------------------


class IssueHistory:
    """One issue's sprint membership and status, queryable at any instant."""

    def __init__(
        self,
        key: str,
        issue_type: str,
        points: float,
        created: Optional[datetime],
        sprint_timeline: List[Tuple[datetime, Set[str]]],
        status_timeline: List[Tuple[datetime, str, str]],
        truncated: bool,
        reestimated: bool,
    ):
        self.key = key
        self.type = issue_type
        self.points = points
        self.created = created
        # (effective from, sprint ids) ascending; first entry dates from creation.
        self.sprint_timeline = sprint_timeline
        # (effective from, status, previous status) ascending.
        self.status_timeline = status_timeline
        self.truncated = truncated
        self.reestimated = reestimated

    def sprints_at(self, moment: datetime) -> Set[str]:
        current: Set[str] = set()
        for effective, ids in self.sprint_timeline:
            if effective > moment:
                break
            current = ids
        return current

    def status_at(self, moment: datetime) -> str:
        current = ""
        for effective, status, _previous in self.status_timeline:
            if effective > moment:
                break
            current = status
        return current

    def existed_at(self, moment: datetime) -> bool:
        return self.created is None or self.created <= moment


def _points(raw: Any) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def _history_entries(issue: Dict[str, Any]) -> List[Tuple[datetime, Dict[str, Any]]]:
    entries = []
    for history in ((issue.get("changelog") or {}).get("histories")) or []:
        when = parse_ts(history.get("created"))
        if when is None:
            continue
        for item in history.get("items") or []:
            entries.append((when, item))
    entries.sort(key=lambda pair: pair[0])
    return entries


def _build_one(
    issue: Dict[str, Any], points_field: Optional[str], sprint_field: Optional[str]
) -> IssueHistory:
    fields = issue.get("fields") or {}
    created = parse_ts(fields.get("created"))
    origin = created or datetime.min.replace(tzinfo=timezone.utc)
    entries = _history_entries(issue)

    # -- sprint membership -------------------------------------------------
    current_ids = {s["id"] for s in sprint_objects(fields.get(sprint_field))} if sprint_field else set()
    sprint_changes = [
        (when, item) for when, item in entries
        if str(item.get("field", "")).lower() == "sprint"
    ]
    if sprint_changes:
        # What it held before the first recorded change is that change's `from`.
        timeline = [(origin, _id_set(sprint_changes[0][1].get("from")))]
        timeline += [(when, _id_set(item.get("to"))) for when, item in sprint_changes]
    else:
        # No sprint history: it has been where it is now since it was created.
        timeline = [(origin, current_ids)]

    # -- status ------------------------------------------------------------
    current_status = str((fields.get("status") or {}).get("name", "") or "")
    status_changes = [
        (when, item) for when, item in entries
        if str(item.get("field", "")).lower() == "status"
    ]
    statuses: List[Tuple[datetime, str, str]] = []
    if status_changes:
        initial = str(status_changes[0][1].get("fromString", "") or "")
        if initial:
            statuses.append((origin, initial, ""))
        for when, item in status_changes:
            statuses.append(
                (when, str(item.get("toString", "") or ""), str(item.get("fromString", "") or ""))
            )
    else:
        resolved = parse_ts(fields.get("resolutiondate"))
        if resolved and resolved > origin:
            # Resolved with no recorded transitions (imported, or the changelog
            # was trimmed). Treating the current status as true since creation
            # would mark it done before every sprint it was ever in.
            statuses.append((resolved, current_status, ""))
        elif current_status:
            statuses.append((origin, current_status, ""))

    changelog = issue.get("changelog") or {}
    total = changelog.get("total")
    returned = len(changelog.get("histories") or [])
    points_name = (points_field or "").lower()
    return IssueHistory(
        key=str(issue.get("key", "")),
        issue_type=str((fields.get("issuetype") or {}).get("name", "") or ""),
        points=_points(fields.get(points_field)) if points_field else 0.0,
        created=created,
        sprint_timeline=timeline,
        status_timeline=statuses,
        truncated=isinstance(total, int) and total > returned,
        reestimated=any(
            str(item.get("fieldId", "") or "").lower() == points_name
            or str(item.get("field", "")).lower() in ("story points", "story point estimate")
            for _when, item in entries
        ),
    )


def build_histories(
    issues: Iterable[Dict[str, Any]],
    points_field: Optional[str],
    sprint_field: Optional[str],
) -> List[IssueHistory]:
    return [_build_one(issue, points_field, sprint_field) for issue in issues]


def collect_sprints(
    issues: Iterable[Dict[str, Any]], sprint_field: Optional[str]
) -> List[Dict[str, Any]]:
    """Every sprint seen on any issue, oldest first.

    Sprint metadata rides on the issues, so no board id and no Agile API call
    is needed — and a sprint only shows up here if the JQL reached an issue
    that is still associated with it.
    """
    if not sprint_field:
        return []
    seen: Dict[str, Dict[str, Any]] = {}
    for issue in issues:
        for sprint in sprint_objects((issue.get("fields") or {}).get(sprint_field)):
            known = seen.setdefault(sprint["id"], sprint)
            for key in ("start", "end", "complete"):
                # The legacy blob and the object form can disagree on which
                # dates they carry; keep whichever one has a value.
                if known.get(key) is None and sprint.get(key) is not None:
                    known[key] = sprint[key]
    far_future = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(seen.values(), key=lambda s: (s["start"] or far_future, s["name"]))


# --------------------------------------------------------------------------
# sprints — one row per sprint
# --------------------------------------------------------------------------


def _close_of(sprint: Dict[str, Any], now: datetime) -> Optional[datetime]:
    """The instant to judge a sprint's outcome at."""
    if sprint["complete"]:
        return sprint["complete"]
    if sprint["state"] == "closed":
        return sprint["end"]
    if sprint["end"] is None:
        return now
    return min(sprint["end"], now)


def _done_at(issue: "IssueHistory", moment: datetime, done_statuses: Set[str]) -> bool:
    return issue.existed_at(moment) and issue.status_at(moment).lower() in done_statuses


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def sprint_rows(
    sprints: List[Dict[str, Any]],
    histories: List[IssueHistory],
    done_statuses: Set[str],
    *,
    include_active: bool = False,
    now: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Committed / completed / carried-over points per sprint."""
    now = now or datetime.now(timezone.utc)
    warnings: List[str] = []
    rows: List[Dict[str, Any]] = []
    skipped_open: List[str] = []
    undated: List[str] = []
    already_done = 0

    for sprint in sprints:
        if sprint["start"] is None:
            # Future sprints have no start date; nothing has happened in them.
            if sprint["state"] != "future":
                undated.append(sprint["name"])
            continue
        if sprint["state"] != "closed" and not include_active:
            skipped_open.append(sprint["name"])
            continue
        start, close = sprint["start"], _close_of(sprint, now)
        if close is None or close < start:
            undated.append(sprint["name"])
            continue

        committed = completed = added = removed = carry = 0.0
        issue_count = 0
        for issue in histories:
            at_start = issue.existed_at(start) and sprint["id"] in issue.sprints_at(start)
            at_close = sprint["id"] in issue.sprints_at(close)
            if not (at_start or at_close):
                continue
            if _done_at(issue, start, done_statuses):
                # Finished before the sprint began (typically closed in the gap
                # after the previous sprint). It is in the sprint, but it is
                # neither commitment nor output of it — Jira's own report files
                # these under "completed outside this sprint".
                already_done += 1
                continue
            issue_count += 1
            if at_start:
                committed += issue.points
            if at_start and not at_close:
                removed += issue.points
            if at_close and not at_start:
                added += issue.points
            if at_close:
                if _done_at(issue, close, done_statuses):
                    completed += issue.points
                else:
                    carry += issue.points

        rows.append(
            {
                "sprint": sprint["name"],
                "completed": _fmt(completed),
                "committed": _fmt(committed),
                "carry_over": _fmt(carry),
                "added": _fmt(added),
                "removed": _fmt(removed),
                "issues": str(issue_count),
                "state": sprint["state"],
                "start_date": _iso(start),
                "end_date": _iso(close),
            }
        )

    if skipped_open:
        warnings.append(
            f"skipped {len(skipped_open)} sprint(s) that are not closed "
            f"({', '.join(skipped_open)}): a part-finished sprint reads as a "
            f"velocity collapse. Pass --include-active to keep them."
        )
    if undated:
        warnings.append(
            f"skipped {len(undated)} sprint(s) with no usable start/end date: "
            f"{', '.join(undated)}"
        )
    if already_done:
        warnings.append(
            f"{already_done} issue-sprint pairing(s) left out: the issue was "
            f"already done when the sprint started"
        )
    warnings += _history_warnings(histories)
    return rows, warnings


def _history_warnings(histories: List[IssueHistory]) -> List[str]:
    warnings = []
    truncated = [h.key for h in histories if h.truncated]
    if truncated:
        warnings.append(
            f"changelog truncated by Jira for {len(truncated)} issue(s) "
            f"(e.g. {', '.join(truncated[:3])}); their earliest sprint and status "
            f"history is missing, so early-sprint numbers may be low"
        )
    reestimated = sum(1 for h in histories if h.reestimated)
    if reestimated:
        warnings.append(
            f"{reestimated} issue(s) were re-estimated; points are counted at "
            f"today's value in every sprint, not the value at the time"
        )
    if histories and not any(h.points for h in histories):
        warnings.append(
            "no issue carries story points, so every total is 0 — check the "
            "points field mapping (--points-field)"
        )
    return warnings


# --------------------------------------------------------------------------
# burndown — one row per day of one sprint
# --------------------------------------------------------------------------


def pick_sprint(
    sprints: List[Dict[str, Any]], wanted: Optional[str]
) -> Optional[Dict[str, Any]]:
    """The named sprint, else the active one, else the most recently closed."""
    dated = [s for s in sprints if s["start"] is not None]
    if wanted:
        target = wanted.strip().lower()
        for sprint in dated:
            if sprint["name"].lower() == target or sprint["id"] == target:
                return sprint
        return None
    active = [s for s in dated if s["state"] == "active"]
    if active:
        return active[-1]
    closed = [s for s in dated if s["state"] == "closed"]
    return closed[-1] if closed else (dated[-1] if dated else None)


def burndown_rows(
    sprint: Dict[str, Any],
    histories: List[IssueHistory],
    done_statuses: Set[str],
    *,
    now: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Remaining points at the end of each day of one sprint.

    Scope added mid-sprint raises the line and scope removed drops it, which is
    what a burndown is supposed to show; `total` stays the day-one commitment
    so the ideal line the checker draws is the plan, not the moving target.
    """
    now = now or datetime.now(timezone.utc)
    start, close = sprint["start"], _close_of(sprint, now)
    if start is None or close is None or close < start:
        return [], [f"sprint {sprint['name']!r} has no usable start/end date"]

    zone = start.tzinfo
    total = sum(
        h.points for h in histories
        if h.existed_at(start)
        and sprint["id"] in h.sprints_at(start)
        and not _done_at(h, start, done_statuses)
    )
    rows = []
    day: date = start.date()
    last_day = close.astimezone(zone).date()
    while day <= last_day:
        end_of_day = datetime.combine(day, time(23, 59, 59), tzinfo=zone)
        moment = min(end_of_day, close)
        remaining = sum(
            h.points for h in histories
            if h.existed_at(moment)
            and sprint["id"] in h.sprints_at(moment)
            and h.status_at(moment).lower() not in done_statuses
        )
        rows.append(
            {
                "date": day.isoformat(),
                "remaining_points": _fmt(remaining),
                "total": _fmt(total),
                "sprint": sprint["name"],
            }
        )
        day += timedelta(days=1)
    return rows, _history_warnings(histories)


# --------------------------------------------------------------------------
# transitions — one row per status an issue entered
# --------------------------------------------------------------------------


def transition_rows(histories: List[IssueHistory]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Status log: each row is "this issue entered this status at this time"."""
    rows = []
    for issue in histories:
        for effective, status, previous in issue.status_timeline:
            if not status:
                continue
            rows.append(
                {
                    "id": issue.key,
                    "status": status,
                    "changed_at": _iso(effective),
                    "from_status": previous,
                    "type": issue.type,
                }
            )
    warnings = []
    truncated = [h.key for h in histories if h.truncated]
    if truncated:
        warnings.append(
            f"changelog truncated by Jira for {len(truncated)} issue(s) "
            f"(e.g. {', '.join(truncated[:3])}); their earliest transitions are missing"
        )
    return rows, warnings
