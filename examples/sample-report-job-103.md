# [P2] AAP job 103 'Prod - Network Backup' error: Execution environment image pull failure (high confidence)

| Field | Value |
|---|---|
| Environment | Production |
| Job | [103 Prod - Network Backup](https://aap.apps.ocp.example.com/execution/jobs/playbook/103/output) |
| Status | error |
| Started / finished | 2026-11-24T14:00:00Z / 2026-11-24T14:03:12Z |
| Launch type | scheduled |
| Project revision | a1b2c3d |
| Execution node | aap-ee-prod-1 |
| Failed hosts | n/a |
| Prior failures (same template, last 20 runs) | 0 |

## Classification

- Category: `ee_image_pull` (Execution environment image pull failure)
- Confidence: high (score 3)
- Likely owner: Platform
- Likely cause: The container group / execution node could not pull the EE image (registry auth, tag missing, or network).
- Safe-to-retry candidate: no
- Other signals: pod_or_capacity

## Evidence

```
Error creating pod: container failed to start, ImagePullBackOff: Failed to pull image "pah.example.com/ee-network:2.6": manifest unknown
```

## First response

1. Check the EE image tag exists in Private Automation Hub or registry.redhat.io.
2. Verify the EE pull credential and the image pull secret in the AAP namespace.
3. On OpenShift: oc get events -n <aap-ns> --field-selector reason=Failed.

## Related knowledge from Glean

- [Execution environment registry and pull secrets](https://confluence.example.com/platform/ee-registry) (confluence) - EE tags are promoted from dev to prod hub nightly.
- [CHG0034567 Private Automation Hub upgrade](https://example.service-now.com/CHG0034567) (servicenow) - Hub upgraded 2026-11-24 13:30 CST; repositories re-synced.

## Provenance

- AAP MCP tools used (read-only): jobs_retrieve, jobs_stdout_retrieve, jobs_job_events_list, jobs_job_host_summaries_list, job_templates_retrieve, jobs_list, status_retrieve
- Generated: 2026-11-24T20:38:32+00:00
