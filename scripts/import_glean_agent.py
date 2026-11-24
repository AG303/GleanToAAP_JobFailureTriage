#!/usr/bin/env python3
"""Validate, zip and (optionally) import the Glean agent spec.

  python3 scripts/import_glean_agent.py --check            # validate only
  python3 scripts/import_glean_agent.py --zip out.zip       # build the bundle
  GLEAN_INSTANCE=acme GLEAN_API_TOKEN=... \\
  AAP_MCP_JOBS_PROVIDER_ID=... AAP_MCP_MONITORING_PROVIDER_ID=... \\
      python3 scripts/import_glean_agent.py --import

The import calls POST /rest/api/v1/agents/{agent_id}/import (multipart, field
"bundle"). Provider ID placeholders are substituted from the environment at
packaging time so the committed spec stays tenant-neutral.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import uuid
import urllib.request
import zipfile
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "glean_agent" / "aap-job-failure-triage"
PLACEHOLDERS = {
    "REPLACE_WITH_AAP_MCP_JOB_MANAGEMENT_PROVIDER_ID": "AAP_MCP_JOBS_PROVIDER_ID",
    "REPLACE_WITH_AAP_MCP_SYSTEM_MONITORING_PROVIDER_ID": "AAP_MCP_MONITORING_PROVIDER_ID",
    "REPLACE_WITH_AAP_MCP_INVENTORY_PROVIDER_ID": "AAP_MCP_INVENTORY_PROVIDER_ID",
}


def validate() -> list:
    errs = []
    spec = (AGENT_DIR / "spec.yaml").read_text()
    instr = (AGENT_DIR / "instructions.md").read_text()
    m = re.search(r"^id:\s*([0-9a-f]+)\s*$", spec, re.M)
    if not m or len(m.group(1)) != 32:
        errs.append("spec.yaml id must be a 32-character lowercase hex string")
    name = re.search(r"^name:\s*(.+)$", spec, re.M)
    if not name or len(name.group(1).strip()) > 100:
        errs.append("spec.yaml name is required and must be at most 100 characters")
    if len(instr) > 32000:
        errs.append(f"instructions.md is {len(instr)} characters; the limit is 32,000")
    for line in re.findall(r"^\s*-\s*(skills/[^\s]+)", spec, re.M):
        if not (AGENT_DIR / line / "SKILL.md").exists():
            errs.append(f"skill {line} has no SKILL.md")
    for sk in AGENT_DIR.glob("skills/*/SKILL.md"):
        if not sk.read_text().startswith("---\nname:"):
            errs.append(f"{sk} needs name/description frontmatter")
    for cmd in re.findall(r"`(jobs_[a-z_]+|job_templates_[a-z_]+|status_retrieve|instance_groups_list)`", instr):
        if f"name: {cmd}" not in spec:
            errs.append(f"instructions use tool {cmd} which is not selected in spec.yaml")
    if re.search(r"name:\s*\S*(launch|cancel|relaunch|create|update|destroy)", spec):
        errs.append("spec.yaml selects a write tool; this agent must stay read-only")
    return errs


def build_zip(substitute: bool) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(AGENT_DIR.rglob("*")):
            if p.is_file():
                data = p.read_text()
                if substitute and p.name == "spec.yaml":
                    for ph, env in PLACEHOLDERS.items():
                        if os.environ.get(env):
                            data = data.replace(ph, os.environ[env])
                    if "REPLACE_WITH_" in data:
                        print("warning: unresolved toolProviderId placeholders; Glean drops those providers. "
                              "Attach the MCP tools in Agent Builder > Capabilities after import.", file=sys.stderr)
                z.writestr(f"{AGENT_DIR.name}/{p.relative_to(AGENT_DIR)}", data)
    return buf.getvalue()


def import_agent(bundle: bytes) -> dict:
    inst = os.environ["GLEAN_INSTANCE"]
    token = os.environ["GLEAN_API_TOKEN"]
    agent_id = re.search(r"^id:\s*(\S+)", (AGENT_DIR / "spec.yaml").read_text(), re.M).group(1)
    base = os.environ.get("GLEAN_BASE_URL") or f"https://{inst}-be.glean.com"
    boundary = uuid.uuid4().hex
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"bundle\"; filename=\"agent.zip\"\r\n"
        "Content-Type: application/zip\r\n\r\n".encode() + bundle + b"\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"versionSource\"\r\n\r\nGIT\r\n".encode(),
    ]
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"gitCommitSha\"\r\n\r\n{sha}\r\n".encode())
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{base}/rest/api/v1/agents/{agent_id}/import", body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--zip")
    ap.add_argument("--import", dest="do_import", action="store_true")
    a = ap.parse_args()
    errs = validate()
    for e in errs:
        print(f"error: {e}", file=sys.stderr)
    if errs:
        return 1
    print("agent spec OK")
    if a.zip:
        Path(a.zip).write_bytes(build_zip(substitute=True))
        print(f"wrote {a.zip}")
    if a.do_import:
        print(json.dumps(import_agent(build_zip(substitute=True)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
