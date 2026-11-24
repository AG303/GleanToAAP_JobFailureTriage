"""End-to-end and unit tests. Run: python3 -m unittest discover -s tests -v"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mocks  # noqa: E402
import triage_agent  # noqa: E402
from triage.aap_mcp import AapMcpCollector, redact  # noqa: E402
from triage.classifier import classify  # noqa: E402
from triage.engine import Config, triage_job  # noqa: E402
from triage.glean_client import GleanClient  # noqa: E402
from triage.mcp_client import McpClient, McpError  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mcp_state = mocks.McpState()
        cls.mcp = mocks.start(mocks.make_mcp_handler(cls.mcp_state))
        cls.mon_state = mocks.McpState(toolset="system_monitoring")
        cls.mon = mocks.start(mocks.make_mcp_handler(cls.mon_state))
        cls.glean_state = mocks.GleanState()
        cls.glean = mocks.start(mocks.make_glean_handler(cls.glean_state))
        cls.tmp = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.mcp, cls.mon, cls.glean):
            s.shutdown()
            s.server_close()

    def cfg(self, **kw) -> Config:
        base = dict(aap_mcp_url=mocks.url(self.mcp, "/mcp/job_management"), aap_token=mocks.TOKEN,
                    aap_url="https://aap.example.com", aap_mcp_monitoring_url=mocks.url(self.mon, "/mcp/system_monitoring"),
                    glean_base_url=mocks.url(self.glean), glean_token=mocks.GLEAN_TOKEN, glean_mode="search",
                    glean_agent_id="0123456789abcdef0123456789abcdef", glean_poll_seconds=0.05, report_dir=self.tmp)
        base.update(kw)
        return Config(**base)


class TestMcpClient(Base):
    def test_initialize_list_and_session(self):
        c = McpClient(mocks.url(self.mcp, "/mcp/job_management"), mocks.TOKEN)
        info = c.initialize()
        self.assertEqual(info["serverInfo"]["name"], "aap-mcp-server (mock)")
        self.assertTrue(c.session_id)
        names = [t["name"] for t in c.list_tools()]
        self.assertIn("jobs_stdout_retrieve", names)

    def test_sse_responses(self):
        st = mocks.McpState(sse=True)
        srv = mocks.start(mocks.make_mcp_handler(st))
        try:
            c = McpClient(mocks.url(srv, "/mcp/job_management"), mocks.TOKEN)
            job = c.call_tool("jobs_retrieve", {"id": 101})
            self.assertEqual(job["status"], "failed")
        finally:
            srv.shutdown()

    def test_bad_token(self):
        c = McpClient(mocks.url(self.mcp, "/mcp/job_management"), "wrong")
        with self.assertRaises(McpError):
            c.initialize()


class TestClassifier(unittest.TestCase):
    CASES = {
        "unreachable": "fatal: [h]: UNREACHABLE! => Failed to connect to the host via ssh: Connection timed out",
        "syntax_vars": "AnsibleUndefinedVariable: 'db_password' is undefined",
        "ee_image_pull": "Error creating pod: ImagePullBackOff Failed to pull image x: manifest unknown",
        "become": "fatal: [db02]: FAILED! => {\"msg\": \"Missing sudo password\"}",
        "missing_content": "ERROR! couldn't resolve module/action 'community.general.foo'",
        "vault": "ERROR! Attempting to decrypt but no vault secrets found",
        "disk_full": "OSError: [Errno 28] No space left on device",
        "auth": "Permission denied (publickey,gssapi-keyex).",
        "timeout": "Job terminated due to timeout",
        "network_dns": "Could not resolve host: repo.example.com",
        "python_interpreter": "/bin/sh: /usr/bin/python: not found",
        "pod_or_capacity": "Container OOMKilled",
    }

    def test_categories(self):
        for want, text in self.CASES.items():
            with self.subTest(want=want):
                self.assertEqual(classify(text).category, want)

    def test_specific_beats_generic(self):
        c = classify("fatal: [db02]: FAILED! => {\"msg\": \"Missing sudo password\", \"failed\": true}")
        self.assertEqual(c.category, "become")

    def test_unknown(self):
        c = classify("everything looked fine")
        self.assertEqual(c.category, "unknown")
        self.assertEqual(c.confidence, "low")

    def test_redaction(self):
        out = redact("password=hunter2 token: abc123 Authorization: Bearer xyz.abc\n"
                     "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----")
        for secret in ("hunter2", "abc123", "xyz.abc", "MIIE"):
            self.assertNotIn(secret, out)


class TestCollector(Base):
    def test_collect_unreachable(self):
        jobs = McpClient(mocks.url(self.mcp, "/mcp/job_management"), mocks.TOKEN)
        mon = McpClient(mocks.url(self.mon, "/mcp/system_monitoring"), mocks.TOKEN)
        ctx = AapMcpCollector(jobs, mon).collect(101)
        self.assertEqual(ctx.failed_hosts(), ["web03.prod.example.com"])
        self.assertEqual(len(ctx.failed_events), 1)
        self.assertIn("UNREACHABLE", ctx.stdout_tail)
        self.assertEqual(ctx.recent_failures_same_template, 1)
        self.assertIn("status_retrieve", ctx.tools_used)
        # stdout must be requested as JSON (AAP returns 406 otherwise)
        stdout_calls = [c for c in self.mcp_state.calls if c["name"] == "jobs_stdout_retrieve"]
        self.assertEqual(stdout_calls[-1]["arguments"]["format"], "json")

    def test_only_read_tools_called(self):
        st = mocks.McpState(allow_write=True)
        srv = mocks.start(mocks.make_mcp_handler(st))
        try:
            AapMcpCollector(McpClient(mocks.url(srv), mocks.TOKEN)).collect(102)
            called = {c["name"] for c in st.calls}
            self.assertFalse(called & set(mocks.WRITE_TOOLS))
        finally:
            srv.shutdown()

    def test_missing_job(self):
        with self.assertRaises(McpError):
            AapMcpCollector(McpClient(mocks.url(self.mcp), mocks.TOKEN)).collect(9999)


class TestEndToEnd(Base):
    def test_search_mode_all_scenarios(self):
        want = {101: "unreachable", 102: "syntax_vars", 103: "ee_image_pull", 104: "become", 105: "unknown"}
        for jid, cat in want.items():
            with self.subTest(job=jid):
                r = triage_job(self.cfg(), jid)
                self.assertEqual(r.cls.category, cat)
                self.assertTrue(r.knowledge)
                md = r.to_markdown()
                self.assertIn(f"AAP job {jid}", md)
                self.assertNotIn("SuperSecret123", md)
                json.loads(r.to_json())
        self.assertEqual(triage_job(self.cfg(), 101).priority, "P2")

    def test_prompt_sent_to_glean_is_redacted(self):
        self.glean_state.requests.clear()
        triage_job(self.cfg(glean_mode="chat"), 102)
        sent = json.dumps(self.glean_state.requests)
        self.assertNotIn("SuperSecret123", sent)
        self.assertIn("/rest/api/v1/chat", sent)

    def test_chat_mode(self):
        r = triage_job(self.cfg(glean_mode="chat"), 101)
        self.assertIn("FW-2231", r.glean_summary)

    def test_agent_mode_rejects_write_tools(self):
        self.glean_state.decisions.clear()
        r = triage_job(self.cfg(glean_mode="agent"), 101)
        self.assertIn("INC0012345", r.glean_summary)
        d = {x["interaction_id"]: x["decision"] for x in self.glean_state.decisions}
        self.assertEqual(d, {"i-read": "APPROVE", "i-write": "REJECT"})
        self.assertEqual(r.glean_rejected_tools, ["jobs_relaunch_create"])

    def test_agent_sync_mode(self):
        g = GleanClient("x", mocks.GLEAN_TOKEN, base_url=mocks.url(self.glean))
        res = g.run_agent("0123456789abcdef0123456789abcdef", "hi", durable=False)
        self.assertEqual(res["text"], "Sync agent answer.")

    def test_agent_auth_required_is_warning(self):
        self.glean_state.require_auth = True
        try:
            r = triage_job(self.cfg(glean_mode="agent"), 101)
            self.assertTrue(any("authorization" in w for w in r.ctx.warnings))
        finally:
            self.glean_state.require_auth = False

    def test_glean_off(self):
        r = triage_job(self.cfg(glean_mode="off"), 104)
        self.assertEqual(r.knowledge, [])


class TestCli(Base):
    def _env(self):
        return {"AAP_MCP_URL": mocks.url(self.mcp, "/mcp/job_management"), "AAP_TOKEN": mocks.TOKEN,
                "GLEAN_BASE_URL": mocks.url(self.glean), "GLEAN_API_TOKEN": mocks.GLEAN_TOKEN,
                "TRIAGE_REPORT_DIR": self.tmp}

    def test_triage_command(self):
        old = dict(os.environ)
        os.environ.update(self._env())
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = triage_agent.main(["triage", "--job-id", "101", "--no-notify"])
            self.assertEqual(rc, 0)
            self.assertIn("Host unreachable", buf.getvalue())
            self.assertTrue((Path(self.tmp) / "job-101.json").exists())
        finally:
            os.environ.clear()
            os.environ.update(old)

    def test_tools_command_flags_writes(self):
        st = mocks.McpState(allow_write=True)
        srv = mocks.start(mocks.make_mcp_handler(st))
        old = dict(os.environ)
        os.environ.update({**self._env(), "AAP_MCP_URL": mocks.url(srv)})
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = triage_agent.main(["tools"])
            self.assertEqual(rc, 3)
            self.assertIn("[WRITE] jobs_relaunch_create", buf.getvalue())
        finally:
            os.environ.clear()
            os.environ.update(old)
            srv.shutdown()

    def test_webhook(self):
        import queue
        from http.server import ThreadingHTTPServer
        import threading
        q: "queue.Queue[int]" = queue.Queue()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), triage_agent.make_handler(self.cfg(), q, "s3cret"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def post(body, token="s3cret"):
            req = urllib.request.Request(base + "/webhook/aap", json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "X-Triage-Token": token})
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                e.close()
                return e.code, {}
        try:
            self.assertEqual(post({"id": 101, "status": "failed"}, "bad")[0], 401)
            self.assertEqual(post({"id": 101, "status": "failed"}), (202, {"queued": 101}))
            self.assertEqual(post({"id": 101, "status": "failed"})[1], {"duplicate": 101})
            self.assertIn("skipped", post({"id": 106, "status": "successful"})[1])
            self.assertEqual(post({"job": {"id": 102, "status": "error"}})[1], {"queued": 102})
            self.assertEqual(q.qsize(), 2)
            with urllib.request.urlopen(base + "/healthz") as r:
                self.assertEqual(r.status, 200)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
