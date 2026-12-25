"""Preview or submit one approved local ComfyUI text-to-image graph."""

import argparse
import hashlib
import http.client
import json
import re
import struct
import sys
import time
import uuid
import zlib
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import digest, require

PORT = 8188
PNG = b"\x89PNG\r\n\x1a\n"
LIMIT = 1024 * 1024
NODES = {
    "CheckpointLoaderSimple",
    "CLIPTextEncode",
    "EmptyLatentImage",
    "KSampler",
    "VAEDecode",
    "SaveImage",
}


def inspect_graph(graph):
    require(isinstance(graph, dict) and 1 <= len(graph) <= 16, "API workflow required")
    by_type = {}
    for key, node in graph.items():
        require(isinstance(key, str) and re.fullmatch("[0-9]{1,8}", key), "node ID")
        require(
            isinstance(node, dict) and set(node) <= {"class_type", "inputs", "_meta"},
            "node fields",
        )
        kind = node.get("class_type")
        require(isinstance(kind, str) and kind in NODES, "unsupported node")
        require(isinstance(node.get("inputs"), dict), "node inputs")
        require(kind == "CLIPTextEncode" or kind not in by_type, "duplicate node")
        by_type[kind] = key
    require(by_type.keys() == NODES, "incomplete workflow")
    latent = graph[by_type["EmptyLatentImage"]]["inputs"]
    size = (latent.get("width"), latent.get("height"))
    require(
        all(type(n) is int and 8 <= n <= 2048 and n % 8 == 0 for n in size),
        "dimensions",
    )
    require(
        type(latent.get("batch_size")) is int and latent["batch_size"] == 1,
        "single batch",
    )
    steps = graph[by_type["KSampler"]]["inputs"].get("steps")
    require(type(steps) is int and 1 <= steps <= 100, "sampling steps")
    model = graph[by_type["CheckpointLoaderSimple"]]["inputs"].get("ckpt_name")
    require(
        isinstance(model, str)
        and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_. -]{0,127}\.safetensors", model),
        "local safetensors checkpoint",
    )
    output = by_type["SaveImage"]
    prefix = graph[output]["inputs"].get("filename_prefix")
    require(
        isinstance(prefix, str) and re.fullmatch("[A-Za-z0-9_-]{1,48}", prefix),
        "simple filename prefix",
    )
    return output, size, model


def fetch(path, body=None, image=False):
    # Direct loopback only, without proxies, redirects, or retrying a POST.
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        if body is None:
            conn.request("GET", path)
        else:
            conn.request(
                "POST",
                path,
                json.dumps(body, allow_nan=False).encode(),
                {"Content-Type": "application/json"},
            )
        response = conn.getresponse()
        require(response.status == 200, f"ComfyUI HTTP {response.status}")
        limit = (20 if image else 2) * LIMIT
        raw = response.read(limit + 1)
        require(len(raw) <= limit, "response too large")
        if image:
            return raw
        data = json.loads(raw)
        require(isinstance(data, dict), "expected JSON object")
        return data
    finally:
        conn.close()


def result(job, output):
    for _ in range(60):
        history = fetch("/history/" + job)
        if job in history:
            record = history[job]
            require(isinstance(record, dict), "history entry")
            status = record.get("status")
            require(
                isinstance(status, dict)
                and status.get("completed") is True
                and status.get("status_str") == "success",
                "job failed",
            )
            outputs = record.get("outputs")
            require(
                isinstance(outputs, dict) and isinstance(outputs.get(output), dict),
                "missing SaveImage node",
            )
            images = outputs[output].get("images")
            require(
                isinstance(images, list)
                and len(images) == 1
                and isinstance(images[0], dict),
                "one image required",
            )
            item = images[0]
            name = item.get("filename")
            require(
                item.get("type") == "output"
                and item.get("subfolder") == ""
                and isinstance(name, str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,128}\.png", name),
                "unsafe image reference",
            )
            return fetch(
                "/view?"
                + urlencode({"filename": name, "type": "output", "subfolder": ""}),
                image=True,
            )
        time.sleep(2)
    raise TimeoutError("poll limit reached, job may still be running")


def clean_png(raw, size):
    """Accept common ComfyUI RGB(A) PNGs and remove embedded workflow text."""
    require(raw.startswith(PNG), "expected PNG")
    offset, pixels, header = len(PNG), bytearray(), None
    for _ in range(4096):
        require(offset + 12 <= len(raw), "truncated PNG")
        length, kind = struct.unpack_from(">I4s", raw, offset)
        end = offset + 12 + length
        require(end <= len(raw), "PNG chunk size")
        data = raw[offset + 8 : end - 4]
        require(
            zlib.crc32(kind + data) == struct.unpack_from(">I", raw, end - 4)[0],
            "PNG checksum",
        )
        if header is None:
            require(kind == b"IHDR" and len(data) == 13, "PNG header")
            width, height, depth, color, compression, filt, interlace = struct.unpack(
                ">IIBBBBB", data
            )
            require(
                (width, height) == size
                and depth == 8
                and color in (2, 6)
                and not (compression or filt or interlace),
                "PNG dimensions or encoding",
            )
            header = raw[offset:end]
            stride = 1 + width * (3 if color == 2 else 4)
        elif kind == b"IDAT":
            pixels.extend(data)
        elif kind == b"IEND":
            require(length == 0 and end == len(raw), "PNG trailer")
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(pixels, stride * height + 1)
            require(
                decoder.eof
                and not decoder.unused_data
                and len(decoded) == stride * height
                and all(f <= 4 for f in decoded[::stride]),
                "bad PNG pixels",
            )
            chunk = b"IDAT" + zlib.compress(decoded)
            return (
                PNG
                + header
                + struct.pack(">I", len(chunk) - 4)
                + chunk
                + struct.pack(">I", zlib.crc32(chunk))
                + raw[offset:end]
            )
        else:
            require(kind[:1].islower(), "unknown critical PNG chunk")
        offset = end
    raise ValueError("PNG chunk limit")


def run(graph, directory, panel, approve=None):
    output, size, model = inspect_graph(graph)
    require(type(panel) is int and 1 <= panel <= 24, "panel number")
    target = directory / f"panel-{panel:02}.png"
    token = digest({"prompt": graph, "destination": str(target.absolute())})
    info = {"approval": token, "size": size, "checkpoint": model, "target": str(target)}
    if approve is None:
        return info
    require(approve == token, "approval mismatch")
    directory.mkdir(mode=0o700, exist_ok=True)
    require(
        not directory.is_symlink() and not target.is_symlink() and not target.exists(),
        "unsafe or existing output",
    )
    response = fetch("/prompt", {"prompt": graph})
    job = response.get("prompt_id")
    require(
        isinstance(job, str)
        and str(uuid.UUID(job)) == job
        and not response.get("error"),
        "invalid submission",
    )
    print(f"ComfyUI job {job}", file=sys.stderr)
    data = clean_png(result(job, output), size)
    with target.open("xb") as handle:
        handle.write(data)
    return dict(info, prompt_id=job, sha256=hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--panel", type=int, required=True)
    parser.add_argument("--approve")
    args = parser.parse_args()
    try:
        require(
            args.workflow.is_file() and args.workflow.stat().st_size <= LIMIT,
            "workflow size",
        )
        workflow = json.loads(args.workflow.read_text(encoding="utf-8"))
        print(json.dumps(run(workflow, args.directory, args.panel, args.approve)))
    except (
        ValueError,
        OSError,
        RecursionError,
        http.client.HTTPException,
        zlib.error,
    ) as error:
        parser.error(str(error))
