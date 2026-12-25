"""Offline unit tests for the opt-in real worker benchmark."""

import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import real_eval


class RealEvaluation(unittest.TestCase):
    spec = real_eval.Model("test", "test", hashlib.sha256(b"test").hexdigest(), 4)

    def test_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "verified"
            real_eval.stage_model(io.BytesIO(b"test"), target, self.spec)
            self.assertEqual(target.read_bytes(), b"test")
            for i, invalid in enumerate([b"t", b"tess", b"tests"]):
                with self.assertRaises(ValueError):
                    real_eval.stage_model(
                        io.BytesIO(invalid), Path(tmp) / str(i), self.spec
                    )

    def test_unconditional_approval_fails(self):
        def approve(image, request, timeout):
            self.assertEqual(request["role"], "qa")
            self.assertNotIn("expected", request)
            self.assertNotIn("id", request)
            return {"pass": True, "report": "fixture"}

        result = real_eval.benchmark("fixture", approve, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["falsePass"], 4)
        self.assertEqual(result["falseReject"], 0)
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(len({r["id"] for r in result["cases"]}), 8)

    def test_unconditional_rejection_fails(self):
        result = real_eval.benchmark("fixture", lambda *_: {"pass": False}, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["falsePass"], 0)
        self.assertEqual(result["falseReject"], 4)

    def test_truncated_json_never_earns_credit(self):
        def truncated(*_):
            return json.loads('{"pass": false, "report": "')

        result = real_eval.benchmark("fixture", truncated, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["accuracy"], 0)
        self.assertEqual(result["invalidJSON"], 8)
        self.assertEqual(result["falseReject"], 0)
        self.assertEqual(result["falsePass"], 0)
        self.assertTrue(all(r["actual"] is None for r in result["cases"]))

    def test_invalid_worker_reply(self):
        for reply in [{"pass": 1, "report": "ok"}, {"pass": True, "report": " "}]:
            with (
                patch.object(
                    real_eval.subprocess,
                    "check_output",
                    return_value=json.dumps(reply).encode(),
                ),
                self.assertRaises(ValueError),
            ):
                real_eval.local_worker("unused", {}, 1)
