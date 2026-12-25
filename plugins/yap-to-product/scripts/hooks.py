"""Loopback webhook intake; use a TLS reverse proxy and a separate sync worker."""

import datetime as dt
import hashlib
import hmac
import json
import os
import re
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
    if event == "push":
        # Audit only. A push never starts deployment or approves a task.
        sha = doc["after"]
        require(
            isinstance(sha, str) and re.fullmatch("[0-9a-f]{40}", sha), "invalid commit"
        )
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS pushes(id TEXT PRIMARY KEY,sha TEXT,received INTEGER)"
            )
            return (
                db.execute(
                    "INSERT OR IGNORE INTO pushes VALUES (?,?,?)",
                    (expected, sha, int(time.time())),
                ).rowcount
                == 1
            )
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
    guid = headers.get("X-GitHub-Delivery")
    if guid is not None:
        require(
            re.fullmatch("[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", guid),
            "invalid delivery",
        )
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS inbox(id TEXT PRIMARY KEY,issue INTEGER,received INTEGER)"
        )
        inserted = (
            db.execute(
                "INSERT OR IGNORE INTO inbox VALUES (?,?,?)",
                (expected, number, int(time.time())),
            ).rowcount
            == 1
        )
        if inserted and guid:
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipts(guid TEXT PRIMARY KEY,received INTEGER)"
            )
            db.execute("INSERT INTO receipts VALUES (?,?)", (guid, int(time.time())))
        return inserted


def check_delivery(db, repo, hook_id):
    """Compare the most recent Issues delivery with our authenticated local inbox."""
    require(re.fullmatch("[1-9][0-9]*", hook_id), "numeric hook ID required")
    require(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'"
        ).fetchone(),
        "no authenticated Issues deliveries",
    )
    route = "hooks/" + hook_id
    hook = github(repo, route)
    cfg = hook["config"]
    require(
        hook["active"] is True
        and "issues" in hook["events"]
        and cfg.get("insecure_ssl") in ("0", 0)
        and cfg["url"].startswith("https://")
        and cfg["content_type"] == "json",
        "check hook settings",
    )
    events = github(repo, route + "/deliveries?per_page=100")
    delivery = next((d for d in events if d["event"] == "issues"), None)
    require(
        delivery and delivery["status_code"] == 202,
        "no recent accepted Issues delivery",
    )
    received = db.execute(
        "SELECT received FROM receipts WHERE guid=?", (delivery["guid"],)
    ).fetchone()
    sent = dt.datetime.fromisoformat(delivery["delivered_at"]).timestamp()
    require(
        received and 0 <= time.time() - sent <= 3600 and abs(received[0] - sent) <= 60,
        "stale or unmatched delivery",
    )
    return {
        "event": "issues",
        "delivery": delivery["id"],
        "received": received[0],
        "matched": True,
    }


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
    queue = db.execute(
        "SELECT issue,max(rowid) FROM inbox WHERE received>=0 GROUP BY issue"
    ).fetchall()
    for number, last in queue:
        key = mapping.get(plan["repo"] + "#" + str(number))
        if key:
            remote = read(plan["repo"], "issues/" + str(number))
            require(
                remote["number"] == number
                and "pull_request" not in remote
                and remote["repository_url"]
                == "https://api.github.com/repos/" + plan["repo"],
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
            db.execute(
                "UPDATE inbox SET received=-1 WHERE issue=? AND rowid<=?",
                (number, last),
            )
    return {
        key: json.loads(value)
        for key, value in db.execute("SELECT task,data FROM incoming")
    }


def watch(db, plan, policy, config):
    from board import publish
    from fleet import orchestrate

    require(policy.get("webhooks") is True, "enable webhooks first")
    last = None
    while json.loads(config.read_text()) == policy:
        drain(db, plan)
        state = execute(db, plan, "status")
        fingerprint = encode(
            {
                k: [
                    v["stage"],
                    v.get("issue"),
                    v.get("remote", {}).get("paused", False),
                ]
                for k, v in state.items()
            }
        )
        if last != fingerprint:
            if policy.get("autoSyncStatus") is True:
                publish(db, plan, validate(plan))
            if policy.get("autoFleet") is True:
                results = orchestrate(db, plan, policy["fleet"])
                print(encode({k: v["status"] for k, v in results.items()}), flush=True)
            last = fingerprint
        time.sleep(15)


def server(db, plan, port):
    secret = os.environ["YAP_WEBHOOK_SECRET"].encode()
    require(len(secret) >= 32, "short webhook secret")

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def do_POST(self):
            try:
                self.connection.settimeout(5)
                require(not self.headers.get_all("Transfer-Encoding"), "encoding")
                for header in (
                    "Content-Length",
                    "X-GitHub-Event",
                    "X-Hub-Signature-256",
                ):
                    require(
                        len(self.headers.get_all(header, [])) == 1,
                        "missing or duplicate header",
                    )
                length = int(self.headers["Content-Length"])
                require(self.path == "/github" and 0 < length <= 1048576, "bad request")
                raw = self.rfile.read(length)
                require(len(raw) == length, "truncated")
                receive(db, plan["repo"], secret, self.headers, raw)
            except (TypeError, KeyError, ValueError, OSError, RecursionError):
                self.send_error(400)
                return
            self.send_response(202)
            self.end_headers()

        def log_message(self, *args):
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    filename, mode, *args = sys.argv[1:]
    plan = json.loads(Path(filename).read_text())
    path = Path.home() / ".yap-protected" / (validate(plan) + ".sqlite")
    require(path.is_file() and not path.is_symlink(), "initialise protected plan first")
    os.umask(0o077)
    db = sqlite3.connect(path)
    if mode == "listen":
        server(db, plan, int(args[0]) if args else 8971).serve_forever()
    elif mode == "drain":
        print(encode(drain(db, plan)))
    else:
        raise SystemExit("listen or drain")
