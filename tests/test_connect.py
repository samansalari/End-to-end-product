import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/yap-to-product"
sys.path.insert(0, str(PLUGIN / "scripts"))
import connect


class Connect(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.keys = self.home / "private" / "keys.env"

    def cli(self, *args, default=False, ok=True):
        command = [sys.executable, "-IB", str(PLUGIN / "scripts/connect.py")]
        if not default:
            command.extend(["--file", str(self.keys)])
        result = subprocess.run(
            [*command, *args],
            cwd=self.home,
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout + result.stderr

    def test_private_init_status_no_overwrite(self):
        log = self.cli("init")
        self.assertEqual(stat.S_IMODE(self.keys.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o600)
        values = connect.read(self.keys)
        self.assertEqual(set(values), {"YAP_WEBHOOK_SECRET"})
        secret = values["YAP_WEBHOOK_SECRET"]
        self.assertRegex(secret, "^[0-9a-f]{64}$")
        self.assertNotIn(secret, log)
        saved = self.keys.read_bytes()
        self.cli("init", ok=False)
        self.assertEqual(self.keys.read_bytes(), saved)
        report = self.cli("status")
        self.assertNotIn(secret, report)
        status = json.loads(report)
        self.assertEqual(set(status), connect.ALL)
        self.assertEqual(status["YAP_WEBHOOK_SECRET"], "configured")
        self.assertEqual(status["JUICE_API_KEY"], "missing")

    def test_default_file_and_real_offline_preview(self):
        self.cli("init", default=True)
        default = self.home / ".config/yap-to-product/keys.env"
        secret = connect.read(default)["YAP_WEBHOOK_SECRET"]
        brief = self.home / "brief.json"
        brief.write_text(json.dumps({"prompt": "Design the first screen"}))
        preview = self.cli("run", "juice", str(brief), "unused", default=True)
        self.assertTrue(json.loads(preview)["preview"])
        self.assertNotIn(secret, preview)
        self.assertFalse((self.home / "unused").exists())
        plan = self.cli(
            "run", "yap", str(PLUGIN / "example.json"), "preview", default=True
        )
        self.assertEqual(
            json.loads(plan)["plan"], json.loads((PLUGIN / "example.json").read_bytes())
        )
        self.assertNotIn(secret, plan)

    def test_private_file_and_parent_permissions(self):
        connect.init(self.keys)
        for path, mode in [(self.keys, 0o640), (self.keys.parent, 0o710)]:
            with self.subTest(path=path):
                original = stat.S_IMODE(path.stat().st_mode)
                path.chmod(mode)
                with self.assertRaises(ValueError):
                    connect.read(self.keys)
                path.chmod(original)
        other_uid = os.getuid() + 1
        for target in (self.keys, self.keys.parent):
            with (
                patch.object(connect.os, "getuid", return_value=other_uid),
                self.assertRaises(ValueError),
            ):
                connect.secure(target.stat(), folder=target.is_dir())

    def test_no_symlinks_or_hardlinks(self):
        connect.init(self.keys)
        link = self.home / "linked"
        link.symlink_to(self.keys.parent, target_is_directory=True)
        with self.assertRaises((ValueError, OSError)):
            connect.read(link / self.keys.name)
        with self.assertRaises((ValueError, OSError)):
            connect.init(link / "new.env")
        self.assertFalse((self.keys.parent / "new.env").exists())
        named = self.keys.with_name("linked.env")
        named.symlink_to(self.keys)
        with self.assertRaises((ValueError, OSError)):
            connect.read(named)
        with self.assertRaises((ValueError, OSError)):
            connect.init(named)
        self.keys.with_name("copy.env").hardlink_to(self.keys)
        with self.assertRaises(ValueError):
            connect.read(self.keys)

    def test_literal_values_only_and_sanitized_errors(self):
        connect.init(self.keys)
        literal = "abc=$HOME:$(pwd):%2F!#"
        self.keys.write_text("EXA_API_KEY=" + literal + "\n")
        self.assertEqual(connect.read(self.keys), {"EXA_API_KEY": literal})
        self.assertNotIn(literal, self.cli("status"))
        for invalid in [
            "BAD_NAME=private-test",
            "export EXA_API_KEY=private-test",
            "EXA_API_KEY='private-test'",
            "EXA_API_KEY=one\nEXA_API_KEY=private-test",
            "EXA_API_KEY=private-test #comment",
            "EXA_API_KEY=" + "x" * 33000,
        ]:
            self.keys.write_text(invalid)
            report = self.cli("status", ok=False)
            self.assertNotIn("private-test", report)

    def test_isolate_credentials(self):
        keys = {k: "from-private-file-" + k for k in connect.ALL}
        cases = [
            (
                "market",
                ["discover", "b", "d", "--live", "exa", "--live=parallel"],
                {"EXA_API_KEY", "PARALLEL_API_KEY"},
            ),
            ("market", ["assess", "b", "d"], set()),
            ("competition", ["--live=tinyfish"], {"TINYFISH_API_KEY"}),
            ("juice", ["brief", "design"], set()),
            ("juice", ["brief", "design", "--live"], {"JUICE_API_KEY"}),
            ("studio", ["brief", "output"], set()),
            ("hooks", ["plan", "listen"], {"YAP_WEBHOOK_SECRET"}),
            ("railway", ["owner/repo"], {"RAILWAY_TOKEN", "YAP_WEBHOOK_SECRET"}),
            ("yap", ["plan", "preview"], set()),
            ("yap", ["plan", "sync"], {"YAP_GITHUB_TOKEN"}),
        ]
        with patch.dict(
            os.environ,
            {
                "HOME": str(self.home),
                "JUICE_API_KEY": "ambient",
                "OTHER_TOKEN": "unrelated",
                "PYTHONPATH": "ignore",
            },
            clear=True,
        ):
            for module, args, names in cases:
                with self.subTest(module=module, args=args):
                    env = connect.environment(keys, module, args)
                    self.assertEqual(
                        env, {"HOME": str(self.home), **{k: keys[k] for k in names}}
                    )
            env = connect.environment(keys, "protected", ["p", "webhook-check", "52"])
            self.assertEqual(
                env,
                {"HOME": str(self.home), "YAP_GITHUB_TOKEN": keys["YAP_HOOK_TOKEN"]},
            )
            with self.assertRaises(ValueError):
                connect.environment(keys, "../arbitrary", [])

    def test_refuse_relative_and_plugin_paths(self):
        for path in (Path("keys.env"), PLUGIN / "keys.env.example"):
            self.keys = path
            self.cli("status", ok=False)
