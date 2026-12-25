"""One-shot Railway PoC in a new, empty project via a project-scoped token."""

import argparse
import http.client
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import github
from yap import digest, encode, require

IDENTITY = "query {projectToken {projectId environmentId}}"
SCOPE = """query project($id: String!) {
 project(id:$id) { id name services {edges {node {id}}} environments {edges {node {id name}}} }
}"""
CREATE = """mutation serviceCreate($input:ServiceCreateInput!) {
 serviceCreate(input:$input){id name}
}"""
DOMAIN = """mutation serviceDomainCreate($input:ServiceDomainCreateInput!) {
 serviceDomainCreate(input:$input){domain}
}"""


def api(query, variables):
    token = os.getenv("RAILWAY_TOKEN", "")
    require(re.fullmatch(r"[!-~]+", token), "set Railway project token")
    conn = http.client.HTTPSConnection("backboard.railway.com", timeout=30)
    try:
        conn.request(
            "POST",
            "/graphql/v2",
            encode({"query": query, "variables": variables}).encode(),
            {
                "Content-Type": "application/json",
                "Project-Access-Token": token,
                "User-Agent": "yap-railway/0.8",
            },
        )
        res = conn.getresponse()
        require(res.status == 200, f"Railway HTTP {res.status}")
        raw = res.read(1_000_001)
        require(len(raw) <= 1_000_000, "Railway response too large")
        doc = json.loads(raw)
        require(
            not doc.get("errors") and isinstance(doc.get("data"), dict),
            "Railway rejected request",
        )
        return doc["data"]
    finally:
        conn.close()


def provision(repo, approve=None):
    require(
        re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo) and ".." not in repo,
        "repository slug",
    )
    secret = os.getenv("YAP_WEBHOOK_SECRET", "")
    require(
        re.fullmatch("[A-Za-z0-9_-]{32,128}", secret), "use the generated webhook key"
    )
    identity = api(IDENTITY, {})["projectToken"]
    project = api(SCOPE, {"id": identity["projectId"]})["project"]
    environments = project["environments"]["edges"]
    require(
        project["id"] == identity["projectId"]
        and not project["services"]["edges"]
        and len(environments) == 1
        and environments[0]["node"]["id"] == identity["environmentId"],
        "new, empty, single-environment Railway project required",
    )
    sha = github(repo, "commits/main")["sha"]
    require(re.fullmatch("[0-9a-f]{40}", sha), "invalid revision")
    for path in ("railway.json", "Dockerfile.railway"):
        require(
            github(repo, "contents/" + quote(path) + "?ref=" + sha)["type"] == "file",
            "missing Railway build file",
        )
    plan = {
        "repo": repo,
        "ref": "main",
        "reviewed_head": sha,
        "project": project["name"],
        **identity,
        "service": "yap-poc",
        "public_https": True,
        "github_auto_deploy_possible": True,
    }
    if not approve:
        return {**plan, "approval": digest(plan)}
    require(approve == digest(plan), "project or revision changed")
    service = api(
        CREATE,
        {
            "input": {
                "projectId": project["id"],
                "name": "yap-poc",
                "source": {"repo": repo},
                "branch": "main",
                "variables": {"YAP_WEBHOOK_SECRET": secret, "YAP_REPO": repo},
            }
        },
    )["serviceCreate"]
    require(service["name"] == "yap-poc" and service["id"], "unexpected service")
    domain = api(
        DOMAIN,
        {
            "input": {
                "serviceId": service["id"],
                "environmentId": identity["environmentId"],
            }
        },
    )["serviceDomainCreate"]["domain"]
    require(
        re.fullmatch(r"[a-z0-9.-]+\.railway\.app", domain), "inspect generated domain"
    )
    return {
        "service": service["id"],
        "url": "https://" + domain + "/github",
        "reviewed_head": sha,
        "status": "provisioned_unverified",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo")
    parser.add_argument("--approve")
    args = parser.parse_args()
    try:
        print(encode(provision(args.repo, args.approve)))
    except (
        KeyError,
        TypeError,
        ValueError,
        OSError,
        http.client.HTTPException,
        AttributeError,
        RecursionError,
    ) as e:
        why = str(e) if type(e) is ValueError else "provider error"
        raise SystemExit(
            why + ". Inspect Railway before retrying. Never repeat an uncertain create."
        ) from None
