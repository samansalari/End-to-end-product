import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "plugins/yap-to-product/scripts"
sys.path.insert(0, str(S))
import adapters
import protected
from yap import CHECKS, digest, encode, execute

SHA = "d" * 40


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = json.loads((ROOT / "example.json").read_text())
        self.policy = dict(
            repo="org/repo",
            branch="main",
            workflows=[23],
            reviewers=["qa"],
            health_host="example.org",
            plan=digest(self.plan),
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        execute(self.db, self.plan, "init", approval=digest(self.plan))
        for a in ["start", "built", "verify"]:
            execute(self.db, self.plan, a, "catalog", self.proof(a))
        repo = {"full_name": "org/repo"}
        self.pr = dict(
            head=dict(sha=SHA, repo=repo),
            base=dict(ref="main", repo=repo),
            draft=False,
            state="open",
            merged=False,
            user=dict(login="dev"),
        )
        self.reviews = [dict(user=dict(login="qa"), state="APPROVED", commit_id=SHA)]
        self.run_data = dict(
            workflow_id=23,
            head_sha=SHA,
            event="push",
            status="completed",
            conclusion="success",
            head_repository=repo,
            id=123,
        )

        def call(repo, path):
            if "reviews?" in path:
                return self.reviews
            if "actions/" in path:
                return dict(workflow_runs=[self.run_data])
            return self.pr

        mock = patch.object(adapters, "github", side_effect=call)
        mock.start()
        self.addCleanup(mock.stop)
        self.keys = {}
        for role in ["reviewer", "operator", "owner"]:
            key = self.root / role
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                check=True,
            )
            (self.root / (role + ".allowed")).write_text(
                role + " " + key.with_suffix(".pub").read_text()
            )
            self.keys[role] = key

    def proof(self, a):
        return {
            k: SHA if k == "commit" else "qa" if k == "reviewer" else "pass:run"
            for k in CHECKS[a]
        }

    def sign(self, a="review", role="reviewer"):
        req = dict(
            key="catalog",
            plan=digest(self.plan),
            policy=digest(self.policy),
            sequence=len(execute(self.db, self.plan, "audit")),
            pr=1,
            issued=int(time.time()),
            evidence=adapters.attest(self.policy, SHA, 1),
            action=a,
            proof=self.proof(a),
        )
        sig = self.root / "signature"
        sig.write_bytes(
            subprocess.check_output(
                [
                    "ssh-keygen",
                    "-Y",
                    "sign",
                    "-q",
                    "-f",
                    str(self.keys[role]),
                    "-n",
                    "yap-v1",
                ],
                input=encode(req).encode(),
            )
        )
        return req, sig

    def apply(self, pair):
        return protected.gate(
            self.db, self.plan, "catalog", self.policy, self.root, *pair
        )

    def test_path(self):
        self.apply(self.sign())
        self.apply(self.sign("release", "operator"))
        with patch.object(protected, "get", return_value=dict(commit=SHA, status="ok")):
            self.apply(self.sign("live", "operator"))
        self.assertEqual(self.apply(self.sign("accept", "owner"))["stage"], "accept")

    def test_wrong_role(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.apply(self.sign(role="owner"))

    def test_tamper(self):
        pair = self.sign()
        pair[0]["proof"]["review_url"] = "pass:other"
        with self.assertRaises(subprocess.CalledProcessError):
            self.apply(pair)

    def test_stale(self):
        pair = self.sign()
        execute(self.db, self.plan, "reserve", "catalog", {}, digest(self.plan))
        with self.assertRaises(ValueError):
            self.apply(pair)

    def test_ci_regression(self):
        pair = self.sign()
        self.run_data["conclusion"] = "failure"
        with self.assertRaises(ValueError):
            self.apply(pair)

    def test_dismissal(self):
        pair = self.sign()
        self.reviews.append(dict(self.reviews[0], state="DISMISSED"))
        with self.assertRaises(ValueError):
            self.apply(pair)

    def test_author(self):
        self.pr["user"]["login"] = "qa"
        with self.assertRaises(ValueError):
            self.sign()

    def test_stale_health(self):
        self.apply(self.sign())
        self.apply(self.sign("release", "operator"))
        with (
            patch.object(
                protected, "get", return_value=dict(commit="b" * 40, status="ok")
            ),
            self.assertRaises(ValueError),
        ):
            self.apply(self.sign("live", "operator"))

    def test_jira(self):
        issue = dict(
            key="DEMO-1",
            fields=dict(project=dict(key="DEMO"), status=dict(name="Open"), labels=[]),
        )
        with (
            patch.dict(
                os.environ,
                YAP_JIRA_HOST="example.atlassian.net",
                YAP_JIRA_BASIC="fixture",
            ),
            patch.object(adapters, "get", return_value=issue),
        ):
            self.assertEqual(
                adapters.tracker(self.plan, "jira", "DEMO-1")["status"], "Open"
            )
            with self.assertRaises(ValueError):
                adapters.tracker(self.plan, "jira", "NO-1")

    def test_backup_restore(self):
        with patch.dict(os.environ, HOME=str(self.root)):
            base = self.root / ".yap-protected"
            base.mkdir(mode=0o700)
            (base / "policy.json").write_text(encode(self.policy))
            cmd = [
                sys.executable,
                "-I",
                str(S / "protected.py"),
                str(ROOT / "example.json"),
            ]
            for args in [
                ["init"],
                ["start", "catalog", '{"branch":"test"}'],
                ["backup"],
            ]:
                subprocess.check_output(cmd + args)
            path = base / (digest(self.plan) + ".sqlite")
            path.rename(base / "old")
            (base / "recovery.sqlite").rename(path)
            self.assertEqual(
                json.loads(subprocess.check_output(cmd + ["status"]))["catalog"][
                    "stage"
                ],
                "start",
            )
            with self.assertRaises(subprocess.CalledProcessError):
                subprocess.check_output(cmd + ["release"], stderr=subprocess.PIPE)
