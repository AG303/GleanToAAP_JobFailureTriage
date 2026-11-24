"""Optional outbound notifications: Slack / Google Chat webhooks, ServiceNow work note.

These are the only writes the bridge performs, and none of them touch AAP.
Each is off unless its environment variable is set.
"""

from __future__ import annotations

import base64
from typing import Optional

from . import http
from .report import TriageReport


def post_slack(webhook: str, report: TriageReport) -> None:
    http.request("POST", webhook, {}, {"text": report.to_chat_text()}, 20)


def post_google_chat(webhook: str, report: TriageReport) -> None:
    http.request("POST", webhook, {}, {"text": report.to_chat_text()}, 20)


def servicenow_work_note(instance_url: str, user: str, password: str, report: TriageReport,
                         incident_number: Optional[str] = None) -> str:
    """Add a work note to an existing incident (found by number or by the job URL in
    the short description). Returns the sys_id updated, or '' if none matched."""
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    hdrs = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
    base = instance_url.rstrip("/") + "/api/now/table/incident"
    if incident_number:
        q = f"number={incident_number}"
    else:
        q = f"active=true^short_descriptionLIKEAAP job {report.ctx.job_id}"
    import json
    import urllib.parse
    _, _, text = http.request("GET", f"{base}?sysparm_limit=1&sysparm_fields=sys_id&sysparm_query={urllib.parse.quote(q)}", hdrs, None, 30)
    rows = json.loads(text).get("result", [])
    if not rows:
        return ""
    sys_id = rows[0]["sys_id"]
    note = report.to_markdown()[:30000]
    http.request("PATCH", f"{base}/{sys_id}", hdrs, {"work_notes": note}, 30)
    return sys_id
