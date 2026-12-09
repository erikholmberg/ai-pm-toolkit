---
name: llm-cost-review
description: Review LLM spend from an AI gateway. Pulls usage from LiteLLM, OpenRouter or an export, then reports what is driving cost by feature and model and whether prompt caching is paying for itself. Use for an LLM or AI cost review, a spend spike, a budget question, or a "should we cache this" question.
argument-hint: "[litellm|openrouter|path/to/export] [days]"
---

# LLM cost review

Arguments: $ARGUMENTS. A provider name or an export path, then optionally how many days back (default 30).

## 1. Locate the toolkit

The scripts live in a clone of the ai-pm-toolkit repository, not in this plugin. Use the first of these directories that contains `connectors/fetch.py`, and call it `TOOLKIT`:

1. `${user_config.toolkit_dir}` (the configured clone; skip if empty or not a real path)
2. `${CLAUDE_PLUGIN_ROOT}/..` (the plugin was loaded from inside a clone)
3. The current project directory

If none qualifies, stop and tell the user to clone the repository and set the plugin's "AI PM Toolkit clone" option. Do not reimplement the scripts.

Write every CSV to a fresh temporary directory (`mktemp -d`), called `WORK` below. Everything needs only `python3`; there is nothing to install.

## 2. Fetch

```bash
# LiteLLM proxy: LITELLM_BASE_URL, LITELLM_API_KEY
python3 TOOLKIT/connectors/fetch.py gateway llm_usage --provider litellm --days 30 --out WORK/usage.csv
# OpenRouter: OPENROUTER_API_KEY
python3 TOOLKIT/connectors/fetch.py gateway llm_usage --provider openrouter --days 30 --out WORK/usage.csv
# An export from anything else
python3 TOOLKIT/connectors/fetch.py gateway llm_usage --input EXPORT.json --out WORK/usage.csv
```

If the user named neither, check which of those environment variables are set and use that provider; if none are, ask.

## 3. Analyze

```bash
python3 TOOLKIT/scripts/llm-usage-summary.py --csv WORK/usage.csv --group-by feature
python3 TOOLKIT/scripts/llm-usage-summary.py --csv WORK/usage.csv --group-by model
python3 TOOLKIT/scripts/prompt-cache-roi.py  --csv WORK/usage.csv
```

## 4. Interpret

1. **What is the spend and where is it going?** Total for the window, then the few feature and model combinations that make up most of it. Name the concentration ("two features are 70%") instead of listing every row.
2. **What changed?** If the window shows a step or a spike, say which feature and model moved and whether requests, tokens per request, or the model mix moved it. If you cannot tell which from the data, say so.
3. **Is caching paying?** Per feature: hit rate, reads per write against the break-even, and net savings. A cache with few reads per write costs more than no cache; call those out as candidates to turn off or to move to a longer TTL.
4. **What to do.** At most three actions, each with the saving the scripts support. For "what if we moved this feature to another model", run `TOOLKIT/scripts/model-migration-estimator.py --help` and use it instead of estimating by hand.

Caveats that belong in the report when they apply:

- Cost comes from the gateway's own `cost_usd` where it reports one. Where the scripts price tokens themselves they use `TOOLKIT/scripts/model_pricing.py`; a model missing from that table, or marked unverified there, makes its cost an estimate. `python3 TOOLKIT/scripts/model_pricing.py --check` lists the unverified entries.
- A feature column that is empty means requests were not tagged at the gateway. Report the untagged share; a by-feature breakdown that is mostly "unknown" answers nothing.
- Cache figures need cached-token columns. If the source did not report them, say caching could not be assessed. Do not report it as zero.

## Reporting rules

- Every `fetch.py` run prints warnings and writes `<out>.meta.json` beside the CSV. Read the warnings and carry any that affect a conclusion into the report. A fetch that returns no rows is a finding to report, not something to work around.
- Quote numbers from the script output. Do not recompute, round differently, or fill a gap with an estimate.
- If credentials are missing, say which environment variable, and offer two alternatives: an export file via `--input`, or `--offline`, which replays the bundled sample data. Label anything produced with `--offline` as sample data in the first line of the report.
- Lead with the decision or the one thing that needs attention, then the evidence, then caveats. No script-by-script walkthrough.
