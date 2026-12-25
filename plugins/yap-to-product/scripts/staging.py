"""Opt-in Coolify staging rehearsal. Run via connect.py in its own process."""

import argparse
import http.client
import json
import os
import re
import sqlite3
import stat
import sys
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coolify
from adapters import github
from operations import monitor
from yap import digest, encode, require

SHA = r"[0-9a-f]{40}"
ID = r"[A-Za-z0-9-]{1,128}"
MARKER = r"(?:^|[./-])(?:staging|stage|stg|sandbox)(?:[./-]|$)"


def hostname(value):
    require(
        isinstance(value, str)
        and len(value) <= 253
        and re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value
        )
        and value.rsplit(".", 1)[-1]
        not in {"local", "localhost", "internal", "invalid", "test", "example"},
        "public HTTPS hostname required",
    )
    return value


def unique_fields(items):
    result = dict(items)
    require(len(items) == len(result), "ambiguous proof")
    return result


def railway(path):
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as src:
        info = os.fstat(src.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and not info.st_mode & 0o022
            and info.st_size <= 65536,
            "unsafe proof",
        )
        raw = src.read(65537)
        require(len(raw) <= 65536, "oversized proof")
    proof = json.loads(raw, object_pairs_hook=unique_fields)
    require(
        isinstance(proof, dict)
        and proof.get("platform") == "railway"
        and proof.get("status") == "pass"
        and proof.get("signed_delivery") is True
        and re.fullmatch(SHA, proof.get("commit", ""))
        and re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)",
            proof.get("checked_at", ""),
        ),
        "passing Railway proof required",
    )
    require(
        datetime.fromisoformat(proof["checked_at"]) <= datetime.now(UTC),
        "future proof",
    )
    return {
        "host": hostname(proof.get("host")),
        "commit": proof["commit"],
        "checked_at": proof["checked_at"],
        "digest": digest(proof),
    }


def target(proof):
    cfg = {
        k.lower(): os.environ.get("YAP_STAGING_" + k, "")
        for k in ("HOST", "UUID", "ENV_ID", "REPO", "BRANCH", "HEALTH_HOST")
    }
    branch = cfg["branch"]
    require(
        len({hostname(cfg["host"]), hostname(cfg["health_host"]), proof["host"]}) == 3
        and re.search(MARKER, cfg["health_host"].split(".")[0])
        and re.search(MARKER, branch)
        and not re.search(
            r"(?:^|[./-])(?:prod|production|main|master)(?:[./-]|$)",
            branch.lower() + "/" + cfg["health_host"].split(".")[0],
        )
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,199}", branch)
        and ".." not in branch
        and "//" not in branch
        and re.fullmatch(ID, cfg["uuid"])
        and re.fullmatch(r"[1-9][0-9]*", cfg["env_id"])
        and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", cfg["repo"])
        and ".." not in cfg["repo"],
        "isolated staging target required",
    )
    return cfg


@contextmanager
def staging_token():
    # connect.py execs this command with a staging-only environment.
    token = os.getenv("YAP_STAGING_TOKEN")
    require(token and not os.getenv("YAP_COOLIFY_TOKEN"), "staging token only")
    os.environ["YAP_COOLIFY_TOKEN"] = token
    try:
        yield
    finally:
        del os.environ["YAP_COOLIFY_TOKEN"]


def binding(cfg):
    app = coolify.api(cfg["host"], "applications/" + cfg["uuid"])
    repo = cfg["repo"]
    require(
        app["uuid"] == cfg["uuid"]
        and str(app["environment_id"]) == cfg["env_id"]
        and app["git_branch"] == cfg["branch"]
        and app["git_repository"]
        in (repo, f"https://github.com/{repo}", f"https://github.com/{repo}.git")
        and app["fqdn"]
        in ("https://" + cfg["health_host"], "https://" + cfg["health_host"] + "/")
        and app["settings"]["is_auto_deploy_enabled"] is False
        and re.fullmatch(r"[1-9][0-9]*", str(app["id"])),
        "staging app binding mismatch",
    )
    return str(app["id"]), app.get("git_commit_sha")


def head(cfg):
    ref = github(cfg["repo"], "branches/" + quote(cfg["branch"], safe=""))
    require(ref["name"] == cfg["branch"], "wrong GitHub branch")
    sha = ref["commit"]["sha"]
    require(re.fullmatch(SHA, sha), "invalid GitHub SHA")
    return sha


def current(cfg, app_id, job=None, sha=None, restore=None):
    route = "applications/" + cfg["uuid"]
    inventory = coolify.api(cfg["host"], route + "/rollback-images")
    active = inventory["current"]
    require(
        re.fullmatch(SHA, active) and (sha is None or active == sha),
        "unexpected current commit",
    )
    for tag, running in ((active, True), (restore, False)):
        if tag is not None:
            require(
                any(
                    x["tag"] == tag
                    and x["is_current"] is running
                    and x["source"] == "local"
                    for x in inventory["images"]
                ),
                "missing local image",
            )
    rows = coolify.api(cfg["host"], "deployments/" + route + "?take=1")["deployments"]
    require(len(rows) == 1, "missing latest deployment")
    row = rows[0]
    require(
        str(row["application_id"]) == app_id
        and row["pull_request_id"] == 0
        and row["status"] == "finished"
        and row["commit"] == active
        and re.fullmatch(ID, row["deployment_uuid"])
        and (job is None or row["deployment_uuid"] == job),
        "unexpected latest deployment",
    )
    return active, row["deployment_uuid"]


def preflight(proof):
    cfg = target(proof)
    app_id, pin = binding(cfg)
    previous, prior_job = current(cfg, app_id)
    monitor(cfg["health_host"], previous)
    candidate = head(cfg)
    require(
        candidate != previous and pin in (None, "", "HEAD", candidate),
        "no distinct deployable branch head",
    )
    return {
        "action": "staging-deploy-and-rollback-v1",
        "railway": proof,
        "target": cfg,
        "app_id": app_id,
        "previous": previous,
        "previous_job": prior_job,
        "head": candidate,
    }


def wait_job(plan, job, rollback):
    for i in range(60):
        if i:
            time.sleep(5)
        row = coolify.api(plan["target"]["host"], "deployments/" + job)
        require(
            row["deployment_uuid"] == job
            and str(row["application_id"]) == plan["app_id"]
            and row["pull_request_id"] == 0
            and row["rollback"] is rollback
            and row["restart_only"] is False,
            "unexpected deployment",
        )
        if row["status"] == "finished":
            require(
                row["commit"] == plan["previous" if rollback else "head"],
                "wrong deployed commit",
            )
            return
        require(
            row["status"] in ("queued", "pending", "running", "in_progress"),
            "deployment failed",
        )
    raise TimeoutError("inspect staging deployment")


def journal():
    root = Path.home() / ".yap-protected"
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077,
        "unsafe journal directory",
    )
    path = root / "staging.sqlite"
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600),
        "r+b",
    ) as f:
        info = os.fstat(f.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and not info.st_mode & 0o077,
            "unsafe journal file",
        )
    db = sqlite3.connect(path)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("""CREATE TABLE IF NOT EXISTS drills(
        approval TEXT PRIMARY KEY, app TEXT, plan TEXT, state TEXT,
        deployment TEXT, rollback_job TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP)""")
    return db


def rehearse(plan, approval):
    require(approval == digest(plan), "approval mismatch")
    cfg = plan["target"]
    host, app = cfg["host"], cfg["uuid"]
    # Health sampling takes time. Recheck the selected resources immediately
    # before reserving the one-shot deployment.
    app_id, pin = binding(cfg)
    require(
        app_id == plan["app_id"] and pin in (None, "", "HEAD", plan["head"]),
        "application changed",
    )
    current(cfg, app_id, plan["previous_job"], plan["previous"])
    require(head(cfg) == plan["head"], "staging branch changed")
    with closing(journal()) as db:

        def record(state):
            with db:
                db.execute(
                    """UPDATE drills SET state=?, deployment=?, rollback_job=?,
                              updated=CURRENT_TIMESTAMP WHERE approval=?""",
                    (state, deployed, rolled, approval),
                )

        deployed = rolled = None
        with db:
            db.execute("BEGIN IMMEDIATE")
            require(
                not db.execute(
                    "SELECT 1 FROM drills WHERE app=? AND state!='verified'", (app,)
                ).fetchone(),
                "unresolved prior rehearsal",
            )
            db.execute(
                "INSERT INTO drills(approval,app,plan,state) VALUES(?,?,?,'deploy-uncertain')",
                (approval, app, encode(plan)),
            )
        jobs = coolify.api(host, "deploy", {"uuid": app})["deployments"]
        require(
            len(jobs) == 1 and jobs[0]["resource_uuid"] == app,
            "unexpected deployment resource",
        )
        deployed = jobs[0]["deployment_uuid"]
        require(
            re.fullmatch(ID, deployed) and deployed != plan["previous_job"],
            "unexpected deployment ID",
        )
        record("deploy-queued")
        wait_job(plan, deployed, False)
        record("deployed")
        monitor(cfg["health_host"], plan["head"])
        require(binding(cfg)[0] == plan["app_id"], "application changed")
        current(cfg, plan["app_id"], deployed, plan["head"], plan["previous"])
        record("rollback-uncertain")
        rolled = coolify.api(
            host, "applications/" + app + "/rollback", {"commit": plan["previous"]}
        )["deployment_uuid"]
        require(
            re.fullmatch(ID, rolled) and rolled not in (deployed, plan["previous_job"]),
            "unexpected rollback ID",
        )
        record("rollback-queued")
        wait_job(plan, rolled, True)
        monitor(cfg["health_host"], plan["previous"])
        require(binding(cfg)[0] == plan["app_id"], "application changed")
        current(cfg, plan["app_id"], rolled, plan["previous"])
        record("verified")
        return {
            "status": "verified",
            "deployment": deployed,
            "rollback": rolled,
            "restored": plan["previous"],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("preflight", "rehearse"))
    parser.add_argument("--proof", required=True, type=Path)
    parser.add_argument("--approve")
    args = parser.parse_args()
    if args.command == "rehearse":
        require(re.fullmatch("[0-9a-f]{64}", args.approve or ""), "approval required")
    else:
        require(args.approve is None, "preflight never accepts approval")
    proof = railway(args.proof)
    with staging_token():
        plan = preflight(proof)
        if args.command == "preflight":
            print(encode({"plan": plan, "digest": digest(plan)}))
        else:
            print(encode(rehearse(plan, args.approve)))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        sqlite3.Error,
        http.client.HTTPException,
    ) as exc:
        raise SystemExit(
            f"Staging halted ({type(exc).__name__}). Inspect the private journal and Coolify before any further action."
        ) from None
