"""Collect failed-job context from AAP 2.6 through the AAP MCP server.

Only read tools are used. Tool names come from the AAP MCP server, which
generates them from the AAP OpenAPI operationIds (for example jobs_retrieve,
jobs_stdout_retrieve, jobs_job_events_list). When two services expose the same
operation the server prefixes the service (controller-jobs_retrieve), so
names are resolved by exact match first, then by suffix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .mcp_client import McpClient, McpError, McpToolError

# logical name -> candidate MCP tool names (first match wins)
READ_TOOLS: Dict[str, List[str]] = {
    "job": ["jobs_retrieve"],
    "stdout": ["jobs_stdout_retrieve"],
    "events": ["jobs_job_events_list"],
    "host_summaries": ["jobs_job_host_summaries_list"],
    "jobs_list": ["jobs_list"],
    "job_template": ["job_templates_retrieve"],
    "workflow_job": ["workflow_jobs_retrieve"],
    "workflow_nodes": ["workflow_jobs_workflow_nodes_list"],
    # system_monitoring toolset (optional second MCP endpoint)
    "platform_status": ["status_retrieve"],
    "instance_groups": ["instance_groups_list"],
}

# Never callable from this agent, even if the server exposes them.
WRITE_VERBS = re.compile(r"_(create|update|partial_update|destroy|launch|cancel|relaunch)(_|$)")

FAILED_EVENTS = {"runner_on_failed", "runner_on_unreachable", "runner_item_on_failed",
                 "runner_on_async_failed", "playbook_on_no_hosts_matched", "error"}

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED PRIVATE KEY]"),
    (re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|client[_-]?secret)(\"?\s*[:=]\s*\"?)[^\s\",}]+"), r"\1\2[REDACTED]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED AWS KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "[REDACTED GITHUB TOKEN]"),
    (re.compile(r"\$ANSIBLE_VAULT;[^\n]*\n(?:[0-9a-f]+\n?)+"), "[REDACTED VAULT BLOB]\n"),
]


def redact(text: str) -> str:
    if not text:
        return text
    for pat, repl in SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


@dataclass
class JobContext:
    job_id: int
    job: Dict[str, Any] = field(default_factory=dict)
    stdout_tail: str = ""
    failed_events: List[Dict[str, Any]] = field(default_factory=list)
    host_summaries: List[Dict[str, Any]] = field(default_factory=list)
    job_template: Dict[str, Any] = field(default_factory=dict)
    platform_status: Any = None
    recent_failures_same_template: int = 0
    warnings: List[str] = field(default_factory=list)
    tools_used: List[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        return str(self.job.get("status", "unknown"))

    @property
    def name(self) -> str:
        return str(self.job.get("name", f"job {self.job_id}"))

    def failed_hosts(self) -> List[str]:
        hosts = []
        for s in self.host_summaries:
            if s.get("failed") or s.get("failures") or s.get("dark"):
                hosts.append(str(s.get("host_name") or (s.get("summary_fields") or {}).get("host", {}).get("name") or s.get("host")))
        if not hosts:
            hosts = sorted({str(e.get("host_name")) for e in self.failed_events if e.get("host_name")})
        return hosts

    def evidence_text(self) -> str:
        """All text the classifier should look at, most specific first."""
        parts: List[str] = []
        expl = self.job.get("job_explanation") or ""
        if expl:
            parts.append(f"job_explanation: {expl}")
        rtb = self.job.get("result_traceback") or ""
        if rtb:
            parts.append(f"result_traceback: {rtb[-4000:]}")
        for ev in self.failed_events:
            parts.append(ev.get("stdout") or "")
            res = (ev.get("event_data") or {}).get("res") or {}
            if isinstance(res, dict):
                for k in ("msg", "stderr", "module_stderr", "module_stdout", "exception"):
                    if res.get(k):
                        parts.append(f"{k}: {str(res[k])[:2000]}")
        parts.append(self.stdout_tail)
        return redact("\n".join(p for p in parts if p))


def _items(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, dict):
        if isinstance(payload.get("results"), list):
            return payload["results"]
        return [payload]
    if isinstance(payload, list):
        return payload
    return []


class AapMcpCollector:
    """Resolve tool names once, then gather everything needed for triage."""

    def __init__(self, jobs_client: McpClient, monitoring_client: Optional[McpClient] = None,
                 stdout_tail_chars: int = 12000, max_events: int = 200):
        self.jobs = jobs_client
        self.monitoring = monitoring_client
        self.stdout_tail_chars = stdout_tail_chars
        self.max_events = max_events
        self._resolved: Dict[str, Optional[tuple]] = {}

    def _resolve(self, logical: str) -> Optional[tuple]:
        if logical in self._resolved:
            return self._resolved[logical]
        found = None
        for client in [c for c in (self.jobs, self.monitoring) if c is not None]:
            try:
                names = [t["name"] for t in client.list_tools()]
            except McpError:
                continue
            for cand in READ_TOOLS[logical]:
                exact = [n for n in names if n == cand]
                suffix = [n for n in names if n.endswith("-" + cand) or n.endswith("." + cand)]
                pick = (exact or sorted(suffix, key=lambda n: (not n.startswith("controller"), n)))
                if pick:
                    found = (client, pick[0])
                    break
            if found:
                break
        if found and WRITE_VERBS.search(found[1]):
            found = None  # defence in depth: never resolve a write tool
        self._resolved[logical] = found
        return found

    def _call(self, ctx: JobContext, logical: str, args: Dict[str, Any]) -> Any:
        target = self._resolve(logical)
        if not target:
            ctx.warnings.append(f"MCP tool for '{logical}' not exposed by the AAP MCP server; skipped")
            return None
        client, name = target
        try:
            out = client.call_tool(name, args)
            ctx.tools_used.append(name)
            return out
        except (McpToolError, McpError) as exc:
            ctx.warnings.append(f"{name} failed: {exc}")
            return None

    def collect(self, job_id: int) -> JobContext:
        ctx = JobContext(job_id=job_id)
        job = self._call(ctx, "job", {"id": job_id})
        if not isinstance(job, dict):
            raise McpError(f"Could not read job {job_id} through the AAP MCP server: {ctx.warnings}")
        ctx.job = job

        # AAP returns 406 for stdout unless the format is JSON (Red Hat known issue),
        # so ask for json first and fall back to txt.
        out = self._call(ctx, "stdout", {"id": job_id, "format": "json"})
        if out is None:
            out = self._call(ctx, "stdout", {"id": job_id, "format": "txt"})
        text = out.get("content", "") if isinstance(out, dict) else (out or "")
        ctx.stdout_tail = redact(str(text)[-self.stdout_tail_chars:])

        # Newest events first: failures cluster at the end of a run.
        evs = self._call(ctx, "events", {"id": job_id, "page_size": self.max_events, "order_by": "-counter"})
        ctx.failed_events = [e for e in _items(evs)
                             if e.get("failed") or e.get("event") in FAILED_EVENTS][:25]
        ctx.failed_events.reverse()

        hs = self._call(ctx, "host_summaries", {"id": job_id, "page_size": 200})
        ctx.host_summaries = _items(hs)

        jt_id = job.get("job_template") or job.get("unified_job_template")
        if jt_id:
            jt = self._call(ctx, "job_template", {"id": jt_id})
            if isinstance(jt, dict):
                ctx.job_template = {k: jt.get(k) for k in (
                    "id", "name", "description", "playbook", "scm_branch", "execution_environment",
                    "inventory", "project", "timeout", "forks", "become_enabled", "last_job_failed")}
            recent = self._call(ctx, "jobs_list", {
                "search": str(job.get("name", "")), "page_size": 20, "order_by": "-finished"})
            ctx.recent_failures_same_template = sum(
                1 for j in _items(recent)
                if j.get("status") in ("failed", "error") and j.get("id") != job_id
                and (j.get("job_template") == jt_id or j.get("unified_job_template") == jt_id))

        if self.monitoring is not None:
            ctx.platform_status = self._call(ctx, "platform_status", {})
        return ctx
