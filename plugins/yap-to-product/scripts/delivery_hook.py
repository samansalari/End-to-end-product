"""Register one Issues webhook and verify a GitHub delivery on the Railway PoC."""

import argparse
import datetime as dt
import hmac
import http.client
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from poc import GUID, SHA, demo, sign
from sources import public_url
from yap import digest, encode, require


def call(host, path, body=None, headers=None):
    conn = http.client.HTTPSConnection(host, timeout=15)
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            body,
            {
                "User-Agent": "yap-poc/0.8",
                "Accept": "application/json",
                "Content-Type": "application/json",
                **(headers or {}),
            },
        )
        res = conn.getresponse()
        require(
            res.status in (200, 201),
            f"HTTP {res.status}. Inspect delivery before retrying.",
        )
        raw = res.read(2_000_001)
        require(len(raw) <= 2_000_000, "unexpected response size")
        return json.loads(raw)
    finally:
        conn.close()


def github(repo, path, payload=None):
    require(
        re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) and ".." not in repo,
        "invalid repository",
    )
    return call(
        "api.github.com",
        "/repos/" + repo + "/" + path,
        None if payload is None else encode(payload).encode(),
        {"Authorization": "Bearer " + os.environ["YAP_HOOK_TOKEN"]},
    )


def target(url):
    parts = urlsplit(public_url(url))
    require(
        parts.path == "/github"
        and not parts.query
        and url == f"https://{parts.hostname}/github",
        "expected https://HOST/github",
    )
    return parts.hostname


def live(repo, host, commit):
    data = call(host, "/health")
    require(
        data
        == {
            "status": "ok",
            "webhook_enabled": True,
            "platform": "railway",
            "repo": repo,
            "commit": commit,
        },
        "unexpected Railway target, commit or disabled webhook",
    )
    require(call(host, "/demo") == demo(), "demo differs from reviewed checkout")


def register(repo, url, commit, secret, approve=None):
    host = target(url)
    require(re.fullmatch(SHA, commit) and len(secret) >= 32, "invalid commit or secret")
    live(repo, host, commit)
    current = github(repo, "hooks?per_page=100")
    require(isinstance(current, list) and len(current) < 100, "incomplete hook listing")
    existing = [h for h in current if h["config"]["url"] == url]
    if existing:
        require(
            len(existing) == 1
            and existing[0]["active"]
            and "issues" in existing[0]["events"],
            "conflicting hook, inspect settings",
        )
        return {"existing_hook": existing[0]["id"]}
    summary = {"repo": repo, "url": url, "events": ["issues"], "commit": commit}
    if not approve:
        return {**summary, "approval": digest(summary)}
    require(approve == digest(summary), "registration changed")
    created = github(
        repo,
        "hooks",
        {
            "name": "web",
            "active": True,
            "events": ["issues"],
            "config": {
                "url": url,
                "content_type": "json",
                "insecure_ssl": "0",
                "secret": secret.decode(),
            },
        },
    )
    require(
        created["config"]["url"] == url and created["active"] is True,
        "inspect webhook settings",
    )
    return {"created_hook": created["id"]}


def verify(repo, url, commit, secret, hook_id):
    host = target(url)
    require(
        re.fullmatch(SHA, commit)
        and re.fullmatch("[1-9][0-9]*", hook_id)
        and len(secret) >= 32,
        "invalid hook, commit or secret",
    )
    live(repo, host, commit)
    route = "hooks/" + hook_id
    hook = github(repo, route)
    cfg = hook["config"]
    require(
        hook["active"] is True
        and "issues" in hook["events"]
        and cfg["url"] == url
        and cfg["content_type"] == "json"
        and cfg["insecure_ssl"] in (0, "0"),
        "unexpected webhook configuration",
    )
    rows = github(repo, route + "/deliveries?per_page=100")
    event = next((r for r in rows if r["event"] in ("ping", "issues")), None)
    require(
        event and event["status_code"] == 202 and re.fullmatch(GUID, event["guid"]),
        "no accepted delivery",
    )
    sent = dt.datetime.fromisoformat(event["delivered_at"]).timestamp()
    require(0 <= time.time() - sent <= 3600, "stale webhook delivery")
    query = {"guid": event["guid"], "nonce": secrets.token_hex(24)}
    raw = encode(query).encode()
    result = call(
        host, "/receipt", raw, {"X-Hub-Signature-256": sign(secret, b"receipt:" + raw)}
    )
    proof = result["proof"]
    require(
        hmac.compare_digest(
            result["signature"], sign(secret, b"proof:" + encode(proof).encode())
        ),
        "invalid receipt",
    )
    require(
        all(proof[k] == v for k, v in query.items())
        and proof["event"] == event["event"]
        and abs(proof["received"] - sent) <= 60
        and proof["platform"] == "railway"
        and proof["commit"] == commit
        and proof["repo"] == repo,
        "wrong receipt",
    )
    return {
        "platform": "railway",
        "host": host,
        "commit": commit,
        "status": "pass",
        "signed_delivery": True,
        "event": proof["event"],
        "delivery_id": event["id"],
        "repo": repo,
        "checked_at": dt.datetime.now(dt.UTC).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["register", "verify"])
    parser.add_argument("repo")
    parser.add_argument("commit")
    parser.add_argument("--approve")
    parser.add_argument("--hook-id")
    parser.add_argument("--proof", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    values = (
        args.repo,
        os.environ["YAP_WEBHOOK_URL"],
        args.commit,
        os.environ["YAP_WEBHOOK_SECRET"].encode(),
    )
    if args.action == "register":
        result = register(*values, args.approve)
    else:
        require(args.proof and args.hook_id, "provide --proof and --hook-id")
        result = verify(*values, args.hook_id)
        with args.proof.open("x") as out:
            out.write(encode(result) + "\n")
    print(encode(result))


if __name__ == "__main__":
    try:
        main()
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        RecursionError,
        http.client.HTTPException,
    ) as exc:
        raise SystemExit(
            str(exc)
            if type(exc) is ValueError
            else "check inputs, key file, hook settings and private output path"
        ) from None
