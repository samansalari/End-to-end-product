"""Preview or produce an approved local creative brief. No network installs."""

import argparse
import hashlib
import html
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from comfy import clean_png
from creative import STUDIO, TIMED, build, check, delivery
from yap import digest, require

DEFAULT = ["#142333", "#F1EBD9", "#FC7048"]
VERSIONS = {
    "remotion": "4.0.551",
    "@remotion/cli": "4.0.551",
    "react": "19.2.3",
    "react-dom": "19.2.3",
}
THREE = ("build/three.core.js", "build/three.module.js", "LICENSE")


def read(path, limit):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= limit,
        "invalid local file",
    )
    return path.read_bytes()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tools(path, timed):
    require(
        path and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o022,
        "trusted operator toolchain required",
    )
    cfg = json.loads(read(path, 16384))
    expected = {"root", "lock_sha256"}
    if timed:
        expected.update({"node", "chromium", "node_sha256", "chromium_sha256"})
    require(
        isinstance(cfg, dict)
        and set(cfg) == expected
        and all(isinstance(v, str) for v in cfg.values()),
        "toolchain fields",
    )
    root = Path(cfg["root"])
    require(root.is_absolute() and root.resolve() == root, "absolute toolchain root")
    lock = root / "package-lock.json"
    require(sha(lock) == cfg["lock_sha256"], "toolchain lock mismatch")
    packages = json.loads(read(lock, 16_000_000))["packages"]
    for name, version in (VERSIONS if timed else {"three": "0.188.0"}).items():
        pkg = "node_modules/" + name
        installed = json.loads(read(root / pkg / "package.json", 1_000_000))
        require(
            packages[pkg]["version"] == installed["version"] == version,
            f"expected {name} {version}",
        )
    if timed:
        for name in ("node", "chromium"):
            binary = Path(cfg[name])
            require(
                binary.is_absolute()
                and binary.is_file()
                and os.access(binary, os.X_OK)
                and sha(binary) == cfg[name + "_sha256"],
                "tool binary mismatch",
            )
    return cfg


def logo(b, out, colors):
    bg, ink, accent = colors
    for index, scene in enumerate(b["scenes"], 1):
        name = html.escape(scene["caption"])
        petals = 3 + (index + int(digest(scene)[:2], 16)) % 6
        mark = "".join(
            f'<path fill="{accent if i == 0 else ink}" transform="rotate({360 * i / petals:.3f})" d="M12 -10 Q4 -35 0 -93 Q64 -50 12 -10Z"/>'
            for i in range(petals)
        )
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="-120 -120 240 240" width="{b["width"]}" height="{b["height"]}">
<title>{name}</title><rect x="-120" y="-120" width="240" height="240" fill="{bg}"/>
<g id="symbol">{mark}<circle r="10" fill="{accent}"/></g></svg>"""
        (out / f"logo-{index:02}.svg").write_text(svg, encoding="utf-8")


def viewer(b, out, colors, cfg):
    root = Path(cfg["root"]) / "node_modules/three"
    for filename in THREE:
        (out / Path(filename).name).write_bytes(read(root / filename, 8_000_000))
    (out / "viewer.js").write_bytes((STUDIO / "viewer.js").read_bytes())
    title = html.escape(b["scenes"][0]["caption"])
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; style-src 'unsafe-inline'">
<title>{title}</title><style>body{{margin:0;background:{colors[0]};color:{colors[1]};font:16px system-ui}}
main{{position:absolute;top:4%;left:5%;right:5%;pointer-events:none}}button{{pointer-events:auto;border:0;background:{colors[1]};padding:10px 18px;cursor:pointer}}
output{{padding:12px}}canvas{{display:block;touch-action:none}}</style>
<canvas></canvas><main data-mode="{b["medium"]}" data-count="{len(b["scenes"])}" data-colors="{",".join(colors)}">
<h2>{title}</h2><button></button><output aria-live="polite"></output></main><script type="module" src="./viewer.js"></script></html>"""
    (out / "index.html").write_text(page, encoding="utf-8")


def render(cfg, src, out, panels, hashes, size):
    with tempfile.TemporaryDirectory(prefix="yap-render-") as tmp:
        root = Path(tmp)
        (root / "package.json").write_text('{"private":true}')
        (root / "node_modules").symlink_to(
            Path(cfg["root"]) / "node_modules", target_is_directory=True
        )
        (root / "entry.jsx").write_bytes(src.read_bytes())
        (root / "panels").mkdir()
        for name, expected in hashes.items():
            data = read(panels / name, 20_000_000)
            require(hashlib.sha256(data).hexdigest() == expected, "panel changed")
            (root / "panels" / name).write_bytes(clean_png(data, size))
        cmd = [
            cfg["node"],
            "node_modules/@remotion/cli/remotion-cli.js",
            "render",
            "entry.jsx",
            "YapAnimatic",
            "preview.mp4",
            "--public-dir=panels",
            "--browser-executable=" + cfg["chromium"],
            "--concurrency=1",
            "--codec=h264",
        ]
        env = {"HOME": tmp, "TMPDIR": tmp, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        with subprocess.Popen(
            cmd,
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as proc:
            try:
                require(proc.wait(timeout=600) == 0, "Remotion render failed")
            except BaseException:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                raise
        video = read(root / "preview.mp4", 256_000_000)
        require(video[4:8] == b"ftyp", "invalid MP4")
        (out / "preview.mp4").write_bytes(video)


def produce(b, dest, *, toolchain=None, panels=None, juice_html=None, approve=None):
    check(b)
    mode = b["medium"]
    timed = mode in TIMED
    design = (
        hashlib.sha256(read(juice_html, 16_777_216)).hexdigest() if juice_html else None
    )
    delivery(b, design)
    require(not dest.exists() and not dest.is_symlink(), "use a fresh destination")
    require(
        timed == bool(panels) and (mode != "logo") == bool(toolchain),
        "check panels and toolchain options",
    )
    cfg = tools(toolchain, timed) if toolchain else {}
    size = (b["width"], b["height"])
    inputs = {}
    if timed:
        require(
            all(d <= 4096 and d % 2 == 0 for d in size)
            and sum(s["frames"] for s in b["scenes"]) <= 3600,
            "render size or duration",
        )
        for i in range(len(b["scenes"])):
            name = f"panel-{i + 1:02}.png"
            inputs[name] = hashlib.sha256(read(panels / name, 20_000_000)).hexdigest()
    engine = "Remotion" if timed else ("SVG" if mode == "logo" else "Three.js")
    job = {
        "brief": digest(b),
        "engine": engine,
        "toolchain": cfg,
        "panels": inputs,
        "juice": design,
        "destination": str(dest.resolve()),
        "palette": b.get("palette", DEFAULT),
    }
    token = digest(job)
    if approve is None:
        return {"approval": token, **job}
    require(token == approve, "approval mismatch")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staging = Path(tmp)
        build(b, staging / "handoff", juice_html)
        require(
            json.loads((staging / "handoff/brief.json").read_bytes())["juice_sha256"]
            == design,
            "design changed",
        )
        out = staging / "media"
        out.mkdir()
        if timed:
            render(cfg, staging / "handoff/remotion.jsx", out, panels, inputs, size)
        elif mode == "logo":
            logo(b, out, job["palette"])
        else:
            viewer(b, out, job["palette"], cfg)
        evidence = {
            "engine": engine,
            "approval": token,
            "outputs": {p.name: sha(p) for p in out.iterdir()},
        }
        (staging / "render.json").write_text(json.dumps(evidence, indent=2))
        dest.mkdir(mode=0o700)
        for item in staging.iterdir():
            item.rename(dest / item.name)
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path)
    parser.add_argument("dest", type=Path)
    for option in ("toolchain", "panels", "juice-html"):
        parser.add_argument("--" + option, type=Path)
    parser.add_argument("--approve")
    args = vars(parser.parse_args())
    try:
        b = json.loads(read(args.pop("brief"), 131072))
        print(json.dumps(produce(b, **args)))
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        RecursionError,
        subprocess.TimeoutExpired,
    ) as error:
        parser.error(str(error))
