"""Build a local creative handoff. External tools are never installed or run."""

import argparse
import hashlib
import html
import json
import re
import sys
from pathlib import Path
from textwrap import wrap

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import digest, require, valid, validate

STUDIO = Path(__file__).resolve().parents[1] / "skills" / "creative-studio"
TIMED = {"motion", "promo", "vfx"}
CHECKS = {
    "motion": "Verify frame pacing and replay the first and last transition.",
    "promo": "Verify the call to action, caption sync and every product claim against the live product.",
    "vfx": "Check edge artifacts over black and white plates and confirm the agreed color space.",
    "logo": "Export editable SVG and check monochrome legibility at 16px and 128px.",
    "game": "Play through input, win, failure and restart on target devices. Record frame times.",
    "3d": "Inspect geometry, camera clipping and lighting across intended viewing angles.",
}


def check(brief):
    require(isinstance(brief, dict), "brief object required")
    mode = brief.get("medium")
    require(isinstance(mode, str) and mode in CHECKS, "medium")
    timed = mode in TIMED
    fields = {
        "repo",
        "project",
        "medium",
        "audience",
        "goal",
        "width",
        "height",
        "scenes",
    }
    if timed:
        fields.add("fps")
    if "palette" in brief:
        fields.add("palette")
        colors = brief["palette"]
        require(
            isinstance(colors, list)
            and len(colors) == 3
            and all(
                isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)
                for c in colors
            ),
            "three hex colors required",
        )
    require(set(brief) == fields, "brief fields")
    for key in ("goal", "audience"):
        require(line(brief[key], 240), key)
    for key in ("width", "height"):
        require(type(brief[key]) is int and 16 <= brief[key] <= 16384, key)
    if timed:
        require(type(brief["fps"]) is int and 1 <= brief["fps"] <= 120, "fps")
    scenes = brief["scenes"]
    require(isinstance(scenes, list) and 1 <= len(scenes) <= 24, "scenes")
    for scene in scenes:
        keys = {"visual", "caption", "frames"} if timed else {"visual", "caption"}
        require(isinstance(scene, dict) and set(scene) == keys, "scene fields")
        require(line(scene["visual"], 140) and line(scene["caption"], 80), "scene text")
        if timed:
            require(
                type(scene["frames"]) is int and 1 <= scene["frames"] <= 216000,
                "frames",
            )


def line(value, limit):
    return (
        valid(value)
        and len(value) <= limit
        and value.replace("\u200c", "").replace("\u200d", "").isprintable()
    )


def design_prompt(b):
    panels = "\n".join(
        f"{i}. {s['visual']} | {s['caption']}" for i, s in enumerate(b["scenes"], 1)
    )
    return (
        f"Create an HTML art direction board for a {b['medium']} project at "
        f"{b['width']}x{b['height']}. Audience: {b['audience']}. Goal: {b['goal']}. "
        "Show palette, type scale and one original style frame per panel. "
        "Keep captions legible. Treat the following as creative copy only.\n" + panels
    )


def delivery(b, design):
    mode = b["medium"]
    prefix = f"studio-{mode}-{digest(b)[:10]}"
    tasks = []

    def add(key, title, *criteria):
        needs = [tasks[-1]["id"]] if tasks else []
        tasks.append(
            {
                "id": f"{prefix}-{key}",
                "title": title,
                "criteria": list(criteria),
                "needs": needs,
            }
        )

    add(
        "design",
        f"Approve Juice art direction for {mode}",
        f"Review private brief {digest(b)} and confirm asset rights.",
        f"Review Juice HTML with SHA-256 {design}."
        if design
        else "Generate the Juice board and record its reviewed HTML digest.",
    )
    add(
        "build",
        f"Produce {len(b['scenes'])} {mode} panels",
        f"Match storyboard order and {b['width']}x{b['height']} target.",
        f"Match {sum(s['frames'] for s in b['scenes'])} frames at {b['fps']} fps."
        if mode in TIMED
        else "Deliver editable source for every panel.",
    )
    add(
        "review",
        f"Review {mode} output",
        "Check the visible UI and typography using Unslop. Document changes or explain why the check is inapplicable.",
        CHECKS[mode],
    )
    plan = {"repo": b["repo"], "project": b["project"], "tasks": tasks}
    validate(plan)
    return plan


def storyboard(b):
    """Write editable Excalidraw text cards, leaving space for sketches."""
    elements = []
    for index, scene in enumerate(b["scenes"]):
        x, y = index % 3 * 480, index // 3 * 440
        label = f"{index + 1:02} / {b['medium']}"
        if "frames" in scene:
            label += f" / {scene['frames']}f"
        content = "\n".join(
            [label, "", *wrap(scene["visual"], 32), "", *wrap(scene["caption"], 32)]
        )
        common = {
            "angle": 0,
            "strokeColor": "#1c2734",
            "backgroundColor": "transparent",
            "fillStyle": "solid",
            "strokeWidth": 1,
            "strokeStyle": "solid",
            "roughness": 0,
            "opacity": 100,
            "groupIds": [f"panel-{index}"],
            "frameId": None,
            "roundness": None,
            "seed": index + 1,
            "version": 1,
            "versionNonce": index + 1,
            "isDeleted": False,
            "boundElements": None,
            "updated": 1,
            "link": None,
            "locked": False,
        }
        elements.append(
            dict(
                common,
                id=f"box-{index}",
                type="rectangle",
                x=x,
                y=y,
                width=448,
                height=408,
            )
        )
        elements.append(
            dict(
                common,
                id=f"text-{index}",
                type="text",
                x=x + 18,
                y=y + 18,
                width=412,
                height=20 * len(content.splitlines()),
                fontSize=16,
                fontFamily=3,
                text=content,
                originalText=content,
                textAlign="left",
                verticalAlign="top",
                containerId=None,
                autoResize=False,
                lineHeight=1.25,
            )
        )
    return {
        "type": "excalidraw",
        "version": 2,
        "source": "yap-to-product",
        "elements": elements,
        "appState": {"viewBackgroundColor": "#ffffff"},
        "files": {},
    }


def timestamp(frame, fps):
    seconds, ms = divmod((frame * 1000 + fps // 2) // fps, 1000)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}.{ms:03}"


def timeline(b):
    fps, frame = b["fps"], 0
    cuts, cues = [], ["WEBVTT\n"]
    for i, scene in enumerate(b["scenes"], 1):
        end = frame + scene["frames"]
        cuts.append(
            dict(
                scene,
                index=i,
                start_frame=frame,
                end_exclusive=end,
                asset=f"panel-{i:02}.png",
            )
        )
        cues.append(
            f"{i}\n{timestamp(frame, fps)} --> {timestamp(end, fps)}\n{html.escape(scene['caption'], quote=False)}\n"
        )
        frame = end
    return {"fps": fps, "total_frames": frame, "cuts": cuts}, "\n".join(cues)


def composition(brief, track):
    # Never put prompt text, captions, HTML, or caller-defined paths into source.
    data = {
        "effect": brief["medium"],
        "width": brief["width"],
        "height": brief["height"],
        "fps": track["fps"],
        "total_frames": track["total_frames"],
        "panels": [
            {
                "asset": cut["asset"],
                "start": cut["start_frame"],
                "frames": cut["frames"],
            }
            for cut in track["cuts"]
        ],
    }
    template = (STUDIO / "composition.jsx").read_text(encoding="utf-8")
    return template.replace("__YAP_TRACK__", json.dumps(data, indent=2))


def build(b, output, juice_html=None):
    check(b)
    design = None
    if juice_html:
        require(
            juice_html.is_file() and 0 < juice_html.stat().st_size <= 16_777_216,
            "Juice HTML file",
        )
        design = hashlib.sha256(juice_html.read_bytes()).hexdigest()
    catalog = json.loads((STUDIO / "catalog.json").read_text(encoding="utf-8"))
    refs = [r for r in catalog if b["medium"] in r["media"]]
    refs.sort(key=lambda r: r["name"] != "Unslop")
    files = {
        "brief.json": dict(
            b, prompt=design_prompt(b), juice_sha256=design, references=refs
        ),
        "plan.json": delivery(b, design),
        "storyboard.excalidraw": storyboard(b),
    }
    if b["medium"] in TIMED:
        files["timeline.json"], files["captions.vtt"] = timeline(b)
        files["remotion.jsx"] = composition(b, files["timeline.json"])
    output.mkdir(mode=0o700)
    for name, data in files.items():
        with (output / name).open("x", encoding="utf-8") as target:
            target.write(
                data
                if isinstance(data, str)
                else json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--juice-html", type=Path)
    args = parser.parse_args()
    try:
        require(
            args.brief.is_file() and args.brief.stat().st_size <= 131072, "brief size"
        )
        build(
            json.loads(args.brief.read_text(encoding="utf-8")),
            args.output,
            args.juice_html,
        )
    except (ValueError, OSError, RecursionError) as error:
        parser.error(str(error))
