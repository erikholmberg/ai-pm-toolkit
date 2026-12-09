#!/usr/bin/env node
/**
 * LangSmith PM Tools MCP Server
 * 
 * An MCP server that provides LangSmith integration for Product Managers.
 * 
 * Capabilities:
 * - Query runs and traces
 * - Analyze experiments
 * - Manage datasets
 * - View project metrics
 * 
 * Environment Variables:
 * - LANGSMITH_API_KEY: Your LangSmith API key
 * - LANGSMITH_ENDPOINT: (Optional) Custom endpoint (default: https://api.smith.langchain.com)
 * - LANGSMITH_WORKSPACE_ID: (Optional) Workspace to use, for keys that span several
 *
 * Endpoints follow the published v2 API reference (docs.langchain.com/langsmith):
 *   GET  /api/v2/sessions, /api/v2/sessions/{id}     tracing projects and experiments
 *   POST /api/v2/runs/query                           runs, cursor-paginated
 *   GET  /api/v2/runs/{id}, /api/v2/traces/{id}/runs  need the owning project_id
 *   GET  /api/v2/datasets                             -> { items, next_cursor }
 * Two v1 calls remain where v2 has no equivalent: a run without its project,
 * and a dataset by id.
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";

const LANGSMITH_API_KEY = process.env.LANGSMITH_API_KEY ?? "";
const LANGSMITH_ENDPOINT = (process.env.LANGSMITH_ENDPOINT || "https://api.smith.langchain.com").replace(/\/+$/, "");
const LANGSMITH_WORKSPACE_ID = process.env.LANGSMITH_WORKSPACE_ID;

if (!LANGSMITH_API_KEY) {
  console.error("Missing required environment variable: LANGSMITH_API_KEY");
  process.exit(1);
}

async function langsmithRequest(endpoint: string, options: RequestInit = {}) {
  const response = await fetch(`${LANGSMITH_ENDPOINT}${endpoint}`, {
    ...options,
    headers: {
      "x-api-key": LANGSMITH_API_KEY,
      ...(LANGSMITH_WORKSPACE_ID ? { "x-tenant-id": LANGSMITH_WORKSPACE_ID } : {}),
      "Content-Type": "application/json",
      "Accept": "application/json",
      ...options.headers,
    },
  });

  if (!response.ok) {
    const error = await response.text();
    throw new Error(`LangSmith API error: ${response.status} - ${error}`);
  }

  return response.json();
}

const server = new Server(
  {
    name: "langsmith-pm-tools",
    version: "1.0.0",
  },
  {
    capabilities: {
      tools: {},
    },
  }
);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Build a query string; arrays become repeated params, unset values are dropped. */
function query(params: Record<string, string | number | boolean | string[] | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => search.append(key, v));
    else search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/** v2 list endpoints return { items, next_cursor }. */
function items(result: any): any[] {
  return Array.isArray(result?.items) ? result.items : [];
}

/**
 * A tracing project's UUID. The v2 run endpoints take project ids only, so a
 * name is resolved with an exact-match lookup first.
 */
async function resolveProjectId(idOrName: string): Promise<string> {
  if (UUID.test(idOrName)) return idOrName;
  const result = await langsmithRequest(`/api/v2/sessions${query({ name: idOrName, page_size: 1 })}`);
  const match = items(result)[0];
  if (!match?.id) {
    throw new Error(`No LangSmith project named "${idOrName}". Use list_projects to see names.`);
  }
  return match.id;
}

// Run endpoints return only `id` unless fields are selected.
const RUN_LIST_FIELDS = [
  "ID", "NAME", "RUN_TYPE", "STATUS", "START_TIME", "END_TIME", "LATENCY_SECONDS",
  "ERROR_PREVIEW", "TRACE_ID", "IS_ROOT", "TOTAL_TOKENS", "TOTAL_COST",
  "INPUTS_PREVIEW", "OUTPUTS_PREVIEW",
];
const RUN_DETAIL_FIELDS = [
  "ID", "NAME", "RUN_TYPE", "STATUS", "START_TIME", "END_TIME", "LATENCY_SECONDS",
  "ERROR", "TRACE_ID", "IS_ROOT", "PARENT_RUN_IDS", "TOTAL_TOKENS", "PROMPT_TOKENS",
  "COMPLETION_TOKENS", "TOTAL_COST", "INPUTS", "OUTPUTS", "METADATA", "TAGS",
  "FEEDBACK_STATS", "REFERENCE_EXAMPLE_ID",
];
const RUN_TYPES = ["TOOL", "CHAIN", "LLM", "RETRIEVER", "EMBEDDING", "PROMPT", "PARSER"];
const MAX_RUN_PAGE = 1000;

function runSummary(r: any) {
  return {
    id: r.id,
    traceId: r.trace_id,
    name: r.name || "",
    runType: r.run_type,
    isRoot: r.is_root,
    status: r.status,
    error: r.error ?? r.error_preview ?? null,
    latencySeconds: r.latency_seconds ?? null,
    startTime: r.start_time,
    endTime: r.end_time ?? null,
    totalTokens: r.total_tokens ?? null,
    totalCost: r.total_cost ?? null,
    inputs: r.inputs ?? r.inputs_preview ?? null,
    outputs: r.outputs ?? r.outputs_preview ?? null,
  };
}

function runDetail(r: any) {
  return {
    ...runSummary(r),
    parentRunIds: r.parent_run_ids ?? [],
    promptTokens: r.prompt_tokens ?? null,
    completionTokens: r.completion_tokens ?? null,
    metadata: r.metadata ?? {},
    tags: r.tags ?? [],
    feedbackStats: r.feedback_stats ?? {},
    referenceExampleId: r.reference_example_id ?? null,
  };
}

interface RunQuery {
  projectId: string;
  limit: number;
  selects: string[];
  runType?: string;
  startTime?: string;
  endTime?: string;
  hasError?: boolean;
  isRoot?: boolean;
  filter?: string;
}

/** POST /api/v2/runs/query, following the cursor until `limit` runs are in hand. */
async function queryRuns(q: RunQuery): Promise<{ runs: any[]; truncated: boolean }> {
  const body: Record<string, unknown> = {
    project_ids: [await resolveProjectId(q.projectId)],
    selects: q.selects,
  };
  if (q.runType) {
    const runType = q.runType.toUpperCase();
    if (!RUN_TYPES.includes(runType)) {
      throw new Error(`Unknown runType "${q.runType}". One of: ${RUN_TYPES.join(", ").toLowerCase()}`);
    }
    body.run_type = runType;
  }
  if (q.startTime) body.min_start_time = q.startTime;
  if (q.endTime) body.max_start_time = q.endTime;
  if (q.hasError !== undefined) body.has_error = q.hasError;
  if (q.isRoot !== undefined) body.is_root = q.isRoot;
  if (q.filter) body.filter = q.filter;

  const runs: any[] = [];
  let cursor: string | undefined;
  while (runs.length < q.limit) {
    const page = await langsmithRequest("/api/v2/runs/query", {
      method: "POST",
      body: JSON.stringify({
        ...body,
        page_size: Math.min(q.limit - runs.length, MAX_RUN_PAGE),
        ...(cursor ? { cursor } : {}),
      }),
    });
    const batch = items(page);
    runs.push(...batch);
    cursor = page?.next_cursor || undefined;
    if (!cursor || batch.length === 0) return { runs, truncated: false };
  }
  return { runs, truncated: true };
}

const WINDOW_NOTE =
  "Without startTime, LangSmith searches the last 24 hours only.";

function projectSummary(p: any) {
  return {
    id: p.id,
    name: p.name,
    type: p.type,
    startTime: p.start_time,
    lastRunStartTime: p.last_run_start_time ?? null,
    referenceDatasetId: p.reference_dataset_id ?? null,
    runCount: p.run_count ?? null,
    errorRate: p.error_rate ?? null,
    latencyP50: p.latency_p50 ?? null,
    latencyP99: p.latency_p99 ?? null,
    totalTokens: p.total_tokens ?? null,
    totalCost: p.total_cost ?? null,
    feedbackStats: p.feedback_stats ?? {},
  };
}

const str = (description: string) => ({ type: "string", description });
const num = (description: string) => ({ type: "number", description });
const bool = (description: string) => ({ type: "boolean", description });
const PROJECT = str("Project ID (UUID) or exact project name");
const START = str(`Start time (ISO 8601). ${WINDOW_NOTE}`);
const END = str("End time (ISO 8601, default now)");

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "list_projects",
      description: "Use when: listing LangSmith tracing projects and experiments, with run counts, error rate and latency.",
      inputSchema: {
        type: "object",
        properties: {
          limit: num("Maximum number of results (default 50, max 100)"),
          nameContains: str("Filter by project name containing this string"),
        },
      },
    },
    {
      name: "get_project",
      description: "Use when: reading details and run statistics of one LangSmith project.",
      inputSchema: { type: "object", properties: { projectId: PROJECT }, required: ["projectId"] },
    },
    {
      name: "list_runs",
      description: `Use when: listing runs in a LangSmith project, newest first. ${WINDOW_NOTE}`,
      inputSchema: {
        type: "object",
        properties: {
          projectId: PROJECT,
          runType: str("Filter by run type: llm, chain, tool, retriever, embedding, prompt, parser"),
          startTime: START,
          endTime: END,
          limit: num("Maximum number of results (default 100)"),
          error: bool("true for runs that errored, false for runs that did not"),
        },
        required: ["projectId"],
      },
    },
    {
      name: "get_run",
      description: "Use when: inspecting one LangSmith run, with inputs, outputs, tokens, cost and feedback.",
      inputSchema: {
        type: "object",
        properties: {
          runId: str("Run ID"),
          projectId: str("ID or exact name of the project that owns the run. Recommended: without it the deprecated v1 endpoint is used"),
        },
        required: ["runId"],
      },
    },
    {
      name: "get_trace",
      description: "Use when: loading a full trace including child runs.",
      inputSchema: {
        type: "object",
        properties: {
          traceId: str("Trace ID"),
          projectId: str("ID or exact name of the project that owns the trace"),
        },
        required: ["traceId", "projectId"],
      },
    },
    {
      name: "get_project_stats",
      description: "Use when: summarizing project health (run count, error rate, latency percentiles, tokens, cost). Statistics are computed by LangSmith over the whole window, not sampled.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: PROJECT,
          startTime: str("Compute statistics from this time on (ISO 8601). Default: LangSmith's own default window"),
        },
        required: ["projectId"],
      },
    },
    {
      name: "list_datasets",
      description: "Use when: listing LangSmith datasets.",
      inputSchema: {
        type: "object",
        properties: {
          nameContains: str("Filter by dataset name containing this string"),
          limit: num("Maximum number of results (default 50, max 100)"),
        },
      },
    },
    {
      name: "get_dataset",
      description: "Use when: reading one LangSmith dataset.",
      inputSchema: {
        type: "object",
        properties: { datasetId: str("Dataset ID (UUID) or exact dataset name") },
        required: ["datasetId"],
      },
    },
    {
      name: "query_traces",
      description: `Use when: querying LangSmith traces (root runs) with a filter expression. ${WINDOW_NOTE}`,
      inputSchema: {
        type: "object",
        properties: {
          projectId: PROJECT,
          filter: str("LangSmith filter expression, e.g. and(eq(run_type, \"llm\"), gt(latency, 5))"),
          startTime: START,
          endTime: END,
          limit: num("Maximum number of results (default 100)"),
        },
        required: ["projectId"],
      },
    },
    {
      name: "get_eval_results",
      description: "Use when: loading eval results. With projectId (an experiment): its aggregate feedback scores and per-example runs. With only datasetId: the experiments run on that dataset and their aggregate scores.",
      inputSchema: {
        type: "object",
        properties: {
          projectId: str("Experiment (project) ID or exact name"),
          datasetId: str("Dataset ID: list the experiments run against it"),
          startTime: str(`Start time (ISO 8601) for per-example runs. ${WINDOW_NOTE}`),
          limit: num("Maximum number of results (default 100)"),
        },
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
    switch (name) {
      case "list_projects": {
        const limit = Math.min((args?.limit as number) || 50, 100);
        const result = await langsmithRequest(
          `/api/v2/sessions${query({
            page_size: limit,
            name_contains: args?.nameContains as string,
            include_stats: true,
          })}`
        );
        const projects = items(result).map(projectSummary);
        return json({ count: projects.length, hasMore: Boolean(result?.next_cursor), projects });
      }

      case "get_project":
      case "get_project_stats": {
        const projectId = await resolveProjectId(args?.projectId as string);
        const project = await langsmithRequest(
          `/api/v2/sessions/${projectId}${query({
            include_stats: true,
            stats_start_time: name === "get_project_stats" ? (args?.startTime as string) : undefined,
          })}`
        );
        return json(projectSummary(project));
      }

      case "list_runs": {
        const limit = (args?.limit as number) || 100;
        const { runs, truncated } = await queryRuns({
          projectId: args?.projectId as string,
          limit,
          selects: RUN_LIST_FIELDS,
          runType: args?.runType as string,
          startTime: args?.startTime as string,
          endTime: args?.endTime as string,
          hasError: args?.error as boolean | undefined,
        });
        return json({
          count: runs.length,
          hasMore: truncated,
          ...(args?.startTime ? {} : { note: WINDOW_NOTE }),
          runs: runs.map(runSummary),
        });
      }

      case "get_run": {
        const runId = encodeURIComponent(args?.runId as string);
        if (args?.projectId) {
          const projectId = await resolveProjectId(args.projectId as string);
          const run = await langsmithRequest(
            `/api/v2/runs/${runId}${query({ project_id: projectId, selects: RUN_DETAIL_FIELDS })}`
          );
          return json(runDetail(run));
        }
        // v2 needs the owning project. v1 does not, but is deprecated; its
        // latency field is not named latency_seconds, so derive it.
        const run = await langsmithRequest(`/api/v1/runs/${runId}`);
        const detail = runDetail({ ...run, project_id: run.session_id });
        if (detail.latencySeconds == null && run.start_time && run.end_time) {
          detail.latencySeconds = (Date.parse(run.end_time) - Date.parse(run.start_time)) / 1000;
        }
        return json({
          ...detail,
          note: "Fetched through the deprecated v1 endpoint; pass projectId to use v2.",
        });
      }

      case "get_trace": {
        const traceId = encodeURIComponent(args?.traceId as string);
        const projectId = await resolveProjectId(args?.projectId as string);
        const result = await langsmithRequest(
          `/api/v2/traces/${traceId}/runs${query({ project_id: projectId, selects: RUN_DETAIL_FIELDS })}`
        );
        const runs = items(result).map(runDetail);
        const root = runs.find((r) => r.isRoot) ?? null;
        return json({
          traceId: args?.traceId,
          runCount: runs.length,
          root,
          childRuns: runs.filter((r) => r !== root),
        });
      }

      case "list_datasets": {
        const limit = Math.min((args?.limit as number) || 50, 100);
        const result = await langsmithRequest(
          `/api/v2/datasets${query({ page_size: limit, name_contains: args?.nameContains as string })}`
        );
        const datasets = items(result).map((d: any) => ({
          id: d.id,
          name: d.name,
          description: d.description || "",
          dataType: d.data_type,
          createdAt: d.created_at,
          modifiedAt: d.modified_at,
          exampleCount: d.example_count ?? null,
          experimentCount: d.session_count ?? null,
        }));
        return json({ count: datasets.length, hasMore: Boolean(result?.next_cursor), datasets });
      }

      case "get_dataset": {
        const idOrName = args?.datasetId as string;
        let dataset: any;
        if (UUID.test(idOrName)) {
          // The only documented get-by-id for datasets is v1.
          dataset = await langsmithRequest(`/api/v1/datasets/${idOrName}`);
        } else {
          const result = await langsmithRequest(
            `/api/v2/datasets${query({ name: idOrName, page_size: 1 })}`
          );
          dataset = items(result)[0];
          if (!dataset) throw new Error(`No LangSmith dataset named "${idOrName}".`);
        }
        return json({
          id: dataset.id,
          name: dataset.name,
          description: dataset.description || "",
          dataType: dataset.data_type,
          createdAt: dataset.created_at,
          modifiedAt: dataset.modified_at,
          exampleCount: dataset.example_count ?? null,
          experimentCount: dataset.session_count ?? null,
          lastExperimentStartTime: dataset.last_session_start_time ?? null,
          metadata: dataset.metadata ?? {},
        });
      }

      case "query_traces": {
        const limit = (args?.limit as number) || 100;
        const { runs, truncated } = await queryRuns({
          projectId: args?.projectId as string,
          limit,
          selects: RUN_LIST_FIELDS,
          isRoot: true,
          filter: args?.filter as string,
          startTime: args?.startTime as string,
          endTime: args?.endTime as string,
        });
        return json({
          count: runs.length,
          hasMore: truncated,
          ...(args?.startTime ? {} : { note: WINDOW_NOTE }),
          traces: runs.map(runSummary),
        });
      }

      case "get_eval_results": {
        const limit = (args?.limit as number) || 100;
        const projectArg = args?.projectId as string | undefined;
        const datasetId = args?.datasetId as string | undefined;

        if (!projectArg) {
          if (!datasetId) throw new Error("Pass projectId (an experiment) or datasetId.");
          // In LangSmith an experiment is a project tied to a dataset.
          const result = await langsmithRequest(
            `/api/v2/sessions${query({
              reference_dataset_id: datasetId,
              include_stats: true,
              page_size: Math.min(limit, 100),
            })}`
          );
          const experiments = items(result).map(projectSummary);
          return json({ datasetId, count: experiments.length, experiments });
        }

        const projectId = await resolveProjectId(projectArg);
        const experiment = await langsmithRequest(
          `/api/v2/sessions/${projectId}${query({ include_stats: true })}`
        );
        // One root run per dataset example; its feedback_stats are the scores.
        const { runs, truncated } = await queryRuns({
          projectId,
          limit,
          selects: RUN_DETAIL_FIELDS,
          isRoot: true,
          startTime: (args?.startTime as string) || experiment.start_time,
        });
        return json({
          experiment: projectSummary(experiment),
          count: runs.length,
          hasMore: truncated,
          results: runs.map((r: any) => ({
            id: r.id,
            referenceExampleId: r.reference_example_id ?? null,
            status: r.status,
            error: r.error ?? null,
            feedbackStats: r.feedback_stats ?? {},
            latencySeconds: r.latency_seconds ?? null,
            inputs: r.inputs ?? null,
            outputs: r.outputs ?? null,
          })),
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
  console.error("LangSmith PM Tools MCP server running");
}

main().catch(console.error);
