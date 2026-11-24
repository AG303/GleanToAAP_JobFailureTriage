# [P4] AAP job 104 'Prod - Harden Linux' failed: Privilege escalation (become/sudo) failure (medium confidence)

| Field | Value |
|---|---|
| Environment | Production |
| Job | [104 Prod - Harden Linux](https://aap.apps.ocp.example.com/execution/jobs/playbook/104/output) |
| Status | failed |
| Started / finished | 2026-11-24T14:00:00Z / 2026-11-24T14:03:12Z |
| Launch type | scheduled |
| Project revision | a1b2c3d |
| Execution node | aap-ee-prod-1 |
| Failed hosts | db02 |
| Prior failures (same template, last 20 runs) | 0 |

## Classification

- Category: `become` (Privilege escalation (become/sudo) failure)
- Confidence: medium (score 2)
- Likely owner: Infrastructure
- Likely cause: become is enabled but the account lacks sudo rights or the become password is missing/wrong.
- Safe-to-retry candidate: no
- Other signals: module_failure

## Evidence

```
fatal: [db02]: FAILED! => Missing sudo password
msg: Missing sudo password
fatal: [db02]: FAILED! => {"msg": "Missing sudo password"}
```

## First response

1. Check the sudoers entry for the automation account on the failed hosts.
2. Confirm the credential provides a become password if NOPASSWD is not configured.

## Related knowledge from Glean

- [Linux sudoers standard for automation accounts](https://confluence.example.com/security/sudoers-standard) (confluence) - svc_ansible requires NOPASSWD for the hardening role.

## Provenance

- AAP MCP tools used (read-only): jobs_retrieve, jobs_stdout_retrieve, jobs_job_events_list, jobs_job_host_summaries_list, job_templates_retrieve, jobs_list, status_retrieve
- Generated: 2026-11-24T20:38:32+00:00
