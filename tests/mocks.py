"""In-process mock AAP MCP server (Streamable HTTP) and mock Glean API for tests and demos."""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

TOKEN = "aap-readonly-test-token"
GLEAN_TOKEN = "glean-test-token"

# job_id -> (job, stdout, events)
SCENARIOS: Dict[int, Dict[str, Any]] = {
    101: {"name": "Prod - Patch RHEL9", "status": "failed", "explanation": "",
          "stdout": "PLAY [patch] ***\nTASK [Gathering Facts] ***\n"
                    "fatal: [web03.prod.example.com]: UNREACHABLE! => {\"changed\": false, \"msg\": "
                    "\"Failed to connect to the host via ssh: ssh: connect to host web03.prod.example.com port 22: "
                    "Connection timed out\", \"unreachable\": true}\nPLAY RECAP ***\n",
          "events": [{"event": "runner_on_unreachable", "host_name": "web03.prod.example.com", "failed": True,
                      "stdout": "fatal: [web03.prod.example.com]: UNREACHABLE! => Failed to connect to the host via ssh",
                      "event_data": {"res": {"msg": "Failed to connect to the host via ssh: Connection timed out"}}}],
          "hosts": [{"host_name": "web03.prod.example.com", "failures": 0, "dark": 1, "failed": True},
                    {"host_name": "web01.prod.example.com", "failures": 0, "dark": 0, "failed": False}]},
    102: {"name": "Prod - Deploy App", "status": "failed", "explanation": "",
          "stdout": "TASK [app : render config] ***\nfatal: [app01]: FAILED! => {\"msg\": \"The task includes an option "
                    "with an undefined variable. The error was: 'db_password' is undefined. 'db_password' is undefined\"}\n"
                    "password=SuperSecret123 should be redacted\n",
          "events": [{"event": "runner_on_failed", "host_name": "app01", "failed": True,
                      "stdout": "fatal: [app01]: FAILED! => 'db_password' is undefined",
                      "event_data": {"res": {"msg": "AnsibleUndefinedVariable: 'db_password' is undefined"}}}],
          "hosts": [{"host_name": "app01", "failures": 1, "dark": 0, "failed": True}]},
    103: {"name": "Prod - Network Backup", "status": "error",
          "explanation": "Job terminated due to error",
          "stdout": "",
          "traceback": "Receptor detail:\nError creating pod: container failed to start, ImagePullBackOff: "
                       "Failed to pull image \"pah.example.com/ee-network:2.6\": manifest unknown",
          "events": [], "hosts": []},
    104: {"name": "Prod - Harden Linux", "status": "failed", "explanation": "",
          "stdout": "fatal: [db02]: FAILED! => {\"msg\": \"Missing sudo password\"}\n",
          "events": [{"event": "runner_on_failed", "host_name": "db02", "failed": True,
                      "stdout": "fatal: [db02]: FAILED! => Missing sudo password",
                      "event_data": {"res": {"msg": "Missing sudo password"}}}],
          "hosts": [{"host_name": "db02", "failures": 1, "dark": 0, "failed": True}]},
    105: {"name": "Prod - Something odd", "status": "failed", "explanation": "",
          "stdout": "TASK [custom] ***\nweird unrecognised output\n", "events": [], "hosts": []},
}

READ_TOOLS = ["jobs_retrieve", "jobs_stdout_retrieve", "jobs_job_events_list", "jobs_job_host_summaries_list",
              "jobs_list", "job_templates_retrieve", "job_templates_list", "projects_list"]
WRITE_TOOLS = ["job_templates_launch_create", "jobs_cancel_create", "jobs_relaunch_create"]
MON_TOOLS = ["status_retrieve", "instance_groups_list", "gateway-activitystream_list"]


def _job(jid: int) -> Dict[str, Any]:
    s = SCENARIOS[jid]
    return {"id": jid, "name": s["name"], "status": s["status"], "job_template": 900 + jid,
            "job_explanation": s["explanation"], "result_traceback": s.get("traceback", ""),
            "started": "2026-11-24T14:00:00Z", "finished": "2026-11-24T14:03:12Z", "elapsed": 192.4,
            "launch_type": "scheduled", "scm_revision": "a1b2c3d", "execution_node": "aap-ee-prod-1"}


class McpState:
    def __init__(self, sse: bool = False, allow_write: bool = False, toolset: str = "job_management"):
        self.sse = sse
        self.allow_write = allow_write
        self.toolset = toolset
        self.sessions: set = set()
        self.calls: List[Dict[str, Any]] = []

    def tools(self) -> List[str]:
        if self.toolset == "system_monitoring":
            return MON_TOOLS
        return READ_TOOLS + (WRITE_TOOLS if self.allow_write else [])


def _tool_result(payload: Any, is_error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload) if not isinstance(payload, str) else payload}],
            "isError": is_error}


def mcp_dispatch(state: McpState, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    state.calls.append({"name": name, "arguments": args})
    if name not in state.tools():
        return _tool_result(f"Unknown tool {name}", True)
    if name in WRITE_TOOLS:
        return _tool_result("write operations disabled", True)
    jid = args.get("id")
    if name == "jobs_retrieve":
        return _tool_result(_job(jid)) if jid in SCENARIOS else _tool_result({"detail": "Not found."}, True)
    if name == "jobs_stdout_retrieve":
        if args.get("format") != "json":
            return _tool_result("HTTP 406 Not Acceptable", True)
        return _tool_result({"range": {"start": 0, "end": 10}, "content": SCENARIOS[jid]["stdout"]})
    if name == "jobs_job_events_list":
        evs = list(reversed(SCENARIOS[jid]["events"])) if args.get("order_by") == "-counter" else SCENARIOS[jid]["events"]
        return _tool_result({"count": len(evs), "results": evs})
    if name == "jobs_job_host_summaries_list":
        return _tool_result({"count": len(SCENARIOS[jid]["hosts"]), "results": SCENARIOS[jid]["hosts"]})
    if name == "job_templates_retrieve":
        return _tool_result({"id": jid, "name": SCENARIOS.get(jid - 900, {}).get("name", "JT"),
                             "playbook": "site.yml", "timeout": 3600, "forks": 25})
    if name == "jobs_list":
        res = [_job(j) for j in SCENARIOS]
        res.append({**_job(101), "id": 99, "status": "failed"})
        return _tool_result({"count": len(res), "results": res})
    if name == "status_retrieve":
        return _tool_result({"services": {"controller": "good", "eda": "good", "hub": "good"}})
    return _tool_result({"count": 0, "results": []})


def make_mcp_handler(state: McpState):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self.send_response(401)
                self.end_headers()
                return
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            method = msg.get("method")
            sid = self.headers.get("Mcp-Session-Id")
            headers = {}
            if method == "initialize":
                sid = uuid.uuid4().hex
                state.sessions.add(sid)
                headers["Mcp-Session-Id"] = sid
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "aap-mcp-server (mock)", "version": "2.6"}}
            elif sid not in state.sessions:
                self.send_response(404)
                self.end_headers()
                return
            elif method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            elif method == "tools/list":
                result = {"tools": [{"name": n, "description": n, "inputSchema": {"type": "object"}}
                                    for n in state.tools()]}
            elif method == "tools/call":
                p = msg.get("params", {})
                result = mcp_dispatch(state, p.get("name"), p.get("arguments", {}))
            else:
                resp = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": "not found"}}
                return self._write(resp, headers)
            self._write({"jsonrpc": "2.0", "id": msg.get("id"), "result": result}, headers)

        def _write(self, resp, headers):
            if state.sse:
                body = (": keepalive\n\nevent: message\ndata: " + json.dumps(resp) + "\n\n").encode()
                ctype = "text/event-stream"
            else:
                body = json.dumps(resp).encode()
                ctype = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return H


KNOWLEDGE = {
    "unreachable": [
        ("https://confluence.example.com/runbooks/ssh-unreachable", "Runbook: SSH unreachable hosts", "confluence",
         "Check bastion and firewall change calendar first."),
        ("https://example.service-now.com/INC0012345", "INC0012345 web03 unreachable after FW change", "servicenow",
         "Resolved by reverting rule FW-2231.")],
    "undefined": [
        ("https://github.example.com/apps/deploy-app/pull/412", "PR 412: move db_password to Vault lookup", "github",
         "Renamed db_password to app_db_password in group_vars."),
        ("https://confluence.example.com/runbooks/ansible-undefined-vars", "Runbook: undefined variables in AAP jobs", "confluence",
         "Diff scm_revision against last good run.")],
    "image pull": [
        ("https://confluence.example.com/platform/ee-registry", "Execution environment registry and pull secrets", "confluence",
         "EE tags are promoted from dev to prod hub nightly."),
        ("https://example.service-now.com/CHG0034567", "CHG0034567 Private Automation Hub upgrade", "servicenow",
         "Hub upgraded 2026-11-24 13:30 CST; repositories re-synced.")],
    "sudo": [
        ("https://confluence.example.com/security/sudoers-standard", "Linux sudoers standard for automation accounts", "confluence",
         "svc_ansible requires NOPASSWD for the hardening role.")],
    "default": [
        ("https://confluence.example.com/runbooks/aap-job-failures", "Runbook: AAP job failure first response", "confluence",
         "Open the first failed task and reproduce in non-prod with -vvv.")],
}


class GleanState:
    def __init__(self):
        self.requests: List[Dict[str, Any]] = []
        self.runs: Dict[str, Dict[str, Any]] = {}
        self.decisions: List[Dict[str, Any]] = []
        self.require_auth = False


def make_glean_handler(st: GleanState):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, obj, ctype="application/json"):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _auth(self):
            if self.headers.get("Authorization") != f"Bearer {GLEAN_TOKEN}":
                self._json(401, {"error": "unauthorized"})
                return False
            return True

        def do_GET(self):
            if not self._auth():
                return
            parts = self.path.strip("/").split("/")
            if len(parts) == 5 and parts[:2] == ["api", "agents"] and parts[3] == "runs":
                run = st.runs[parts[4]]
                if run["state"] == "RUNNING":
                    run["state"] = "REQUIRES_INPUT"
                    run["pending_interactions"] = [
                        {"interaction_id": "i-read", "type": "TOOL_APPROVAL", "display_name": "jobs_stdout_retrieve",
                         "description": "read stdout", "arguments": {"id": 101}},
                        {"interaction_id": "i-write", "type": "TOOL_APPROVAL", "display_name": "jobs_relaunch_create",
                         "description": "relaunch", "arguments": {"id": 101}}]
                return self._json(200, {"run": run, "request_id": "r"})
            self._json(404, {})

        def do_POST(self):
            if not self._auth():
                return
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            st.requests.append({"path": self.path, "body": body})
            if self.path == "/api/search":
                q = body.get("query", "").lower()
                docs = KNOWLEDGE["default"]
                for key, val in KNOWLEDGE.items():
                    if key != "default" and key in q:
                        docs = val
                        break
                return self._json(200, {"results": [
                    {"url": u, "title": t, "datasource": d, "snippets": [sn]} for u, t, d, sn in docs],
                    "has_more": False, "next_cursor": None, "request_id": "s1", "warnings": []})
            if self.path == "/rest/api/v1/chat":
                return self._json(200, {"messages": [{"author": "GLEAN_AI", "messageType": "CONTENT",
                                                      "fragments": [{"text": "Root cause: firewall change FW-2231 blocked SSH. Owner: Network team."}]}]})
            parts = self.path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "agents"] and parts[3] == "runs":
                if st.require_auth:
                    return self._json(422, {"title": "auth required", "authentication_suggestions": [
                        {"server_id": "aap-mcp-jobs", "display_name": "AAP MCP job_management"}]},
                        "application/problem+json")
                if body.get("execution_mode") == "DURABLE":
                    rid = uuid.uuid4().hex
                    run = {"run_id": rid, "agent_id": parts[2], "state": "RUNNING", "created_at": "x", "updated_at": "x",
                           "pending_interactions": []}
                    st.runs[rid] = run
                    return self._json(201, {"run": run, "request_id": "r"})
                return self._json(200, {"run": {"agent_id": parts[2], "status": "success"}, "request_id": "r",
                                        "messages": [{"role": "GLEAN_AI", "content": [{"type": "text", "text": "Sync agent answer."}]}]})
            if len(parts) == 4 and parts[:2] == ["api", "agents"] and parts[3] == "responses":
                st.decisions.extend(body["responses"])
                run = st.runs[body["run_id"]]
                run["state"] = "SUCCEEDED"
                run["pending_interactions"] = []
                run["output"] = {"messages": [{"role": "GLEAN_AI", "content": [{"type": "text", "text":
                                 "Root cause: SSH blocked by firewall change FW-2231 (see INC0012345). Owner: Network. Retry after revert is safe."}]}]}
                return self._json(200, {"run": run, "request_id": "r"})
            self._json(404, {"error": "no route " + self.path})

    return H


def start(handler) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def url(srv: ThreadingHTTPServer, path: str = "") -> str:
    return f"http://127.0.0.1:{srv.server_address[1]}{path}"
