import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/yap-to-product"
sys.path.insert(0, str(PLUGIN / "scripts"))
import economics as econ

EXAMPLE = PLUGIN / "skills/market-research/model.example.json"


class Economics(unittest.TestCase):
    def setUp(self):
        self.model = econ.read(EXAMPLE)
        self.inputs = self.model["inputs"]

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result.json"
            cmd = [
                sys.executable,
                "-I",
                "-B",
                PLUGIN / "scripts/economics.py",
                EXAMPLE,
                out,
            ]
            subprocess.run(cmd, check=True, capture_output=True)
            results = json.loads(out.read_text())["scenarios"]
            self.assertNotEqual(
                subprocess.run(cmd, check=False, capture_output=True).returncode, 0
            )
        base = results["base"]
        self.assertEqual(
            base["annual_market"],
            {
                "tam": {"accounts": 10000, "revenue": "12000000.00"},
                "sam": {"accounts": 2000, "revenue": "2400000.00"},
                "som": {"accounts": 150, "revenue": "180000.00"},
            },
        )
        self.assertEqual(base["break_even_accounts"], 91)
        self.assertEqual(base["monthly_result_at_som"], "3250.00")
        self.assertEqual(base["contribution_ltv"], "1400.00")
        self.assertEqual(base["cac_payback_months"], "4.29")
        self.assertTrue(base["capacity_limited"])
        self.assertFalse(results["low"]["covers_costs_at_som"])
        self.assertEqual(results["high"]["annual_market"]["som"]["accounts"], 200)

    def test_zero_denominators_and_losses(self):
        self.inputs["monthly_churn"]["value"] = 0
        self.inputs["monthly_price"]["value"] = 0
        result = econ.analyze(self.model)["scenarios"]["base"]
        for key in (
            "contribution_ltv",
            "ltv_to_cac",
            "cac_payback_months",
            "break_even_accounts",
            "contribution_margin_pct",
        ):
            self.assertIsNone(result[key])
        self.assertFalse(result["covers_costs_at_som"])

    def test_invalid_values(self):
        for key, val in [
            ("total_accounts", 1),
            ("monthly_churn", "1.1"),
            ("cac", "NaN"),
            ("capture_rate", True),
            ("capacity_accounts", "1.5"),
            ("monthly_price", 0.1),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                model = econ.read(EXAMPLE)
                model["inputs"][key]["value"] = val
                econ.analyze(model)

    def test_evidence_link(self):
        text = "The subscription costs USD 100."
        url = "https://vendor.example.org/plans"
        ident = econ.digest([url, text])[:16]
        evidence = {"sources": [{"text": text, "url": url, "id": ident}]}
        self.inputs["monthly_price"] = {
            "value": 100,
            "source_id": ident,
            "observed": "2024-12-31",
            "excerpt": text,
            "basis": "One subscription per account.",
        }
        with self.assertRaises(ValueError):
            econ.analyze(self.model)
        result = econ.analyze(self.model, evidence)["scenarios"]["base"]
        self.assertEqual(result["provenance"]["monthly_price"]["age_days"], 1)
        self.assertNotIn("monthly_price", result["assumptions"])
        self.inputs["monthly_price"]["excerpt"] = "fabricated quote"
        with self.assertRaises(ValueError):
            econ.analyze(self.model, evidence)
