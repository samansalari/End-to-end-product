import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import studio


class Production(unittest.TestCase):
    def setUp(self):
        # macOS commonly exposes $TMPDIR via /var -> /private/var.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.root / "out"
        self.brief = json.loads((studio.STUDIO / "orbit.json").read_bytes())

    def test_offline_svg_and_approval(self):
        self.brief["medium"] = "logo"
        preview = studio.produce(self.brief, self.out)
        self.assertFalse(self.out.exists())
        self.brief["scenes"][0]["caption"] = "</title><script>alert(1)</script>"
        with self.assertRaisesRegex(ValueError, "approval mismatch"):
            studio.produce(self.brief, self.out, approve=preview["approval"])
        token = studio.produce(self.brief, self.out)["approval"]
        result = studio.produce(self.brief, self.out, approve=token)
        svg = self.out / "media/logo-01.svg"
        self.assertEqual(studio.sha(svg), result["outputs"][svg.name])
        self.assertEqual(
            ET.parse(svg).find("{*}title").text, self.brief["scenes"][0]["caption"]
        )
        self.assertNotIn("<script>", svg.read_text())
        with self.assertRaises(ValueError):
            studio.produce(self.brief, self.out, approve=token)

    def test_reject_command_and_palette_injection(self):
        for patch_dict in (
            {"command": "exec"},
            {"palette": ["pink", "black", "url(x)"]},
        ):
            with self.assertRaises(ValueError):
                studio.produce(dict(self.brief, **patch_dict), self.out)

    def test_three_project_lock_and_local_bundle(self):
        root = self.root / "node_modules/three"
        (root / "build").mkdir(parents=True)
        for f in studio.THREE:
            (root / f).write_text("test")
        (root / "package.json").write_text('{"version":"0.188.0"}')
        lock = self.root / "package-lock.json"
        lock.write_text('{"packages":{"node_modules/three":{"version":"0.188.0"}}}')
        cfg = self.root / "cfg.json"
        cfg.write_text(
            json.dumps({"root": str(self.root), "lock_sha256": studio.sha(lock)})
        )
        cfg.chmod(0o600)
        for mode in ("game", "3d"):
            brief = dict(self.brief, medium=mode)
            out = self.root / mode
            approval = studio.produce(brief, out, toolchain=cfg)["approval"]
            studio.produce(brief, out, toolchain=cfg, approve=approval)
            page = (out / "media/index.html").read_text()
            self.assertIn('data-mode="' + mode + '"', page)
            self.assertNotIn("https:", page)
            self.assertTrue((out / "media/LICENSE").exists())
        lock.write_text("{}")
        with self.assertRaisesRegex(ValueError, "lock mismatch"):
            studio.produce(self.brief, self.out, toolchain=cfg)

    def test_reject_aliased_toolchain_root(self):
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        cfg = self.root / "cfg.json"
        cfg.write_text(json.dumps({"root": str(alias), "lock_sha256": "0" * 64}))
        cfg.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "absolute toolchain root"):
            studio.tools(cfg, False)

    def test_refuse_panel_changed_since_preview(self):
        brief = json.loads((studio.STUDIO / "example.json").read_bytes())
        for n in (1, 2):
            (self.root / f"panel-{n:02}.png").write_bytes(b"image")
        with (
            patch.object(studio, "tools", return_value={}),
            patch.object(studio, "render") as render,
        ):
            args = {"panels": self.root, "toolchain": self.root / "cfg.json"}
            token = studio.produce(brief, self.out, **args)["approval"]
            (self.root / "panel-01.png").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "approval mismatch"):
                studio.produce(brief, self.out, approve=token, **args)
            render.assert_not_called()
