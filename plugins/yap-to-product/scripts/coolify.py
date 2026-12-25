"""One external trigger per approved application/revision. Never retry an uncertain POST."""

import http.client
import json
import os
import re
import time
from urllib.parse import quote

from adapters import attest, check, github
from operations import monitor
from yap import digest, execute


def api(host, route, body=None):
    check(
        re.fullmatch("[A-Za-z0-9.-]+(:[0-9]{1,5})?", host),
        "Coolify HTTPS host required",
    )
    conn = http.client.HTTPSConnection(host, timeout=15)
    try:
        conn.request(
            "POST" if body else "GET",
            "/api/v1/" + route,
            json.dumps(body) if body else None,
            {
                "Authorization": "Bearer " + os.environ["YAP_COOLIFY_TOKEN"],
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        response = conn.getresponse()
        check(
            response.status in (200, 201, 202),
            "Coolify returned HTTP " + str(response.status),
        )
        raw = response.read(8000001)
        check(len(raw) <= 8000000, "oversized deployment response")
        return json.loads(raw)
    finally:
        conn.close()


def preflight(policy):
    """Check the app binding with a GET only, including when autoDeploy is off."""
    cfg = policy["coolify"]
    app, host = cfg["uuid"], cfg["host"]
    check(
        re.fullmatch("[a-zA-Z0-9-]+", app) and os.environ.get("YAP_COOLIFY_TOKEN"),
        "missing resource or token",
    )
    target = api(host, "applications/" + app)
    check(
        target["uuid"] == app
        and target["git_branch"] == policy["branch"]
        and target["git_repository"]
        in (
            policy["repo"],
            "https://github.com/" + policy["repo"],
            "https://github.com/" + policy["repo"] + ".git",
        ),
        "unexpected deployment target",
    )
    return {"application": "matched", "autoDeploy": cfg.get("autoDeploy") is True}


def deploy(db, plan, key, policy, request):
    cfg = policy["coolify"]
    app = cfg["uuid"]
    host = cfg["host"]
    sha = request["proof"]["commit"]
    check(
        cfg.get("autoDeploy") is True
        and request["action"] == "release"
        and request["policy"] == digest(policy),
        "deployment disabled",
    )
    check(
        re.fullmatch("[a-zA-Z0-9-]+", app) and os.environ.get("YAP_COOLIFY_TOKEN"),
        "missing resource or token",
    )
    state = execute(db, plan, "status")[key]
    check(state["stage"] == "release" and state["commit"] == sha, "release changed")
    check(attest(policy, sha, request["pr"]) == request["evidence"], "checks changed")
    ref = github(policy["repo"], "commits/" + quote(policy["branch"], safe=""))
    check(ref["sha"] == sha, "branch advanced")
    preflight(policy)
    if policy.get("webhooks") is True:
        from hooks import drain

        remote = drain(db, plan)
        check(not remote.get(key, {}).get("paused"), "remote hold")
    check(execute(db, plan, "status")[key]["stage"] == "release", "release revoked")
    identity = digest([host, app, sha])
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS deployments(id TEXT PRIMARY KEY, job TEXT, status TEXT)"
        )
        db.execute("INSERT INTO deployments VALUES (?,NULL,'uncertain')", (identity,))
    response = api(host, "deploy", {"uuid": app})
    jobs = response["deployments"]
    check(len(jobs) == 1 and jobs[0]["resource_uuid"] == app, "unexpected resource")
    job = jobs[0]["deployment_uuid"]
    check(re.fullmatch("[a-zA-Z0-9-]+", job), "unexpected job")
    with db:
        db.execute(
            "UPDATE deployments SET job=?, status='queued' WHERE id=?", (job, identity)
        )
    for attempt in range(60):
        if attempt:
            time.sleep(5)
        row = api(host, "deployments/" + job)
        check(row["deployment_uuid"] == job, "wrong job")
        if row["status"] == "finished":
            check(row["commit"] == sha, "wrong deployed revision")
            monitor(policy["health_host"], sha)
            with db:
                db.execute(
                    "UPDATE deployments SET status='verified' WHERE id=?", (identity,)
                )
            return {"deployment": job, "verified": sha}
        check(
            row["status"] in ("queued", "in_progress", "pending", "running"),
            "deployment unsuccessful",
        )
    raise TimeoutError("inspect Coolify before taking further action")
