"""Glean clients used by the triage bridge.

Three retrieval modes, all permission-aware on the Glean side:

  search  Platform API  POST /api/search                 (scope search:query)
  chat    Client API    POST /rest/api/v1/chat           (scope chat)
  agent   Platform API  POST /api/agents/{agent_id}/runs (scope agents)

Agent mode runs the published "AAP Job Failure Triage" Glean agent, which
itself calls the AAP MCP server as a Glean action pack. Any tool approval the
run raises is auto-rejected unless the tool is on READ_ONLY_TOOL_ALLOWLIST,
which keeps the whole loop read-only even if someone attaches a write tool to
the agent later.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from . import http

READ_ONLY_TOOL_ALLOWLIST = {
    "jobs_retrieve", "jobs_stdout_retrieve", "jobs_job_events_list",
    "jobs_job_host_summaries_list", "jobs_list", "job_templates_retrieve",
    "job_templates_list", "workflow_jobs_retrieve", "workflow_jobs_workflow_nodes_list",
    "projects_list", "status_retrieve", "instance_groups_list", "hosts_retrieve", "hosts_list",
}


class GleanError(Exception):
    pass


class GleanAuthRequired(GleanError):
    """422: the agent has tools the caller must OAuth-authorize first."""

    def __init__(self, suggestions: List[Dict[str, Any]]):
        names = ", ".join(s.get("display_name") or s.get("server_id", "?") for s in suggestions)
        super().__init__(f"Glean agent tools need user authorization first: {names}")
        self.suggestions = suggestions


class GleanClient:
    def __init__(self, instance: str, token: str, act_as: Optional[str] = None,
                 timeout: float = 120.0, base_url: Optional[str] = None):
        self.base = (base_url or f"https://{instance}-be.glean.com").rstrip("/")
        self.token = token
        self.act_as = act_as
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if self.act_as:  # only for global tokens; user-scoped tokens ignore it
            h["X-Glean-ActAs"] = self.act_as
        return h

    def _post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            _, _, text = http.request("POST", self.base + path, self._headers(), body, self.timeout)
        except http.HttpError as exc:
            data = exc.json() or {}
            if exc.status == 422 and data.get("authentication_suggestions"):
                raise GleanAuthRequired(data["authentication_suggestions"]) from None
            raise GleanError(str(exc)) from None
        return json.loads(text) if text else {}

    def _get(self, path: str) -> Dict[str, Any]:
        try:
            _, _, text = http.request("GET", self.base + path, self._headers(), None, self.timeout)
        except http.HttpError as exc:
            raise GleanError(str(exc)) from None
        return json.loads(text) if text else {}

    # -- search ----------------------------------------------------------
    def search(self, query: str, page_size: int = 8,
               datasources: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        body: Dict[str, Any] = {"query": query, "page_size": page_size}
        if datasources:
            body["datasources"] = datasources
        res = self._post("/api/search", body)
        return [{
            "title": r.get("title"), "url": r.get("url"), "datasource": r.get("datasource"),
            "snippet": " ".join((r.get("snippets") or [])[:2])[:500],
            "updated_at": r.get("updated_at"),
        } for r in res.get("results", [])]

    # -- chat (Client API) -----------------------------------------------
    def chat(self, prompt: str) -> str:
        res = self._post("/rest/api/v1/chat", {
            "messages": [{"author": "USER", "fragments": [{"text": prompt}]}],
            "stream": False,
        })
        out: List[str] = []
        for m in res.get("messages", []):
            if m.get("author") == "GLEAN_AI" and m.get("messageType", "CONTENT") == "CONTENT":
                out.extend(f.get("text", "") for f in m.get("fragments", []) if f.get("text"))
        return "".join(out).strip()

    # -- agent (Platform API) --------------------------------------------
    @staticmethod
    def _messages_text(messages: List[Dict[str, Any]]) -> str:
        parts = []
        for m in messages or []:
            if m.get("role") == "GLEAN_AI":
                parts.extend(c.get("text", "") for c in m.get("content", []) if c.get("type") == "text")
        return "\n".join(p for p in parts if p).strip()

    def run_agent(self, agent_id: str, prompt: str, durable: bool = True,
                  poll_seconds: float = 5.0, max_wait: float = 1800.0,
                  input_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Run the Glean triage agent and return {"state", "text", "run_id", "rejected"}."""
        body: Dict[str, Any] = {"stream": False}
        if input_fields:
            body["input"] = input_fields
        else:
            body["messages"] = [{"role": "USER", "content": [{"type": "text", "text": prompt}]}]
        if not durable:
            res = self._post(f"/api/agents/{agent_id}/runs", body)
            return {"state": "SUCCEEDED", "text": self._messages_text(res.get("messages", [])),
                    "run_id": None, "rejected": []}

        body["execution_mode"] = "DURABLE"
        run = self._post(f"/api/agents/{agent_id}/runs", body).get("run", {})
        run_id = run.get("run_id")
        rejected: List[str] = []
        deadline = time.time() + max_wait
        while True:
            state = run.get("state")
            if state == "REQUIRES_INPUT":
                decisions = []
                for p in run.get("pending_interactions", []):
                    tool = (p.get("display_name") or p.get("tool_id") or "").split("/")[-1]
                    ok = tool in READ_ONLY_TOOL_ALLOWLIST or any(tool.endswith("-" + t) for t in READ_ONLY_TOOL_ALLOWLIST)
                    if not ok:
                        rejected.append(tool)
                    decisions.append({"interaction_id": p["interaction_id"],
                                      "decision": "APPROVE" if ok else "REJECT"})
                if decisions:
                    self._post(f"/api/agents/{agent_id}/responses", {"run_id": run_id, "responses": decisions})
            elif state in ("SUCCEEDED", "FAILED", "CANCELLED", "EXPIRED"):
                text = ""
                out = run.get("output") or {}
                if isinstance(out, dict):
                    text = self._messages_text(out.get("messages", [])) or str(out.get("text", ""))
                if state != "SUCCEEDED" and run.get("error"):
                    text = text or f"{run['error'].get('code')}: {run['error'].get('message')}"
                return {"state": state, "text": text, "run_id": run_id, "rejected": rejected}
            if time.time() > deadline:
                return {"state": "TIMEOUT", "text": "", "run_id": run_id, "rejected": rejected}
            time.sleep(poll_seconds)
            run = self._get(f"/api/agents/{agent_id}/runs/{run_id}").get("run", {})
