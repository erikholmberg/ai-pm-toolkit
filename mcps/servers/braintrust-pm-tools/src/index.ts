#!/usr/bin/env node
/**
 * Braintrust PM Tools MCP Server
 * 
 * An MCP server that provides Braintrust integration for Product Managers.
 * 
 * Capabilities:
 * - Query experiments and eval results
 * - Manage datasets
 * - View project metrics
 * - Analyze logs and traces
 * 
 * Environment Variables:
 * - BRAINTRUST_API_KEY: Your Braintrust API key
 * - BRAINTRUST_ORG_NAME: (Optional) Default organization name, for keys that
 *   span several organizations
 * - BRAINTRUST_API_URL: (Optional) API base, for self-hosted or EU deployments
 *
 * Endpoints follow the published API reference (docs.braintrust.dev):
 *   GET /v1/project, /v1/experiment, /v1/dataset        -> { objects: [...] }
 *   GET /v1/experiment/{id}/summarize?summarize_scores=true
 *   GET /v1/project_logs/{project_id}/fetch             -> { events, cursor }
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";

const BRAINTRUST_API_KEY = process.env.BRAINTRUST_API_KEY;
const BRAINTRUST_ORG_NAME = process.env.BRAINTRUST_ORG_NAME;

if (!BRAINTRUST_API_KEY) {
  console.error("Missing required environment variable: BRAINTRUST_API_KEY");
  process.exit(1);
}

const BASE_URL = (process.env.BRAINTRUST_API_URL || "https://api.braintrust.dev").replace(/\/+$/, "");

/** Build a query string, dropping unset values. */
function query(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** List endpoints return { objects: [...] }. */
function objects(result: any): any[] {
  return Array.isArray(result?.objects) ? result.objects : [];
}

/**
 * Aggregate scores and metrics for an experiment. With a comparison
 * experiment, each score also carries diff / improvements / regressions.
 */
async function summarizeExperiment(experimentId: string, comparisonExperimentId?: string) {
  const summary = await braintrustRequest(
    `/v1/experiment/${encodeURIComponent(experimentId)}/summarize` +
      query({ summarize_scores: true, comparison_experiment_id: comparisonExperimentId })
  );
  const scores: Record<string, any> = {};
  for (const [key, value] of Object.entries<any>(summary.scores || {})) {
    scores[value?.name || key] = {
      score: value?.score,
      diff: value?.diff,
      improvements: value?.improvements,
      regressions: value?.regressions,
    };
  }
  const metrics: Record<string, any> = {};
  for (const [key, value] of Object.entries<any>(summary.metrics || {})) {
    metrics[value?.name || key] = { value: value?.metric, unit: value?.unit, diff: value?.diff };
  }
  return {
    experimentName: summary.experiment_name,
    projectName: summary.project_name,
    experimentUrl: summary.experiment_url,
    comparisonExperimentName: summary.comparison_experiment_name ?? null,
    scores,
    metrics,
  };
}

async function braintrustRequest(endpoint: string, options: RequestInit = {}) {
  const response = await fetch(`${BASE_URL}${endpoint}`, {
    ...options,
    headers: {
      "Authorization": `Bearer ${BRAINTRUST_API_KEY}`,
      "Content-Type": "application/json",
      "Accept": "application/json",
      ...options.headers,
    },
  });

  if (!response.ok) {
    const error = await response.text();
    throw new Error(`Braintrust API error: ${response.status} - ${error}`);
  }

  return response.json();
}

const server = new Server(
  {
    name: "braintrust-pm-tools",
    version: "1.0.0",
  },
  {
    capabilities: {
      tools: {},
    },
  }
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "list_projects",
      description: "Use when: listing Braintrust projects.",
      inputSchema: {
        type: "object",
        properties: {
          orgName: {
            type: "string",
            description: "Organization name (optional, uses BRAINTRUST_ORG_NAME if not provided)",
          },
          limit: {
            type: "number",
            description: "Maximum number of results (default 50)",
          },
        },
      },
    },
    {
      name: "get_project",
      description: "Use when: reading details of one Braintrust project.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: {
            type: "string",
            description: "Project ID",
          },
        },
        required: ["projectId"],
      },
    },
    {
      name: "list_experiments",
      description: "Use when: listing experiments in a Braintrust project.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: {
            type: "string",
            description: "Project ID",
          },
          limit: {
            type: "number",
            description: "Maximum number of results (default 50)",
          },
        },
        required: ["projectId"],
      },
    },
    {
      name: "get_experiment",
      description: "Use when: loading details and aggregate scores for one experiment.",
      inputSchema: {
        type: "object",
        properties: {
          experimentId: {
            type: "string",
            description: "Experiment ID",
          },
          includeResults: {
            type: "boolean",
            description: "Include detailed results (default true)",
          },
        },
        required: ["experimentId"],
      },
    },
    {
      name: "get_experiment_summary",
      description: "Use when: you need summary statistics for an experiment.",
      inputSchema: {
        type: "object",
        properties: {
          experimentId: {
            type: "string",
            description: "Experiment ID",
          },
        },
        required: ["experimentId"],
      },
    },
    {
      name: "list_datasets",
      description: "Use when: listing Braintrust datasets.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: {
            type: "string",
            description: "Project ID (optional, lists all if not provided)",
          },
          orgName: {
            type: "string",
            description: "Organization name (optional)",
          },
          limit: {
            type: "number",
            description: "Maximum number of results (default 50)",
          },
        },
      },
    },
    {
      name: "get_dataset",
      description: "Use when: reading one Braintrust dataset.",
      inputSchema: {
        type: "object",
        properties: {
          datasetId: {
            type: "string",
            description: "Dataset ID",
          },
        },
        required: ["datasetId"],
      },
    },
    {
      name: "query_logs",
      description: "Use when: reading recent Braintrust project logs. Returns the most recent traces (root spans); startTime/endTime narrow that fetched page, they do not search further back.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: {
            type: "string",
            description: "Project ID",
          },
          startTime: {
            type: "string",
            description: "Start time (ISO 8601 format)",
          },
          endTime: {
            type: "string",
            description: "End time (ISO 8601 format)",
          },
          limit: {
            type: "number",
            description: "Maximum number of log events to fetch (default 100)",
          },
        },
        required: ["projectId"],
      },
    },
    {
      name: "compare_experiments",
      description: "Use when: comparing scores across experiments. The first ID is the baseline; each later experiment reports its diff, improvements and regressions against it.",
      inputSchema: {
        type: "object",
        properties: {
          experimentIds: {
            type: "array",
            items: { type: "string" },
            description: "List of experiment IDs to compare",
          },
        },
        required: ["experimentIds"],
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  const json = (value: unknown) => ({
    content: [{ type: "text", text: JSON.stringify(value, null, 2) }],
  });

  try {
    const orgName = (args?.orgName as string) || BRAINTRUST_ORG_NAME;

    switch (name) {
      case "list_projects": {
        const limit = (args?.limit as number) || 50;
        const result = await braintrustRequest(`/v1/project${query({ limit, org_name: orgName })}`);
        const projects = objects(result).map((p: any) => ({
          id: p.id,
          name: p.name,
          orgId: p.org_id,
          createdAt: p.created,
          description: p.description || "",
        }));
        return json({ count: projects.length, projects });
      }

      case "get_project": {
        const projectId = args?.projectId as string;
        const project = await braintrustRequest(`/v1/project/${encodeURIComponent(projectId)}`);
        return json({
          id: project.id,
          name: project.name,
          orgId: project.org_id,
          description: project.description || "",
          createdAt: project.created,
        });
      }

      case "list_experiments": {
        const projectId = args?.projectId as string;
        const limit = (args?.limit as number) || 50;
        const result = await braintrustRequest(
          `/v1/experiment${query({ project_id: projectId, limit })}`
        );
        const experiments = objects(result)
          .filter((e: any) => !e.deleted_at)
          .map((e: any) => ({
            id: e.id,
            name: e.name,
            projectId: e.project_id,
            createdAt: e.created,
            datasetId: e.dataset_id ?? null,
            baseExperimentId: e.base_exp_id ?? null,
            tags: e.tags || [],
          }));
        return json({ count: experiments.length, experiments });
      }

      case "get_experiment": {
        const experimentId = args?.experimentId as string;
        const includeResults = args?.includeResults !== false;
        const experiment = await braintrustRequest(
          `/v1/experiment/${encodeURIComponent(experimentId)}`
        );

        let results = null;
        let resultsError: string | undefined;
        if (includeResults) {
          try {
            const summary = await summarizeExperiment(experimentId);
            results = { scores: summary.scores, metrics: summary.metrics, url: summary.experimentUrl };
          } catch (error) {
            // Say so: a missing summary must not read as "no scores".
            resultsError = error instanceof Error ? error.message : String(error);
          }
        }

        return json({
          id: experiment.id,
          name: experiment.name,
          projectId: experiment.project_id,
          createdAt: experiment.created,
          description: experiment.description || "",
          datasetId: experiment.dataset_id ?? null,
          baseExperimentId: experiment.base_exp_id ?? null,
          metadata: experiment.metadata || {},
          tags: experiment.tags || [],
          results,
          ...(resultsError ? { resultsError } : {}),
        });
      }

      case "get_experiment_summary": {
        const experimentId = args?.experimentId as string;
        const summary = await summarizeExperiment(experimentId);
        return json({ experimentId, ...summary });
      }

      case "list_datasets": {
        const projectId = args?.projectId as string;
        const limit = (args?.limit as number) || 50;
        const result = await braintrustRequest(
          `/v1/dataset${query({
            limit,
            project_id: projectId,
            org_name: projectId ? undefined : orgName,
          })}`
        );
        const datasets = objects(result)
          .filter((d: any) => !d.deleted_at)
          .map((d: any) => ({
            id: d.id,
            name: d.name,
            projectId: d.project_id,
            createdAt: d.created,
            description: d.description || "",
          }));
        return json({ count: datasets.length, datasets });
      }

      case "get_dataset": {
        const datasetId = args?.datasetId as string;
        const dataset = await braintrustRequest(`/v1/dataset/${encodeURIComponent(datasetId)}`);
        return json({
          id: dataset.id,
          name: dataset.name,
          projectId: dataset.project_id,
          createdAt: dataset.created,
          description: dataset.description || "",
          metadata: dataset.metadata || {},
        });
      }

      case "query_logs": {
        const projectId = args?.projectId as string;
        const startTime = args?.startTime as string | undefined;
        const endTime = args?.endTime as string | undefined;
        const limit = (args?.limit as number) || 100;

        const result = await braintrustRequest(
          `/v1/project_logs/${encodeURIComponent(projectId)}/fetch${query({ limit })}`
        );
        const events: any[] = Array.isArray(result?.events) ? result.events : [];

        // One entry per trace: child spans (scorers, nested calls) repeat the
        // case. The API takes no time range, so the window is applied here.
        const from = startTime ? Date.parse(startTime) : NaN;
        const to = endTime ? Date.parse(endTime) : NaN;
        const logs = events
          .filter((e: any) =>
            e.is_root === true || (e.is_root == null && e.span_id === e.root_span_id)
          )
          .filter((e: any) => {
            const at = Date.parse(e.created);
            if (!Number.isNaN(from) && !(at >= from)) return false;
            if (!Number.isNaN(to) && !(at <= to)) return false;
            return true;
          })
          .map((e: any) => ({
            id: e.id,
            timestamp: e.created,
            input: e.input,
            output: e.output,
            expected: e.expected,
            scores: e.scores || {},
            metadata: e.metadata || {},
            tags: e.tags || [],
            error: e.error ?? null,
          }));

        return json({
          count: logs.length,
          eventsFetched: events.length,
          note:
            startTime || endTime
              ? "The time window was applied to the most recent events fetched; raise limit to reach further back."
              : undefined,
          logs,
        });
      }

      case "compare_experiments": {
        const experimentIds = (args?.experimentIds as string[]) || [];
        const baselineId = experimentIds[0];

        const experiments = await Promise.all(
          experimentIds.map(async (id, index) => {
            try {
              const summary = await summarizeExperiment(id, index > 0 ? baselineId : undefined);
              return {
                id,
                name: summary.experimentName,
                role: index === 0 ? "baseline" : "candidate",
                scores: summary.scores,
                metrics: summary.metrics,
                url: summary.experimentUrl,
              };
            } catch (error) {
              return { id, error: error instanceof Error ? error.message : String(error) };
            }
          })
        );

        return json({
          baselineExperimentId: baselineId,
          note:
            "Scores are aggregates. A flat average can hide a slice that regressed; compare case by case before a ship decision.",
          experiments,
        });
      }

      default:
        throw new Error(`Unknown tool: ${name}`);
    }
  } catch (error) {
    return {
      content: [
        {
          type: "text",
          text: `Error: ${error instanceof Error ? error.message : String(error)}`,
        },
      ],
      isError: true,
    };
  }
});

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error("Braintrust PM Tools MCP server running");
}

main().catch(console.error);
