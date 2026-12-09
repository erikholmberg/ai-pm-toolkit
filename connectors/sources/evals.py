#!/usr/bin/env python3
"""
evals connector — pull eval results from Braintrust, or from an export.

The eval scripts answer the two questions a ship decision turns on — "is
quality moving?" (eval-score-trend, hallucination-safety-trend) and "is this
candidate actually better, case by case?" (eval-run-diff). Until now each
needed a CSV somebody assembled by hand from an eval dashboard, which is why
they got run at launch reviews and not in between.

Datasets:

    eval_runs    one row per (run, metric): aggregate scores over time
    eval_cases   one row per (run, case): the paired per-case scores

Providers:

    braintrust   GET  /v1/experiment                     — list experiments
                 GET  /v1/experiment/{id}/summarize      — aggregate scores
                 POST /v1/experiment/{id}/fetch          — per-case events
    file         A JSON or CSV export you already have (no network, no key)

`file` exists because it always works, and it is how results from LangSmith,
promptfoo, or a homegrown harness get in: anything that can write a list of
records with a run, a case and a score. The Braintrust calls are written
against the published API reference and exercised against a recorded fixture,
not a live account — `--raw` dumps what actually came back, and every field is
looked up through a list of alternatives so a renamed key is a one-line fix.

Two choices here are deliberate refusals rather than conveniences:

**Which score, when there are several.** eval-run-diff compares one score per
case. An experiment scored by three scorers has no single obvious one, and
averaging unlike scorers produces a number that means nothing and tests as
significant anyway. So `eval_cases` asks for `--score NAME` and lists the
names it found, instead of guessing.

**What makes two cases the same case.** Pairing is the entire point of the
per-case diff. Events are paired on the dataset record they came from; where
an experiment was run on inline data, on a hash of the input. An explicit
`--case-key` (a metadata field) overrides both. Cases that cannot be paired
are still written — eval-run-diff reports them as unmatched rather than
letting them vanish.

Usage:
    export BRAINTRUST_API_KEY=...

    python fetch.py evals eval_runs --project "Support Bot" --out eval-runs.csv
    python fetch.py evals eval_runs --project "Support Bot" --last 30 --include-metrics --out eval-runs.csv
    python fetch.py evals eval_cases --project "Support Bot" --score Factuality --out eval-cases.csv
    python fetch.py evals eval_cases --project "Support Bot" --score Factuality \\
        --experiment prompt-v6 --experiment prompt-v7 --out eval-cases.csv

    python fetch.py evals eval_runs --provider file --input results.json --out eval-runs.csv
    python fetch.py evals eval_runs --offline --out eval-runs.csv       # replay the fixture

Then:
    python scripts/eval-score-trend.py --csv eval-runs.csv --regression-threshold 5
    python scripts/eval-run-diff.py --csv eval-cases.csv --baseline-run prompt-v6 --candidate-run prompt-v7

Requirements:
    None (stdlib only).
"""

import csv
import hashlib
import json
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from base import Connector, ConnectorError, FetchResult

DEFAULT_API_URL = "https://api.braintrust.dev"
PAGE_SIZE = 100
EVENT_PAGE_SIZE = 500

# Field name candidates for --provider file, most specific first. Eval tools
# agree on nothing here, so no key is assumed.
RUN_ALIASES = ("run_id", "run", "experiment_name", "experiment", "version", "name")
DATE_ALIASES = ("date", "created", "created_at", "timestamp", "time", "start_time")
METRIC_ALIASES = ("metric", "metric_name", "score_name", "scorer", "key")
VALUE_ALIASES = ("value", "score", "result", "mean", "avg")
CASE_ALIASES = ("case_id", "id", "case", "test_id", "example_id", "dataset_record_id")
# Per-case scores go by more names than aggregates do; these are the ones
# eval-run-diff itself accepts, so an export it could read directly maps here.
CASE_SCORE_ALIASES = ("score", "value", "result", "judge_score", "rating", "passed")
CATEGORY_ALIASES = ("category", "type", "class", "group", "tag")
SCORE_MAP_KEYS = ("scores", "metrics", "feedback_stats", "results")


class EvalsConnector(Connector):
    name = "evals"
    provides = frozenset({"eval_runs", "eval_cases"})
    description = "Pull eval scores per run and per case from Braintrust or an export."

    @classmethod
    def add_arguments(cls, parser) -> None:
        parser.add_argument(
            "--provider",
            default=None,
            choices=["braintrust", "file"],
            help="Where results come from (default: file if --input is given, "
            "else braintrust)",
        )
        parser.add_argument(
            "--input", help="For --provider file: a JSON or CSV export path"
        )
        parser.add_argument("--project", help="Braintrust project name")
        parser.add_argument("--project-id", help="Braintrust project id (instead of --project)")
        parser.add_argument(
            "--experiment",
            action="append",
            default=[],
            metavar="NAME",
            help="Limit to this experiment; repeatable. Default: the most "
            "recent --last experiments (eval_runs) or the latest two (eval_cases)",
        )
        parser.add_argument(
            "--last",
            type=int,
            default=20,
            help="eval_runs: how many recent experiments to include (default: 20)",
        )
        parser.add_argument(
            "--since",
            metavar="YYYY-MM-DD",
            help="Only experiments created on or after this date",
        )
        parser.add_argument(
            "--include-metrics",
            action="store_true",
            help="eval_runs: also emit duration/token metrics, not just scores",
        )
        parser.add_argument(
            "--score",
            metavar="NAME",
            help="eval_cases: which score to compare. Required when cases carry "
            "more than one",
        )
        parser.add_argument(
            "--case-key",
            metavar="FIELD",
            help="eval_cases: metadata field that identifies a case across runs",
        )
        parser.add_argument(
            "--category-key",
            default="category",
            metavar="FIELD",
            help="eval_cases: metadata field to use as category (default: category)",
        )
        parser.add_argument(
            "--max-cases",
            type=int,
            default=5000,
            help="eval_cases: cap on cases fetched per experiment (default: 5000)",
        )
        parser.add_argument(
            "--raw",
            metavar="PATH",
            help="Also write the untouched provider responses here, for debugging",
        )

    # -- Braintrust --------------------------------------------------------

    def _api(self) -> Tuple[str, Dict[str, str]]:
        base = self.env("BRAINTRUST_API_URL", required=False, default=DEFAULT_API_URL)
        key = self.env("BRAINTRUST_API_KEY")
        return base.rstrip("/"), {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
        }

    def _experiments(self, args, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Experiments in the project, oldest first, deleted ones dropped."""
        if self.offline:
            objects = list(self.load_fixture("braintrust")["experiments"]["objects"])
        else:
            if not (args.project or args.project_id):
                raise ConnectorError(
                    f"{self.name}: need --project or --project-id to know which "
                    f"experiments to read"
                )
            base, headers = self._api()
            scope = (
                {"project_id": args.project_id}
                if args.project_id
                else {"project_name": args.project}
            )
            objects = []
            cursor: Optional[str] = None
            while True:
                params = dict(scope, limit=str(PAGE_SIZE))
                if cursor:
                    params["starting_after"] = cursor
                page = self.get_json(
                    f"{base}/v1/experiment?{urllib.parse.urlencode(params)}", headers
                )
                batch = page.get("objects") or []
                objects.extend(batch)
                if len(batch) < PAGE_SIZE:
                    break
                cursor = batch[-1].get("id")
                if not cursor:
                    break
        raw["experiments"] = objects

        live = [e for e in objects if not e.get("deleted_at")]
        if args.since:
            live = [e for e in live if str(e.get("created") or "")[:10] >= args.since]
        live.sort(key=lambda e: str(e.get("created") or ""))
        return live

    def _select(
        self, experiments: List[Dict[str, Any]], args, default_count: int
    ) -> List[Dict[str, Any]]:
        if args.experiment:
            by_name = {str(e.get("name", "")): e for e in experiments}
            by_id = {str(e.get("id", "")): e for e in experiments}
            chosen = []
            for wanted in args.experiment:
                hit = by_name.get(wanted) or by_id.get(wanted)
                if hit is None:
                    recent = ", ".join(str(e.get("name")) for e in experiments[-8:])
                    raise ConnectorError(
                        f"{self.name}: no experiment named {wanted!r}. "
                        f"Most recent: {recent or '(none)'}"
                    )
                chosen.append(hit)
            return chosen
        return experiments[-default_count:] if default_count > 0 else experiments

    def _summary(self, experiment_id: str) -> Dict[str, Any]:
        if self.offline:
            return self.load_fixture("braintrust")["summaries"].get(experiment_id, {})
        base, headers = self._api()
        return self.get_json(
            f"{base}/v1/experiment/{experiment_id}/summarize?summarize_scores=true",
            headers,
        )

    def _events(self, experiment_id: str, limit: int) -> Tuple[List[Dict[str, Any]], bool]:
        """Every event of one experiment; second value is True if capped."""
        if self.offline:
            events = self.load_fixture("braintrust")["events"].get(experiment_id, [])
            return list(events), False
        base, headers = self._api()
        events: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            body: Dict[str, Any] = {"limit": EVENT_PAGE_SIZE}
            if cursor:
                body["cursor"] = cursor
            page = self.post_json(
                f"{base}/v1/experiment/{experiment_id}/fetch", body, headers
            )
            batch = page.get("events") or []
            events.extend(batch)
            cursor = page.get("cursor")
            if not batch or not cursor:
                return events, False
            if len(_root_events(events)) >= limit:
                return events, True

    def _runs_from_braintrust(self, args, warnings: List[str], raw: Dict[str, Any]):
        experiments = self._select(self._experiments(args, raw), args, args.last)
        rows = []
        unscored = []
        raw["summaries"] = {}
        for experiment in experiments:
            summary = self._summary(str(experiment.get("id", "")))
            raw["summaries"][str(experiment.get("id", ""))] = summary
            base = {
                "run_id": experiment.get("name") or experiment.get("id"),
                "date": experiment.get("created") or "",
                "experiment_id": experiment.get("id") or "",
            }
            scores = summary.get("scores") or {}
            if not scores:
                unscored.append(str(base["run_id"]))
            for key, score in sorted(scores.items()):
                if not isinstance(score, dict) or score.get("score") is None:
                    continue
                rows.append(dict(base, metric=score.get("name") or key, value=score["score"], unit="score"))
            if args.include_metrics:
                for key, metric in sorted((summary.get("metrics") or {}).items()):
                    if not isinstance(metric, dict) or metric.get("metric") is None:
                        continue
                    rows.append(
                        dict(
                            base,
                            metric=metric.get("name") or key,
                            value=metric["metric"],
                            unit=metric.get("unit") or "",
                        )
                    )
        if unscored:
            warnings.append(
                f"{len(unscored)} experiment(s) had no scores and contribute no "
                f"rows: {', '.join(unscored[:5])}" + (" ..." if len(unscored) > 5 else "")
            )
        if args.include_metrics:
            warnings.append(
                "--include-metrics adds duration and token metrics, where lower "
                "is better; run eval-score-trend.py with --metric and "
                "--lower-is-better for those rather than across all metrics"
            )
        query = {
            "provider": "braintrust",
            "project": args.project or args.project_id,
            "experiments": [str(e.get("name")) for e in experiments],
        }
        return rows, query

    def _cases_from_braintrust(self, args, warnings: List[str], raw: Dict[str, Any]):
        experiments = self._select(self._experiments(args, raw), args, 2)
        if len(experiments) < 2 and not args.experiment:
            warnings.append(
                "fewer than two experiments found; eval-run-diff needs a "
                "baseline and a candidate"
            )
        per_run: List[Tuple[str, List[Dict[str, Any]]]] = []
        raw["events"] = {}
        for experiment in experiments:
            experiment_id = str(experiment.get("id", ""))
            events, capped = self._events(experiment_id, args.max_cases)
            raw["events"][experiment_id] = events
            roots = _root_events(events)
            if capped:
                warnings.append(
                    f"{experiment.get('name')}: stopped at --max-cases "
                    f"{args.max_cases}; the comparison only covers cases fetched"
                )
            per_run.append((str(experiment.get("name") or experiment_id), roots))

        names = sorted(
            {
                name
                for _run, roots in per_run
                for event in roots
                for name, value in (event.get("scores") or {}).items()
                if value is not None
            }
        )
        score_name = _choose_score(self.name, names, args.score)

        rows = []
        unscored = hashed = 0
        for run, roots in per_run:
            for event in roots:
                value = (event.get("scores") or {}).get(score_name)
                if value is None:
                    unscored += 1
                    continue
                case_id, was_hashed = _case_id(event, args.case_key)
                hashed += was_hashed
                rows.append(
                    {
                        "run_id": run,
                        "case_id": case_id,
                        "score": value,
                        "category": _category(event, args.category_key),
                        "metric": score_name,
                    }
                )
        if unscored:
            warnings.append(
                f"{unscored} case(s) had no '{score_name}' score and were skipped "
                f"(usually the scorer errored on them)"
            )
        if hashed:
            warnings.append(
                f"{hashed} case(s) had no dataset record to pair on and were "
                f"identified by a hash of their input; a reworded input will "
                f"read as a different case. Pass --case-key to pair on a "
                f"metadata field instead."
            )
        _warn_unpaired(rows, warnings)
        query = {
            "provider": "braintrust",
            "project": args.project or args.project_id,
            "experiments": [run for run, _ in per_run],
            "score": score_name,
            "scores_available": names,
        }
        return rows, query

    # -- file --------------------------------------------------------------

    def _load_file(self, args) -> List[Dict[str, Any]]:
        if not args.input:
            raise ConnectorError(
                f"{self.name}: --provider file needs --input pointing at a "
                f"JSON or CSV export"
            )
        path = Path(args.input)
        if not path.exists():
            raise ConnectorError(f"{self.name}: no such file: {path}")
        if path.suffix.lower() == ".csv":
            with path.open(newline="", encoding="utf-8-sig") as f:
                return [dict(row) for row in csv.DictReader(f)]
        with path.open(encoding="utf-8") as f:
            return _as_records(json.load(f))

    def _runs_from_file(self, args, warnings: List[str], raw: Dict[str, Any]):
        records = self._load_file(args)
        raw["records"] = records
        rows = []
        skipped = 0
        for record in records:
            run = _first(record, RUN_ALIASES)
            date = _first(record, DATE_ALIASES)
            if run is None or date is None:
                skipped += 1
                continue
            nested = _score_map(record)
            if nested:
                # Wide form: one record per run carrying a {name: score} map.
                for metric, value in sorted(nested.items()):
                    rows.append({"run_id": run, "date": date, "metric": metric, "value": value})
                continue
            metric = _first(record, METRIC_ALIASES)
            value = _first(record, VALUE_ALIASES)
            if metric is None or value is None:
                skipped += 1
                continue
            rows.append({"run_id": run, "date": date, "metric": metric, "value": value})
        if skipped:
            warnings.append(
                f"{skipped} of {len(records)} record(s) had no recognizable "
                f"run/date/metric/value and were skipped; --raw shows their shape"
            )
        return rows, {"provider": "file", "input": str(args.input), "records_in": len(records)}

    def _cases_from_file(self, args, warnings: List[str], raw: Dict[str, Any]):
        records = self._load_file(args)
        raw["records"] = records
        names = sorted({name for r in records for name in _score_map(r)})
        score_name = _choose_score(self.name, names, args.score) if names else None

        rows = []
        skipped = 0
        for record in records:
            run = _first(record, RUN_ALIASES)
            case = _first(record, CASE_ALIASES)
            nested = _score_map(record)
            value = nested.get(score_name) if nested else _first(record, CASE_SCORE_ALIASES)
            if run is None or case is None or value is None:
                skipped += 1
                continue
            rows.append(
                {
                    "run_id": run,
                    "case_id": case,
                    "score": value,
                    "category": _first(record, (args.category_key,) + CATEGORY_ALIASES) or "",
                    "metric": score_name or "",
                }
            )
        if skipped:
            warnings.append(
                f"{skipped} of {len(records)} record(s) had no recognizable "
                f"run/case/score and were skipped; --raw shows their shape"
            )
        _warn_unpaired(rows, warnings)
        return rows, {
            "provider": "file",
            "input": str(args.input),
            "records_in": len(records),
            "score": score_name,
        }

    # -- main --------------------------------------------------------------

    def fetch(self, dataset: str, args) -> FetchResult:
        warnings: List[str] = []
        raw: Dict[str, Any] = {}
        provider = args.provider or ("file" if args.input and not self.offline else "braintrust")
        if self.offline:
            provider = "braintrust"

        handler = {
            ("braintrust", "eval_runs"): self._runs_from_braintrust,
            ("braintrust", "eval_cases"): self._cases_from_braintrust,
            ("file", "eval_runs"): self._runs_from_file,
            ("file", "eval_cases"): self._cases_from_file,
        }[(provider, dataset)]
        rows, query = handler(args, warnings, raw)

        if args.raw:
            Path(args.raw).write_text(
                json.dumps(raw, indent=2, default=str), encoding="utf-8"
            )
        if not rows:
            warnings.append(
                "no rows produced — check the project and experiment names (or "
                "the export's column names), or run with --raw to see what came back"
            )
        if self.offline:
            query["provider"] = "(fixture)"
        return FetchResult(rows, query, warnings)


# --------------------------------------------------------------------------
# Shape handling
# --------------------------------------------------------------------------


def _as_records(payload: Any) -> List[Dict[str, Any]]:
    """The list of records inside whatever envelope an export used."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("data", "results", "objects", "events", "runs", "experiments", "records", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return [r for r in value if isinstance(r, dict)]
        return [payload]
    return []


def _first(record: Dict[str, Any], names: Iterable[str]) -> Any:
    """First non-empty value among `names`, looking one level into metadata."""
    for name in names:
        if name in record and record[name] not in (None, ""):
            return record[name]
    nested = record.get("metadata")
    if isinstance(nested, dict):
        for name in names:
            if name in nested and nested[name] not in (None, ""):
                return nested[name]
    return None


def _score_map(record: Dict[str, Any]) -> Dict[str, float]:
    """A record's {score name: number} map, if it carries one."""
    for key in SCORE_MAP_KEYS:
        value = record.get(key)
        if not isinstance(value, dict) or not value:
            continue
        out = {}
        for name, score in value.items():
            if isinstance(score, dict):  # {"avg": 0.9, "n": 40} style
                score = _first(score, ("score", "avg", "mean", "value"))
            if isinstance(score, bool):
                out[str(name)] = 1.0 if score else 0.0
            elif isinstance(score, (int, float)):
                out[str(name)] = float(score)
        if out:
            return out
    return {}


def _root_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One event per case.

    An experiment's events include every span of every trace — the task call,
    each scorer, nested LLM calls. Only the root span carries the case's final
    scores; counting the rest would multiply every case by its trace depth.
    """
    roots = []
    for event in events:
        if event.get("is_root") is True:
            roots.append(event)
        elif event.get("is_root") is None and event.get("span_id") == event.get("root_span_id"):
            roots.append(event)
    return roots


def _choose_score(source: str, names: List[str], wanted: Optional[str]) -> str:
    if wanted:
        lookup = {n.lower(): n for n in names}
        if wanted.lower() not in lookup:
            raise ConnectorError(
                f"{source}: no score named {wanted!r}. Scores on these cases: "
                f"{', '.join(names) or '(none)'}"
            )
        return lookup[wanted.lower()]
    if len(names) == 1:
        return names[0]
    if not names:
        raise ConnectorError(f"{source}: these cases carry no scores at all")
    raise ConnectorError(
        f"{source}: cases carry {len(names)} scores ({', '.join(names)}). "
        f"Pick one with --score NAME — averaging unlike scorers gives a number "
        f"that means nothing."
    )


def _case_id(event: Dict[str, Any], case_key: Optional[str]) -> Tuple[str, int]:
    """(stable id for pairing across runs, 1 if it had to be hashed)."""
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    if case_key:
        value = metadata.get(case_key, event.get(case_key))
        if value not in (None, ""):
            return str(value), 0
    origin = event.get("origin")
    if isinstance(origin, dict) and origin.get("id"):
        return str(origin["id"]), 0
    canonical = json.dumps(event.get("input"), sort_keys=True, default=str)
    return "in-" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12], 1


def _category(event: Dict[str, Any], key: str) -> str:
    metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    value = metadata.get(key)
    if value in (None, ""):
        tags = event.get("tags") or []
        value = tags[0] if tags else ""
    return str(value)


def _warn_unpaired(rows: List[Dict[str, Any]], warnings: List[str]) -> None:
    """Flag runs that share few cases — the diff is only over the overlap."""
    by_run: Dict[str, set] = {}
    for row in rows:
        by_run.setdefault(str(row["run_id"]), set()).add(str(row["case_id"]))
    if len(by_run) < 2:
        return
    shared = set.intersection(*by_run.values())
    largest = max(len(ids) for ids in by_run.values())
    if largest and len(shared) < 0.8 * largest:
        warnings.append(
            f"only {len(shared)} of {largest} cases appear in every run; "
            f"eval-run-diff compares the overlap, so check the runs used the "
            f"same dataset (or pass --case-key)"
        )
