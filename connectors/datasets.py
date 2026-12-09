#!/usr/bin/env python3
"""
Dataset contracts (shared)

The canonical column shapes every connector emits and every script already
reads.

This module — not the fetchers — is the point of the connector layer. A Jira
fetcher is worth little on its own; a Jira fetcher and a Linear fetcher that
emit *the same columns* mean `cycle-lead-time-analyzer.py` works against either
without knowing which one ran. That only holds if the column names are pinned
somewhere both connectors can read, which is here.

Every canonical name below was derived from the `_col()` alias lists already
in scripts/, not invented. The rule the derivation had to satisfy:

    A canonical name is valid only if it appears somewhere in the alias list
    of *every* script that consumes the dataset.

`_col()` returns the first alias that matches the file's headers, so a name
that is any script's alias — even its fourth — resolves correctly there. Names
that failed the rule were rejected as canonical: `resolved` appears in no
issue script's alias list for the completion date (they all say `done`), and
`category` is absent from `backlog-health-report.py` and `sprint-mix-report.py`
(both say `type`). Each column below records which scripts accept it.

Rejected-as-canonical is not rejected outright. Jira's export header for that
date is literally "Resolved", so `resolved` is carried as an *alias* on `done`:
aliases are what a connector matches source headers against, while the
canonical name is what gets written out. The two lists serve different ends and
only the canonical name has to satisfy the rule above.

Usage:
    import datasets

    spec = datasets.get("issues")
    warnings = spec.validate(rows)
    print(spec.column_names())

    python datasets.py            # list contracts
    python datasets.py issues     # full column detail for one

Requirements:
    None (stdlib only).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from _toolkit import csv_columns

__all__ = ["Column", "Dataset", "DATASETS", "get", "names", "UnknownDatasetError"]


class UnknownDatasetError(KeyError):
    """Raised when a dataset name isn't in the registry."""


@dataclass(frozen=True)
class Column:
    """One canonical column in a dataset contract.

    `aliases` is the union of spellings the consuming scripts already accept,
    which is what lets a source connector map a raw export header
    ("Story Points", "customfield_10016") onto the canonical name.
    """

    name: str
    description: str
    kind: str = "text"  # text | number | date
    required: bool = False
    aliases: Tuple[str, ...] = ()
    consumers: Tuple[str, ...] = ()

    def all_names(self) -> Tuple[str, ...]:
        """Canonical name first, then every accepted alias."""
        return (self.name,) + tuple(a for a in self.aliases if a != self.name)


@dataclass(frozen=True)
class Dataset:
    """A canonical table shape that connectors produce and scripts consume."""

    name: str
    description: str
    columns: Tuple[Column, ...]
    consumers: Tuple[str, ...] = ()
    notes: str = ""

    def column_names(self) -> List[str]:
        return [c.name for c in self.columns]

    def required_columns(self) -> List[str]:
        return [c.name for c in self.columns if c.required]

    def get_column(self, name: str) -> Optional[Column]:
        target = csv_columns.normalize(name)
        for col in self.columns:
            if csv_columns.normalize(col.name) == target:
                return col
        return None

    def resolve_header(self, header: str) -> Optional[str]:
        """Map a source header onto a canonical column name, or None.

        Matching is normalized, so "Story Points", "story_points", and
        "STORY POINTS" all land on `points`.
        """
        norm = csv_columns.normalize(header)
        for col in self.columns:
            for candidate in col.all_names():
                if csv_columns.normalize(candidate) == norm:
                    return col.name
        return None

    def validate(self, rows: Sequence[Dict[str, Any]]) -> List[str]:
        """Check rows against the contract; return warnings (never raises).

        Warnings, not errors, because a partial dataset is still useful: most
        scripts need only a subset of the columns, so a fetch missing
        `blocker_reason` should still be written out — just noisily.
        """
        warnings: List[str] = []
        if not rows:
            return [f"{self.name}: no rows returned"]

        present = set()
        for row in rows:
            present.update(row.keys())

        for col in self.columns:
            if col.required and col.name not in present:
                warnings.append(
                    f"{self.name}: required column '{col.name}' missing "
                    f"({col.description})"
                )

        extras = [c for c in sorted(present) if self.get_column(c) is None]
        if extras:
            warnings.append(
                f"{self.name}: {len(extras)} non-canonical column(s) passed "
                f"through unchanged: {', '.join(extras[:8])}"
                + (" ..." if len(extras) > 8 else "")
            )

        # Sample rather than scan: this is a smell test for a mis-mapped column,
        # and a bad mapping shows up in the first few rows or not at all.
        sample = rows[: min(50, len(rows))]
        for col in self.columns:
            if col.kind not in ("number", "date") or col.name not in present:
                continue
            bad = 0
            for row in sample:
                raw = str(row.get(col.name, "") or "").strip()
                if not raw:
                    continue
                ok = (
                    _looks_numeric(raw) if col.kind == "number" else _looks_dateish(raw)
                )
                if not ok:
                    bad += 1
            if bad:
                warnings.append(
                    f"{self.name}: column '{col.name}' expects {col.kind} but "
                    f"{bad}/{len(sample)} sampled rows don't parse — likely "
                    f"mapped to the wrong source field"
                )
        return warnings


def _looks_numeric(raw: str) -> bool:
    try:
        float(raw.replace(",", "").replace("%", "").strip())
        return True
    except ValueError:
        return False


def _looks_dateish(raw: str) -> bool:
    """Cheap shape check, not a parse.

    The connector has already normalized what it could to ISO; anything left
    that carries no digits is almost certainly not a date.
    """
    digits = sum(ch.isdigit() for ch in raw)
    return digits >= 4 and any(sep in raw for sep in ("-", "/", ":", " ")) or digits >= 6


# --------------------------------------------------------------------------
# issues — one row per ticket
#
# Consumers confirmed by reading their alias lists (7 scripts). Note that
# sprint-velocity-tracker.py, commitment-predictability-index.py, and
# sprint-burndown-checker.py are NOT consumers: they read sprint-level
# aggregates, and status-duration-analyzer.py reads a transition log. Those are
# the `sprints`, `burndown`, and `transitions` contracts further down.
# --------------------------------------------------------------------------

_ISSUE_CONSUMERS = (
    "backlog-aging-report",
    "backlog-health-report",
    "blocker-wait-summary",
    "cycle-lead-time-analyzer",
    "sprint-mix-report",
    "sprint-scope-checker",
    "throughput-wip-analyzer",
)

ISSUES = Dataset(
    name="issues",
    description="One row per ticket / work item.",
    consumers=_ISSUE_CONSUMERS,
    notes=(
        "Different consumers require different subsets: cycle-lead-time needs "
        "created + done; throughput-wip needs id plus done or status; "
        "backlog-aging needs id + created. Only id and created are marked "
        "required here — the intersection every consumer depends on."
    ),
    columns=(
        Column(
            name="id",
            description="Ticket key or unique id.",
            required=True,
            aliases=("key", "issue_key", "issue key", "issue_id", "ticket_id"),
            consumers=_ISSUE_CONSUMERS,
        ),
        Column(
            name="summary",
            description="Short title.",
            aliases=("title", "subject"),
            consumers=(
                "backlog-aging-report",
                "backlog-health-report",
                "sprint-scope-checker",
            ),
        ),
        Column(
            name="status",
            description="Current workflow state.",
            aliases=("state", "stage"),
            consumers=("backlog-health-report", "throughput-wip-analyzer"),
        ),
        Column(
            name="type",
            description="Issue type (Bug, Story, Task...).",
            aliases=("issue type", "issuetype", "issue_type"),
            consumers=(
                "backlog-health-report",
                "blocker-wait-summary",
                "sprint-mix-report",
            ),
        ),
        Column(
            name="priority",
            description="Priority label.",
            aliases=("pri",),
            consumers=(
                "backlog-aging-report",
                "backlog-health-report",
                "sprint-mix-report",
                "sprint-scope-checker",
            ),
        ),
        Column(
            name="assignee",
            description="Current assignee.",
            aliases=("assignee name", "owner"),
            consumers=("backlog-health-report", "sprint-mix-report"),
        ),
        Column(
            name="points",
            description="Story point estimate.",
            kind="number",
            aliases=(
                "story points",
                "story point",
                "estimate",
                "customfield_10016",
                "custom field (story points)",
            ),
            consumers=(
                "backlog-aging-report",
                "backlog-health-report",
                "sprint-scope-checker",
            ),
        ),
        Column(
            name="created",
            description="Creation timestamp (ISO 8601).",
            kind="date",
            required=True,
            aliases=("created date", "createdate", "created_at", "created_date"),
            consumers=(
                "backlog-aging-report",
                "backlog-health-report",
                "blocker-wait-summary",
                "cycle-lead-time-analyzer",
                "throughput-wip-analyzer",
            ),
        ),
        Column(
            name="started",
            description="Moved to in-progress (ISO 8601).",
            kind="date",
            aliases=("in_progress", "in development", "indev", "started_at"),
            consumers=(
                "blocker-wait-summary",
                "cycle-lead-time-analyzer",
                "throughput-wip-analyzer",
            ),
        ),
        Column(
            name="done",
            description="Completion timestamp (ISO 8601).",
            kind="date",
            aliases=(
                "resolved",
                "resolution date",
                "resolutiondate",
                "completed",
                "closed",
                "completed_at",
            ),
            consumers=(
                "blocker-wait-summary",
                "cycle-lead-time-analyzer",
                "throughput-wip-analyzer",
            ),
        ),
        Column(
            name="updated",
            description="Last update timestamp (ISO 8601).",
            kind="date",
            aliases=("updated date", "updatedate", "last updated"),
            consumers=("backlog-health-report",),
        ),
        Column(
            name="sprint",
            description="Sprint or cycle name.",
            aliases=("sprint_id", "cycle"),
            consumers=("throughput-wip-analyzer",),
        ),
        Column(
            name="component",
            description="Component / area.",
            aliases=("components", "component/s"),
            consumers=("sprint-mix-report",),
        ),
        Column(
            name="description",
            description="Full description body.",
            consumers=("backlog-health-report",),
        ),
        Column(
            name="blocker_reason",
            description="Why the item sat blocked.",
            aliases=("blocker", "blocked_reason", "wait_reason"),
            consumers=("blocker-wait-summary",),
        ),
    ),
)


# --------------------------------------------------------------------------
# llm_usage — one row per (date, model, feature)
#
# Unlike `issues`, this contract could NOT be derived from existing scripts:
# nothing in scripts/ reads a usage table. The cost tools there are estimators
# that take scalar assumptions (--input-tokens, --requests-per-month) and
# project forward; none of them consumes actuals. So the names here are
# designed, and grounded in the two vocabularies already in the repo rather
# than invented fresh:
#
#   * `cached_input_tokens` and `cache_write_tokens` are the parameter names
#     scripts/model_pricing.py:compute_cost() already uses, so a row can be
#     priced by passing it straight through.
#   * `input_tokens` / `output_tokens` / `requests` match the --input-tokens,
#     --output-tokens, and --requests-per-month flags the estimators take, so
#     the summary script can print numbers you paste directly into them.
#
# Aliases cover what gateways actually emit: OpenAI-lineage APIs say
# prompt_tokens / completion_tokens, and every provider spells the cache
# fields differently.
# --------------------------------------------------------------------------

_USAGE_CONSUMERS = ("llm-usage-summary", "prompt-cache-roi")

LLM_USAGE = Dataset(
    name="llm_usage",
    description="LLM spend and token usage, one row per date + model + feature.",
    consumers=_USAGE_CONSUMERS,
    notes=(
        "Rows are aggregates, not individual calls: a gateway that returns raw "
        "request logs should roll them up to one row per (date, model, "
        "feature) before writing. `cost_usd` is what the provider billed; the "
        "summary script re-derives cost from model_pricing.py and reports the "
        "gap, which is how markup or stale pricing shows up."
    ),
    columns=(
        Column(
            name="date",
            description="Usage date (ISO 8601).",
            kind="date",
            required=True,
            aliases=("day", "period", "timestamp", "start_time", "starttime"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="model",
            description="Model id as billed.",
            required=True,
            aliases=("model_name", "model_id", "engine", "deployment"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="feature",
            description="Product surface, tag, or team the spend belongs to.",
            aliases=("tag", "app", "project", "team", "user", "key_alias", "label"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="provider",
            description="Upstream provider (anthropic, openai, bedrock...).",
            aliases=("provider_name", "vendor", "upstream"),
        ),
        Column(
            name="requests",
            description="Number of calls.",
            kind="number",
            aliases=("calls", "count", "request_count", "n"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="input_tokens",
            description="Uncached input tokens billed.",
            kind="number",
            aliases=("prompt_tokens", "tokens_in", "input", "prompt"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="output_tokens",
            description="Output tokens billed.",
            kind="number",
            aliases=("completion_tokens", "tokens_out", "output", "completion"),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="cached_input_tokens",
            description="Input tokens served from cache (billed at read rate).",
            kind="number",
            aliases=(
                "cache_read_tokens",
                "cache_read_input_tokens",
                "cached_tokens",
                "cache_read",
                "prompt_cache_read_tokens",
            ),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="cache_write_tokens",
            description="Input tokens written to cache (billed at write rate).",
            kind="number",
            aliases=(
                "cache_creation_input_tokens",
                "cache_write",
                "cache_creation_tokens",
                "prompt_cache_write_tokens",
            ),
            consumers=_USAGE_CONSUMERS,
        ),
        Column(
            name="reasoning_tokens",
            description="Reasoning/thinking tokens, where the provider reports them.",
            kind="number",
            aliases=("thinking_tokens", "reasoning"),
        ),
        Column(
            name="cost_usd",
            description="Cost billed by the provider, USD.",
            kind="number",
            aliases=("cost", "spend", "total_cost", "usd", "amount", "usage"),
            consumers=_USAGE_CONSUMERS,
        ),
    ),
)


# --------------------------------------------------------------------------
# sprints — one row per sprint
#
# Derived, like `issues`. sprint-velocity-tracker and
# commitment-predictability-index carry identical alias lists (sprint /
# completed / committed / carry_over), so those four names are the
# intersection outright.
#
# velocity-trend-analyzer was the exception that tested the rule: it read one
# hardcoded column, `points`, which neither sibling accepts — so no name
# satisfied all three. Rather than pick a canonical name two scripts can't
# read, or leave the third out, that script's lookup was widened to the same
# alias list its siblings already use. That is the one script edit this
# contract cost, and it is recorded here because the rule says a contract that
# needs script edits deserves suspicion.
#
# `added`, `removed`, `issues`, `state` and the dates have no consumer yet.
# They are kept because they are the reason a committed/completed gap exists,
# and a reader holding only the gap has to go back to Jira to explain it.
# --------------------------------------------------------------------------

_SPRINT_CONSUMERS = (
    "commitment-predictability-index",
    "sprint-velocity-tracker",
    "velocity-trend-analyzer",
)

SPRINTS = Dataset(
    name="sprints",
    description="Sprint-level delivery aggregates, one row per sprint.",
    consumers=_SPRINT_CONSUMERS,
    notes=(
        "Rows are oldest sprint first, which the trend scripts rely on. Open "
        "sprints are excluded unless asked for: a half-finished sprint reads "
        "as a velocity collapse. Points are counted at their current estimate."
    ),
    columns=(
        Column(
            name="sprint",
            description="Sprint name.",
            required=True,
            aliases=("name", "label", "iteration"),
            consumers=_SPRINT_CONSUMERS,
        ),
        Column(
            name="completed",
            description="Points finished during the sprint (not done at start, done at close).",
            kind="number",
            required=True,
            aliases=("done", "velocity", "points_done", "actual"),
            consumers=_SPRINT_CONSUMERS,
        ),
        Column(
            name="committed",
            description="Points in the sprint at the moment it started.",
            kind="number",
            aliases=("planned", "points_planned", "target", "scope"),
            consumers=("commitment-predictability-index", "sprint-velocity-tracker"),
        ),
        Column(
            name="carry_over",
            description="Points still in the sprint and not done when it closed.",
            kind="number",
            aliases=("carryover", "spill", "incomplete", "remaining"),
            consumers=("sprint-velocity-tracker",),
        ),
        Column(
            name="added",
            description="Points that joined after the sprint started.",
            kind="number",
        ),
        Column(
            name="removed",
            description="Points that were committed, then pulled out before close.",
            kind="number",
        ),
        Column(
            name="issues",
            description="Issues that were in the sprint at its start or its close.",
            kind="number",
        ),
        Column(name="state", description="closed | active | future."),
        Column(
            name="start_date",
            description="Sprint start (ISO 8601).",
            kind="date",
            aliases=("start", "started"),
        ),
        Column(
            name="end_date",
            description="When the sprint was completed, else its planned end (ISO 8601).",
            kind="date",
            aliases=("end", "complete_date", "completed_at"),
        ),
    ),
)


# --------------------------------------------------------------------------
# burndown — one row per day of one sprint
#
# One consumer, so the names are its first-choice aliases. A file holds one
# sprint: the checker draws a single ideal line from first row to last.
# --------------------------------------------------------------------------

_BURNDOWN_CONSUMERS = ("sprint-burndown-checker",)

BURNDOWN = Dataset(
    name="burndown",
    description="Daily remaining points for one sprint.",
    consumers=_BURNDOWN_CONSUMERS,
    notes=(
        "`total` is the day-one commitment and is the same on every row, so the "
        "ideal line is the plan; scope added mid-sprint shows up as "
        "`remaining_points` rising above it."
    ),
    columns=(
        Column(
            name="date",
            description="Calendar day (ISO 8601).",
            kind="date",
            required=True,
            aliases=("day", "timestamp", "datetime"),
            consumers=_BURNDOWN_CONSUMERS,
        ),
        Column(
            name="remaining_points",
            description="Points in the sprint and not done at the end of that day.",
            kind="number",
            required=True,
            aliases=("remaining_estimate", "remaining", "points_remaining"),
            consumers=_BURNDOWN_CONSUMERS,
        ),
        Column(
            name="total",
            description="Points committed at sprint start.",
            kind="number",
            aliases=("total_points", "committed", "scope"),
            consumers=_BURNDOWN_CONSUMERS,
        ),
        Column(name="sprint", description="Sprint the rows belong to."),
    ),
)


# --------------------------------------------------------------------------
# transitions — one row per status an issue entered
#
# One consumer (status-duration-analyzer, transition-log mode). `id` rather
# than the script's first-choice `issue_id`: both are in its alias list, and
# `id` is what `issues` calls the same key, so the two files join without a
# rename.
# --------------------------------------------------------------------------

_TRANSITION_CONSUMERS = ("status-duration-analyzer",)

TRANSITIONS = Dataset(
    name="transitions",
    description="Status history, one row per status an issue entered.",
    consumers=_TRANSITION_CONSUMERS,
    notes=(
        "Each row means 'this issue entered this status at this time', "
        "including a first row for the status it was created in. Time in a "
        "status is the gap to the issue's next row."
    ),
    columns=(
        Column(
            name="id",
            description="Ticket key — joins to `issues.id`.",
            required=True,
            aliases=("issue_id", "key", "issue_key", "issue key"),
            consumers=_TRANSITION_CONSUMERS,
        ),
        Column(
            name="status",
            description="Status entered.",
            required=True,
            aliases=("to_status", "state", "to_state"),
            consumers=_TRANSITION_CONSUMERS,
        ),
        Column(
            name="changed_at",
            description="When it entered that status (ISO 8601).",
            kind="date",
            required=True,
            aliases=("entered_at", "timestamp"),
            consumers=_TRANSITION_CONSUMERS,
        ),
        Column(
            name="from_status",
            description="Status it left; blank on the creation row.",
            aliases=("from_state", "previous_status"),
        ),
        Column(
            name="type",
            description="Issue type, for --group-by type.",
            aliases=("issue type", "issuetype", "issue_type"),
            consumers=_TRANSITION_CONSUMERS,
        ),
    ),
)


# --------------------------------------------------------------------------
# eval_runs — one row per (run, metric)
#
# Derived. eval-score-trend and hallucination-safety-trend read an identical
# long shape, and all four names are each script's first-choice alias — the
# cleanest intersection of any contract here.
#
# Long, not wide: a run scored by four scorers is four rows. Both consumers
# filter on the metric column, and a wide table would need a new column (and a
# contract change) every time someone adds a scorer.
# --------------------------------------------------------------------------

_EVAL_RUN_CONSUMERS = ("eval-score-trend", "hallucination-safety-trend")

EVAL_RUNS = Dataset(
    name="eval_runs",
    description="Aggregate eval scores over time, one row per run + metric.",
    consumers=_EVAL_RUN_CONSUMERS,
    notes=(
        "Scores are whatever scale the source uses (Braintrust: 0-1, higher is "
        "better). Direction is not in the data: pass --lower-is-better to "
        "eval-score-trend for rates and latencies."
    ),
    columns=(
        Column(
            name="run_id",
            description="Run / experiment name.",
            aliases=("run", "id", "version"),
            consumers=_EVAL_RUN_CONSUMERS,
        ),
        Column(
            name="date",
            description="When the run happened (ISO 8601).",
            kind="date",
            required=True,
            aliases=("timestamp", "time"),
            consumers=_EVAL_RUN_CONSUMERS,
        ),
        Column(
            name="metric",
            description="Score or metric name.",
            required=True,
            aliases=("metric_name", "name"),
            consumers=_EVAL_RUN_CONSUMERS,
        ),
        Column(
            name="value",
            description="The aggregate value for that metric on that run.",
            kind="number",
            required=True,
            aliases=("score",),
            consumers=_EVAL_RUN_CONSUMERS,
        ),
        Column(name="unit", description="'score', or the metric's unit (s, tok...)."),
        Column(name="experiment_id", description="Source system's id for the run."),
    ),
)


# --------------------------------------------------------------------------
# eval_cases — one row per (run, case)
#
# One consumer: eval-run-diff, in its single-file mode (--csv with
# --baseline-run / --candidate-run). The names are its first-choice aliases.
#
# This is the *paired score* shape only. llm-judge-calibration-checker
# (human_score, judge_score), guardrail-effectiveness-analyzer
# (actual_violation, flagged) and groundedness-scorer (response, reference)
# are also "per eval case" but share no columns with it or each other; they
# are not consumers and would each need their own contract.
# --------------------------------------------------------------------------

_EVAL_CASE_CONSUMERS = ("eval-run-diff",)

EVAL_CASES = Dataset(
    name="eval_cases",
    description="Per-case eval scores, one row per run + case, for paired comparison.",
    consumers=_EVAL_CASE_CONSUMERS,
    notes=(
        "`case_id` must mean the same case in every run — that pairing is what "
        "the diff tests. One score per file; `metric` records which one."
    ),
    columns=(
        Column(
            name="run_id",
            description="Run / experiment name.",
            required=True,
            aliases=("run", "version", "experiment"),
            consumers=_EVAL_CASE_CONSUMERS,
        ),
        Column(
            name="case_id",
            description="Stable case identifier, shared across runs.",
            required=True,
            aliases=("id", "case", "test_id", "name"),
            consumers=_EVAL_CASE_CONSUMERS,
        ),
        Column(
            name="score",
            description="The case's score on the chosen scorer.",
            kind="number",
            required=True,
            aliases=("value", "result", "judge_score", "rating", "passed"),
            consumers=_EVAL_CASE_CONSUMERS,
        ),
        Column(
            name="category",
            description="Slice for the per-category breakdown.",
            aliases=("type", "class", "group", "tag"),
            consumers=_EVAL_CASE_CONSUMERS,
        ),
        Column(name="metric", description="Which scorer `score` came from."),
    ),
)


DATASETS: Dict[str, Dataset] = {
    d.name: d
    for d in (ISSUES, LLM_USAGE, SPRINTS, BURNDOWN, TRANSITIONS, EVAL_RUNS, EVAL_CASES)
}


def names() -> List[str]:
    """Registered dataset names."""
    return sorted(DATASETS)


def get(name: str) -> Dataset:
    """Look up a dataset contract by name."""
    key = (name or "").strip().lower()
    if key not in DATASETS:
        raise UnknownDatasetError(
            f"Unknown dataset {name!r}. Known datasets: {', '.join(names())}"
        )
    return DATASETS[key]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Inspect the canonical dataset contracts.",
        epilog="Example: datasets.py issues",
    )
    parser.add_argument("dataset", nargs="?", help="Dataset to describe in full")
    args = parser.parse_args()

    if not args.dataset:
        print("Canonical datasets\n")
        for spec in (DATASETS[n] for n in names()):
            print(f"  {spec.name:<12} {spec.description}")
            print(f"  {'':<10} columns:   {', '.join(spec.column_names())}")
            print(f"  {'':<10} consumers: {len(spec.consumers)} scripts")
            print()
        print("Run `datasets.py <name>` for full column detail.")
        raise SystemExit(0)

    spec = get(args.dataset)
    print(f"{spec.name} — {spec.description}\n")
    if spec.notes:
        print(f"{spec.notes}\n")
    print(f"{'column':<16}{'kind':<8}{'req':<5}aliases accepted")
    print("-" * 78)
    for col in spec.columns:
        req = "yes" if col.required else ""
        alias = ", ".join(col.aliases) or "—"
        print(f"{col.name:<16}{col.kind:<8}{req:<5}{alias}")
    print(f"\nConsumers ({len(spec.consumers)}):")
    for c in spec.consumers:
        print(f"  scripts/{c}.py")
