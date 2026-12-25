import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/yap-to-product"
sys.path.insert(0, str(PLUGIN / "scripts"))
import competition as comp

DIR = PLUGIN / "skills/market-research"


class Competition(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.watch = comp.read(DIR / "watch.example.json")
        self.offer = comp.read(DIR / "observations.example.json")["offers"][0]

    def save(self, day, **fields):
        snap = {"observed": f"2025-01-{day:02d}", "offers": [{**self.offer, **fields}]}
        return comp.monitor(self.watch, self.root, snapshot=snap)["changes"][
            "example-team"
        ]

    def test_cli_once(self):
        cmd = [
            sys.executable,
            "-I",
            "-B",
            PLUGIN / "scripts/competition.py",
            DIR / "watch.example.json",
            self.root,
            "--snapshot",
            DIR / "observations.example.json",
        ]
        report = json.loads(subprocess.run(cmd, check=True, capture_output=True).stdout)
        self.assertEqual(report["statuses"]["example-team"], "baseline")
        self.assertNotEqual(
            subprocess.run(cmd, check=False, capture_output=True).returncode, 0
        )

    def test_missing_observations_keep_last_good(self):
        self.save(1)
        for i, key in enumerate(("price", "period", "currency", "unit", "excerpt"), 2):
            change = self.save(i, **{key: None})
            self.assertEqual(change["status"], "error")
            self.assertIn(key, change["reason"])
        changed = self.save(
            7, price="12.49", excerpt="Team plan USD 12.49 per seat / month"
        )
        self.assertEqual(changed["before"]["observed"], "2025-01-01")
        self.assertEqual(changed["delta"], "-0.01")

    def test_terms(self):
        self.save(1)
        self.assertEqual(self.save(2, price="12.500")["status"], "unchanged")
        changed = self.save(
            3, currency="EUR", period="year", excerpt="EUR 12.50 per seat / year"
        )
        self.assertEqual(changed["status"], "not_comparable")
        self.assertNotIn("delta", changed)
        self.assertEqual(changed["changed_fields"], ["currency", "period"])

    def test_live_dedup(self):
        watch = self.watch + [dict(self.watch[0], id="plus", anchor="Plus plan")]
        url = self.offer["url"]
        text = "Team plan $10USDper user / month Plus plan USD 39 per seat/year"
        with patch.object(
            comp.sources, "collect", return_value=[{"url": url, "text": text}]
        ) as collect:
            report = comp.monitor(watch, self.root, live="tinyfish")
            with self.assertRaises(ValueError):
                comp.monitor(watch, self.root, live="tinyfish")
            collect.assert_called_once_with("tinyfish", "", [url], 1)
        self.assertEqual(report["last_good"]["plus"]["price"], "39")
        self.assertEqual(report["last_good"]["example-team"]["unit"], "user")

    def test_page_replay_tracks_billing_and_feature_mentions(self):
        watch = [dict(self.watch[0], signals=["SSO"])]
        for i, details in enumerate(["annually SSO", "monthly SSO", "monthly"], 1):
            page = {
                "url": self.offer["url"],
                "text": f"Team plan USD 10 per seat/month billed {details}",
            }
            result = comp.monitor(
                watch,
                self.root,
                snapshot={"observed": f"2025-04-0{i}", "pages": [page]},
            )
            record = result["changes"]["example-team"]
            if i == 2:
                self.assertEqual(record["status"], "not_comparable")
                self.assertEqual(record["changed_fields"], ["billing"])
            if i == 3:
                self.assertEqual(record["status"], "content_changed")
                self.assertEqual(record["changed_mentions"], ["SSO"])

    def test_failures(self):
        with patch.object(
            comp.sources, "collect", side_effect=RuntimeError("apify HTTP 502")
        ):
            report = comp.monitor(self.watch, self.root, live="apify")
            self.assertEqual(report["changes"]["example-team"]["status"], "error")
            self.assertEqual(report["last_good"], {})
        for text in (
            "Team plan $10/month",
            "Team plan USD 12",
            "Team plan Contact sales",
            "Team plan USD 10/month Team plan USD 12/month",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                comp.parse_page(text, "Team plan")
