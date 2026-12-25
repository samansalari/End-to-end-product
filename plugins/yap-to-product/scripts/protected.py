"""Independent operator gate. Keys and policy live outside the checkout."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import attest, get, tracker
from yap import digest, encode, execute, require, validate


def verify(root, role, payload, signature):
    keys = root / (role + ".allowed")
    require(
        keys.is_file() and not keys.is_symlink() and not keys.stat().st_mode & 0o022,
        "unsafe trust file",
    )
    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(keys),
            "-I",
            role,
            "-n",
            "yap-v1",
            "-s",
            str(signature),
        ],
        input=encode(payload).encode(),
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=10,
    )


def gate(db, plan, key, policy, root, request, signature):
    action = request["action"]
    role = {
        "review": "reviewer",
        "release": "operator",
        "accept": "owner",
        "live": "operator",
    }[action]
    state = execute(db, plan, "status")[key]
    proof = request["proof"]
    sha = state["commit"]
    require(
        request["plan"] == validate(plan)
        and request["key"] == key
        and request["policy"] == digest(policy)
        and sha == proof["commit"],
        "scope mismatch",
    )
    require(
        0 <= time.time() - request["issued"] <= 900, "expired or future attestation"
    )
    verify(root, role, request, signature)
    if action in ("review", "release"):
        evidence = attest(policy, sha, request["pr"])
        require(request["evidence"] == evidence, "remote evidence changed")
        if action == "review":
            require(proof["reviewer"] == evidence["reviewer"], "reviewer mismatch")
    if action == "live" and policy.get("coolify", {}).get("autoDeploy") is True:
        cfg = policy["coolify"]
        job = db.execute(
            "SELECT job FROM deployments WHERE id=? AND status='verified'",
            (digest([cfg["host"], cfg["uuid"], sha]),),
        ).fetchone()
        require(job and job[0] == proof["deployment"], "unverified Coolify job")
    if action == "live":
        health = get(policy["health_host"], "/health")
        require(
            health.get("commit") == sha and health.get("status") == "ok",
            "unhealthy deployment",
        )
    return execute(
        db, plan, action, key, proof, expected=request["sequence"], signed=request
    )


def run():
    plan_path, cmd, *args = sys.argv[1:]
    plan = json.loads(Path(plan_path).read_text())
    token = validate(plan)
    os.umask(0o077)
    root = Path.home() / ".yap-protected"
    root.mkdir(mode=0o700, exist_ok=True)
    require(
        not root.is_symlink() and not root.stat().st_mode & 0o077,
        "private root required",
    )
    config = root / "policy.json"
    require(
        config.is_file()
        and not config.is_symlink()
        and not config.stat().st_mode & 0o022,
        "unsafe policy",
    )
    policy = json.loads(config.read_text())
    require(
        policy["plan"] == token and policy["repo"] == plan["repo"], "untrusted plan"
    )
    if cmd == "coolify-check":
        from coolify import preflight

        print(encode(preflight(policy)))
        return
    if cmd == "tracker":
        print(encode(tracker(plan, *args, repo=policy["repo"])))
        return
    path = root / (token + ".sqlite")
    require(not path.is_symlink(), "unsafe path")
    require(cmd == "init" or path.is_file(), "missing ledger")
    db = sqlite3.connect(path)
    try:
        if cmd == "webhook-check":
            from hooks import check_delivery

            require(len(args) == 1, "hook ID required")
            print(encode(check_delivery(db, policy["repo"], args[0])))
            return
        if policy.get("webhooks") is True and cmd != "init":
            from hooks import drain

            drain(db, plan)
        if cmd == "watch":
            from hooks import watch

            watch(db, plan, policy, config)
        elif cmd == "fleet":
            from fleet import orchestrate

            print(encode(orchestrate(db, plan, policy["fleet"])))
        elif cmd == "sync":
            from board import publish

            require(args == [token], "approve plan digest")
            print(encode(publish(db, plan, token)))
        elif cmd == "snapshot":
            key, pr = args
            sha = execute(db, plan, "status")[key]["commit"]
            print(
                encode(
                    dict(
                        key=key,
                        plan=token,
                        policy=digest(policy),
                        sequence=len(execute(db, plan, "audit")),
                        pr=int(pr),
                        issued=int(time.time()),
                        evidence=attest(policy, sha, int(pr)),
                    )
                )
            )
        elif cmd == "apply":
            key, request, sig = args
            payload = json.loads(Path(request).read_text())
            if (
                payload["action"] == "release"
                and policy.get("coolify", {}).get("autoDeploy") is True
            ):
                require(os.getenv("YAP_COOLIFY_TOKEN"), "Coolify token missing")
                from coolify import deploy

                result = gate(db, plan, key, policy, root, payload, sig)
                print(encode(result))
                print(encode(deploy(db, plan, key, policy, payload)))
            else:
                print(encode(gate(db, plan, key, policy, root, payload, sig)))
        elif cmd == "backup":
            dest = root / "recovery.sqlite"
            require(
                not dest.exists() and not dest.is_symlink(),
                "archive previous snapshot first",
            )
            copy = sqlite3.connect(dest)
            db.backup(copy)
            copy.close()
            print(dest)
        else:
            require(
                cmd
                in (
                    "status",
                    "audit",
                    "init",
                    "start",
                    "built",
                    "verify",
                    "rework",
                    "reserve",
                    "bind",
                ),
                "signed operation required",
            )
            require(len(args) <= 2, "extra arguments")
            key = args[0] if args else ""
            proof = args[1] if len(args) == 2 else "{}"
            print(encode(execute(db, plan, cmd, key, json.loads(proof), token)))
        if policy.get("autoSyncStatus") is True and cmd in (
            "init",
            "start",
            "built",
            "verify",
            "rework",
            "apply",
        ):
            from board import publish

            print(encode(publish(db, plan, token)))
    finally:
        db.close()


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        raise SystemExit(
            "Protected operation denied: "
            + type(exc).__name__
            + (" " + str(exc) if type(exc) is ValueError else "")
        )
