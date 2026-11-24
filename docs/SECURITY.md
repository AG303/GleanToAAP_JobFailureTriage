# Security and access model

The agent can read failed-job context. It cannot change AAP. Several independent controls each enforce that.

| Layer | Control | Where |
|---|---|---|
| AAP RBAC | Dedicated user with a read-only role on the Production org only | AAP Access Management |
| Token | Personal access token with Scope = Read | AAP user tokens |
| MCP server | Write operations disabled (`ALLOW_WRITE_OPERATIONS=false` / `mcp_allow_write_operations: false`) | MCP server config |
| Bridge | Never resolves tool names with write verbs; `tools` command exits 3 if write tools are exposed | `triage/aap_mcp.py`, `triage_agent.py` |
| Glean agent spec | Selects only read tools; the import script rejects specs that select write tools | `spec.yaml`, `scripts/import_glean_agent.py` |
| Glean action pack | Only read tools enabled for Agents; approval stays on for anything else | Glean Admin Console |
| Glean agent runs | Bridge auto-REJECTs any pending tool approval not on the read-only allowlist and records it in the report | `triage/glean_client.py` |
| Instructions | Agent is told never to launch, relaunch or cancel, and to hand remediation to the change process | `instructions.md` |

## Data handling

- Only the stdout tail (12,000 characters by default), up to 25 failed events and host summaries are collected.
- Secrets are redacted before any data goes to Glean, chat or ServiceNow: private keys, bearer tokens, `password`/`token`/`secret`/`api_key` pairs, AWS access keys, GitHub tokens and vault blobs.
- Glean results are permission-aware for the token's user. Use a user-scoped token, or set `GLEAN_ACT_AS` with a global token, so results match what the on-call group may see.
- Reports are written to an `emptyDir` volume by default. Mount a PVC if you need retention, and apply your log-retention policy.

## Network

- The webhook requires `X-Triage-Token` (constant-time compare) and rejects bodies over 1 MB.
- The NetworkPolicy only admits traffic from the AAP namespace.
- TLS verification is on by default for AAP MCP (`AAP_VERIFY_TLS`, `AAP_CA_FILE`).

## Writes the bridge does perform

None of these touch AAP:

- Slack or Google Chat incoming webhooks (optional)
- A ServiceNow work note on an existing incident (optional; use an account limited to `work_notes` on `incident`)
