import hashlib
import hmac
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "plugins/yap-to-product/scripts"))
import coolify
import fleet
import hooks
from yap import CHECKS, digest, execute, validate


class Automation(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((root / "example.json").read_text())
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.token = validate(self.plan)
        self.do("init")
        self.cfg = dict(
            images=dict.fromkeys(fleet.ROLES, "worker"),
            tasks={"catalog": "fixture", "search": "fixture"},
            timeout=20,
            maxCalls=8,
            runId="x",
        )
        self.key = b"x" * 32
        self.body = json.dumps(
            {
                "repository": {"full_name": self.plan["repo"]},
                "action": "closed",
                "issue": {"number": 5},
            }
        ).encode()
        self.headers = {
            "X-GitHub-Event": "issues",
            "X-Hub-Signature-256": "sha256="
            + hmac.new(self.key, self.body, hashlib.sha256).hexdigest(),
        }

    def do(self, cmd, proof=None):
        return execute(self.db, self.plan, cmd, "catalog", proof or {}, self.token)

    def receive(self):
        return hooks.receive(
            self.db, self.plan["repo"], self.key, self.headers, self.body
        )

    def test_replay(self):
        self.assertTrue(self.receive())
        self.assertFalse(self.receive())

    def test_tampered(self):
        self.body += b" "
        with self.assertRaises(ValueError):
            self.receive()

    def test_scope(self):
        with self.assertRaises(ValueError):
            hooks.receive(self.db, "other/repo", self.key, self.headers, self.body)

    def test_remote_hold(self):
        marker = self.do("reserve")["marker"]
        self.do("bind", dict(marker=marker, repo="org/repo", issue="org/repo#5"))
        self.receive()

        def read(*args):
            return dict(
                repository_url="https://api.github.com/repos/org/repo",
                number=5,
                state="closed",
                title="A",
                labels=[],
                updated_at="now",
            )

        hooks.drain(self.db, self.plan, read)
        self.assertEqual(self.do("status")["catalog"]["stage"], "ready")
        with self.assertRaises(ValueError):
            self.do("start", {"branch": "b"})

    def test_fleet(self):
        calls = []

        def run(image, data, t):
            calls.append(data["role"])
            return {"pass": True, "report": "ok"}

        for _ in range(2):
            res = fleet.orchestrate(self.db, self.plan, self.cfg, run)
            self.assertEqual(res["search"]["status"], "blocked")
            self.assertEqual(res["catalog"]["status"], "review-required")
        self.assertCountEqual(calls, fleet.ROLES)

    def test_budget(self):
        self.cfg["maxCalls"] = 2
        with self.assertRaises(ValueError):
            fleet.orchestrate(self.db, self.plan, self.cfg)

    def test_no_pass(self):
        r = fleet.orchestrate(
            self.db, self.plan, self.cfg, lambda *args: {"pass": False}
        )
        self.assertEqual(r["catalog"]["status"], "blocked")

    def test_image(self):
        with self.assertRaises(ValueError):
            fleet.isolated("mutable:latest", {}, 5)

    def test_eval(self):
        scores = fleet.evaluate(
            [dict(image="cheap", usdPerHour=0), dict(image="safe", usdPerHour=1)],
            [dict(input=b, expected=b) for b in [True, False]],
            10,
            lambda i, b, t: {"pass": i == "cheap" or b},
        )
        self.assertEqual(fleet.select(scores, 0.5), "safe")
        with self.assertRaises(ValueError):
            fleet.select(scores[:1], 0.5)

    def deployment(self, bad=False):
        sha = "a" * 40
        for step in ["start", "built", "verify", "review", "release"]:
            self.do(
                step, {k: sha if k == "commit" else "pass:ok" for k in CHECKS[step]}
            )
        policy = dict(
            coolify=dict(autoDeploy=True, uuid="app", host="test"),
            branch="main",
            repo="org/repo",
            health_host="example.org",
        )
        req = dict(
            proof=dict(commit=sha),
            action="release",
            policy=digest(policy),
            pr=1,
            evidence={},
        )

        def api(host, path, body=None):
            if path == "applications/app":
                return dict(uuid="app", git_branch="main", git_repository="org/repo")
            if path == "deploy":
                return dict(
                    deployments=[dict(resource_uuid="app", deployment_uuid="job")]
                )
            return dict(
                deployment_uuid="job", status="finished", commit="wrong" if bad else sha
            )

        with (
            patch.dict("os.environ", YAP_COOLIFY_TOKEN="fixture"),
            patch.object(coolify, "api", side_effect=api),
            patch.object(coolify, "github", return_value={"sha": sha}),
            patch.object(coolify, "attest", return_value={}),
            patch.object(coolify, "monitor") as watch,
        ):
            args = self.db, self.plan, "catalog", policy, req
            result = coolify.deploy(*args)
            watch.assert_called_once()
            with self.assertRaises(sqlite3.IntegrityError):
                coolify.deploy(*args)
            return result

    def test_deploy(self):
        self.assertEqual(self.deployment()["deployment"], "job")

    def test_mismatch(self):
        with self.assertRaises(ValueError):
            self.deployment(True)

    def test_http(self):
        import http.client
        import threading

        db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(db.close)
        with patch.dict("os.environ", YAP_WEBHOOK_SECRET=self.key.decode()):
            listener = hooks.server(db, self.plan, 0)
        with listener:
            thread = threading.Thread(target=listener.serve_forever, daemon=True)
            thread.start()
            try:
                for raw, code in [(self.body, 202), (self.body + b"x", 400)]:
                    conn = http.client.HTTPConnection(
                        *listener.server_address, timeout=4
                    )
                    conn.request("POST", "/github", raw, self.headers)
                    self.assertEqual(conn.getresponse().status, code)
                    conn.close()
            finally:
                listener.shutdown()
                thread.join()
        self.assertEqual(db.execute("select count(*) from inbox").fetchone()[0], 1)

    def test_watch(self):
        cfg = {"webhooks": True, "autoFleet": True, "fleet": self.cfg}
        from unittest.mock import Mock

        conf = Mock()
        conf.read_text.side_effect = [json.dumps(cfg), json.dumps(cfg), "{}"]
        with (
            patch.object(hooks.time, "sleep"),
            patch.object(fleet, "orchestrate", return_value={}) as run,
        ):
            hooks.watch(self.db, self.plan, cfg, conf)
            run.assert_called_once()
