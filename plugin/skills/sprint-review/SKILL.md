---
name: sprint-review
description: Review sprint delivery from Jira. Pulls sprint aggregates, the current burndown and status history, then reports predictability, velocity trend, scope change and where work waits. Use for a sprint review or retro, a "how did the sprint go" question, or a velocity or forecast question about a Jira project.
argument-hint: "[JIRA-PROJECT-KEY] [sprint name]"
---

# Sprint review

Arguments: $ARGUMENTS. The first is the Jira project key; an optional second names the sprint for the burndown. If no project key was given and none is evident from the conversation, ask for it.

## 1. Locate the toolkit

The scripts live in a clone of the ai-pm-toolkit repository, not in this plugin. Use the first of these directories that contains `connectors/fetch.py`, and call it `TOOLKIT`:

1. `${user_config.toolkit_dir}` (the configured clone; skip if empty or not a real path)
2. `${CLAUDE_PLUGIN_ROOT}/..` (the plugin was loaded from inside a clone)
3. The current project directory

If none qualifies, stop and tell the user to clone the repository and set the plugin's "AI PM Toolkit clone" option. Do not reimplement the scripts.

Write every CSV to a fresh temporary directory (`mktemp -d`), called `WORK` below. Everything needs only `python3`; there is nothing to install.

## 2. Fetch

Needs `JIRA_HOST` and `JIRA_API_TOKEN` (plus `JIRA_EMAIL` on Jira Cloud).

```bash
python3 TOOLKIT/connectors/fetch.py jira sprints     --project KEY --include-active --out WORK/sprints.csv
python3 TOOLKIT/connectors/fetch.py jira burndown    --project KEY [--sprint "NAME"]  --out WORK/burndown.csv
python3 TOOLKIT/connectors/fetch.py jira transitions --project KEY --out WORK/transitions.csv
```

Without `--sprint`, burndown picks the active sprint, or the latest closed one. With no Jira access, `fetch.py csvfile issues --input EXPORT.csv` covers an issue export, but sprint aggregates need the changelog and so need the API.

## 3. Analyze

```bash
python3 TOOLKIT/scripts/commitment-predictability-index.py --csv WORK/sprints.csv
python3 TOOLKIT/scripts/velocity-trend-analyzer.py         --csv WORK/sprints.csv
python3 TOOLKIT/scripts/sprint-velocity-tracker.py         --csv WORK/sprints.csv
python3 TOOLKIT/scripts/sprint-burndown-checker.py         --csv WORK/burndown.csv
python3 TOOLKIT/scripts/status-duration-analyzer.py        --csv WORK/transitions.csv
```

Run each with `--help` first if you need an option (a forecast target, a tolerance, `--group-by`).

## 4. Interpret

Answer, in this order:

1. **Did the team deliver what it committed?** Completed against committed for the last closed sprint, and the predictability index across sprints. In `sprints.csv`, `committed + added - removed = completed + carry_over`; use it to say where the gap went (carried over, or removed).
2. **Was the commitment stable?** `added` and `removed` per sprint. Scope added mid-sprint is the usual cause of a miss that looks like slow delivery.
3. **Is velocity changing?** Trend and its confidence. With fewer than about five closed sprints, say the trend is not established instead of reading direction into it.
4. **Is the current sprint on track?** From the burndown, and only if a sprint is active.
5. **Where does work wait?** The statuses with the longest durations, and whether they are queues (waiting for review, blocked) or work.

Caveats that belong in the report when they apply:

- Points are counted at today's estimate, so a re-estimated ticket changes past sprints.
- Tickets already done when a sprint started are excluded from its commitment; the fetch warns how many.
- An active sprint's row is partial. Do not include it in velocity or predictability.
- The Jira history replay has been tested against recorded data, not every Jira configuration. If a sprint's numbers look wrong, compare one sprint with Jira's own sprint report before relying on the rest.

## Reporting rules

- Every `fetch.py` run prints warnings and writes `<out>.meta.json` beside the CSV. Read the warnings and carry any that affect a conclusion into the report. A fetch that returns no rows is a finding to report, not something to work around.
- Quote numbers from the script output. Do not recompute, round differently, or fill a gap with an estimate.
- If credentials are missing, say which environment variable, and offer two alternatives: an export file via `--input`, or `--offline`, which replays the bundled sample data. Label anything produced with `--offline` as sample data in the first line of the report.
- Lead with the decision or the one thing that needs attention, then the evidence, then caveats. No script-by-script walkthrough.
