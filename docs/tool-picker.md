# Tool picker (by goal)

Use this page when you know **what you want to do**, not which file or server to open. For script names and sample CSVs, see [scripts/README.md](../scripts/README.md). For MCP setup, see [mcps/README.md](../mcps/README.md) and [mcps/guides/mcp-setup-guide.md](../mcps/guides/mcp-setup-guide.md).

---

## Planning and communication

| Intent | Start here |
|--------|------------|
| Write or refine a PRD | [templates/prd-template.md](../templates/prd-template.md), [prompts/core-pm/prd-generator.prompt.md](../prompts/core-pm/prd-generator.prompt.md) |
| Roadmap or quarterly planning | [prompts/core-pm/roadmap-builder.prompt.md](../prompts/core-pm/roadmap-builder.prompt.md), [frameworks/](../frameworks/) |
| Stakeholder or exec update | [prompts/core-pm/stakeholder-update.prompt.md](../prompts/core-pm/stakeholder-update.prompt.md) |
| Meeting notes or synthesis | [prompts/core-pm/meeting-notes-synthesizer.prompt.md](../prompts/core-pm/meeting-notes-synthesizer.prompt.md) |
| Competitive analysis | [prompts/core-pm/competitive-analysis.prompt.md](../prompts/core-pm/competitive-analysis.prompt.md) |

---

## Delivery, backlog, and engineering alignment

| Intent | Start here |
|--------|------------|
| Jira tickets, epics, sprints, JQL | [prompts/core-pm/](../prompts/README.md) (Jira prompts), MCP [jira-pm-assistant](../mcps/servers/jira-pm-assistant/) |
| GitHub issues, PRs, release notes | MCP [github-pm-tools](../mcps/servers/github-pm-tools/) |
| Confluence docs, PRDs in wiki | MCP [confluence-docs](../mcps/servers/confluence-docs/) |
| Notion pages, databases, notes | MCP [notion-pm-tools](../mcps/servers/notion-pm-tools/) |
| Calendar meetings, free/busy, agendas | MCP [calendar-meetings-pm-tools](../mcps/servers/calendar-meetings-pm-tools/) |
| Slack context, threads, summaries | MCP [slack-pm-assistant](../mcps/servers/slack-pm-assistant/) |
| Velocity, burndown, backlog health, DORA | [scripts/README.md](../scripts/README.md) (Delivery, velocity & backlog) |
| Run those scripts on real Jira data instead of a hand-built CSV | [connectors/README.md](../connectors/README.md) — `fetch.py jira issues` or `fetch.py csvfile issues` |
| Velocity, commitment accuracy, burndown, time-in-status from Jira history | `fetch.py jira sprints` / `burndown` / `transitions` → `sprint-velocity-tracker.py`, `commitment-predictability-index.py`, `sprint-burndown-checker.py`, `status-duration-analyzer.py` ([connectors/README.md](../connectors/README.md#history-sprints-burndown-transitions)) |

---

## Experiments, metrics, and product health

| Intent | Start here |
|--------|------------|
| A/B sample size, duration, interpretation | `scripts/ab-test-calculator.py`, `experiment-duration-calculator.py`, `experiment-result-interpreter.py` |
| Feature adoption, funnels, retention | [scripts/README.md](../scripts/README.md) (Adoption, health & retention) |
| Define KPIs for an internal platform or a brand-new capability | [metrics/platform-kpis.md](../metrics/platform-kpis.md) |
| Define success when there is nothing to compare against | [metrics/defining-success-without-a-baseline.md](../metrics/defining-success-without-a-baseline.md) |
| Incidents, SLOs, error budget | [scripts/README.md](../scripts/README.md) (Incidents, SLO & reliability) |
| Product analytics (events, funnels, cohorts) | MCP [product-analytics-pm-tools](../mcps/servers/product-analytics-pm-tools/) |
| One request that fetches, analyzes and interprets: a sprint review, an LLM cost review, or a ship/no-ship eval gate | Claude Code skills `/pm-toolkit:sprint-review`, `/pm-toolkit:llm-cost-review`, `/pm-toolkit:eval-gate` ([plugin/README.md](../plugin/README.md)) |
| Eval score trend, or a case-by-case diff of two runs, from Braintrust or an export | `connectors/fetch.py evals eval_runs` → `eval-score-trend.py`; `fetch.py evals eval_cases` → `eval-run-diff.py` ([connectors/README.md](../connectors/README.md#evals)) |
| LLM eval runs and experiments | MCP [braintrust-pm-tools](../mcps/servers/braintrust-pm-tools/), [langsmith-pm-tools](../mcps/servers/langsmith-pm-tools/); [evals/](../evals/) |

---

## AI/ML-specific PM work

| Intent | Start here |
|--------|------------|
| Model selection (e.g. Bedrock) | [prompts/ai-ml/bedrock-model-selection.prompt.md](../prompts/ai-ml/bedrock-model-selection.prompt.md), [learning/aws-bedrock-for-pms.md](../learning/aws-bedrock-for-pms.md) |
| Model cards, system design, MLOps | [prompts/ai-ml/](../prompts/README.md), [templates/technical-spec-ml.md](../templates/technical-spec-ml.md) |
| Decide whether an AI feature is ready to ship | [evals/frameworks/ship-decision-framework.md](../evals/frameworks/ship-decision-framework.md), [launch/ai-feature-launch-checklist.md](../launch/ai-feature-launch-checklist.md) |
| Agent cost, task success, tool-call reliability | [scripts/README.md](../scripts/README.md) (Agentic AI & orchestration) — `agentic-cost-simulator.py`, `agent-task-success-tracker.py`, `tool-use-reliability-scorer.py` |
| Guardrails, red-teaming, prompt-injection risk | [scripts/README.md](../scripts/README.md) (AI safety, red-teaming & guardrails) — `guardrail-effectiveness-analyzer.py`, `red-team-coverage-tracker.py`, `prompt-injection-risk-scanner.py` |
| Responsible AI / ethics checks | [prompts/ai-ml/ai-ethics-evaluator.prompt.md](../prompts/ai-ml/ai-ethics-evaluator.prompt.md), [governance/](../governance/) |

---

## Cost, pricing, and strategy

| Intent | Start here |
|--------|------------|
| Inference or multi-model cost | `scripts/bedrock-cost-calculator.py`, `multi-model-cost-comparator.py`, `prompt-cost-optimizer.py` |
| What LLM usage actually cost, by model and feature | `connectors/fetch.py gateway llm_usage` → `scripts/llm-usage-summary.py`, `prompt-cache-roi.py` ([connectors/README.md](../connectors/README.md)) |
| Check that the prices behind these numbers are current | `python scripts/model_pricing.py --check` |
| AI initiative ROI, unit economics | `scripts/ai-initiative-roi-calculator.py`, `ai-unit-economics-calculator.py` |
| Pricing and GTM | [strategy/](../strategy/README.md), `scripts/pricing-model-simulator.py` |

---

## Reference indexes

| What | Where |
|------|--------|
| All Python scripts by category | [scripts/README.md](../scripts/README.md) |
| Connectors, dataset contracts, sources | [connectors/README.md](../connectors/README.md) |
| All prompts by folder | [prompts/README.md](../prompts/README.md) |
| MCP servers and env setup | [mcps/README.md](../mcps/README.md) |
| MCP tool names (quick lookup) | [mcps/TOOLS.md](../mcps/TOOLS.md) |
| Example MCP conversations | [mcps/guides/mcp-use-cases-for-pms.md](../mcps/guides/mcp-use-cases-for-pms.md) |
