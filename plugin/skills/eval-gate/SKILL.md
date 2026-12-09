---
name: eval-gate
description: Decide whether an eval candidate is safe to ship. Pulls eval scores from Braintrust or an export, checks the score trend, then compares candidate against baseline case by case with a significance test and a per-category breakdown. Use for a ship or no-ship call on a prompt or model change, "is the new version better", or an eval regression check.
argument-hint: "[project] [baseline-run] [candidate-run]"
---

# Eval gate

Arguments: $ARGUMENTS. The Braintrust project (or an export path), then optionally the baseline and candidate run names. Without names, the two most recent experiments are compared, the older one as baseline. State which two you compared.

## 1. Locate the toolkit

The scripts live in a clone of the ai-pm-toolkit repository, not in this plugin. Use the first of these directories that contains `connectors/fetch.py`, and call it `TOOLKIT`:

1. `${user_config.toolkit_dir}` (the configured clone; skip if empty or not a real path)
2. `${CLAUDE_PLUGIN_ROOT}/..` (the plugin was loaded from inside a clone)
3. The current project directory

If none qualifies, stop and tell the user to clone the repository and set the plugin's "AI PM Toolkit clone" option. Do not reimplement the scripts.

Write every CSV to a fresh temporary directory (`mktemp -d`), called `WORK` below. Everything needs only `python3`; there is nothing to install.

## 2. Fetch

Needs `BRAINTRUST_API_KEY`. For results from LangSmith, promptfoo or a homegrown harness, pass an export with `--input` in place of `--project`.

```bash
python3 TOOLKIT/connectors/fetch.py evals eval_runs  --project "PROJECT" --out WORK/runs.csv
python3 TOOLKIT/connectors/fetch.py evals eval_cases --project "PROJECT" --score SCORE \
    [--experiment BASELINE --experiment CANDIDATE] --out WORK/cases.csv
```

When cases carry more than one score, `eval_cases` stops and lists the score names. Ask the user which score the ship decision rests on. Do not pick one for them and do not average scores. If several matter, fetch and diff each separately.

## 3. Analyze

```bash
python3 TOOLKIT/scripts/eval-score-trend.py --csv WORK/runs.csv --regression-threshold 5
python3 TOOLKIT/scripts/hallucination-safety-trend.py --csv WORK/runs.csv --metric NAME --metric-type hallucination|safety
python3 TOOLKIT/scripts/eval-run-diff.py --csv WORK/cases.csv \
    --baseline-run BASELINE --candidate-run CANDIDATE --by category
```

Direction is not in the data, so both trend scripts must be told it:

- `eval-score-trend` treats higher as better. For a rate or a latency, run it again with `--metric NAME --lower-is-better`.
- `hallucination-safety-trend` treats every metric as a hallucination rate (lower is better) unless told otherwise, and will flag an improving quality score as a regression. Run it once per metric that really is a hallucination rate (`--metric-type hallucination`) or a safety score (`--metric-type safety`), always with `--metric NAME`. If the runs carry no such metric, skip it and say hallucination and safety were not measured.

## 4. Decide

Give one verdict first: **ship**, **do not ship**, or **not enough evidence**. Then the reasons.

- **Do not ship** if the paired test shows a significant regression, or any category regresses materially even when the aggregate is flat or up. An average can hide a category that got worse; the `--by category` table is where that shows.
- **Not enough evidence** if the test is not significant. That result does not mean the runs are equivalent. Report the number of discordant cases and say how many more cases, or which categories, would settle it.
- **Ship** only if the improvement is significant, or the change is being made for another reason (cost, latency) and no category regresses.
- List the regressed cases the diff names so someone can read them. Reading ten regressed cases is worth more than the p-value.

Caveats that belong in the report when they apply:

- The comparison covers only cases present in both runs. Report the paired count against each run's total, and any fetch warning about cases paired by input hash or skipped because the scorer errored.
- A judge-model score is only as good as the judge. If the score is LLM-judged and has not been checked against human labels, say so; `TOOLKIT/scripts/llm-judge-calibration-checker.py` does that check.
- A small eval set cannot detect a small regression. Do not describe an underpowered pass as "no regression".

## Reporting rules

- Every `fetch.py` run prints warnings and writes `<out>.meta.json` beside the CSV. Read the warnings and carry any that affect a conclusion into the report. A fetch that returns no rows is a finding to report, not something to work around.
- Quote numbers from the script output. Do not recompute, round differently, or fill a gap with an estimate.
- If credentials are missing, say which environment variable, and offer two alternatives: an export file via `--input`, or `--offline`, which replays the bundled sample data. Label anything produced with `--offline` as sample data in the first line of the report.
- Lead with the decision or the one thing that needs attention, then the evidence, then caveats. No script-by-script walkthrough.
