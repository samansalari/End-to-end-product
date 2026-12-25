"""Bounded read-only provider clients. No redirect, token persistence or arbitrary URL input."""

import http.client
import json
import os
import re
from urllib.parse import urlencode


def check(condition, message):
    if not condition:
        raise ValueError(message)


def get(host, path, auth=None):
    check(
        re.fullmatch(r"[A-Za-z0-9.-]+", host) and path.startswith("/"), "bad endpoint"
    )
    headers = {"Accept": "application/json", "User-Agent": "yap-delivery/0.4"}
    if auth:
        headers["Authorization"] = auth
    conn = http.client.HTTPSConnection(host, timeout=10)
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        check(response.status == 200, f"provider HTTP {response.status}")
        raw = response.read(4000001)
        check(len(raw) <= 4000000, "oversize response")
        return json.loads(raw)
    finally:
        conn.close()


def github(repo, route):
    check(re.fullmatch(r"[\w-]+/[\w.-]+", repo) and ".." not in repo, "invalid repo")
    token = os.getenv("YAP_GITHUB_TOKEN")
    return get(
        "api.github.com", f"/repos/{repo}/{route}", "Bearer " + token if token else None
    )


def tracker(plan, kind, key, repo=""):
    if kind == "jira":
        check(re.fullmatch(plan["project"] + r"-[1-9]\d*", key), "wrong project")
        host = plan["site"][8:]
        check(
            host == os.environ.get("YAP_JIRA_HOST")
            and re.fullmatch(r"[a-z0-9-]+\.atlassian\.net", host),
            "untrusted Jira host",
        )
        doc = get(
            host,
            "/rest/api/3/issue/" + key + "?fields=status,labels,project",
            "Basic " + os.environ["YAP_JIRA_BASIC"],
        )
        f = doc["fields"]
        check(
            doc["key"] == key and f["project"]["key"] == plan["project"], "wrong issue"
        )
        return dict(key=key, status=f["status"]["name"], labels=f["labels"])
    check(kind == "github" and re.fullmatch("[1-9][0-9]*", key), "issue number")
    doc = github(repo, "issues/" + key)
    check("pull_request" not in doc and str(doc["number"]) == key, "wrong issue")
    return dict(key=key, status=doc["state"], labels=[i["name"] for i in doc["labels"]])


def attest(policy, sha, pr):
    check(
        re.fullmatch("[a-f0-9]{40}", sha) and type(pr) is int and pr > 0,
        "invalid revision",
    )
    repo = policy["repo"]
    pull = github(repo, f"pulls/{pr}")
    check(
        pull["head"]["sha"] == sha
        and pull["base"]["ref"] == policy["branch"]
        and pull["base"]["repo"]["full_name"] == repo
        and pull["head"]["repo"]["full_name"] == repo
        and not pull["draft"]
        and (pull["state"] == "open" or pull["merged"] is True),
        "unexpected PR target",
    )
    reviews = github(repo, f"pulls/{pr}/reviews?per_page=100")
    check(len(reviews) < 100, "review pagination requires investigation")
    votes = {}
    for r in reviews:
        name = r["user"]["login"]
        if r["state"] in ("APPROVED", "DISMISSED", "CHANGES_REQUESTED"):
            votes[name] = (r["state"], r["commit_id"])
    check(
        not any(v[0] == "CHANGES_REQUESTED" for v in votes.values()),
        "changes requested",
    )
    approved = [
        n
        for n in policy["reviewers"]
        if n != pull["user"]["login"] and votes.get(n) == ("APPROVED", sha)
    ]
    check(approved, "no independent approval on revision")
    runs = []
    check(
        isinstance(policy["workflows"], list) and policy["workflows"],
        "workflow policy required",
    )
    for workflow in policy["workflows"]:
        check(type(workflow) is int and workflow > 0, "workflow id")
        params = urlencode(dict(head_sha=sha, per_page=1, event="push"))
        run = github(repo, f"actions/workflows/{workflow}/runs?" + params)[
            "workflow_runs"
        ][0]
        check(
            run["workflow_id"] == workflow
            and run["head_sha"] == sha
            and run["event"] == "push"
            and run["status"] == "completed"
            and run["conclusion"] == "success"
            and run["head_repository"]["full_name"] == repo,
            "CI not green on revision",
        )
        runs.append(run["id"])
    return dict(reviewer=approved[0], runs=runs, pr=pr, commit=sha)
