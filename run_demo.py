#!/usr/bin/env python3
"""Offline demo: start the mock AAP MCP server and mock Glean, triage the sample jobs,
write reports to examples/. No credentials needed.

  python3 run_demo.py [--mode search|chat|agent]
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mocks  # noqa: E402
from triage.engine import Config, triage_job  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--mode", default="search", choices=["search", "chat", "agent", "off"])
ap.add_argument("--out", default=str(ROOT / "examples"))
a = ap.parse_args()

mcp = mocks.start(mocks.make_mcp_handler(mocks.McpState(sse=True)))
mon = mocks.start(mocks.make_mcp_handler(mocks.McpState(toolset="system_monitoring")))
gl = mocks.start(mocks.make_glean_handler(mocks.GleanState()))
cfg = Config(aap_mcp_url=mocks.url(mcp, "/mcp/job_management"), aap_token=mocks.TOKEN,
             aap_mcp_monitoring_url=mocks.url(mon, "/mcp/system_monitoring"),
             aap_url="https://aap.apps.ocp.example.com", glean_base_url=mocks.url(gl),
             glean_token=mocks.GLEAN_TOKEN, glean_mode=a.mode,
             glean_agent_id="83e43d91ae1f4388af4a3042e2e7e549", glean_poll_seconds=0.05)
out = Path(a.out)
out.mkdir(exist_ok=True)
agent_cfg = Config(**{**cfg.__dict__, "glean_mode": "agent"})
for jid in sorted(mocks.SCENARIOS):
    # job 101 shows the full Glean agent run (with a rejected write-tool approval)
    r = triage_job(agent_cfg if jid == 101 else cfg, jid)
    (out / f"sample-report-job-{jid}.md").write_text(r.to_markdown())
    if jid == 101:
        (out / f"sample-report-job-{jid}.json").write_text(r.to_json())
    print(r.headline())
for s in (mcp, mon, gl):
    s.shutdown()
