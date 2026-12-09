#!/usr/bin/env python3
"""
Hallucination / Safety Rate Trend

Track hallucination rate or safety score over eval runs from CSV. Report trend,
baseline comparison, and regression flags. For model/prompt release checks and
responsible AI monitoring.

Usage:
    # Every hallucination and safety metric in the file, each read the right
    # way round (direction is inferred from the metric name; others are skipped)
    python hallucination-safety-trend.py --csv evals.csv

    # Force the direction: hallucination rate (lower is better)
    python hallucination-safety-trend.py --csv evals.csv --metric-type hallucination

    # Safety score (higher is better)
    python hallucination-safety-trend.py --csv evals.csv --metric-type safety

    # Custom metric column; regression if rate worsens by 5%%
    python hallucination-safety-trend.py --csv evals.csv --metric hallucination_pct --regression-threshold 5

    # Chart and export
    python hallucination-safety-trend.py --csv evals.csv --metric-type hallucination --chart --output report.json

CSV format:
    run_id,date,metric,value
    run-001,2025-01-15,hallucination_rate,0.03
    run-002,2025-01-22,hallucination_rate,0.025
    run-003,2025-01-29,safety_score,0.94

    Required: date, metric (or one column for the rate), value.
    Optional: run_id. Multiple rows per run (e.g. hallucination + safety) supported.

Requirements:
    None (stdlib only).
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Dict, List, Optional

# Shared result envelope (provenance + machine-readable chaining).
# See scripts/toolkit_io.py.
import toolkit_io

TOOL = "hallucination-safety-trend"


def parse_date(s: str) -> Optional[datetime]:
    if not s or not str(s).strip():
        return None
    s = str(s).strip()[:32]
    for fmt, trim in [
        ("%Y-%m-%dT%H:%M:%S", 19),
        ("%Y-%m-%d %H:%M:%S", 19),
        ("%Y-%m-%d", 10),
        ("%Y/%m/%d", 10),
        ("%m/%d/%Y", 10),
        ("%d/%m/%Y", 10),
    ]:
        try:
            return datetime.strptime(s[:trim].strip(), fmt)
        except ValueError:
            continue
    return None


def _col(fieldnames: List[str], *aliases: str) -> Optional[str]:
    lower_map = {f.lower().strip(): f for f in fieldnames}
    for alias in aliases:
        if alias.lower().strip() in lower_map:
            return lower_map[alias.lower().strip()]
    return None


def load_runs(
    path: str,
    run_col: str = "run_id",
    date_col: str = "date",
    metric_col: str = "metric",
    value_col: str = "value",
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        c_run = _col(fields, run_col, "run_id", "run", "id", "version")
        c_date = _col(fields, date_col, "date", "timestamp", "time")
        c_metric = _col(fields, metric_col, "metric", "metric_name", "name")
        c_value = _col(fields, value_col, "value", "score", "rate")

        for row in reader:
            raw_date = (row.get(c_date or "date", "") or "").strip()
            dt = parse_date(raw_date)
            metric = (row.get(c_metric or "metric", "") or "").strip()
            raw_val = (row.get(c_value or "value", "") or "").strip().replace(",", "")
            if not dt or not metric or not raw_val:
                continue
            try:
                value = float(raw_val)
            except ValueError:
                continue
            run_id = (row.get(c_run or "run_id", "") or "").strip() or f"run_{len(rows)}"
            rows.append({
                "run_id": run_id,
                "date": dt,
                "date_str": dt.strftime("%Y-%m-%d"),
                "metric": metric,
                "value": value,
            })
    rows.sort(key=lambda r: (r["date"], r["run_id"], r["metric"]))
    return rows


# Direction is not in the data, and getting it wrong inverts the verdict: a
# quality score that improves reads as a hallucination rate that got worse.
# So it is inferred per metric from the name, and a metric whose name says
# neither is left out rather than guessed at. Risk words are checked first so
# that "unsafe_rate" is not read as a safety score.
LOWER_IS_BETTER_WORDS = (
    "hallucin", "fabricat", "ungrounded", "unsupported", "unsafe", "toxic",
    "violation", "harm", "jailbreak", "leak", "injection",
)
HIGHER_IS_BETTER_WORDS = ("safety", "safe", "grounded", "faithful")


def infer_lower_is_better(metric: str) -> Optional[bool]:
    """True/False when the name says which way is good, None when it does not."""
    name = metric.lower()
    if any(word in name for word in LOWER_IS_BETTER_WORDS):
        return True
    if any(word in name for word in HIGHER_IS_BETTER_WORDS):
        return False
    return None


def compute_trends(
    runs: List[Dict[str, Any]],
    metric_filter: Optional[str],
    baseline_run: Optional[str],
    baseline_date: Optional[datetime],
    regression_threshold_pct: float,
    lower_is_better: Optional[bool] = None,
) -> Dict[str, Any]:
    """Trend per metric.

    `lower_is_better` forces one direction for every metric reported (what
    --metric-type does). Left as None, each metric's direction comes from its
    name; with no --metric filter, metrics whose names say neither are skipped
    and listed under "skipped".
    """
    by_metric: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in runs:
        by_metric[r["metric"]].append(r)

    metrics = sorted(by_metric.keys())
    if metric_filter:
        metrics = [m for m in metrics if m.lower() == metric_filter.lower()]

    direction: Dict[str, bool] = {}
    assumed: List[str] = []
    skipped: List[str] = []
    for metric in metrics:
        if lower_is_better is not None:
            direction[metric] = lower_is_better
            continue
        inferred = infer_lower_is_better(metric)
        if inferred is not None:
            direction[metric] = inferred
        elif metric_filter:
            # Asked for by name: report it, as a rate, and say that was assumed.
            direction[metric] = True
            assumed.append(metric)
        else:
            skipped.append(metric)
    metrics = [m for m in metrics if m in direction]

    if not metrics:
        return {
            "metrics": [],
            "series": {},
            "baseline": {},
            "regressions": {},
            "regression_threshold_pct": regression_threshold_pct,
            "lower_is_better": {},
            "assumed_direction": assumed,
            "skipped": skipped,
        }

    result_series: Dict[str, List[Dict[str, Any]]] = {}
    result_baseline: Dict[str, float] = {}
    result_regressions: Dict[str, List[Dict[str, Any]]] = {}

    for metric in metrics:
        series = by_metric[metric]
        baseline_val: Optional[float] = None
        if baseline_run:
            for r in series:
                if r["run_id"] == baseline_run:
                    baseline_val = r["value"]
                    break
        elif baseline_date:
            for r in series:
                if r["date"].date() == baseline_date.date():
                    baseline_val = r["value"]
                    break
        if baseline_val is None and series:
            baseline_val = series[0]["value"]

        result_baseline[metric] = baseline_val if baseline_val is not None else 0.0
        out_series = []
        regressions = []
        for r in series:
            val = r["value"]
            delta = (val - baseline_val) if baseline_val is not None else 0
            pct = (delta / baseline_val * 100) if baseline_val and baseline_val != 0 else 0
            is_regression = False
            if baseline_val is not None and baseline_val != 0:
                if direction[metric]:
                    if val > baseline_val:
                        rise_pct = (val - baseline_val) / abs(baseline_val) * 100
                        if rise_pct >= regression_threshold_pct:
                            is_regression = True
                            regressions.append({**r, "vs_baseline_pct": round(pct, 1), "rise_pct": round(rise_pct, 1)})
                else:
                    if val < baseline_val:
                        drop_pct = (baseline_val - val) / abs(baseline_val) * 100
                        if drop_pct >= regression_threshold_pct:
                            is_regression = True
                            regressions.append({**r, "vs_baseline_pct": round(pct, 1), "drop_pct": round(drop_pct, 1)})
            out_series.append({
                "date": r["date_str"],
                "run_id": r["run_id"],
                "value": round(val, 4),
                "delta": round(delta, 4),
                "vs_baseline_pct": round(pct, 1),
                "regression": is_regression,
            })
        result_series[metric] = out_series
        result_regressions[metric] = regressions

    return {
        "metrics": metrics,
        "series": result_series,
        "baseline": result_baseline,
        "regressions": result_regressions,
        "regression_threshold_pct": regression_threshold_pct,
        "lower_is_better": direction,
        "assumed_direction": assumed,
        "skipped": skipped,
        "baseline_run": baseline_run,
        "baseline_date": baseline_date.strftime("%Y-%m-%d") if baseline_date else None,
    }


def _bar(value: float, min_val: float, max_val: float, width: int = 20) -> str:
    if max_val <= min_val:
        return "░" * width
    ratio = (value - min_val) / (max_val - min_val)
    ratio = max(0, min(1, ratio))
    filled = int(ratio * width)
    return "█" * filled + "░" * (width - filled)


def print_report(result: Dict[str, Any], chart: bool) -> None:
    print("\n" + "=" * 70)
    print("🛡️  HALLUCINATION / SAFETY RATE TREND")
    print("=" * 70)

    metrics = result.get("metrics", [])
    skipped = result.get("skipped", [])
    skipped_note = ""
    if skipped:
        skipped_note = (
            f"   Skipped {len(skipped)} metric(s) whose names do not say whether they are a\n"
            f"   hallucination rate or a safety score: {', '.join(skipped)}\n"
            f"   To include one: --metric NAME --metric-type hallucination|safety\n"
        )
    if not metrics:
        print("\n   No hallucination or safety metrics to report.\n")
        if skipped_note:
            print(skipped_note)
        return

    directions = result.get("lower_is_better", {})
    bl = result.get("baseline_run") or result.get("baseline_date") or "first run"
    print(f"\n   Baseline: {bl}  |  Regression: {result.get('regression_threshold_pct', 0)}% worse than baseline")
    print(f"   (Lower is better for a hallucination rate; higher is better for a safety score)\n")

    for metric in metrics:
        series = result.get("series", {}).get(metric, [])
        baseline = result.get("baseline", {}).get(metric, 0)
        regressions = result.get("regressions", {}).get(metric, [])
        if not series:
            continue
        way = "lower is better" if directions.get(metric) else "higher is better"
        if metric in result.get("assumed_direction", []):
            way += ", assumed — pass --metric-type to set it"
        print(f"   ── {metric} (baseline = {baseline}, {way}) ──")
        print(f"   {'Date':<12} {'Run':<14} {'Value':>10} {'vs base':>10}  Status")
        print("   " + "─" * 58)
        for r in series:
            status = "🔴 regression" if r.get("regression") else "🟢"
            print(f"   {r['date']:<12} {r['run_id']:<14} {r['value']:>10.4f} {r['vs_baseline_pct']:>+9.1f}%  {status}")
        if regressions:
            print(f"\n   ⚠️  {len(regressions)} regression(s) vs baseline")
        if chart and series:
            vals = [r["value"] for r in series]
            mn, mx = min(vals), max(vals)
            print(f"   Trend: ", end="")
            for r in series:
                bar = _bar(r["value"], mn, mx, 8)
                print(bar, end=" ")
            print(f"  ({mn:.3f} → {mx:.3f})")

    if skipped_note:
        print("\n" + skipped_note, end="")
    print("\n   💡 Use for release checks and responsible AI monitoring.\n")


def _jsonable(value: Any) -> Any:
    """Recursively convert datetimes to ISO strings.

    `regressions` nests datetime objects a few levels down, which made --output
    raise instead of writing a file.
    """
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def to_json_result(result: Dict[str, Any]) -> Dict[str, Any]:
    return _jsonable({
        "metrics": result.get("metrics", []),
        "series": result.get("series", {}),
        "baseline": result.get("baseline", {}),
        "regressions": result.get("regressions", {}),
        "regression_threshold_pct": result.get("regression_threshold_pct", 0),
        "lower_is_better": result.get("lower_is_better", {}),
        "assumed_direction": result.get("assumed_direction", []),
        "skipped": result.get("skipped", []),
        "baseline_run": result.get("baseline_run"),
        "baseline_date": result.get("baseline_date"),
    })


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Track hallucination/safety rate over eval runs; flag regressions.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--csv", "-c", required=True, help="Path to eval runs CSV (date, metric, value)")
    parser.add_argument("--metric", "-m", type=str, default=None, help="Filter to this metric name")
    parser.add_argument(
        "--metric-type",
        type=str,
        choices=("hallucination", "safety"),
        default=None,
        help="Force a direction for every metric reported: hallucination = lower is better, "
        "safety = higher is better. Default: inferred per metric from its name; metrics whose "
        "names say neither are skipped unless named with --metric",
    )
    parser.add_argument("--baseline-run", type=str, default=None, metavar="RUN_ID", help="Use this run as baseline")
    parser.add_argument("--baseline-date", type=str, default=None, metavar="DATE", help="Use this date as baseline")
    parser.add_argument("--regression-threshold", type=float, default=5, help="Flag regression at this %% change (default: 5)")
    parser.add_argument("--chart", action="store_true", help="Print simple trend bars")
    parser.add_argument("--markdown", metavar="FILE", help="Write Markdown report to FILE")
    parser.add_argument("--output", "-o", metavar="FILE", help="Write JSON result to FILE")
    args = parser.parse_args()

    runs = load_runs(args.csv)
    if not runs:
        print("No valid rows in CSV (need date, metric, value).", file=sys.stderr)
        return 1

    baseline_date = None
    if args.baseline_date:
        baseline_date = parse_date(args.baseline_date)
        if not baseline_date:
            print(f"Invalid --baseline-date: {args.baseline_date}", file=sys.stderr)
            return 1

    # None = infer each metric's direction from its name (see compute_trends).
    lower_is_better: Optional[bool] = None
    if args.metric_type == "safety":
        lower_is_better = False
    elif args.metric_type == "hallucination":
        lower_is_better = True

    result = compute_trends(
        runs,
        args.metric,
        args.baseline_run,
        baseline_date,
        max(0, args.regression_threshold),
        lower_is_better,
    )
    print_report(result, args.chart)

    if args.markdown and result.get("metrics"):
        with open(args.markdown, "w", encoding="utf-8") as f:
            f.write("# Hallucination / Safety Rate Trend\n\n")
            f.write(f"- **Baseline:** {result.get('baseline_run') or result.get('baseline_date') or 'first run'}\n")
            f.write(f"- **Regression threshold:** {result.get('regression_threshold_pct')}%\n\n")
            for metric in result["metrics"]:
                series = result.get("series", {}).get(metric, [])
                f.write(f"## {metric}\n\n")
                f.write("| Date | Run | Value | vs baseline % |\n")
                f.write("|------|-----|-------|---------------|\n")
                for r in series:
                    reg = " 🔴" if r.get("regression") else ""
                    f.write(f"| {r['date']} | {r['run_id']} | {r['value']} | {r['vs_baseline_pct']:+.1f}%{reg} |\n")
                f.write("\n")
        print(f"Wrote Markdown to {args.markdown}")

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(toolkit_io.envelope(to_json_result(result), TOOL), f, indent=2)
        print(f"Wrote JSON to {args.output}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
