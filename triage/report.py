"""Triage report model and Markdown / JSON renderers."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .aap_mcp import JobContext
from .classifier import Classification


@dataclass
class TriageReport:
    ctx: JobContext
    cls: Classification
    aap_url: str
    environment: str
    knowledge: List[Dict[str, Any]] = field(default_factory=list)
    glean_summary: str = ""
    glean_mode: str = "search"
    glean_run_id: Optional[str] = None
    glean_rejected_tools: List[str] = field(default_factory=list)
    generated_at: str = field(default_factory=lambda: dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))

    @property
    def job_url(self) -> str:
        return f"{self.aap_url.rstrip('/')}/execution/jobs/playbook/{self.ctx.job_id}/output"

    @property
    def priority(self) -> str:
        sev = self.cls.rule.severity if self.cls.rule else "medium"
        prod = self.environment.lower().startswith("prod")
        if sev == "high" and prod:
            return "P2"
        if sev == "high" or (prod and self.ctx.recent_failures_same_template >= 2):
            return "P3"
        return "P4"

    def headline(self) -> str:
        return (f"[{self.priority}] AAP job {self.ctx.job_id} '{self.ctx.name}' {self.ctx.status}: "
                f"{self.cls.title} ({self.cls.confidence} confidence)")

    def to_dict(self) -> Dict[str, Any]:
        r = self.cls.rule
        return {
            "generated_at": self.generated_at,
            "environment": self.environment,
            "priority": self.priority,
            "job": {
                "id": self.ctx.job_id, "name": self.ctx.name, "status": self.ctx.status,
                "url": self.job_url, "started": self.ctx.job.get("started"),
                "finished": self.ctx.job.get("finished"), "elapsed": self.ctx.job.get("elapsed"),
                "launch_type": self.ctx.job.get("launch_type"),
                "scm_revision": self.ctx.job.get("scm_revision"),
                "execution_node": self.ctx.job.get("execution_node"),
                "job_explanation": self.ctx.job.get("job_explanation"),
                "job_template": self.ctx.job_template,
            },
            "failed_hosts": self.ctx.failed_hosts(),
            "recent_failures_same_template": self.ctx.recent_failures_same_template,
            "classification": {
                "category": self.cls.category, "title": self.cls.title,
                "confidence": self.cls.confidence, "score": self.cls.score,
                "severity": r.severity if r else None, "owner": r.owner if r else None,
                "likely_cause": r.likely_cause if r else None,
                "remediation": list(r.remediation) if r else [],
                "transient": r.transient if r else False,
                "secondary": self.cls.secondary, "evidence": self.cls.evidence,
            },
            "glean": {
                "mode": self.glean_mode, "run_id": self.glean_run_id,
                "summary": self.glean_summary, "knowledge": self.knowledge,
                "rejected_tools": self.glean_rejected_tools,
            },
            "aap_mcp": {"tools_used": self.ctx.tools_used, "warnings": self.ctx.warnings},
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, default=str)

    def to_markdown(self) -> str:
        d = self.to_dict()
        c = d["classification"]
        j = d["job"]
        L: List[str] = [f"# {self.headline()}", ""]
        L += [
            "| Field | Value |", "|---|---|",
            f"| Environment | {self.environment} |",
            f"| Job | [{j['id']} {j['name']}]({j['url']}) |",
            f"| Status | {j['status']} |",
            f"| Started / finished | {j['started']} / {j['finished']} |",
            f"| Launch type | {j['launch_type']} |",
            f"| Project revision | {j['scm_revision']} |",
            f"| Execution node | {j['execution_node']} |",
            f"| Failed hosts | {', '.join(d['failed_hosts']) or 'n/a'} |",
            f"| Prior failures (same template, last 20 runs) | {d['recent_failures_same_template']} |",
            "",
            "## Classification", "",
            f"- Category: `{c['category']}` ({c['title']})",
            f"- Confidence: {c['confidence']} (score {c['score']})",
            f"- Likely owner: {c['owner'] or 'unknown'}",
            f"- Likely cause: {c['likely_cause'] or 'No known pattern matched; review evidence.'}",
            f"- Safe-to-retry candidate: {'yes, after the cause is cleared' if c['transient'] else 'no'}",
        ]
        if c["secondary"]:
            L.append(f"- Other signals: {', '.join(c['secondary'])}")
        L += ["", "## Evidence", "", "```"] + (c["evidence"] or ["(no evidence lines captured)"]) + ["```", ""]
        L += ["## First response", ""] + [f"{i}. {s}" for i, s in enumerate(c["remediation"] or
                                         ["Open the job output and review the first failed task."], 1)]
        if self.glean_summary:
            L += ["", f"## Glean analysis ({self.glean_mode})", "", self.glean_summary]
        if self.knowledge:
            L += ["", "## Related knowledge from Glean", ""]
            for k in self.knowledge:
                snippet = f" - {k['snippet']}" if k.get("snippet") else ""
                L.append(f"- [{k.get('title')}]({k.get('url')}) ({k.get('datasource')}){snippet}")
        if self.glean_rejected_tools:
            L += ["", f"Write tools requested by the Glean agent and rejected by policy: {', '.join(self.glean_rejected_tools)}"]
        L += ["", "## Provenance", "",
              f"- AAP MCP tools used (read-only): {', '.join(self.ctx.tools_used) or 'none'}"]
        for w in self.ctx.warnings:
            L.append(f"- Warning: {w}")
        L += [f"- Generated: {self.generated_at}", ""]
        return "\n".join(L)

    def to_chat_text(self) -> str:
        c = self.to_dict()["classification"]
        first = (c["remediation"] or ["Review job output"])[0]
        hosts = ", ".join(self.ctx.failed_hosts()[:5]) or "n/a"
        return (f"{self.headline()}\nHosts: {hosts}\nLikely owner: {c['owner']}\n"
                f"Next step: {first}\n{self.job_url}")
