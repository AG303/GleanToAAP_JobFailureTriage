# [P2] AAP job 101 'Prod - Patch RHEL9' failed: Host unreachable (SSH / WinRM connectivity) (high confidence)

| Field | Value |
|---|---|
| Environment | Production |
| Job | [101 Prod - Patch RHEL9](https://aap.apps.ocp.example.com/execution/jobs/playbook/101/output) |
| Status | failed |
| Started / finished | 2026-11-24T14:00:00Z / 2026-11-24T14:03:12Z |
| Launch type | scheduled |
| Project revision | a1b2c3d |
| Execution node | aap-ee-prod-1 |
| Failed hosts | web03.prod.example.com |
| Prior failures (same template, last 20 runs) | 1 |

## Classification

- Category: `unreachable` (Host unreachable (SSH / WinRM connectivity))
- Confidence: high (score 4)
- Likely owner: Infrastructure
- Likely cause: The control node could not open a connection to the managed host (host down, firewall, DNS, or SSH daemon).
- Safe-to-retry candidate: yes, after the cause is cleared

## Evidence

```
fatal: [web03.prod.example.com]: UNREACHABLE! => Failed to connect to the host via ssh
fatal: [web03.prod.example.com]: UNREACHABLE! => {"changed": false, "msg": "Failed to connect to the host via ssh: ssh: connect to host web03.prod.example.com port 22: Connection timed out", "unreachable": true}
msg: Failed to connect to the host via ssh: Connection timed out
```

## First response

1. Confirm the host is up and reachable from the execution node on port 22/5986.
2. Check recent firewall or security group changes.
3. Retry only the failed hosts with --limit once connectivity is restored.

## Glean analysis (agent)

Root cause: SSH blocked by firewall change FW-2231 (see INC0012345). Owner: Network. Retry after revert is safe.

## Related knowledge from Glean

- [Runbook: SSH unreachable hosts](https://confluence.example.com/runbooks/ssh-unreachable) (confluence) - Check bastion and firewall change calendar first.
- [INC0012345 web03 unreachable after FW change](https://example.service-now.com/INC0012345) (servicenow) - Resolved by reverting rule FW-2231.

Write tools requested by the Glean agent and rejected by policy: jobs_relaunch_create

## Provenance

- AAP MCP tools used (read-only): jobs_retrieve, jobs_stdout_retrieve, jobs_job_events_list, jobs_job_host_summaries_list, job_templates_retrieve, jobs_list, status_retrieve
- Generated: 2026-11-24T20:38:32+00:00
