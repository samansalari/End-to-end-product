import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import operations as ops


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.old = "a" * 40
        self.new = "b" * 40
        for sha in (self.old, self.new):
            d = self.root / sha
            d.mkdir()
            (d / "REVISION").write_text(sha)
        (self.root / "current").symlink_to(self.new)

    def test_rollback(self):
        def probe(host, path):
            return dict(
                status="ok", commit=(self.root / "current/REVISION").read_text()
            )

        with (
            patch.object(ops, "get", side_effect=probe) as get,
            patch.object(ops.time, "sleep"),
        ):
            ops.rollback(self.root, "test", self.new, self.old)
            self.assertEqual(get.call_count, 3)
            self.assertEqual(os.readlink(self.root / "current"), self.old)

    def test_rollback_bad_health(self):
        with patch.object(ops, "get", return_value={}), self.assertRaises(RuntimeError):
            ops.rollback(self.root, "test", self.new, self.old)

    def test_unexpected_revision(self):
        with self.assertRaises(ValueError):
            ops.switch(self.root, self.old, self.new)

    def test_missing_target(self):
        with self.assertRaises(ValueError):
            ops.switch(self.root, self.new, "c" * 40)

    def test_monitor_regression(self):
        with (
            patch.object(
                ops, "get", side_effect=[{"status": "ok", "commit": self.new}, {}]
            ),
            self.assertRaises(ValueError),
        ):
            ops.monitor("test", self.new, 2, 0)
