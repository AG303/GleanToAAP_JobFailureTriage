# [P4] AAP job 102 'Prod - Deploy App' failed: Playbook syntax or undefined variable (high confidence)

| Field | Value |
|---|---|
| Environment | Production |
| Job | [102 Prod - Deploy App](https://aap.apps.ocp.example.com/execution/jobs/playbook/102/output) |
| Status | failed |
| Started / finished | 2026-11-24T14:00:00Z / 2026-11-24T14:03:12Z |
| Launch type | scheduled |
| Project revision | a1b2c3d |
| Execution node | aap-ee-prod-1 |
| Failed hosts | app01 |
| Prior failures (same template, last 20 runs) | 0 |

## Classification

- Category: `syntax_vars` (Playbook syntax or undefined variable)
- Confidence: high (score 3)
- Likely owner: App team
- Likely cause: A variable is missing from inventory/survey/extra_vars, or a recent commit introduced invalid YAML/Jinja.
- Safe-to-retry candidate: no
- Other signals: module_failure

## Evidence

```
fatal: [app01]: FAILED! => 'db_password' is undefined
msg: AnsibleUndefinedVariable: 'db_password' is undefined
fatal: [app01]: FAILED! => {"msg": "The task includes an option with an undefined variable. The error was: 'db_password' is undefined. 'db_password' is undefined"}
```

## First response

1. Diff the project revision used by this job against the last successful run (scm_revision).
2. Check survey answers and inventory group_vars for the missing variable.
3. Run ansible-lint / --syntax-check in CI before merge.

## Related knowledge from Glean

- [PR 412: move db_password to Vault lookup](https://github.example.com/apps/deploy-app/pull/412) (github) - Renamed db_password to app_db_password in group_vars.
- [Runbook: undefined variables in AAP jobs](https://confluence.example.com/runbooks/ansible-undefined-vars) (confluence) - Diff scm_revision against last good run.

## Provenance

- AAP MCP tools used (read-only): jobs_retrieve, jobs_stdout_retrieve, jobs_job_events_list, jobs_job_host_summaries_list, job_templates_retrieve, jobs_list, status_retrieve
- Generated: 2026-11-24T20:38:32+00:00
