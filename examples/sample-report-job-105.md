# [P4] AAP job 105 'Prod - Something odd' failed: Unclassified failure (low confidence)

| Field | Value |
|---|---|
| Environment | Production |
| Job | [105 Prod - Something odd](https://aap.apps.ocp.example.com/execution/jobs/playbook/105/output) |
| Status | failed |
| Started / finished | 2026-11-24T14:00:00Z / 2026-11-24T14:03:12Z |
| Launch type | scheduled |
| Project revision | a1b2c3d |
| Execution node | aap-ee-prod-1 |
| Failed hosts | n/a |
| Prior failures (same template, last 20 runs) | 0 |

## Classification

- Category: `unknown` (Unclassified failure)
- Confidence: low (score 0)
- Likely owner: unknown
- Likely cause: No known pattern matched; review evidence.
- Safe-to-retry candidate: no

## Evidence

```
TASK [custom] ***
weird unrecognised output
```

## First response

1. Open the job output and review the first failed task.

## Related knowledge from Glean

- [Runbook: AAP job failure first response](https://confluence.example.com/runbooks/aap-job-failures) (confluence) - Open the first failed task and reproduce in non-prod with -vvv.

## Provenance

- AAP MCP tools used (read-only): jobs_retrieve, jobs_stdout_retrieve, jobs_job_events_list, jobs_job_host_summaries_list, job_templates_retrieve, jobs_list, status_retrieve
- Generated: 2026-11-24T20:38:32+00:00
