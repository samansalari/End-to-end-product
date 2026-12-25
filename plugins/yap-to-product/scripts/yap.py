"""Local control plane. Never connects to Jira or deploys."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

STEPS = ("ready", "start", "built", "verify", "review", "release", "live", "accept")
CHECKS = {
    "start": {"branch"},
    "built": {"commit", "build"},
    "verify": {"commit", "tests", "security", "acceptance"},
    "review": {"commit", "reviewer", "review_url"},
    "release": {
        "commit",
        "rollback",
        "backup_restore",
        "staging",
        "monitoring",
        "approval",
    },
    "live": {"commit", "deployment", "health"},
    "accept": {"commit", "accepted_by"},
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def valid(v):
    return (
        isinstance(v, str)
        and 0 < len(v.strip()) <= 2048
        and v.strip().lower()
        not in {
            "no",
            "false",
            "null",
            "todo",
            "unknown",
            "pending",
            "fail",
            "failed",
            "n/a",
            "blocked",
            "skip",
        }
    )


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def validate(plan):
    require(
        isinstance(plan, dict) and set(plan) == {"site", "project", "tasks"},
        "plan fields",
    )
    require(
        isinstance(plan["site"], str)
        and re.fullmatch(r"https://[a-z0-9-]+\.atlassian\.net", str(plan["site"])),
        "site",
    )
    require(
        isinstance(plan["project"], str)
        and re.fullmatch("[A-Z][A-Z0-9]+", str(plan["project"])),
        "project",
    )
    tasks = plan["tasks"]
    require(isinstance(tasks, list) and 0 < len(tasks) <= 500, "task count")
    deps = {}
    for t in tasks:
        require(
            isinstance(t, dict) and set(t) == {"id", "title", "criteria", "needs"},
            "task fields",
        )
        k = t["id"]
        require(
            isinstance(k, str)
            and re.fullmatch("[a-z][a-z0-9-]{0,60}", k)
            and k not in deps,
            "task id",
        )
        require(
            valid(t["title"])
            and isinstance(t["criteria"], list)
            and t["criteria"]
            and all(map(valid, t["criteria"])),
            "criteria/title",
        )
        d = t["needs"]
        require(
            isinstance(d, list) and all(map(valid, d)) and len(d) == len(set(d)),
            "dependencies",
        )
        deps[k] = set(d)
    done = set()
    while deps:
        ready = {k for k, v in deps.items() if v <= done}
        require(ready, "unknown or cyclic dependencies")
        done.update(ready)
        for k in ready:
            del deps[k]
    return digest(plan)


def execute(
    db, plan, action, key="", proof=None, approval="", expected=None, signed=None
):
    token = validate(plan)
    if action == "preview":
        return {"digest": token, "plan": plan}
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT NOT NULL)"
        )
        history = [
            json.loads(r[0]) for r in db.execute("SELECT data FROM events ORDER BY seq")
        ]
        if expected is not None:
            require(
                type(expected) is int and len(history) == expected, "stale sequence"
            )
        if action == "init":
            require(approval == token, "approve exact preview digest")
            if history:
                require(history[0]["digest"] == token, "workspace already bound")
                return "already initialised"
            db.execute(
                "INSERT INTO events(data) VALUES (?)", (encode({"digest": token}),)
            )
            return token
        require(
            history and history[0]["digest"] == token, "uninitialised or changed plan"
        )
        state = {
            t["id"]: dict(stage="ready", sync="local", commit=None)
            for t in plan["tasks"]
        }
        for event in history[1:]:
            state[event["id"]] = event["after"]
        if action == "status":
            return state
        if action == "audit":
            return list(db.execute("SELECT seq,time,data FROM events ORDER BY seq"))
        require(key in state, "unknown task")
        s = state[key]
        task = next(t for t in plan["tasks"] if t["id"] == key)
        require(isinstance(proof, dict), "JSON object required")
        if action == "reserve":
            require(
                s["sync"] == "local" and approval == token and not proof,
                "already reserved or missing approval",
            )
            s.update(
                sync="uncertain",
                marker="yap-" + digest([plan["site"], plan["project"], key])[:32],
            )
        elif action == "bind":
            issue = proof.get("issue")
            require(
                s["sync"] == "uncertain"
                and set(proof) == {"issue", "marker", "site"}
                and proof["marker"] == s["marker"]
                and proof["site"] == plan["site"],
                "check reservation",
            )
            require(
                isinstance(issue, str)
                and re.fullmatch(plan["project"] + "-[1-9][0-9]*", issue)
                and all(i.get("issue") != issue for i in state.values()),
                "wrong or reused issue",
            )
            s.update(sync="linked", issue=issue)
        elif action == "rework":
            require(
                s["stage"] in ("built", "verify", "review", "release", "live")
                and set(proof) == {"reason"}
                and valid(proof["reason"]),
                "rework requires reason",
            )
            s.update(stage="start", commit=None)
        else:
            require(
                action in CHECKS and STEPS.index(action) == STEPS.index(s["stage"]) + 1,
                "invalid transition",
            )
            require(
                set(proof) == CHECKS[action] and all(map(valid, proof.values())),
                "missing or invalid evidence",
            )
            for field in {
                "build",
                "tests",
                "security",
                "acceptance",
                "review_url",
                "backup_restore",
                "staging",
                "approval",
                "health",
                "accepted_by",
            } & proof.keys():
                require(
                    proof[field].startswith("pass:") and valid(proof[field][5:]),
                    "expected pass:<evidence reference> for " + field,
                )
            if action == "start":
                require(
                    all(state[k]["stage"] == "accept" for k in task["needs"]),
                    "dependency unfinished",
                )
            elif action == "built":
                require(
                    re.fullmatch("[0-9a-f]{40}", proof["commit"]),
                    "full Git SHA required",
                )
                s["commit"] = proof["commit"]
            else:
                require(proof["commit"] == s["commit"], "commit mismatch")
            s["stage"] = action
        db.execute(
            "INSERT INTO events(data) VALUES (?)",
            (
                encode(
                    dict(
                        id=key, action=action, proof=proof, after=s, attestation=signed
                    )
                ),
            ),
        )
        return s


def main():
    p = argparse.ArgumentParser()
    p.add_argument("plan", type=Path)
    p.add_argument("action")
    p.add_argument("task", nargs="?", default="")
    p.add_argument("--proof", default="{}")
    p.add_argument("--approve", default="")
    args = p.parse_args()
    plan = json.loads(args.plan.read_text("utf8"))
    os.umask(0o077)
    base = Path.home() / ".yap-local"
    base.mkdir(mode=0o700, exist_ok=True)
    require(
        not base.is_symlink() and not base.stat().st_mode & 0o077,
        "private directory required",
    )
    validate(plan)
    path = base / (digest([plan["site"], plan["project"]]) + ".sqlite")
    require(not path.is_symlink(), "unsafe path")
    db = sqlite3.connect(":memory:" if args.action == "preview" else path)
    try:
        print(
            json.dumps(
                execute(
                    db,
                    plan,
                    args.action,
                    args.task,
                    json.loads(args.proof),
                    args.approve,
                ),
                indent=2,
                ensure_ascii=False,
            )
        )
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
        raise SystemExit(str(error))
