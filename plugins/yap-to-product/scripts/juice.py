"""Generate one private Juice design, with explicit opt-in and resumable polling."""

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import require


def request(path="", prompt=None, token=None):
    key = os.environ.get("JUICE_API_KEY", "")
    require(re.fullmatch(r"[!-~]+", key), "set JUICE_API_KEY")
    html = path.endswith("/html")
    conn = http.client.HTTPSConnection("api.tryjuice.ai", timeout=30)
    try:
        conn.request(
            "POST" if prompt else "GET",
            "/v1/generations" + path,
            json.dumps({"prompt": prompt}).encode() if prompt else None,
            {
                "Authorization": "Bearer " + key,
                **({"Idempotency-Key": token} if prompt else {}),
                "Content-Type": "application/json",
                "Accept": "text/html" if html else "application/json",
            },
        )
        response = conn.getresponse()
        require(response.status in (200, 201, 202), f"Juice HTTP {response.status}")
        mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
        require(
            mime == ("text/html" if html else "application/json"),
            "unexpected Juice format",
        )
        data = response.read(16_000_001)
        require(0 < len(data) <= 16_000_000, "invalid Juice response size")
        return data if html else json.loads(data)
    finally:
        conn.close()


def generate(brief, dest, *, live=False, resume=False):
    require(isinstance(brief, dict), "JSON brief required")
    prompt = brief.get("prompt")
    require(
        isinstance(prompt, str) and 1 <= len(prompt.strip()) <= 32000, "prompt required"
    )
    fingerprint = hashlib.sha256(prompt.encode()).hexdigest()
    if not live:
        require(not resume, "resume requires --live")
        return {"preview": True, "prompt": prompt, "creates": 1}
    require(
        re.fullmatch(r"[!-~]+", os.environ.get("JUICE_API_KEY", "")),
        "set JUICE_API_KEY",
    )
    intent = dest / "intent.json"
    job = dest / "generation.json"
    target = dest / "juice.html"
    if not resume:
        dest.mkdir(mode=0o700)
        with intent.open("x") as out:
            json.dump({"token": str(uuid.uuid4()), "prompt_sha256": fingerprint}, out)
            out.flush()
            os.fsync(out.fileno())
    require(
        not dest.is_symlink()
        and not intent.is_symlink()
        and intent.is_file()
        and not job.is_symlink()
        and not target.is_symlink(),
        "invalid output directory",
    )
    require(not target.exists(), "design already downloaded")
    saved = json.loads(intent.read_bytes())
    token = str(uuid.UUID(saved["token"]))
    require(saved["prompt_sha256"] == fingerprint, "brief changed")
    if job.exists():
        result = json.loads(job.read_bytes())
        require(result["token"] == token, "wrong intent")
    else:
        result = request(prompt=prompt, token=token)
    ident = result["id"]
    require(
        isinstance(ident, str) and re.fullmatch(r"gen_[a-zA-Z0-9_-]{1,128}", ident),
        "invalid generation ID",
    )
    if not job.exists():
        with job.open("x") as out:
            json.dump({"id": ident, "token": token}, out)
    for attempt in range(60):
        if attempt:
            time.sleep(5)
        state = request("/" + ident)
        require(state["id"] == ident, "Juice ID mismatch")
        if state["status"] == "completed":
            html = request("/" + ident + "/html")
            with target.open("xb") as out:
                out.write(html)
            return {
                "id": ident,
                "sha256": hashlib.sha256(html).hexdigest(),
                "file": str(target),
            }
        require(
            state["status"] in ("pending", "processing"),
            "generation stopped, inspect Juice before resubmitting",
        )
    raise TimeoutError("generation pending")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument(
        "--live", action="store_true", help="send a prompt to Juice, may spend credits"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="recover the same submission using the saved key",
    )
    args = parser.parse_args()
    try:
        require(args.brief.stat().st_size <= 1_000_000, "brief too large")
        print(
            json.dumps(
                generate(
                    json.loads(args.brief.read_bytes()),
                    args.dest,
                    live=args.live,
                    resume=args.resume,
                )
            )
        )
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        RecursionError,
        http.client.HTTPException,
    ) as err:
        reason = str(err) if type(err) is ValueError else "request or local file error"
        raise SystemExit(
            f"{reason}. Use --live --resume with a saved job. Check Juice before any new submission."
        ) from None
