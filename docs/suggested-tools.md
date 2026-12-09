# Suggested Tools to Add

Ideas for new **scripts** and **MCP servers** that would complement the existing AI PM Toolkit. Prioritized by impact and fit with current content.

---

## Scripts (Python)

| Tool | Purpose | Why add |
|------|--------|--------|
| **Multi-model cost comparator** | Compare inference cost across Bedrock, OpenAI, and Anthropic (input/output tokens, multiple models). | ✅ Implemented: `scripts/multi-model-cost-comparator.py` |
| **Feature rollout calculator** | Compute sample sizes and duration for phased rollouts (e.g. 1% → 5% → 25% → 100%) with risk/SLO inputs. | ✅ Implemented: `scripts/feature-rollout-calculator.py` |
| **AI initiative ROI / payback** | Estimate payback for an AI project (dev cost, inference cost, revenue or cost savings). | ✅ Implemented: `scripts/ai-initiative-roi-calculator.py` |
| **Confidence interval calculator** | Given sample size and rate (or mean), output CI (e.g. Wilson score for proportions). | ✅ Implemented: `scripts/confidence-interval-calculator.py` |
| **NPS / CSAT summary** | Compute NPS from promoter/detractor counts; CSAT average and distribution from scores. | ✅ Implemented: `scripts/nps-csat-summary.py` |
| **Survey sample size** | Sample size for target margin of error and confidence level (proportions). | ✅ Implemented: `scripts/survey-sample-size.py` |
| **Model / system card builder** | Generate Markdown/YAML model or LLM system cards from CLI or JSON. | ✅ Implemented: `scripts/model-system-card-builder.py` |

---

## MCP Servers

**Already in the repo:** Jira, Confluence, GitHub, Slack, Notion, Braintrust, LangSmith, and read-only product analytics — see [mcps/README.md](../mcps/README.md) and [mcps/TOOLS.md](../mcps/TOOLS.md) for the full tool list.

| Server | Purpose | Status |
|--------|--------|--------|
| **Linear** | Issues, projects, cycles, roadmap. | Suggested — many teams use Linear instead of (or with) Jira; same PM workflows (sprint status, release notes, ticket creation). |
| **Calendar / meetings** | List upcoming meetings, free/busy, or create calendar events. | ✅ Implemented: `mcps/servers/calendar-meetings-pm-tools/` |
| **Customer support** | Read-only: Intercom, Zendesk, or Help Scout (tickets, themes, volume). | Suggested — complements Slack and customer prompts; feedback synthesis and prioritization. |
| **Figma (read-only)** | List files, get frame/screen names and links (no edit). | Suggested — link specs to design; PRDs and eng handoff. |

---

## Connector layer

The manual-input pattern is the toolkit's real ceiling, not the script count. 114 tools that each need a hand-built CSV get used once; the same tools reading from a real system get used weekly.

**Steps 1–2 implemented:** [connectors/](../connectors/) — canonical dataset contracts, the `fetch.py` CLI, the shared `base.py`, the no-auth `csvfile` connector, and the `jira` connector (custom-field discovery, ADF flattening, changelog-derived `started`, Cloud + Data Center pagination). Verified end to end: `connectors/self-test.py` runs both connectors' output through all 7 `issues` consumers and prints a per-source column coverage matrix.

| Step | Connector | Status |
|------|-----------|--------|
| 1 | Contracts + base + CLI + `csvfile` | ✅ Implemented — `issues` contract feeds 7 scripts |
| 2 | **Jira → `issues`** | ✅ Implemented — reuses `JIRA_*` env vars from [jira-pm-assistant](../mcps/servers/jira-pm-assistant/); needed no contract change |
| 3 | **AI gateway → `llm_usage`** | ✅ Implemented — LiteLLM, OpenRouter, and file providers. Required a new consumer (`scripts/llm-usage-summary.py`): no existing script read a usage table |
| 4 | **Jira → `sprints`, `burndown`, `transitions`** | ✅ Implemented — replayed from the changelog the `issues` search already returns, so no new auth or source. Feeds 5 more scripts (14 of 114 total). Cost one script edit: `velocity-trend-analyzer` now accepts its siblings' column names |
| 5 | **Braintrust → `eval_runs`, `eval_cases`** | ✅ Implemented — `evals` source, with a `file` provider for exports from anything else. Feeds 3 more scripts (17 of 114 total); reuses `BRAINTRUST_API_KEY` from [braintrust-pm-tools](../mcps/servers/braintrust-pm-tools/). Needed no script changes |
| 6 | **Skills over the pipelines** | ✅ Implemented — [plugin/](../plugin/) ships `sprint-review`, `llm-cost-review` and `eval-gate`, each chaining fetch → scripts → interpretation |
| 7 | **Linear → `issues`** | Open — the contract test: if this forces a change to `issues`, the contract was wrong. Feeds no new scripts, so only worth building for a team on Linear |

Contracts still to define: `incidents` (and `events`, if a consumer for raw events ever exists — see the audit below). Derive each one's column names from the consuming scripts' existing `_col()` alias lists, as [connectors/datasets.py](../connectors/datasets.py) does for `issues` — designing names fresh produces a contract you then have to edit scripts to satisfy. Where no consumer exists yet (as with `llm_usage`), the contract has to be designed *and* a consumer built, or the connector delivers into a vacuum.

---

## Scripts still worth adding

Re-ranked after building the connector layer, which changed what's feedable:

| Script | Why | Status |
|---|---|---|
| **prompt-cache-roi** | Hit rate as an *output*, not an input; prices the write premium `prompt-cost-optimizer` ignores | ✅ Implemented — second `llm_usage` consumer |
| **eval-run-diff** | Case-level win/loss/tie + McNemar between two eval runs; `eval-score-trend` only compares aggregates | ✅ Implemented — stdlib stats, `--fail-on-regression` CI gate |
| **rate-limit-headroom-planner** | TPM/RPM headroom vs forecast traffic — now feedable from `llm_usage` actuals | Next |
| **eval_cases contract** | `eval-run-diff` anchors the per-case shape (run_id, case_id, score, category) | ✅ Implemented — fed by the `evals` connector |
| **LangSmith provider for `evals`** | Same two datasets from LangSmith experiments; today LangSmith results go through `--input` | Open |
| **human-review-queue-sizer** | Reviewers needed for HITL escalations; `agent-task-success-tracker` reports the rate but nothing sizes the humans | Open |
| **ai-governance-mapper** | Feature → AI Act risk tier → obligation checklist that `audit-checklist-summary` can score | Open |

### Contract audit

Checked against real `_col()` consumers before building anything:

- **`incidents`** — build it. Three consumers: `incident-rate-trend`, `error-budget-burn-rate`, `dora-metrics-calculator`.
- **`eval_runs`** — ✅ built. `eval-score-trend` and `hallucination-safety-trend` read an identical (run_id, date, metric, value) shape.
- **`events`** — **don't**. Nothing reads raw events; `retention-curve-analyzer`, `feature-adoption-trend`, and `adoption-funnel-analyzer` all consume pre-aggregated shapes. A raw event connector would deliver into a vacuum, the same trap `llm_usage` hit.
- **`eval_cases`** — ✅ built for the paired-score shape `eval-run-diff` reads. The name covers more than one shape, though: `llm-judge-calibration-checker` (human_score, judge_score), `guardrail-effectiveness-analyzer` (actual_violation, flagged), and `groundedness-scorer` (response, reference) have incompatible columns.

---

## Quick wins

- **Scripts:** Multi-model cost comparator and confidence interval calculator (small, high reuse).
- **MCP:** Linear (if your team uses it). Notion, Calendar, and product analytics are implemented: [notion-pm-tools](../mcps/servers/notion-pm-tools/), [calendar-meetings-pm-tools](../mcps/servers/calendar-meetings-pm-tools/), [product-analytics-pm-tools](../mcps/servers/product-analytics-pm-tools/).

---

## Contributing

When adding a tool:

- **Scripts:** Follow patterns in `scripts/` (argparse, docstring, `requirements.txt`).
- **MCPs:** Follow structure in `mcps/servers/`, document env vars in the server `README.md`, and add the server to `mcps/README.md`.

If you implement one of these, consider adding a short note to this file (e.g. “Implemented: Multi-model cost comparator in `scripts/`”).
