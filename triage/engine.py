"""Configuration and the end-to-end triage pipeline.

  AAP job failed
    -> AAP MCP server (read-only tools)   : job, stdout tail, failed events, host summaries
    -> deterministic classifier            : category, evidence, runbook
    -> Glean (search | chat | agent)        : runbooks, past incidents, owners, summary
    -> report (Markdown + JSON)             : file, Slack/Google Chat, ServiceNow work note
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

from .aap_mcp import AapMcpCollector, redact
from .classifier import classify
from .glean_client import GleanAuthRequired, GleanClient, GleanError
from .mcp_client import McpClient
from .report import TriageReport


def _bool(v: Optional[str], default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    aap_mcp_url: str                     # https://<mcp-route>/mcp/job_management
    aap_token: str                       # read-only AAP PAT
    aap_url: str = ""                    # AAP gateway URL for job links
    aap_mcp_monitoring_url: str = ""     # optional .../mcp/system_monitoring
    verify_tls: bool = True
    ca_file: Optional[str] = None
    environment: str = "Production"
    glean_instance: str = ""
    glean_base_url: str = ""
    glean_token: str = ""
    glean_mode: str = "search"           # search | chat | agent | off
    glean_agent_id: str = ""
    glean_datasources: List[str] = field(default_factory=list)
    glean_act_as: str = ""
    glean_poll_seconds: float = 5.0
    slack_webhook: str = ""
    gchat_webhook: str = ""
    snow_instance: str = ""
    snow_user: str = ""
    snow_password: str = ""
    report_dir: str = "reports"

    @classmethod
    def from_env(cls) -> "Config":
        e = os.environ.get
        missing = [k for k in ("AAP_MCP_URL", "AAP_TOKEN") if not e(k)]
        if missing:
            raise SystemExit(f"Missing required environment variables: {', '.join(missing)}")
        return cls(
            aap_mcp_url=e("AAP_MCP_URL", ""), aap_token=e("AAP_TOKEN", ""),
            aap_url=e("AAP_URL", ""), aap_mcp_monitoring_url=e("AAP_MCP_MONITORING_URL", ""),
            verify_tls=_bool(e("AAP_VERIFY_TLS"), True), ca_file=e("AAP_CA_FILE") or None,
            environment=e("TRIAGE_ENVIRONMENT", "Production"),
            glean_instance=e("GLEAN_INSTANCE", ""), glean_base_url=e("GLEAN_BASE_URL", ""),
            glean_token=e("GLEAN_API_TOKEN", ""),
            glean_mode=e("GLEAN_MODE", "search" if e("GLEAN_API_TOKEN") else "off"),
            glean_agent_id=e("GLEAN_AGENT_ID", ""),
            glean_datasources=[d for d in e("GLEAN_DATASOURCES", "").split(",") if d],
            glean_act_as=e("GLEAN_ACT_AS", ""),
            glean_poll_seconds=float(e("GLEAN_POLL_SECONDS", "5")),
            slack_webhook=e("SLACK_WEBHOOK_URL", ""), gchat_webhook=e("GCHAT_WEBHOOK_URL", ""),
            snow_instance=e("SNOW_INSTANCE_URL", ""), snow_user=e("SNOW_USER", ""),
            snow_password=e("SNOW_PASSWORD", ""), report_dir=e("TRIAGE_REPORT_DIR", "reports"),
        )

    def aap_ui_url(self) -> str:
        if self.aap_url:
            return self.aap_url
        # derive https://host from the MCP URL as a best effort
        from urllib.parse import urlparse
        u = urlparse(self.aap_mcp_url)
        return f"{u.scheme}://{u.hostname}"


def build_glean_prompt(report: TriageReport) -> str:
    c = report.cls
    ctx = report.ctx
    ev = "\n".join(c.evidence[:6])
    return redact(
        f"An Ansible Automation Platform job failed in {report.environment}. Triage it.\n"
        f"Job {ctx.job_id} '{ctx.name}' status={ctx.status}. Template: {ctx.job_template.get('name')}, "
        f"playbook {ctx.job_template.get('playbook')}, project revision {ctx.job.get('scm_revision')}.\n"
        f"Failed hosts: {', '.join(ctx.failed_hosts()[:10]) or 'n/a'}. "
        f"Prior failures of this template in its last 20 runs: {ctx.recent_failures_same_template}.\n"
        f"Deterministic classification: {c.category} ({c.title}), confidence {c.confidence}.\n"
        f"Evidence:\n{ev}\n\n"
        "Using company knowledge (runbooks, past incidents, change records, ownership docs), return: "
        "1) most likely root cause in two sentences, 2) the owning team, 3) up to five concrete next steps, "
        "4) links to the most relevant runbooks or past incidents, 5) whether a retry is safe. "
        "Do not propose or perform any write action in AAP."
    )


def build_glean_query(report: TriageReport) -> str:
    rule = report.cls.rule
    base = rule.glean_terms if rule else "ansible job failed"
    tmpl = report.ctx.job_template.get("name") or report.ctx.name
    return f"{base} {tmpl}"[:300]


def triage_job(cfg: Config, job_id: int, glean: Optional[GleanClient] = None) -> TriageReport:
    jobs = McpClient(cfg.aap_mcp_url, cfg.aap_token, cfg.verify_tls, cfg.ca_file)
    mon = (McpClient(cfg.aap_mcp_monitoring_url, cfg.aap_token, cfg.verify_tls, cfg.ca_file)
           if cfg.aap_mcp_monitoring_url else None)
    ctx = AapMcpCollector(jobs, mon).collect(job_id)
    cls = classify(ctx.evidence_text())
    report = TriageReport(ctx=ctx, cls=cls, aap_url=cfg.aap_ui_url(),
                          environment=cfg.environment, glean_mode=cfg.glean_mode)

    if cfg.glean_mode != "off" and cfg.glean_token:
        glean = glean or GleanClient(cfg.glean_instance, cfg.glean_token, cfg.glean_act_as or None,
                                     base_url=cfg.glean_base_url or None)
        try:
            report.knowledge = glean.search(build_glean_query(report), 6, cfg.glean_datasources or None)
            if cfg.glean_mode == "chat":
                report.glean_summary = glean.chat(build_glean_prompt(report))
            elif cfg.glean_mode == "agent":
                if not cfg.glean_agent_id:
                    raise GleanError("GLEAN_MODE=agent requires GLEAN_AGENT_ID")
                res = glean.run_agent(cfg.glean_agent_id, build_glean_prompt(report),
                                      poll_seconds=cfg.glean_poll_seconds)
                report.glean_summary = res["text"] or f"Glean agent run ended in state {res['state']}"
                report.glean_run_id = res["run_id"]
                report.glean_rejected_tools = res["rejected"]
        except GleanAuthRequired as exc:
            ctx.warnings.append(str(exc))
        except GleanError as exc:
            ctx.warnings.append(f"Glean call failed: {exc}")
    return report
