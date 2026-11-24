# Setup

Order: AAP read-only identity, AAP MCP server, Glean action pack, Glean agent, triage bridge, AAP webhook.

## 1. Read-only AAP identity

1. Create a local or LDAP user, for example `svc-aap-triage`.
2. Grant it a read-only role on the Production organization only, for example Organization Auditor. Do not grant execute, admin or credential use. MCP tools act with the caller's permissions, so this role caps what the agent can see.
3. As that user, create a personal access token with Scope = Read (Access Management > Users > svc-aap-triage > Tokens). Store it as `AAP_TOKEN`.

## 2. AAP MCP server

Deploy the MCP server for your install type by following Red Hat's "Deploying the MCP server" guide for AAP 2.6. Keep write operations disabled:

- Containerized installer inventory: `mcp_allow_write_operations: false` (the default)
- Standalone container: `ALLOW_WRITE_OPERATIONS=false` (the default)

Standalone example (lab only):

```bash
podman run -d --name aap-mcp -p 3000:3000 \
  -e BASE_URL=https://aap.example.com \
  -e ALLOW_WRITE_OPERATIONS=false \
  -e SESSION_TIMEOUT=1200 \
  registry.redhat.io/ansible-automation-platform-tech-preview/mcp-server-rhel9:latest
```

Endpoints used by this prototype:

| Toolset | URL |
|---|---|
| job_management | `https://<mcp-host>:8448/mcp/job_management` (or `http://localhost:3000/mcp/job_management`) |
| system_monitoring | `https://<mcp-host>:8448/mcp/system_monitoring` |

Verify with the bridge, which exits 3 if any write tool is exposed:

```bash
AAP_MCP_URL=https://<mcp-host>:8448/mcp/job_management AAP_TOKEN=... python3 triage_agent.py tools
```

## 3. Glean action pack (Mode A, and the bridge's `agent` mode)

A Glean admin does this once:

1. Admin Console > Platform > Actions (Tools) > Add > Import tools from MCP server.
2. Server URL: `https://<mcp-host>:8448/mcp/job_management`. Authentication: header `Authorization: Bearer <read-only AAP token>`, or per-user OAuth if you have configured AAP OAuth for MCP.
3. Enable only these tools for Agents: `jobs_retrieve`, `jobs_stdout_retrieve`, `jobs_job_events_list`, `jobs_job_host_summaries_list`, `jobs_list`, `job_templates_retrieve`, `workflow_jobs_retrieve`, `workflow_jobs_workflow_nodes_list`, `projects_list`. Leave approval required for any write tool.
4. Repeat for `/mcp/system_monitoring` with `status_retrieve` and `instance_groups_list`.
5. Restrict the action pack to the platform engineering and on-call groups.
6. Note each action pack's provider ID.

## 4. Import the Glean agent

```bash
python3 scripts/import_glean_agent.py --check           # validates spec.yaml, instructions, skill, read-only tools
export GLEAN_INSTANCE=acme GLEAN_API_TOKEN=...           # token allowed to create agents
export AAP_MCP_JOBS_PROVIDER_ID=... AAP_MCP_MONITORING_PROVIDER_ID=...
python3 scripts/import_glean_agent.py --import           # POST /rest/api/v1/agents/<id>/import
```

Then open the agent in Agent Builder, confirm the AAP tools appear under Capabilities, test with "triage job <id>", and publish. If the provider IDs were not set, Glean drops those tool entries, and you attach the tools in Agent Builder before publishing.

`.github/workflows/ci.yml` runs the tests and the spec check on every push. On `main`, it also imports the agent when the `GLEAN_INSTANCE` variable and the `GLEAN_API_TOKEN` secret are set.

## 5. Triage bridge on OpenShift

```bash
oc new-project aap-triage
podman build -t quay.io/your-org/aap-glean-triage:0.1.0 -f Containerfile . && podman push quay.io/your-org/aap-glean-triage:0.1.0
cp config/triage.env.example config/triage.env   # edit
oc create secret generic aap-glean-triage --from-env-file=config/triage.env
oc apply -f deploy/openshift/triage-bridge.yaml
```

Glean token scopes needed by the bridge: `search:query` for `search`, plus `chat` for `chat`, or `agents` for `agent`.

## 6. AAP failure webhook

```bash
ansible-galaxy collection install ansible.controller
CONTROLLER_HOST=https://aap.example.com CONTROLLER_OAUTH_TOKEN=<org-admin token> \
TRIAGE_WEBHOOK_TOKEN=<same value as in the secret> \
ansible-playbook deploy/aap/configure_failure_webhook.yml
```

This creates the "Glean triage - job failed" webhook notification template and attaches it to the Production organization's error notifications. The admin token is used only for this one-time setup.

## 7. Smoke test

1. Launch a template in Production that is designed to fail, for example one that pings an unreachable host.
2. `oc logs deploy/aap-glean-triage` should show `queued` and then the report headline.
3. Check Slack, Google Chat or the ServiceNow incident work notes.
