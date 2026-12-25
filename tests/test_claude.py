"""Exercise the packaged plugin from a different project and profile."""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/yap-to-product"
sys.path.insert(0, str(PLUGIN / "scripts"))
import connect
import local_setup


class LocalClaude(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "Private Home"
        self.home.mkdir()
        self.cwd = root / "پروژه test"
        self.cwd.mkdir()
        self.plugin = root / "Installed Plugins" / PLUGIN.name
        shutil.copytree(
            PLUGIN, self.plugin, ignore=shutil.ignore_patterns("__pycache__")
        )
        self.keys = self.home / ".config/yap-to-product/keys.env"

    def launch(self, *args, ok=True):
        result = subprocess.run(
            ["/bin/sh", str(self.plugin / "scripts/claude.sh"), *args],
            cwd=self.cwd,
            env={
                "HOME": str(self.home),
                "PATH": os.environ["PATH"],
                "LANG": "en_US.UTF-8",
            },
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout + result.stderr

    def test_installed_offline_product_flow(self):
        self.assertTrue((self.plugin / "skills/start/SKILL.md").exists())
        result = json.loads(self.launch("setup"))
        self.assertEqual(result["services"]["juice"], "missing")
        self.assertEqual(set(result["services"]), set(local_setup.SERVICES))
        saved = self.keys.read_bytes()
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o600)
        self.launch("setup")
        self.assertEqual(saved, self.keys.read_bytes())
        self.launch(
            "run",
            "creative",
            self.plugin / "skills/creative-studio/example.json",
            "draft",
        )
        self.assertTrue((self.cwd / "draft/storyboard.excalidraw").is_file())
        preview = json.loads(self.launch("run", "juice", "draft/brief.json", "design"))
        self.assertTrue(preview["preview"])
        self.assertFalse((self.cwd / "design").exists())
        plan = json.loads(self.launch("run", "yap", "draft/plan.json", "preview"))
        self.assertRegex(plan["digest"], r"^[0-9a-f]{64}$")
        self.assertTrue(plan["plan"]["tasks"])
        self.launch(
            "run",
            "economics",
            self.plugin / "skills/market-research/model.example.json",
            "economics.json",
        )
        self.assertTrue((self.cwd / "economics.json").is_file())
        self.assertFalse((self.plugin / "draft").exists())

    def test_mac_private_dialog_redaction_and_replace(self):
        self.launch("setup")
        initial = connect.read(self.keys)
        token = "example$!opaque-key"
        response = subprocess.CompletedProcess([], 0, stdout=(token + "\n").encode())
        output = io.StringIO()
        with (
            patch.object(sys, "platform", "darwin"),
            patch("local_setup.subprocess.run", return_value=response) as run,
            redirect_stdout(output),
        ):
            local_setup.configure(self.keys, "juice", connect.read)
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/osascript")
            self.assertNotIn(token, str(run.call_args))
            self.assertIn("with hidden answer", run.call_args.args[0][2])
        self.assertNotIn(token, output.getvalue())
        self.assertEqual(connect.read(self.keys), {**initial, "JUICE_API_KEY": token})
        self.assertEqual(stat.S_IMODE(self.keys.stat().st_mode), 0o600)
        self.assertNotIn(token, self.launch("setup"))
        with patch("local_setup.ask", return_value=b"different"):
            local_setup.configure(self.keys, "juice", connect.read)
        self.assertNotIn(token, self.keys.read_text())
        self.assertEqual(connect.read(self.keys)["JUICE_API_KEY"], "different")

    def test_cancel_invalid_value_and_unknown_fields(self):
        self.launch("setup")
        saved = self.keys.read_bytes()
        for code, value in (
            (1, b"cancelled"),
            (0, b"\n"),
            (0, b"one\nEXA_API_KEY=fake\n"),
            (0, b"token with spaces\n"),
        ):
            with (
                patch.object(sys, "platform", "darwin"),
                patch(
                    "local_setup.subprocess.run",
                    return_value=subprocess.CompletedProcess([], code, stdout=value),
                ),
                self.assertRaises(ValueError),
            ):
                local_setup.configure(self.keys, "github", connect.read)
        for args in (
            ["juice", "unexpected-value"],
            ["YAP_COOLIFY_TOKEN"],
            ["../../other"],
        ):
            self.assertNotIn(
                "unexpected-value", self.launch("configure", *args, ok=False)
            )
        self.assertEqual(saved, self.keys.read_bytes())

    def test_concurrent_change_survives(self):
        self.launch("setup")

        def replace(_):
            self.keys.write_text("EXA_API_KEY=new\n")
            return b"would-overwrite"

        with (
            patch("local_setup.ask", side_effect=replace),
            self.assertRaises(ValueError),
        ):
            local_setup.configure(self.keys, "exa", connect.read)
        self.assertEqual(connect.read(self.keys), {"EXA_API_KEY": "new"})

    def test_comfy_read_only_no_device_output(self):
        data = {"system": {"private": "never-display"}, "devices": []}
        with (
            patch("comfy.fetch", return_value=data) as fetch,
            redirect_stdout(io.StringIO()) as report,
        ):
            local_setup.check_comfy()
            fetch.assert_called_once_with("/system_stats")
            self.assertNotIn("never-display", report.getvalue())
        with (
            patch("comfy.fetch", return_value={}),
            self.assertRaisesRegex(ValueError, "Could not verify"),
        ):
            local_setup.check_comfy()

    @unittest.skipUnless(
        sys.platform == "darwin", "requires the macOS AppleScript compiler"
    )
    def test_real_apple_script_compilation_without_prompt(self):
        subprocess.run(
            [
                "/usr/bin/osacompile",
                "-o",
                str(self.cwd / "prompt.scpt"),
                "-e",
                local_setup.DIALOG,
            ],
            check=True,
            timeout=20,
        )


if __name__ == "__main__":
    unittest.main()
