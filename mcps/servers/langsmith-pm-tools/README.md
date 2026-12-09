# LangSmith PM Tools MCP Server

An MCP server for LangSmith AI evaluation workflows relevant to Product Managers.

## Features

- 📊 **List Projects**: Browse your LangSmith projects
- 🔍 **Query Runs**: List and filter runs/traces
- 📈 **Project Stats**: Get statistics (error rates, latency, success rates)
- 🔬 **Traces**: Get detailed trace information with child runs
- 📚 **Datasets**: Manage and query test datasets
- ✅ **Eval Results**: Get evaluation results for projects

## Setup

### 1. Install & Build

```bash
npm install
npm run build
```

### 2. Configure

Get your API key from LangSmith: **Settings** > **API Keys**

```bash
export LANGSMITH_API_KEY=your-api-key
export LANGSMITH_ENDPOINT=https://api.smith.langchain.com  # Optional, for self-hosted
export LANGSMITH_WORKSPACE_ID=your-workspace-id               # Optional, for keys spanning several workspaces
```

### 3. Add to MCP Config

```json
{
  "mcpServers": {
    "langsmith-pm-tools": {
      "command": "node",
      "args": ["/path/to/langsmith-pm-tools/dist/index.js"],
      "env": {
        "LANGSMITH_API_KEY": "your-api-key",
        "LANGSMITH_ENDPOINT": "https://api.smith.langchain.com"
      }
    }
  }
}
```

## Available Tools

### list_projects
List tracing projects and experiments, with run count, error rate and latency.

### get_project
Get detailed information about a specific project.

### list_runs
List runs in a project, newest first, filtered by type, time window or error status. Without a start time LangSmith searches the last 24 hours only.

### get_run
Get one run with inputs, outputs, tokens, cost and feedback. Pass `projectId` as well; without it the deprecated v1 endpoint is used.

### get_trace
Get a trace with all child runs. Needs `traceId` and the owning `projectId`.

### get_project_stats
Get LangSmith's own statistics for a project: run count, error rate, latency p50/p99, tokens, cost. Computed server-side over the whole window, not from a sample of runs.

### list_datasets
List datasets, optionally filtered by name.

### get_dataset
Get one dataset by ID or exact name.

### query_traces
Query traces (root runs) with a LangSmith filter expression.

### get_eval_results
With `projectId` (an experiment): its aggregate feedback scores and per-example runs. With only `datasetId`: the experiments run on that dataset.

## Example Usage

```
"Show me all runs in the chat-assistant project from the last 24 hours"

"Get statistics for the search-feature project. What's the error rate?"

"List all traces that had errors in the last week"

"Show me evaluation results for the latest dataset"

"What's the average latency for runs in the production project?"
```

## Use Cases for PMs

### Daily Health Checks
```
"Get statistics for the production project. Show me error rates 
and average latency from the last 24 hours."
```

### Debugging Issues
```
"Find all runs with errors in the chat-assistant project from 
the last hour. Show me the error messages."
```

### Performance Monitoring
```
"What's the average latency trend for the search project? 
Are there any performance regressions?"
```

### Evaluation Analysis
```
"Get evaluation results for the latest model. What's the 
accuracy and what are the failure cases?"
```

## API Reference

The server uses the LangSmith v2 REST API (`/api/v2/sessions`, `/api/v2/runs/query`, `/api/v2/traces/{id}/runs`, `/api/v2/datasets`), following the [published reference](https://docs.langchain.com/langsmith). Projects can be given by ID or exact name; names are resolved to IDs first. It has been exercised against a mock of the documented responses, not a live workspace.

For self-hosted LangSmith deployments, set `LANGSMITH_ENDPOINT` to your deployment URL.
