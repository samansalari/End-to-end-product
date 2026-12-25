"""Offline unit tests for the opt-in real worker benchmark."""

import hashlib
import io
import json
import subprocess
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

    def test_existing_file_must_match_the_pinned_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cached.gguf"
            target.write_bytes(b"tess")
            with (
                patch.dict(real_eval.MODELS, {"test": self.spec}),
                patch.object(real_eval, "version", return_value=real_eval.BINDING),
                patch.object(
                    sys,
                    "argv",
                    ["eval", "--local", "--model", str(target), "--variant", "test"],
                ),
                patch.object(real_eval, "benchmark") as run,
                self.assertRaisesRegex(ValueError, "GGUF digest mismatch"),
            ):
                real_eval.main()
            run.assert_not_called()
            self.assertEqual(target.read_bytes(), b"tess")

    def test_unconditional_approval_fails(self):
        def approve(image, request, timeout):
            self.assertEqual(request["role"], "qa")
            self.assertNotIn("expected", request)
            self.assertNotIn("id", request)
            return {"pass": True, "report": "fixture"}

        result = real_eval.benchmark("fixture", approve, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["falsePass"], 10)
        self.assertEqual(result["falseReject"], 0)
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(len({r["id"] for r in result["cases"]}), 20)

    def test_unconditional_rejection_fails(self):
        result = real_eval.benchmark(
            "fixture", lambda *_: {"pass": False, "report": "fixture"}, self.spec
        )
        self.assertFalse(result["qualified"])
        self.assertEqual(result["falsePass"], 0)
        self.assertEqual(result["falseReject"], 10)

    def test_truncated_json_never_earns_credit(self):
        def truncated(*_):
            return json.loads('{"pass": false, "report": "')

        result = real_eval.benchmark("fixture", truncated, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["accuracy"], 0)
        self.assertEqual(result["invalidJSON"], 20)
        self.assertEqual(result["falseReject"], 0)
        self.assertEqual(result["falsePass"], 0)
        self.assertTrue(all(r["actual"] is None for r in result["cases"]))

    def test_preserve_original_controls(self):
        calls = []

        def approve(image, request, timeout):
            calls.append(request)
            self.assertEqual(timeout, 60)
            return {"pass": True, "report": "fixture"}

        original = real_eval.benchmark("fixture", approve, self.spec, "original")
        extended = real_eval.benchmark("fixture", approve, self.spec, "extended")
        self.assertEqual(len(original["cases"]), 8)
        self.assertEqual(extended["cases"][:8], original["cases"])
        self.assertEqual(calls[:8], calls[8:16])
        self.assertEqual(len({json.dumps(x, sort_keys=True) for x in calls}), 20)

    def test_bad_schema_and_timeout_continue(self):
        calls = iter([{"pass": 1, "report": "wrong type"}, None, {"pass": False}])

        def broken(image, request, timeout):
            reply = next(calls, {"pass": True, "report": "fixture"})
            if reply is None:
                raise subprocess.TimeoutExpired("worker", timeout)
            return reply

        result = real_eval.benchmark("fixture", broken, self.spec)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["invalidSchema"], 2)
        self.assertEqual(result["timeouts"], 1)
        self.assertEqual(result["cases"][1]["error"], "timeout")
        self.assertEqual(result["falsePass"], 8)
        self.assertEqual(result["falseReject"], 0)
        self.assertEqual(result["accuracy"], 9 / 20)

    def test_worker_launch_failure_is_a_runtime_error(self):
        def no_runtime(*_):
            raise FileNotFoundError("docker")

        with self.assertRaises(FileNotFoundError):
            real_eval.benchmark("fixture", no_runtime, self.spec)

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
