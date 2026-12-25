"""Railway PoC. No provider keys, deployment permissions or user-supplied jobs."""

import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from creative import check, delivery, timeline
from economics import analyze
from hooks import receive
from yap import encode, require, validate

GUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
SHA = r"[a-f0-9]{40}"


def demo():
    skills = HERE.parent / "skills"
    model = json.loads((skills / "market-research/model.example.json").read_bytes())
    results = analyze(model)["scenarios"]
    brief = json.loads((skills / "creative-studio/example.json").read_bytes())
    check(brief)
    plan = delivery(brief, None)
    track, _ = timeline(brief)
    return {
        "synthetic": True,
        "plan_digest": validate(plan),
        "tasks": len(plan["tasks"]),
        "frames": track["total_frames"],
        "currency": model["currency"],
        "annual_markets": {k: v["annual_market"] for k, v in results.items()},
        "break_even_accounts": results["base"]["break_even_accounts"],
    }


def sign(secret, body):
    return "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()


def process(db, secret, repo, headers, raw):
    guid = headers["X-GitHub-Delivery"].lower()
    require(re.fullmatch(GUID, guid), "delivery")
    event = headers["X-GitHub-Event"]
    require(event in ("issues", "ping"), "unsupported event")
    if event == "ping":
        require(
            "hook_id" in json.loads(raw) or "zen" in json.loads(raw), "invalid ping"
        )
    receive(db, repo, secret, headers, raw)
    with db:
        db.execute(
            "INSERT OR IGNORE INTO poc_receipts VALUES (?,?,?)",
            (guid, event, int(time.time())),
        )
        db.execute(
            "DELETE FROM poc_receipts WHERE received<?", (int(time.time()) - 86400,)
        )
        if event == "issues":
            db.execute(
                "DELETE FROM receipts WHERE received<?", (int(time.time()) - 86400,)
            )
            db.execute(
                "DELETE FROM inbox WHERE received<?", (int(time.time()) - 86400,)
            )


def serve(address, path, repo, sha, secret, railway=False):
    require(
        re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) and ".." not in repo,
        "repo",
    )
    require(re.fullmatch(SHA, sha), "commit")
    require(not secret or len(secret) >= 32, "short key")
    ready = demo()
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS poc_receipts(guid TEXT PRIMARY KEY,event TEXT,received INTEGER)"
        )
    db.close()
    health = {
        "status": "ok",
        "commit": sha,
        "webhook_enabled": bool(secret),
        "platform": "railway" if railway else "local",
        "repo": repo,
    }

    class Handler(BaseHTTPRequestHandler):
        timeout = 7

        def log_message(self, *args):
            pass

        def respond(self, code, value):
            body = encode(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.respond(200, health)
            elif self.path == "/demo":
                self.respond(200, ready)
            else:
                self.respond(404, {})

        def do_POST(self):
            if self.path not in ("/github", "/receipt"):
                return self.respond(404, {})
            if not secret:
                return self.respond(503, {})
            try:
                require(not self.headers.get_all("Transfer-Encoding"), "encoding")
                fields = ["Content-Length", "X-Hub-Signature-256"]
                if self.path == "/github":
                    fields += ["X-GitHub-Event", "X-GitHub-Delivery"]
                require(
                    all(len(self.headers.get_all(k, [])) == 1 for k in fields),
                    "headers",
                )
                n = int(self.headers["Content-Length"])
                require(0 < n <= (1048576 if self.path == "/github" else 512), "size")
                raw = self.rfile.read(n)
                require(len(raw) == n, "truncated")
                db = sqlite3.connect(path, timeout=3)
                try:
                    if self.path == "/github":
                        process(db, secret, repo, self.headers, raw)
                        return self.respond(202, {})
                    require(
                        hmac.compare_digest(
                            sign(secret, b"receipt:" + raw),
                            self.headers["X-Hub-Signature-256"],
                        ),
                        "invalid receipt request",
                    )
                    query = json.loads(raw)
                    require(
                        isinstance(query, dict) and set(query) == {"guid", "nonce"},
                        "unexpected receipt fields",
                    )
                    require(
                        re.fullmatch(GUID, query["guid"])
                        and re.fullmatch("[0-9a-f]{48}", query["nonce"]),
                        "receipt fields",
                    )
                    row = db.execute(
                        "SELECT event,received FROM poc_receipts WHERE guid=?",
                        (query["guid"],),
                    ).fetchone()
                    if not row:
                        return self.respond(404, {})
                    proof = {**health, **query, "event": row[0], "received": row[1]}
                    return self.respond(
                        200,
                        {
                            "proof": proof,
                            "signature": sign(
                                secret, b"proof:" + encode(proof).encode()
                            ),
                        },
                    )
                finally:
                    db.close()
            except (
                ValueError,
                KeyError,
                AttributeError,
                TypeError,
                RecursionError,
                UnicodeError,
            ):
                self.respond(400, {})
            except sqlite3.Error:
                self.respond(503, {})

    return ThreadingHTTPServer(address, Handler)


def main():
    os.umask(0o077)
    env = os.environ
    repo = (
        env.get("YAP_REPO")
        or env["RAILWAY_GIT_REPO_OWNER"] + "/" + env["RAILWAY_GIT_REPO_NAME"]
    )
    sha = env.get("RAILWAY_GIT_COMMIT_SHA") or env["YAP_POC_SHA"]
    path = Path(env.get("YAP_POC_DIR", "/tmp/yap-poc"))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        not path.is_symlink() and not path.stat().st_mode & 0o077,
        "unsafe data directory",
    )
    railway = bool(
        env.get("RAILWAY_PROJECT_ID")
        and env.get("RAILWAY_ENVIRONMENT_ID")
        and env.get("RAILWAY_GIT_COMMIT_SHA")
    )
    with serve(
        ("0.0.0.0", int(env.get("PORT", "8080"))),
        path / "poc.sqlite",
        repo,
        sha,
        env.get("YAP_WEBHOOK_SECRET", "").encode(),
        railway,
    ) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
