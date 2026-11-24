# Architecture

## Components

```mermaid
flowchart LR
  subgraph OCP[OpenShift - AAP namespace]
    CTRL[AAP 2.6 controller] -- notification template: job failed --> BR[Triage bridge<br/>triage_agent.py serve]
    MCP[AAP MCP server<br/>ALLOW_WRITE_OPERATIONS=false]
    MCP -- REST, caller's token --> CTRL
  end
  BR -- MCP Streamable HTTP<br/>read tools only --> MCP
  BR -- search / chat / agent run --> GLEAN[Glean]
  GLEAN -- action pack: MCP tools --> MCP
  BR -- report --> OUT[Slack / Google Chat / ServiceNow work note]
  ENG[Engineer in Glean chat] --> GLEAN
```

## Pipeline (Mode B, bridge)

1. Trigger: the AAP webhook notification template posts `{"id", "status", "name", "url"}` to `POST /webhook/aap` with an `X-Triage-Token` header. Non-failed statuses and duplicate job IDs are acknowledged and skipped. Work is queued and processed by worker threads.
2. Collect over MCP (`triage/aap_mcp.py`):

   | Step | MCP tool | Arguments | Toolset |
   |---|---|---|---|
   | Job record | `jobs_retrieve` | `id` | job_management |
   | Output tail | `jobs_stdout_retrieve` | `id`, `format: json` (falls back to `txt`) | job_management |
   | Failed events | `jobs_job_events_list` | `id`, `order_by: -counter`, `page_size: 200` | job_management |
   | Failed hosts | `jobs_job_host_summaries_list` | `id` | job_management |
   | Template | `job_templates_retrieve` | `id` | job_management |
   | Repeat failures | `jobs_list` | `search`, `order_by: -finished` | job_management |
   | Platform health | `status_retrieve` | none | system_monitoring (optional) |

   Tool names come from the AAP OpenAPI operation IDs that the AAP MCP server publishes. If two services collide, the server prefixes the service (`controller-jobs_retrieve`), and the collector resolves by exact name first, then by suffix. Any name matching a write verb (`create`, `update`, `destroy`, `launch`, `cancel`, `relaunch`) is never resolved.
3. Redact: private keys, bearer tokens, `password=`/`token:` style pairs, AWS and GitHub keys and vault blobs are removed before anything leaves the bridge.
4. Classify (`triage/classifier.py`): 13 ordered rules score matches across `job_explanation`, `result_traceback`, failed event messages and the stdout tail. Specific rules outrank the `module_failure` catch-all. Each rule carries severity, owner, likely cause, first-response steps, a retry hint and Glean search terms.
5. Glean (`triage/glean_client.py`):
   - `search` (default): `POST /api/search` with the rule's search terms plus template name, optionally limited to `GLEAN_DATASOURCES`.
   - `chat`: search, plus `POST /rest/api/v1/chat` with a structured, redacted prompt.
   - `agent`: search, plus `POST /api/agents/{id}/runs` with `execution_mode: DURABLE`, polling `GET /api/agents/{id}/runs/{run_id}`. When the run is `REQUIRES_INPUT`, each pending tool approval is answered through `POST /api/agents/{id}/responses`: APPROVE for allowlisted read tools, REJECT for everything else. A 422 with `authentication_suggestions` is reported as a warning, and the deterministic report is still produced.
6. Report (`triage/report.py`): Markdown and JSON in `TRIAGE_REPORT_DIR`, a short chat message, and optionally a ServiceNow work note on the matching active incident. Priority: P2 for high-severity categories in Production; P3 for other high-severity failures or a repeat failure (2+ in the last 20 runs) in Production; P4 otherwise.

## Mode A (Glean-native agent)

`glean_agent/aap-job-failure-triage/` follows the Glean agent specification (`spec.yaml`, `instructions.md`, `skills/`). The agent:

- uses the same read tools from the AAP MCP job_management and system_monitoring toolsets
- applies the `aap-failure-taxonomy` skill (the same table the bridge uses)
- searches only operational datasources (`gleanSearchConfig`)
- returns a fixed report format with owner, next steps and links

The bridge's `agent` mode runs this same agent, so interactive and automatic triage stay consistent.

## Failure modes and behaviour

| Condition | Behaviour |
|---|---|
| MCP 401 | Clear error, exit 2; webhook worker logs and continues |
| MCP session expired (404) | Error surfaced; the next job opens a fresh session |
| Tool not exposed | Step skipped, warning recorded in report provenance |
| stdout 406 (non-JSON) | Requested as JSON first; `txt` fallback |
| Glean error or auth required | Warning in report; deterministic triage still delivered |
| Notification failure | Logged; report file is already written |
| 429/502/503/504 | Retried with backoff, honouring `Retry-After` |
