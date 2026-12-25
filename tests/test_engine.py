import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/yap-to-product/scripts"))
from yap import CHECKS, STEPS, execute, validate

SHA = "a" * 40


class Engine(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((ROOT / "example.json").read_text())
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.token = validate(self.plan)
        self.do("init", approval=self.token)

    def do(self, a, k="catalog", p=None, approval=""):
        return execute(self.db, self.plan, a, k, {} if p is None else p, approval)

    def travel(self, target):
        for a in STEPS[1:]:
            self.do(
                a, p={f: SHA if f == "commit" else "pass:run-123" for f in CHECKS[a]}
            )
            if a == target:
                return

    def test_full(self):
        self.travel("accept")
        self.assertEqual(
            self.do("start", "search", {"branch": "feature"})["stage"], "start"
        )

    def test_dependency(self):
        with self.assertRaises(ValueError):
            self.do("start", "search", {"branch": "feature"})

    def test_skip(self):
        with self.assertRaises(ValueError):
            self.do("live")

    def test_scope(self):
        self.plan["project"] = "OTHER"
        with self.assertRaises(ValueError):
            self.do("status")

    def test_changed_plan(self):
        self.plan["tasks"][0]["title"] = "changed"
        with self.assertRaises(ValueError):
            self.do("init", approval=self.token)

    def test_bad_plans(self):
        t = self.plan["tasks"][0]
        for field, bad in [
            ("id", "search"),
            ("needs", ["search"]),
            ("needs", ["unknown"]),
            ("criteria", []),
            ("title", " "),
        ]:
            old = t[field]
            t[field] = bad
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                validate(self.plan)
            t[field] = old

    def test_all_required(self):
        for a in STEPS[1:]:
            good = {f: SHA if f == "commit" else "pass:ref" for f in CHECKS[a]}
            for f in good:
                with self.subTest(a=a, field=f), self.assertRaises(ValueError):
                    self.do(a, p={k: v for k, v in good.items() if k != f})
            self.do(a, p=good)

    def test_negative_evidence(self):
        self.travel("start")
        with self.assertRaises(ValueError):
            self.do("built", p={"commit": SHA, "build": "failure:run"})
        self.assertEqual(len(self.do("audit")), 2)

    def test_wrong_sha(self):
        self.travel("built")
        with self.assertRaises(ValueError):
            self.do(
                "verify",
                p=dict(
                    commit="b" * 40,
                    tests="pass:x",
                    security="pass:y",
                    acceptance="pass:z",
                ),
            )

    def test_rework(self):
        self.travel("release")
        self.assertIsNone(self.do("rework", p={"reason": "new code"})["commit"])
        with self.assertRaises(ValueError):
            self.do("live")

    def test_reservation(self):
        with self.assertRaises(ValueError):
            self.do("reserve")
        s = self.do("reserve", approval=self.token)
        with self.assertRaises(ValueError):
            self.do("reserve", approval=self.token)
        p = dict(repo=self.plan["repo"], marker=s["marker"], issue="OTHER-123")
        with self.assertRaises(ValueError):
            self.do("bind", p=p)
        p["issue"] = "org/repo#1"
        self.do("bind", p=p)
        p["marker"] = self.do("reserve", "search", approval=self.token)["marker"]
        with self.assertRaises(ValueError):
            self.do("bind", "search", p)

    def test_parallel_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state"

            def run(a):
                db = sqlite3.connect(path)
                try:
                    return execute(db, self.plan, a, "catalog", {}, self.token)
                except ValueError:
                    return None
                finally:
                    db.close()

            run("init")
            with ThreadPoolExecutor(4) as pool:
                self.assertEqual(
                    sum(bool(x) for x in pool.map(run, ["reserve"] * 4)), 1
                )
            self.assertEqual(run("status")["catalog"]["sync"], "uncertain")

    def test_preview(self):
        self.assertEqual(self.do("preview")["digest"], self.token)
        self.assertEqual(len(self.do("audit")), 1)
