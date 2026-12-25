import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugins/yap-to-product/scripts"
sys.path.insert(0, str(SCRIPTS))

import creative
from yap import validate


class Studio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / "output"
        self.example = creative.STUDIO / "example.json"
        self.brief = json.loads(self.example.read_text(encoding="utf-8"))

    def test_routing(self):
        sources = set()
        for medium in ("motion", "promo", "vfx", "logo", "game", "3d"):
            with self.subTest(medium=medium):
                brief = dict(self.brief, medium=medium)
                if medium not in creative.TIMED:
                    brief.pop("fps")
                    brief["scenes"] = [{"visual": "Overview", "caption": "Try it"}]
                out = self.output.with_name(medium)
                creative.build(brief, out)
                validate(json.loads((out / "plan.json").read_text()))
                design = json.loads((out / "brief.json").read_text())
                self.assertIn(brief["goal"], design["prompt"])
                self.assertIsNone(design["juice_sha256"])
                self.assertEqual(design["references"][0]["name"], "Unslop")
                for ref in design["references"]:
                    self.assertIn(medium, ref["media"])
                    self.assertRegex(
                        ref["source"],
                        r"^https://github\.com/[^/]+/[^/]+/tree/[0-9a-f]{40}$",
                    )
                    sources.add(ref["source"])
                self.assertEqual(
                    (out / "timeline.json").is_file(), medium in creative.TIMED
                )
                self.assertEqual(
                    (out / "remotion.jsx").is_file(), medium in creative.TIMED
                )
        self.assertEqual(len(sources), 15)

    def test_cli(self):
        design = self.output.with_suffix(".html")
        design.write_bytes(b"<html>board</html>")
        cmd = [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPTS / "creative.py"),
            str(self.example),
            str(self.output),
            "--juice-html",
            str(design),
        ]
        subprocess.run(cmd, check=True)
        data = json.loads((self.output / "brief.json").read_text())
        self.assertEqual(
            data["juice_sha256"], hashlib.sha256(design.read_bytes()).hexdigest()
        )
        cards = json.loads((self.output / "storyboard.excalidraw").read_text())
        self.assertEqual(cards["type"], "excalidraw")
        self.assertEqual(len({elem["id"] for elem in cards["elements"]}), 4)
        self.assertEqual(
            subprocess.run(cmd, check=False, capture_output=True).returncode, 2
        )
        self.assertEqual(json.loads((self.output / "brief.json").read_text()), data)

    def test_timing_and_caption_encoding(self):
        self.brief["scenes"][0].update(caption="می‌توان <b> & -->", frames=1)
        self.brief["scenes"][1]["frames"] = 29
        creative.build(self.brief, self.output)
        captions = (self.output / "captions.vtt").read_text(encoding="utf-8")
        self.assertIn("می‌توان &lt;b&gt; &amp; --&gt;", captions)
        self.assertIn("00:00:00.033 --> 00:00:01.000", captions)
        cuts = json.loads((self.output / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(cuts["total_frames"], 30)
        self.assertEqual(
            cuts["cuts"][1]["start_frame"], cuts["cuts"][0]["end_exclusive"]
        )

    def test_composition_contains_only_fixed_local_assets_and_timing(self):
        self.brief["scenes"][0].update(
            visual="https://example.invalid/image.png", caption="</script>unsafe"
        )
        creative.build(self.brief, self.output)
        code = (self.output / "remotion.jsx").read_text()
        self.assertNotIn("unsafe", code)
        self.assertNotIn("https:", code)
        self.assertNotIn("__YAP_TRACK__", code)
        self.assertIn("staticFile(asset)", code)
        track = json.loads(code.split("const track = ", 1)[1].split(";", 1)[0])
        self.assertEqual(track["fps"], 30)
        self.assertEqual(track["total_frames"], 210)
        self.assertEqual(
            track["panels"],
            [
                {"asset": "panel-01.png", "start": 0, "frames": 90},
                {"asset": "panel-02.png", "start": 90, "frames": 120},
            ],
        )

    def test_reject_invalid_before_write(self):
        for patch in (
            {"repo": "bad"},
            {"medium": "logo"},
            {"width": False},
            {"fps": 0},
            {"scenes": []},
            {"command": "run"},
            {"scenes": [dict(self.brief["scenes"][0], caption="a\nb")]},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                creative.build(dict(self.brief, **patch), self.output)
        self.assertFalse(self.output.exists())
