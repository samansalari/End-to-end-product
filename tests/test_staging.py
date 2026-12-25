"""Entirely mocked staging operator checks. No provider or network access."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import staging

GOOD, HEAD = "a" * 40, "b" * 40


class Staging(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.proof = home / "railway.json"
        self.doc = {
            "platform": "railway",
            "status": "pass",
            "signed_delivery": True,
            "checked_at": "2025-01-01T00:00:00Z",
            "host": "poc.example.org",
            "commit": "c" * 40,
        }
        self.proof.write_text(json.dumps(self.doc))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "YAP_STAGING_TOKEN": "private-fixture",
                    "YAP_STAGING_HOST": "panel.example.org",
                    "YAP_STAGING_UUID": "app",
                    "YAP_STAGING_HEALTH_HOST": "staging.example.org",
                    "YAP_STAGING_ENV_ID": "8",
                    "YAP_STAGING_REPO": "owner/project",
                    "YAP_STAGING_BRANCH": "staging",
                },
                clear=True,
            )
        )
        self.app = {
            "id": 42,
            "environment_id": 8,
            "uuid": "app",
            "git_repository": "owner/project",
            "git_branch": "staging",
            "git_commit_sha": "HEAD",
            "fqdn": "https://staging.example.org",
            "settings": {"is_auto_deploy_enabled": False},
        }
        self.branch = {"name": "staging", "commit": {"sha": HEAD}}
        self.github = self.enterContext(
            patch.object(staging, "github", return_value=self.branch)
        )
        self.monitor = self.enterContext(patch.object(staging, "monitor"))
        self.http = self.enterContext(
            patch.object(staging.coolify, "api", side_effect=self.mock_api)
        )
        self.job = "before"
        self.posts = []
        self.fail = None
        self.bad = {}
        self.keep = True

    def mock_api(self, host, route, body=None):
        self.assertEqual(host, "panel.example.org")
        self.assertEqual(os.environ["YAP_COOLIFY_TOKEN"], "private-fixture")
        if body is not None:
            self.posts.append((route, body))
            if self.fail == route:
                raise TimeoutError
            if route == "deploy":
                self.job = "new"
                return {
                    "deployments": [{"resource_uuid": "app", "deployment_uuid": "new"}]
                }
            self.assertEqual(route, "applications/app/rollback")
            self.job = "restored"
            return {"deployment_uuid": "restored"}
        active = HEAD if self.job == "new" else GOOD
        row = {
            "application_id": "42",
            "deployment_uuid": self.job,
            "pull_request_id": 0,
            "rollback": self.job == "restored",
            "restart_only": False,
            "status": "finished",
            "commit": active,
        }
        if route == "applications/app":
            return self.app
        if route == "applications/app/rollback-images":
            return {
                "current": active,
                "images": [
                    {"tag": tag, "source": "local", "is_current": tag == active}
                    for tag in (GOOD, HEAD)
                    if tag == active or self.keep
                ],
            }
        if route == "deployments/applications/app?take=1":
            return {"deployments": [row]}
        self.assertEqual(route, "deployments/" + self.job)
        return {**row, **self.bad.get(self.job, {})}

    def cli(self, cmd="preflight", approval=None):
        args = ["staging.py", cmd, "--proof", str(self.proof)]
        if approval:
            args += ["--approve", approval]
        with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()) as out:
            staging.main()
            return json.loads(out.getvalue())

    def status(self):
        with closing(staging.journal()) as db:
            return db.execute(
                "SELECT state,deployment,rollback_job FROM drills"
            ).fetchone()

    def test_read_only_then_round_trip(self):
        result = self.cli()
        self.assertNotIn("private-fixture", json.dumps(result))
        self.assertFalse(self.posts)
        self.assertFalse((self.proof.parent / ".yap-protected").exists())
        self.github.assert_called_once_with("owner/project", "branches/staging")
        self.assertEqual(self.cli("rehearse", result["digest"])["restored"], GOOD)
        self.assertNotIn("YAP_COOLIFY_TOKEN", os.environ)
        self.assertEqual(
            self.posts,
            [
                ("deploy", {"uuid": "app"}),
                ("applications/app/rollback", {"commit": GOOD}),
            ],
        )
        self.assertEqual(
            [x.args[1] for x in self.monitor.call_args_list], [GOOD, GOOD, HEAD, GOOD]
        )
        self.assertEqual(self.status(), ("verified", "new", "restored"))
        self.assertEqual(
            (self.proof.parent / ".yap-protected/staging.sqlite").stat().st_mode
            & 0o077,
            0,
        )
        self.job = "before"
        with self.assertRaises(sqlite3.IntegrityError):
            self.cli("rehearse", result["digest"])
        self.assertEqual(len(self.posts), 2)

    def test_no_railway_proof_no_provider_calls(self):
        for key, value in [
            ("signed_delivery", 1),
            ("status", "pending"),
            ("host", "http://localhost"),
            ("host", "127.0.0.1"),
            ("commit", "ABC"),
            ("checked_at", "2999-01-01T00:00:00Z"),
            ("checked_at", "yesterday"),
            ("platform", "other"),
        ]:
            self.proof.write_text(json.dumps({**self.doc, key: value}))
            with self.assertRaises(ValueError):
                self.cli()
        self.proof.unlink()
        with self.assertRaises(FileNotFoundError):
            self.cli()
        self.http.assert_not_called()
        self.github.assert_not_called()

    def test_missing_approval_or_ambient_production_token(self):
        with self.assertRaises(ValueError):
            self.cli("rehearse")
        with (
            patch.dict(os.environ, YAP_COOLIFY_TOKEN="production"),
            self.assertRaises(ValueError),
        ):
            self.cli()
        self.http.assert_not_called()

    def test_staging_only(self):
        for key, value in [
            ("YAP_STAGING_BRANCH", "main"),
            ("YAP_STAGING_HEALTH_HOST", "www.example.org"),
            ("YAP_STAGING_TOKEN", ""),
            ("YAP_STAGING_HOST", "https://portal.example.org"),
        ]:
            with patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                self.cli()
        self.http.assert_not_called()

    def test_target_mismatch(self):
        for key, value in [
            ("environment_id", 9),
            ("git_branch", "main"),
            ("git_repository", "other/project"),
            ("fqdn", "https://production.example.org"),
            ("uuid", "other"),
            ("git_commit_sha", GOOD),
            ("settings", {"is_auto_deploy_enabled": True}),
        ]:
            with patch.dict(self.app, {key: value}), self.assertRaises(ValueError):
                self.cli()
        self.assertFalse(self.posts)

    def test_changed_proof_and_revision(self):
        approval = self.cli()["digest"]
        self.proof.write_text(json.dumps({**self.doc, "note": "new evidence"}))
        with self.assertRaises(ValueError):
            self.cli("rehearse", approval)
        self.proof.write_text(json.dumps(self.doc))
        self.branch["commit"]["sha"] = "d" * 40
        with self.assertRaises(ValueError):
            self.cli("rehearse", approval)
        self.assertFalse(self.posts)

    def test_uncertain_deploy_never_retries(self):
        self.fail = "deploy"
        approval = self.cli()["digest"]
        with self.assertRaises(TimeoutError):
            self.cli("rehearse", approval)
        self.assertNotIn("YAP_COOLIFY_TOKEN", os.environ)
        self.assertEqual(self.status(), ("deploy-uncertain", None, None))
        self.branch["commit"]["sha"] = "d" * 40
        with self.assertRaises(ValueError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(len(self.posts), 1)

    def test_uncertain_rollback_never_retries(self):
        self.fail = "applications/app/rollback"
        with self.assertRaises(TimeoutError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(self.status(), ("rollback-uncertain", "new", None))
        self.job = "before"
        with self.assertRaises(ValueError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(len(self.posts), 2)

    def test_mismatched_job_stops(self):
        self.bad = {"new": {"application_id": "43"}}
        with self.assertRaises(ValueError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(self.status(), ("deploy-queued", "new", None))
        self.assertEqual(len(self.posts), 1)

    def test_wrong_rollback_commit_never_verified(self):
        self.bad = {"restored": {"commit": HEAD}}
        with self.assertRaises(ValueError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(self.status(), ("rollback-queued", "new", "restored"))

    def test_removed_image_blocks_rollback(self):
        self.keep = False
        with self.assertRaises(ValueError):
            self.cli("rehearse", self.cli()["digest"])
        self.assertEqual(self.status(), ("deployed", "new", None))
        self.assertEqual(len(self.posts), 1)

    def test_health_mismatch_is_not_verified(self):
        approval = self.cli()["digest"]
        self.monitor.side_effect = [GOOD, ValueError("wrong live SHA")]
        with self.assertRaises(ValueError):
            self.cli("rehearse", approval)
        self.assertEqual(self.status(), ("deployed", "new", None))
        self.assertEqual(len(self.posts), 1)

    def test_changed_head_before_deployment(self):
        approval = self.cli()["digest"]
        self.github.side_effect = [
            self.branch,
            {"name": "staging", "commit": {"sha": "d" * 40}},
        ]
        with self.assertRaises(ValueError):
            self.cli("rehearse", approval)
        self.assertFalse(self.posts)

    def test_unsafe_and_ambiguous_proof(self):
        self.proof.write_text('{"status":"fail",' + json.dumps(self.doc)[1:])
        with self.assertRaises(ValueError):
            self.cli()
        self.proof.write_text(json.dumps(self.doc))
        self.proof.chmod(0o666)
        with self.assertRaises(ValueError):
            self.cli()
        self.http.assert_not_called()
        self.github.assert_not_called()

    def test_public_journal_directory(self):
        approval = self.cli()["digest"]
        root = self.proof.parent / ".yap-protected"
        root.mkdir()
        root.chmod(0o755)
        with self.assertRaises(ValueError):
            self.cli("rehearse", approval)
        self.assertFalse(self.posts)
