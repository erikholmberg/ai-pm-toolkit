#!/usr/bin/env python3
"""
Connector Self-Test

Runs each connector against its fixture and then feeds the result to every
script the dataset contract claims to feed.

The second half is the part that matters. A connector that writes a tidy CSV
still fails at its actual job if `cycle-lead-time-analyzer.py` can't read it,
and nothing about the CSV looks wrong when that happens — the script just
reports zero tickets and exits 0 with a confident empty table. So this asserts
on the scripts' *behavior*, not just their exit codes: a consumer that runs
cleanly while finding none of the rows is reported as a failure.

That check is what pins the contract. Rename a canonical column and this goes
red immediately, instead of six weeks later in a report nobody re-derived.

Usage:
    python self-test.py
    python self-test.py --verbose
    python self-test.py --only csvfile      # by source
    python self-test.py --only sprints      # or by dataset
    python self-test.py --output report.json

Requirements:
    None (stdlib only).
"""

import argparse
import csv
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import datasets
import registry
from _toolkit import SCRIPTS_DIR, toolkit_io

TOOL = "connector-self-test"
HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"

# Extra required flags a consumer needs that carry no data (scalar thresholds,
# capacities). Without these the script exits 2 on argparse, which would look
# like a contract failure but isn't one.
CONSUMER_EXTRA_ARGS: Dict[str, List[str]] = {
    "sprint-scope-checker": ["--capacity", "30"],
    # Single-file mode needs to be told which two runs to pair. These name runs
    # in the fixture; they select rows, they do not map columns.
    "eval-run-diff": ["--baseline-run", "prompt-v5", "--candidate-run", "prompt-v6"],
}

# How each connector is driven in the test: one case per (source, dataset).
# Adding a source, or a dataset to a source, means adding an entry.
CONNECTOR_CASES: List[Dict[str, Any]] = [
    {
        "source": "csvfile",
        "dataset": "issues",
        "args": ["--input", str(FIXTURES / "sample-jira-export.csv")],
        "min_rows": 6,
    },
    {
        "source": "jira",
        "dataset": "issues",
        "args": ["--offline", "--with-started"],
        "min_rows": 42,
    },
    {
        "source": "jira",
        "dataset": "sprints",
        "args": ["--offline"],
        # Five closed sprints in the fixture; the open one is left out.
        "min_rows": 5,
        "check": "_check_sprints",
    },
    {
        "source": "jira",
        "dataset": "burndown",
        "args": ["--offline", "--sprint", "Sprint 41"],
        "min_rows": 5,
    },
    {
        "source": "jira",
        "dataset": "transitions",
        "args": ["--offline"],
        "min_rows": 100,
    },
    {
        "source": "gateway",
        "dataset": "llm_usage",
        "args": ["--offline"],
        "min_rows": 30,
    },
    {
        "source": "evals",
        "dataset": "eval_runs",
        "args": ["--offline"],
        # 6 live experiments x 4 scores; the deleted experiment contributes none.
        "min_rows": 24,
        "check": "_check_eval_runs",
    },
    {
        "source": "evals",
        "dataset": "eval_cases",
        "args": ["--offline", "--score", "Factuality"],
        "min_rows": 118,
        "check": "_check_eval_cases",
    },
]


def _check_eval_runs(data: List[Dict[str, str]]) -> List[str]:
    problems = []
    runs = {row["run_id"] for row in data}
    if any("abandoned" in run for run in runs):
        problems.append("eval_runs: a deleted experiment was included")
    if len(runs) != 6:
        problems.append(f"eval_runs: expected 6 runs, got {len(runs)}")
    return problems


def _check_eval_cases(data: List[Dict[str, str]]) -> List[str]:
    """One row per case, not per span, and the two runs must actually pair."""
    problems = []
    by_run: Dict[str, set] = {}
    for row in data:
        by_run.setdefault(row["run_id"], set()).add(row["case_id"])
    if len(by_run) != 2:
        return [f"eval_cases: expected the latest 2 runs, got {sorted(by_run)}"]
    for run, ids in by_run.items():
        if len(ids) > 60:
            problems.append(
                f"eval_cases: {run} has {len(ids)} cases but the fixture has 60 "
                f"— scorer spans are being counted as cases"
            )
    shared = set.intersection(*by_run.values())
    if len(shared) < 58:
        problems.append(
            f"eval_cases: only {len(shared)} cases pair across runs, expected 58 "
            f"— case ids are not stable between experiments"
        )
    return problems


def _check_sprints(data: List[Dict[str, str]]) -> List[str]:
    """Scope has to balance: what went in equals what came out.

    committed + added - removed is everything that was ever the sprint's to
    do; completed + carry_over is where it all ended up. A replay bug (an issue
    counted in two buckets, or dropped between them) breaks the equality long
    before it produces a number anyone would question by eye.
    """
    problems = []
    for row in data:
        try:
            scope = float(row["committed"]) + float(row["added"]) - float(row["removed"])
            outcome = float(row["completed"]) + float(row["carry_over"])
        except (KeyError, ValueError) as exc:
            problems.append(f"sprints: unreadable row {row.get('sprint')!r}: {exc}")
            continue
        if abs(scope - outcome) > 1e-6:
            problems.append(
                f"sprints: {row['sprint']} does not balance — committed+added-removed "
                f"= {scope:g} but completed+carry_over = {outcome:g}"
            )
    if not any(float(r.get("removed") or 0) for r in data):
        problems.append("sprints: fixture has a mid-sprint removal but none was detected")
    if not any(float(r.get("added") or 0) for r in data):
        problems.append("sprints: fixture has mid-sprint additions but none was detected")
    return problems


def _run(cmd: List[str], cwd: Optional[Path] = None) -> Tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _row_count(output: str) -> Optional[int]:
    """Largest integer a consumer reports, as a proxy for 'it saw the data'.

    Deliberately loose: the consuming scripts each phrase their headline count
    differently ("Total items", "Tickets analyzed", "Completed"), and pinning
    an exact phrase per script would break every time one is reworded. All this
    needs to distinguish is 'found rows' from 'found nothing'.
    """
    numbers = [int(n) for n in re.findall(r"\b(\d{1,6})\b", output)]
    return max(numbers) if numbers else None


def test_connector(case: Dict[str, Any], verbose: bool) -> Dict[str, Any]:
    name = case["source"]
    result: Dict[str, Any] = {
        "connector": name,
        "dataset": case["dataset"],
        "fetch": "fail",
        "rows": 0,
        "consumers": [],
        "failures": [],
    }
    dataset = case["dataset"]

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"{dataset}.csv"
        code, output = _run(
            [sys.executable, "fetch.py", name, dataset, "--out", str(out)]
            + case["args"],
            cwd=HERE,
        )
        if code != 0 or not out.exists():
            result["failures"].append(f"fetch failed (exit {code}): {output.strip()}")
            return result

        with out.open(encoding="utf-8") as f:
            reader = csv.DictReader(f)
            data = list(reader)
        rows = len(data)
        result["fetch"] = "ok"
        result["rows"] = rows
        # A column present but blank in every row is not really provided; the
        # coverage matrix should say so rather than imply parity that isn't there.
        result["columns"] = sorted(
            c for c in (reader.fieldnames or [])
            if any(str(r.get(c, "")).strip() for r in data)
        )
        if rows < case.get("min_rows", 1):
            result["failures"].append(
                f"fetch produced {rows} rows, expected >= {case.get('min_rows', 1)}"
            )
        if case.get("check"):
            result["failures"].extend(globals()[case["check"]](data))

        sidecar = Path(f"{out}.meta.json")
        if not sidecar.exists():
            result["failures"].append("no .meta.json provenance sidecar written")
        else:
            meta = toolkit_io.metadata(str(sidecar))
            if meta["tool"] != f"connector:{name}":
                result["failures"].append(
                    f"sidecar tool is {meta['tool']!r}, expected 'connector:{name}'"
                )

        for consumer in datasets.get(dataset).consumers:
            script = SCRIPTS_DIR / f"{consumer}.py"
            entry: Dict[str, Any] = {"script": consumer}
            if not script.exists():
                entry["status"] = "missing"
                result["failures"].append(f"{consumer}: script not found")
                result["consumers"].append(entry)
                continue

            cmd = [sys.executable, str(script), "--csv", str(out)]
            cmd += CONSUMER_EXTRA_ARGS.get(consumer, [])
            code, output = _run(cmd, cwd=SCRIPTS_DIR)
            seen = _row_count(output)
            entry["exit"] = code
            entry["max_number_seen"] = seen

            if code != 0:
                entry["status"] = "error"
                result["failures"].append(
                    f"{consumer}: exit {code} — {output.strip().splitlines()[-1] if output.strip() else 'no output'}"
                )
            elif not seen:
                # Ran fine and found nothing: the silent-mapping failure this
                # whole test exists to catch.
                entry["status"] = "empty"
                result["failures"].append(
                    f"{consumer}: exit 0 but reported no rows — columns likely unmapped"
                )
            else:
                entry["status"] = "ok"
            result["consumers"].append(entry)
            if verbose:
                print(f"    {entry['status']:<8} {consumer}")

    return result


def _report_coverage(results: List[Dict[str, Any]]) -> int:
    """Compare what each connector fills in, per dataset.

    This is the cross-source check the whole contract exists for: two sources
    are interchangeable only if a script asking for `done` gets the same thing
    from both. Divergence — a column no connector populates, or a column
    outside the contract — is a failure. Sources legitimately differ in
    *coverage* (a CSV export has no changelog, so no `started`), and that is
    reported as information, not a failure.
    """
    by_dataset: Dict[str, List[Dict[str, Any]]] = {}
    for result in results:
        if result["fetch"] == "ok":
            by_dataset.setdefault(result["dataset"], []).append(result)

    failures = 0
    for dataset, group in sorted(by_dataset.items()):
        spec = datasets.get(dataset)
        canonical = spec.column_names()
        print(f"\n  coverage — {dataset}")
        width = max(len(c) for c in canonical) + 2
        header = "".join(f"{r['connector'][:9]:<11}" for r in group)
        print(f"    {'column':<{width}}{header}")
        for column in canonical:
            marks = "".join(
                ("  yes      " if column in r.get("columns", []) else "  -        ")
                for r in group
            )
            print(f"    {column:<{width}}{marks}")

        for result in group:
            extras = [c for c in result.get("columns", []) if spec.get_column(c) is None]
            # Passing a source column through unchanged is a feature, so extras
            # alone aren't a fault. An extra whose *name is an alias* of a
            # canonical column is: it means the connector left data sitting in
            # a column no script will look at, while the canonical column it
            # belonged in stays empty. That is the silent-zero failure again,
            # one level up.
            shadowed = [
                (c, spec.resolve_header(c)) for c in extras if spec.resolve_header(c)
            ]
            passthrough = [c for c in extras if not spec.resolve_header(c)]
            for column, canonical in shadowed:
                failures += 1
                print(
                    f"    FAIL {result['connector']}: column {column!r} is an "
                    f"alias of canonical '{canonical}' but was left unmapped"
                )
            if passthrough:
                print(
                    f"    note {result['connector']}: {len(passthrough)} source "
                    f"column(s) passed through: {', '.join(passthrough[:6])}"
                )
    return failures


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Verify each connector's output actually feeds its consuming scripts.",
        epilog="Example: self-test.py --verbose",
    )
    parser.add_argument("--only", help="Substring filter on connector name")
    parser.add_argument("--verbose", action="store_true", help="Show each consumer")
    parser.add_argument("--output", help="Write a JSON report")
    args = parser.parse_args(argv)

    cases = [
        case
        for case in CONNECTOR_CASES
        if not args.only
        or args.only in case["source"]
        or args.only in case["dataset"]
    ]
    # Every (source, dataset) a connector claims to provide needs a case: a
    # dataset added to `provides` without one would otherwise pass untested.
    covered = {(c["source"], c["dataset"]) for c in CONNECTOR_CASES}
    untested = []
    for source, cls, error in registry.describe_all():
        if cls is None:
            untested.append(f"{source} (import failed: {error})")
            continue
        for dataset in sorted(cls.provides):
            if (source, dataset) not in covered:
                untested.append(f"{source}:{dataset}")

    print("=" * 70)
    print("CONNECTOR SELF-TEST")
    print("=" * 70)

    results = []
    for case in cases:
        print(f"\n  {case['source']} -> {case['dataset']}")
        result = test_connector(case, args.verbose)
        results.append(result)
        ok = sum(1 for c in result["consumers"] if c.get("status") == "ok")
        total = len(result["consumers"])
        print(f"    fetch: {result['fetch']} ({result['rows']} rows)")
        print(f"    consumers reading it: {ok}/{total}")
        for failure in result["failures"]:
            print(f"    FAIL {failure}")

    failed = sum(len(r["failures"]) for r in results)
    failed += _report_coverage(results)

    print("\n" + "-" * 70)
    if untested:
        # Reported, not hidden: a registered connector with no case is an
        # untested connector, which is a gap rather than a pass.
        print(f"  no test case: {', '.join(untested)}")
    print(f"  connectors tested: {len(results)}   failures: {failed}")
    print("-" * 70)

    if args.output:
        report = {
            "connectors_tested": len(results),
            "failures": failed,
            "untested": untested,
            "results": results,
        }
        toolkit_io.write(args.output, report, TOOL)
        print(f"  report -> {args.output}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
