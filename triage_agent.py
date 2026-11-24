#!/usr/bin/env python3
"""AAP 2.6 job failure triage agent (AAP MCP server + Glean).

Commands
  tools                 List tools exposed by the AAP MCP server and flag any write tools.
  triage --job-id N     Triage one failed job and write Markdown + JSON reports.
  serve                 Run a webhook receiver for an AAP notification template (job failed).
  latest                Triage the most recent failed jobs (catch-up / cron mode).

Configuration comes from environment variables; see config/triage.env.example.
Python 3.9+, standard library only.
"""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from triage import __version__
from triage.aap_mcp import WRITE_VERBS
from triage.engine import Config, triage_job
from triage.mcp_client import McpClient, McpError
from triage import notify

log = logging.getLogger("triage")


def write_reports(cfg: Config, report) -> Path:
    out = Path(cfg.report_dir)
    out.mkdir(parents=True, exist_ok=True)
    base = out / f"job-{report.ctx.job_id}"
    base.with_suffix(".md").write_text(report.to_markdown())
    base.with_suffix(".json").write_text(report.to_json())
    return base.with_suffix(".md")


def deliver(cfg: Config, report) -> None:
    for name, fn, target in (("slack", notify.post_slack, cfg.slack_webhook),
                             ("google-chat", notify.post_google_chat, cfg.gchat_webhook)):
        if target:
            try:
                fn(target, report)
            except Exception as exc:  # notification failures must not lose the report
                log.warning("%s notification failed: %s", name, exc)
    if cfg.snow_instance and cfg.snow_user:
        try:
            sys_id = notify.servicenow_work_note(cfg.snow_instance, cfg.snow_user, cfg.snow_password, report)
            log.info("ServiceNow work note %s", f"added to {sys_id}" if sys_id else "skipped (no matching incident)")
        except Exception as exc:
            log.warning("ServiceNow work note failed: %s", exc)


def run_one(cfg: Config, job_id: int) -> int:
    report = triage_job(cfg, job_id)
    path = write_reports(cfg, report)
    deliver(cfg, report)
    log.info("%s -> %s", report.headline(), path)
    return 0


def cmd_tools(cfg: Config, _args) -> int:
    rc = 0
    for url in [u for u in (cfg.aap_mcp_url, cfg.aap_mcp_monitoring_url) if u]:
        c = McpClient(url, cfg.aap_token, cfg.verify_tls, cfg.ca_file)
        info = c.initialize()
        tools = c.list_tools()
        writes = [t["name"] for t in tools if WRITE_VERBS.search(t["name"])]
        print(f"{url}  server={info.get('serverInfo', {}).get('name')} tools={len(tools)}")
        for t in tools:
            flag = "WRITE" if t["name"] in writes else "read "
            print(f"  [{flag}] {t['name']}")
        if writes:
            rc = 3
            print(f"  WARNING: {len(writes)} write tools exposed. Set ALLOW_WRITE_OPERATIONS=false "
                  "(mcp_allow_write_operations: false) on the MCP server for this agent.")
    return rc


def cmd_triage(cfg: Config, args) -> int:
    report = triage_job(cfg, args.job_id)
    path = write_reports(cfg, report)
    if not args.no_notify:
        deliver(cfg, report)
    print(report.to_json() if args.json else report.to_markdown())
    log.info("report written to %s", path)
    return 0


def cmd_latest(cfg: Config, args) -> int:
    c = McpClient(cfg.aap_mcp_url, cfg.aap_token, cfg.verify_tls, cfg.ca_file)
    names = [t["name"] for t in c.list_tools()]
    tool = next((n for n in names if n == "jobs_list" or n.endswith("-jobs_list")), None)
    if not tool:
        raise SystemExit("jobs_list is not exposed on this MCP endpoint")
    res = c.call_tool(tool, {"search": "", "page_size": max(args.limit * 3, 20), "order_by": "-finished"})
    failed = [j for j in res.get("results", []) if j.get("status") in ("failed", "error")][: args.limit]
    state = Path(cfg.report_dir) / ".seen.json"
    seen = set(json.loads(state.read_text())) if state.exists() else set()
    for j in failed:
        if j["id"] in seen:
            continue
        run_one(cfg, j["id"])
        seen.add(j["id"])
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(sorted(seen)[-1000:]))
    return 0


def make_handler(cfg: Config, work: "queue.Queue[int]", secret: str):
    seen: set = set()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = f"aap-glean-triage/{__version__}"

        def log_message(self, fmt, *a):  # route through logging
            log.info("%s %s", self.address_string(), fmt % a)

        def _send(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path in ("/healthz", "/readyz"):
                return self._send(200, {"status": "ok", "queue": work.qsize()})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path.rstrip("/") != "/webhook/aap":
                return self._send(404, {"error": "not found"})
            if secret and not hmac.compare_digest(self.headers.get("X-Triage-Token", ""), secret):
                return self._send(401, {"error": "bad token"})
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                return self._send(413, {"error": "too large"})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "invalid json"})
            job = body.get("job") if isinstance(body.get("job"), dict) else body
            job_id = job.get("id")
            status = str(job.get("status", "failed")).lower()
            if not isinstance(job_id, int):
                return self._send(400, {"error": "payload has no integer job id"})
            if status not in ("failed", "error"):
                return self._send(202, {"skipped": f"status {status}"})
            with lock:
                if job_id in seen:
                    return self._send(202, {"duplicate": job_id})
                seen.add(job_id)
            work.put(job_id)
            self._send(202, {"queued": job_id})

    return Handler


def cmd_serve(cfg: Config, args) -> int:
    secret = os.environ.get("TRIAGE_WEBHOOK_TOKEN", "")
    if not secret:
        log.warning("TRIAGE_WEBHOOK_TOKEN is not set; the webhook accepts unauthenticated requests")
    work: "queue.Queue[int]" = queue.Queue()

    def worker():
        while True:
            job_id = work.get()
            try:
                run_one(cfg, job_id)
            except Exception as exc:
                log.error("triage of job %s failed: %s", job_id, exc)
            finally:
                work.task_done()

    for _ in range(args.workers):
        threading.Thread(target=worker, daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(cfg, work, secret))
    log.info("listening on %s:%s (POST /webhook/aap)", args.host, args.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tools")
    t = sub.add_parser("triage")
    t.add_argument("--job-id", type=int, required=True)
    t.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    t.add_argument("--no-notify", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=int(os.environ.get("TRIAGE_PORT", "8080")))
    s.add_argument("--workers", type=int, default=2)
    la = sub.add_parser("latest")
    la.add_argument("--limit", type=int, default=5)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
    cfg = Config.from_env()
    try:
        return {"tools": cmd_tools, "triage": cmd_triage, "serve": cmd_serve, "latest": cmd_latest}[args.cmd](cfg, args)
    except McpError as exc:
        log.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
