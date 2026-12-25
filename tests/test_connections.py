import datetime as dt
import hmac
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import coolify
import hooks


class OperatorChecks(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.repo = "example/repo"
        self.guid = "831ecf31-4c7b-487d-bdf0-3d105736a609"
        self.event = dict(
            id=1,
            guid=self.guid,
            status_code=202,
            event="issues",
            delivered_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        )
        self.settings = dict(
            active=True,
            events=["issues"],
            config=dict(
                url="https://example.org/github", content_type="json", insecure_ssl="0"
            ),
        )

    def send(self, event="issues", guid=None, sha=None):
        body = dict(
            repository={"full_name": self.repo},
            action="edited",
            issue={"number": 5},
            after=sha or "a" * 40,
        )
        raw = json.dumps(body).encode()
        secret = b"test" * 8
        signature = "sha256=" + hmac.digest(secret, raw, "sha256").hex()
        headers = {
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": guid or self.guid,
        }
        return hooks.receive(self.db, self.repo, secret, headers, raw)

    def test_push_cannot_trigger_work(self):
        self.assertTrue(self.send("push"))
        self.assertFalse(self.send("push"))
        self.assertEqual(
            self.db.execute("SELECT sha FROM pushes").fetchall(), [("a" * 40,)]
        )
        self.assertEqual(
            self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall(),
            [("pushes",)],
        )
        with self.assertRaises(ValueError):
            self.send("push", sha="unsafe")

    def test_confirm(self):
        self.send()
        with patch.object(
            hooks, "github", side_effect=[self.settings, [self.event]]
        ) as get:
            self.assertTrue(hooks.check_delivery(self.db, self.repo, "42")["matched"])
            self.assertEqual(
                get.call_args.args, (self.repo, "hooks/42/deliveries?per_page=100")
            )

    def test_delivery_must_match(self):
        self.send()
        for invalid in [
            {"guid": "different"},
            {"event": "push"},
            {"status_code": 500},
            {"delivered_at": "2001-01-01T12:00:00Z"},
        ]:
            with (
                self.subTest(invalid),
                patch.object(
                    hooks,
                    "github",
                    side_effect=[self.settings, [dict(self.event, **invalid)]],
                ),
                self.assertRaises(ValueError),
            ):
                hooks.check_delivery(self.db, self.repo, "42")
        with (
            patch.object(
                hooks, "github", return_value=dict(self.settings, active=False)
            ),
            self.assertRaises(ValueError),
        ):
            hooks.check_delivery(self.db, self.repo, "42")
        self.assertFalse(self.send(guid="a" * 8 + self.guid[8:]))
        self.assertEqual(
            self.db.execute("SELECT guid FROM receipts").fetchall(), [(self.guid,)]
        )

    def test_preflight_get_only(self):
        policy = dict(
            repo=self.repo, branch="main", coolify=dict(host="test", uuid="app")
        )
        for branch in ("main", "other"):
            data = dict(uuid="app", git_repository=self.repo, git_branch=branch)
            with (
                patch.dict("os.environ", YAP_COOLIFY_TOKEN="fixture"),
                patch.object(coolify, "api", return_value=data) as api,
            ):
                if branch == "main":
                    self.assertEqual(
                        coolify.preflight(policy),
                        {"application": "matched", "autoDeploy": False},
                    )
                else:
                    with self.assertRaises(ValueError):
                        coolify.preflight(policy)
                api.assert_called_once_with("test", "applications/app")
