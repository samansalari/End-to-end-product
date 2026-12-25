"""Real local HTTP listener, mocked GitHub control plane. No external communication."""

import datetime as dt
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import delivery_hook as hook
import poc

REPO = "sample/demo"
COMMIT = "a" * 40
SECRET = b"private-credential-for-unit-testing-only"
GUID = "aabbccdd-0000-4000-8000-123456789abc"
URL = "https://example.up.railway.app/github"


def request(addr, path, raw=None, headers=None):
    conn = http.client.HTTPConnection(*addr, timeout=4)
    try:
        conn.request("GET" if raw is None else "POST", path, raw, headers or {})
        r = conn.getresponse()
        return r.status, json.loads(r.read())
    finally:
        conn.close()


def send(addr, event="ping", valid=True, repo=REPO, secret=SECRET):
    doc = {"repository": {"full_name": repo}, "zen": "hello"}
    if event == "issues":
        doc.update(action="opened", issue={"number": 1})
    raw = json.dumps(doc).encode()
    signature = poc.sign(secret, raw)
    return request(
        addr,
        "/github",
        raw if valid else raw + b" ",
        {
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": GUID,
        },
    )


class Proof(unittest.TestCase):
    def start(self, secret=SECRET, platform=True):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "poc.sqlite"
        srv = self.enterContext(
            poc.serve(("127.0.0.1", 0), path, REPO, COMMIT, secret, platform)
        )
        thread = threading.Thread(
            target=srv.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        self.path = path
        return srv.server_address

    def relay(self, addr):
        def forwarded(host, path, body=None, headers=None):
            self.assertEqual(host, "example.up.railway.app")
            code, data = request(addr, path, body, headers)
            if code != 200:
                raise ValueError("relay refused")
            return data

        return patch.object(hook, "call", forwarded)

    def mock_data(self):
        cfg = {
            "config": {"url": URL, "content_type": "json", "insecure_ssl": "0"},
            "events": ["issues"],
            "active": True,
            "id": 4,
        }
        return cfg, [
            {
                "event": "ping",
                "guid": GUID,
                "id": 32,
                "delivered_at": dt.datetime.now(dt.UTC).isoformat(),
                "status_code": 202,
            }
        ]

    def test_real_loopback(self):
        addr = self.start()
        self.assertEqual(request(addr, "/health")[1]["commit"], COMMIT)
        self.assertEqual(request(addr, "/demo")[1]["frames"], 210)
        self.assertEqual(request(addr, "/receipt")[0], 404)
        self.assertEqual(send(addr, "issues", False)[0], 400)
        self.assertEqual(send(addr, repo="other/repo")[0], 400)
        self.assertEqual(send(addr, "issues")[0], 202)
        self.assertEqual(send(addr, "issues")[0], 202)
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM inbox").fetchone()[0], 1)
        self.assertEqual(
            db.execute("SELECT count(*) FROM poc_receipts").fetchone()[0], 1
        )

    def test_disabled(self):
        self.assertEqual(send(self.start(b""))[0], 503)
        with self.relay(self.start(platform=False)), self.assertRaises(ValueError):
            hook.live(REPO, "example.up.railway.app", COMMIT)

    def test_registration_requires_matching_digest(self):
        addr = self.start()
        cfg, _ = self.mock_data()
        with (
            self.relay(addr),
            patch.object(hook, "github", side_effect=[[], [], [], cfg, [cfg]]) as calls,
        ):
            args = (REPO, URL, COMMIT, SECRET)
            plan = hook.register(*args)
            self.assertNotIn(SECRET.decode(), json.dumps(plan))
            with self.assertRaises(ValueError):
                hook.register(*args, "wrong")
            self.assertEqual(
                hook.register(*args, plan["approval"]), {"created_hook": 4}
            )
            self.assertEqual(
                hook.register(*args, plan["approval"]), {"existing_hook": 4}
            )
            self.assertEqual(
                [c.args[1] for c in calls.call_args_list].count("hooks"), 1
            )

    def test_proof_requires_fresh_matching_receipt(self):
        addr = self.start()
        args = REPO, URL, COMMIT, SECRET, "4"
        with self.relay(addr):
            with (
                patch.object(hook, "github", side_effect=self.mock_data()),
                self.assertRaises(ValueError),
            ):
                hook.verify(*args)
            self.assertEqual(send(addr)[0], 202)
            with patch.object(hook, "github", side_effect=self.mock_data()):
                proof = hook.verify(*args)
            self.assertTrue(proof["signed_delivery"])
            self.assertEqual(proof["event"], "ping")
            self.assertNotIn(SECRET.decode(), json.dumps(proof))
            with (
                patch.object(hook, "github", side_effect=self.mock_data()),
                self.assertRaises(ValueError),
            ):
                hook.verify(REPO, URL, COMMIT, b"z" * 32, "4")
            cfg, rows = self.mock_data()
            rows[0]["delivered_at"] = "2000-01-01T00:00:00Z"
            with (
                patch.object(hook, "github", side_effect=[cfg, rows]),
                self.assertRaises(ValueError),
            ):
                hook.verify(*args)

    def test_bad_urls(self):
        for url in [
            "http://example.org/github",
            URL + "?secret=x",
            URL + "/more",
            "https://localhost/github",
        ]:
            with self.assertRaises(ValueError):
                hook.target(url)


class Provision(unittest.TestCase):
    def setUp(self):
        import railway

        self.module = railway
        self.project = {
            "project": {
                "id": "project",
                "name": "Yap",
                "services": {"edges": []},
                "environments": {"edges": [{"node": {"id": "env"}}]},
            }
        }
        self.id = {"projectToken": {"projectId": "project", "environmentId": "env"}}
        self.enterContext(patch.dict(os.environ, YAP_WEBHOOK_SECRET=SECRET.decode()))
        self.read = self.enterContext(
            patch.object(
                railway, "github", return_value={"sha": COMMIT, "type": "file"}
            )
        )

    def test_empty_project_approval(self):
        with patch.object(
            self.module,
            "api",
            side_effect=[self.id, self.project] * 3
            + [
                {"serviceCreate": {"name": "yap-poc", "id": "s"}},
                {"serviceDomainCreate": {"domain": "yap.up.railway.app"}},
            ],
        ) as api:
            plan = self.module.provision(REPO)
            with self.assertRaises(ValueError):
                self.module.provision(REPO, "wrong")
            self.assertEqual(api.call_count, 4)
            data = self.module.provision(REPO, plan["approval"])
            self.assertEqual(data["status"], "provisioned_unverified")
            self.assertNotIn(SECRET.decode(), str(plan) + str(data))
            self.assertEqual(
                set(api.call_args_list[-2].args[1]["input"]["variables"]),
                {"YAP_REPO", "YAP_WEBHOOK_SECRET"},
            )

    def test_existing_services_rejected(self):
        self.project["project"]["services"]["edges"].append({"node": {"id": "s"}})
        with (
            patch.object(self.module, "api", side_effect=[self.id, self.project]),
            self.assertRaises(ValueError),
        ):
            self.module.provision(REPO)
        self.read.assert_not_called()
