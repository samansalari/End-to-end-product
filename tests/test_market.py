import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/yap-to-product"
sys.path.insert(0, str(PLUGIN / "scripts"))
import market
from yap import digest, validate

SCRIPT = PLUGIN / "scripts/market.py"
BRIEF = PLUGIN / "skills/market-research/example.json"
TODAY = dt.date(2026, 5, 8)
URL = "https://vendor.example.org/pricing"
PAGE = {"url": URL, "title": "Plans", "text": "Plans start at $40 per seat."}
TREG = {
    "endpoint_id": "treg.google.serp.organic:free",
    "status": 200,
    "body": {
        "output": {"results": [{"link": URL, "snippet": "Plans start at $40"}]},
        "raw": "private provider data",
    },
}


class Market(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.out = self.root / "run"
        self.brief = market.read(BRIEF)
        self.https = self.enterContext(
            patch.object(market.http.client, "HTTPSConnection")
        )
        self.enterContext(patch.dict(os.environ, {}, clear=True))

    def save(self, name, data):
        path = self.root / name
        market.write(path, data)
        return path

    def cli(self, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-I", "-B", SCRIPT, *args],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("Traceback", p.stderr)
        return p.stderr

    def test_cli_imports_and_plan(self):
        args = ("discover", BRIEF, self.out)
        self.assertIn("explicit source", self.cli(*args, ok=False))
        self.assertFalse(self.out.exists())
        tiny = {
            "results": [
                {"url": URL + "?utm_campaign=launch", "snippet": PAGE["text"]},
                {"url": "https://localhost/", "snippet": "discard"},
            ]
        }
        result = self.cli(
            *args,
            "--treg",
            self.save("search.json", TREG),
            "--tinyfish",
            self.save("tiny.json", tiny),
            "--records",
            self.save(
                "records.json",
                [
                    {
                        "url": "https://pilot.example.org/1",
                        "text": "The pilot took two days.",
                    }
                ],
            ),
        )
        self.assertEqual(result["unique_urls"], 2)
        self.assertEqual(result["status"], "review_required")
        evidence = market.read(self.out / "evidence.json")
        self.assertNotIn("private provider data", json.dumps(evidence))
        page, record = evidence["sources"]
        self.assertEqual(page["via"], ["treg-import", "tinyfish-import"])
        self.assertEqual(page["text"], PAGE["text"])
        self.assertEqual(record["via"], ["records-import"])
        self.assertEqual(
            market.read(self.out / "review.json"),
            {"evidence": digest(evidence), "findings": []},
        )
        dest = self.root / "assessment"
        result = self.cli("assess", self.out, dest)
        self.assertEqual(result["decision"], "gather_evidence")
        self.assertEqual(set(result["gaps"]), set(market.QUESTIONS))
        plan = market.read(dest / "plan.json")
        validate(plan)
        self.assertEqual(
            plan["tasks"][-1]["needs"], [t["id"] for t in plan["tasks"][:-1]]
        )
        self.assertNotIn(PAGE["text"], json.dumps(plan))
        self.cli("assess", self.out, dest, ok=False)
        self.assertEqual(market.read(dest / "plan.json"), plan)

    def test_input_preflight(self):
        os.environ["EXA_API_KEY"] = "fixture"
        for providers in (
            ["exa", "exa"],
            ["exa", "parallel"],
            ["exa", "tinyfish"],
            ["other"],
        ):
            with self.subTest(providers=providers), self.assertRaises(ValueError):
                market.discover(self.brief, providers, {}, 5, self.out)
        for index, (name, data) in enumerate(
            [
                ("treg", dict(TREG, endpoint_id="other")),
                ("treg", dict(TREG, status=500)),
                ("records", {"not": "an array"}),
            ]
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                path = self.save(f"{name}-{index}.json", data)
                market.discover(self.brief, ["exa"], {name: path}, 5, self.out)
        self.assertFalse(self.out.exists())
        self.https.assert_not_called()

    def test_connector_imports_share_sources_and_isolate_headlines(self):
        exa = {
            "requestId": "private-request",
            "results": [
                {"url": URL + "#plans", "highlights": ["Short summary"]},
                {"url": "https://127.0.0.1/", "highlights": ["Unsafe URL"]},
            ],
        }
        parallel = {
            "session_id": "private-session",
            "results": [
                {
                    "url": URL,
                    "title": "Plans",
                    "publish_date": "2026-03-02",
                    "excerpts": [
                        "Team pricing",
                        "The subscription costs USD 15 per month.",
                    ],
                }
            ],
        }
        news = {
            "items": [
                {
                    "url": "https://news.example.org/article",
                    "title": "Subscription news",
                    "metadata": {"keyword": "private-query"},
                    "publishedAt": "2026-02-01",
                    "text": "should never be imported",
                }
            ]
        }
        result = self.cli(
            "discover",
            BRIEF,
            self.out,
            "--exa",
            self.save("exa.json", exa),
            "--parallel",
            self.save("parallel.json", parallel),
            "--apify-news",
            self.save("news.json", news),
        )
        self.assertEqual(
            result["results"],
            {"exa-import": 1, "parallel-import": 1, "apify-news-import": 1},
        )
        self.assertEqual(
            (result["unique_urls"], result["source_urls"], result["lead_only_urls"]),
            (2, 1, 1),
        )
        evidence = market.read(self.out / "evidence.json")
        (source,) = evidence["sources"]
        self.assertEqual(source["via"], ["exa-import", "parallel-import"])
        self.assertEqual(source["published"], "2026-03-02")
        self.assertEqual(
            source["text"], "Team pricing … The subscription costs USD 15 per month."
        )
        self.assertNotIn("private-", json.dumps(evidence))
        (lead,) = evidence["leads"]
        self.assertFalse(lead["verified"])
        self.assertNotIn("id", lead)
        self.assertNotIn("text", lead)
        self.assertEqual(lead["title"], "Subscription news")
        fake = self.evidence()[1]["findings"][0]
        fake.update(id=digest([lead["url"], lead["title"]])[:16], excerpt=lead["title"])
        review = {"evidence": digest(evidence), "findings": [fake]}
        with self.assertRaisesRegex(ValueError, "unknown citation"):
            market.assess(evidence, review, TODAY)

    def test_headlines_only_and_invalid_imports(self):
        items = [
            {"url": URL, "title": "Price changes"},
            {"url": URL + "/2", "title": "More news"},
        ]
        result = market.discover(
            self.brief, [], {"apify-news": self.save("news.json", items)}, 1, self.out
        )
        self.assertEqual(result["status"], "leads_only")
        self.assertEqual(result["source_urls"], 0)
        self.assertEqual(result["lead_only_urls"], 1)
        self.assertEqual(market.read(self.out / "evidence.json")["sources"], [])
        os.environ["EXA_API_KEY"] = "placeholder"
        for name in ("exa", "parallel", "apify-news"):
            data = self.save(name + ".json", {"results": {}, "items": {}})
            with self.subTest(name=name), self.assertRaises(ValueError):
                market.discover(
                    self.brief, ["exa"], {name: data}, 1, self.root / "invalid"
                )
        self.https.assert_not_called()

    def test_live_once_and_free_treg(self):
        os.environ.update(EXA_API_KEY="exa-key", TREG_TOKEN="treg-key")
        conn = self.https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "0"
        response.read.return_value = json.dumps(TREG["body"]).encode()
        brief = dict(self.brief, urls=[URL + "#private"])
        with patch.object(market.sources, "collect", return_value=[PAGE]) as collect:
            result = market.discover(brief, ["exa", "treg"], {}, 3, self.out)
            collect.assert_called_once_with("exa", self.brief["question"], [URL], 3)
        self.https.assert_called_once_with("treg.to", timeout=30)
        conn.request.assert_called_once()
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual(
            (method, path), ("POST", "/call/treg.google.serp.organic:free")
        )
        self.assertEqual(json.loads(body), {"q": self.brief["question"], "limit": 3})
        self.assertEqual(headers["X-Treg-Token"], "treg-key")
        conn.close.assert_called_once()
        self.assertEqual(result["results"], {"exa": 1, "treg": 1})
        self.assertEqual(result["unique_urls"], 1)
        evidence = market.read(self.out / "evidence.json")
        self.assertEqual(evidence["brief"]["urls"], [URL])
        self.assertEqual(evidence["sources"][0]["via"], ["exa", "treg"])
        self.assertNotIn("treg-key", json.dumps(evidence))

    def test_no_treg_paid_fallback(self):
        os.environ["TREG_TOKEN"] = "token"
        conn = self.https.return_value
        response = conn.getresponse.return_value
        for status, fee in ((402, "0"), (302, "0"), (200, "1")):
            conn.reset_mock()
            response.status = status
            response.getheader.return_value = fee
            with self.assertRaises(ValueError):
                market.treg("plans", 1)
            conn.request.assert_called_once()
            conn.close.assert_called_once()
            response.read.assert_not_called()

    def test_partial_live_failure_keeps_completed_batch(self):
        os.environ.update(EXA_API_KEY="fixture", PARALLEL_API_KEY="fixture")
        with patch.object(
            market.sources, "collect", side_effect=[[PAGE], RuntimeError("timeout")]
        ) as collect:
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                market.discover(self.brief, ["exa", "parallel"], {}, 3, self.out)
            self.assertEqual(
                collect.call_args_list,
                [
                    call(name, self.brief["question"], [], 3)
                    for name in ("exa", "parallel")
                ],
            )
        self.assertEqual(market.read(self.out / "exa.json")[0]["text"], PAGE["text"])
        self.assertFalse((self.out / "evidence.json").exists())

    def evidence(self):
        rows = []
        findings = []
        for i, (topic, text) in enumerate(
            [
                ("pain", "I re-enter the same tickets daily."),
                ("pain", "I spend an hour copying issues."),
                ("competition", "We provide a ticket sync service."),
                ("pricing", "The team plan costs $10 monthly."),
                ("payment", "Pilot A paid $90 for a month."),
                ("payment", "Pilot B paid $120 for six weeks."),
                ("feasibility", "98 of 100 jobs passed within budget."),
            ]
        ):
            url = f"https://evidence{i}.example.org/notes"
            ident = digest([url, text])[:16]
            via = ["records-import"] if topic in ("payment", "feasibility") else ["exa"]
            rows.append({"id": ident, "url": url, "via": via, "text": text})
            findings.append(
                {
                    "id": ident,
                    "topic": topic,
                    "publisher": f"Publisher {i}",
                    "excerpt": text,
                    "observed": str(TODAY),
                    "interpretation": "Private conclusion",
                    "verified": True,
                    "stance": "support",
                }
            )
        evidence = {"brief": self.brief, "sources": rows}
        return evidence, {"evidence": digest(evidence), "findings": findings}

    def test_verified_decision_and_stable_ids(self):
        evidence, review = self.evidence()
        report, plan = market.assess(evidence, review, TODAY)
        self.assertEqual(report["decision"], "consider_limited_pilot")
        self.assertEqual(report["gaps"], [])
        self.assertEqual(len(plan["tasks"]), 1)
        self.assertNotIn("Private conclusion", json.dumps(plan))
        tomorrow, later = market.assess(evidence, review, TODAY + dt.timedelta(days=1))
        self.assertEqual(tomorrow["decision_id"], report["decision_id"])
        self.assertEqual(later, plan)
        review["findings"][0]["stance"] = "against"
        disputed, updated = market.assess(evidence, review, TODAY)
        self.assertEqual(disputed["decision"], "investigate_counterevidence")
        self.assertEqual(disputed["counterevidence"], ["pain"])
        self.assertEqual(updated["tasks"][-1]["id"], plan["tasks"][-1]["id"])
        self.assertNotEqual(disputed["decision_id"], report["decision_id"])

    def test_exclusions_and_independence(self):
        evidence, review = self.evidence()
        findings = review["findings"]
        findings[1]["publisher"] = findings[0]["publisher"].upper()
        findings[2]["observed"] = str(TODAY - dt.timedelta(days=181))
        findings[3]["observed"] = str(TODAY - dt.timedelta(days=180))
        findings[4].update(verified=False, stance="against")
        report, _ = market.assess(evidence, review, TODAY)
        self.assertEqual(set(report["gaps"]), {"pain", "competition", "payment"})
        self.assertEqual(report["decision"], "gather_evidence")
        self.assertEqual(len(report["topics"]["competition"]["excluded"]), 1)
        self.assertEqual(report["topics"]["pain"]["supporting_publishers"], 1)

    def test_search_evidence_cannot_prove_payment_or_feasibility(self):
        for via in (["tinyfish"], ["records-import", "treg-import"]):
            for i in (4, 6):
                evidence, review = self.evidence()
                evidence["sources"][i]["via"] = via
                review["evidence"] = digest(evidence)
                with (
                    self.subTest(via=via, row=i),
                    self.assertRaisesRegex(ValueError, "direct"),
                ):
                    market.assess(evidence, review, TODAY)

    def test_review_integrity(self):
        evidence, review = self.evidence()
        for changes in [
            {"excerpt": "made up quote"},
            {"verified": 1},
            {"id": "unknown"},
            {"observed": str(TODAY + dt.timedelta(days=1))},
        ]:
            finding = dict(review["findings"][0], **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                market.assess(evidence, dict(review, findings=[finding]), TODAY)
        first = review["findings"][0]
        for other in (first, dict(first, topic="pricing")):
            with self.assertRaises(ValueError):
                market.assess(evidence, dict(review, findings=[first, other]), TODAY)
        evidence["sources"][0]["text"] += " Altered."
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            market.assess(evidence, review, TODAY)
        review["evidence"] = digest(evidence)
        with self.assertRaisesRegex(ValueError, "unknown citation"):
            market.assess(evidence, review, TODAY)
