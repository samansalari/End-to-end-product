"""Loopback webhook intake; use a TLS reverse proxy and a separate sync worker."""

import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import github
from yap import encode, execute, require, validate


def receive(db, repo, secret, headers, raw):
    require(len(secret) >= 32 and len(raw) <= 1048576, "size")
    expected = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
    require(
        hmac.compare_digest(expected, headers.get("X-Hub-Signature-256", "")),
        "signature",
    )
    event = headers["X-GitHub-Event"]
    doc = json.loads(raw)
    require(doc["repository"]["full_name"] == repo, "scope")
    if event == "ping":
        return False
    require(
        event == "issues"
        and doc["action"]
        in (
            "closed",
            "reopened",
            "labeled",
            "unlabeled",
            "edited",
            "opened",
            "assigned",
            "unassigned",
            "milestoned",
            "demilestoned",
        ),
        "event",
    )
    number = doc["issue"]["number"]
    require(type(number) is int and number > 0, "issue")
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY,issue INTEGER,received INTEGER)"
        )
        return (
            db.execute(
                "INSERT OR IGNORE INTO inbox VALUES (?,?,?)",
                (expected, number, int(time.time())),
            ).rowcount
            == 1
        )


def drain(db, plan, read=github):
    state = execute(db, plan, "status")
    mapping = {v.get("issue"): k for k, v in state.items() if v.get("issue")}
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY,issue INTEGER,received INTEGER)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS incoming(task TEXT PRIMARY KEY,data TEXT)"
        )
    for item, number in db.execute(
        "SELECT id,issue FROM inbox WHERE received>=0 ORDER BY rowid LIMIT 100"
    ).fetchall():
        key = mapping.get(plan["repo"] + "#" + str(number))
        if key:
            remote = read(plan["repo"], "issues/" + str(number))
            require(
                remote["number"] == number and "pull_request" not in remote,
                "issue mismatch",
            )
            labels = [v["name"] for v in remote["labels"]]
            value = dict(
                state=remote["state"],
                title=remote["title"],
                labels=labels,
                updated=remote["updated_at"],
                paused=remote["state"] == "closed" or "yap:hold" in labels,
            )
        with db:
            if key:
                db.execute(
                    "INSERT OR REPLACE INTO incoming VALUES (?,?)", (key, encode(value))
                )
            db.execute("UPDATE inbox SET received=-1 WHERE id=?", (item,))
    return {
        key: json.loads(value)
        for key, value in db.execute("SELECT task,data FROM incoming")
    }


def serve(db, plan, port):
    secret = os.environ["YAP_WEBHOOK_SECRET"].encode()
    require(len(secret) >= 32, "short webhook secret")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                self.connection.settimeout(5)
                length = int(self.headers["Content-Length"])
                require(self.path == "/github" and 0 < length <= 1048576, "bad request")
                raw = self.rfile.read(length)
                require(len(raw) == length, "truncated")
                receive(db, plan["repo"], secret, self.headers, raw)
            except (TypeError, KeyError, ValueError, OSError):
                self.send_error(400)
                return
            self.send_response(202)
            self.end_headers()

        def log_message(self, *args):
            pass

    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    filename, mode, *args = sys.argv[1:]
    plan = json.loads(Path(filename).read_text())
    path = Path.home() / ".yap-protected" / (validate(plan) + ".sqlite")
    require(path.is_file() and not path.is_symlink(), "initialise protected plan first")
    db = sqlite3.connect(path)
    if mode == "listen":
        serve(db, plan, int(args[0]) if args else 8971)
    elif mode == "drain":
        print(encode(drain(db, plan)))
    else:
        raise SystemExit("listen or drain")
