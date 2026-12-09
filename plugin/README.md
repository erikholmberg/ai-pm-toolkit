# pm-toolkit — Claude Code plugin

Three skills that run the toolkit end to end: fetch real data through [`connectors/`](../connectors/), run the analysis scripts in [`scripts/`](../scripts/), and report what the numbers do and do not support.

| Skill | Pulls | Runs | Answers |
|---|---|---|---|
| `/pm-toolkit:sprint-review [KEY] [sprint]` | Jira `sprints`, `burndown`, `transitions` | commitment-predictability-index, velocity-trend-analyzer, sprint-velocity-tracker, sprint-burndown-checker, status-duration-analyzer | Did we deliver the commitment, was it stable, is velocity moving, where does work wait |
| `/pm-toolkit:llm-cost-review [provider or export] [days]` | Gateway `llm_usage` (LiteLLM, OpenRouter, or an export) | llm-usage-summary, prompt-cache-roi | What drives spend, what changed, is caching paying |
| `/pm-toolkit:eval-gate [project] [baseline] [candidate]` | `eval_runs`, `eval_cases` (Braintrust, or an export) | eval-score-trend, hallucination-safety-trend, eval-run-diff | Ship, do not ship, or not enough evidence |

Claude can also pick a skill up from a plain request ("how did the sprint go for PLAT?").

## Install

The skills call scripts in the repository, so you need a clone either way.

**From a clone (simplest):**

```bash
git clone https://github.com/erikholmberg/ai-pm-toolkit.git
claude --plugin-dir ./ai-pm-toolkit/plugin
```

**As an installed plugin:**

```bash
claude plugin marketplace add erikholmberg/ai-pm-toolkit
claude plugin install pm-toolkit@ai-pm-toolkit
```

An installed plugin is a copy of this folder only, so set its **AI PM Toolkit clone** option (asked at install, or under `/plugin`) to the path of your clone.

## Credentials

Set the same environment variables the connectors read, before starting Claude Code:

| Skill | Variables |
|---|---|
| sprint-review | `JIRA_HOST`, `JIRA_API_TOKEN`, `JIRA_EMAIL` (Cloud) |
| llm-cost-review | `LITELLM_BASE_URL` + `LITELLM_API_KEY`, or `OPENROUTER_API_KEY` |
| eval-gate | `BRAINTRUST_API_KEY` |

No credentials? Ask for a demo run ("run the sprint review on the sample data") and the skill replays the recorded fixtures with `--offline`, labelled as sample data. Exports work too, through `--input`.

## What the skills will not do

They quote the scripts' numbers and carry the connectors' warnings into the report. They do not average unlike eval scores, read a trend into three sprints, or call an underpowered eval comparison "no regression".

## Status

Plugin and marketplace manifests pass `claude plugin validate`, and every command the skills name is run against the fixtures. The connectors behind them are tested on recorded data, not live accounts; see [connectors/README.md](../connectors/README.md).
