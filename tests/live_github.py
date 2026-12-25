"""Read-only live smoke on the exact repository and revision running CI."""

import os
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
from adapters import check, github

sha = os.environ["GITHUB_SHA"]
repo = os.environ["GITHUB_REPOSITORY"]
check(github(repo, "commits/" + sha)["sha"] == sha, "wrong remote revision")
check(
    github(repo, "actions/runs/" + os.environ["GITHUB_RUN_ID"])["head_sha"] == sha,
    "wrong CI head",
)
print("GitHub revision and workflow run verified")

from board import GitHub

client = GitHub(repo)
meta = client.api(client.prefix)
check(meta["full_name"] == repo, "repository scope")
print("Issues enabled:", meta["has_issues"])
check(
    isinstance(client.api(client.prefix + "/issues?state=all&per_page=1"), list),
    "Issues list",
)
data = client.query(
    """query{owner:__type(name:"ProjectV2Owner"){fields{name}} create:__type(name:"CreateProjectV2Input"){inputFields{name}}}"""
)
check(
    any(f["name"] == "projectsV2" for f in data["owner"]["fields"]), "Projects schema"
)
check(
    any(f["name"] == "repositoryId" for f in data["create"]["inputFields"]),
    "repository binding",
)
print("GitHub Issues list and Projects GraphQL schema verified")

# Relay the actual push payload on the hosted runner. The test signs it locally.
# No external listener is exposed and no operator secret is available to CI.
import hashlib
import hmac
import http.client
import secrets
import sqlite3
import threading
import hooks

check(os.environ["GITHUB_EVENT_NAME"] == "push", "expected push")
raw = Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()
secret = secrets.token_hex(32)
os.environ["YAP_WEBHOOK_SECRET"] = secret
signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
db = sqlite3.connect(":memory:", check_same_thread=False)
with hooks.server(db, {"repo": repo}, 0) as listener:
    thread = threading.Thread(target=listener.serve_forever, daemon=True)
    thread.start()
    try:
        for payload, status in ((raw, 202), (raw, 202), (raw + b" ", 400)):
            conn = http.client.HTTPConnection(*listener.server_address, timeout=5)
            try:
                conn.request(
                    "POST",
                    "/github",
                    payload,
                    {"X-GitHub-Event": "push", "X-Hub-Signature-256": signature},
                )
                check(conn.getresponse().status == status, "webhook transport")
            finally:
                conn.close()
    finally:
        listener.shutdown()
        thread.join()
check(
    db.execute("SELECT sha FROM pushes").fetchall() == [(sha,)],
    "event mismatch or duplicate",
)
db.close()
print(
    "Real Actions push received by loopback listener, local signature, replay and tamper checks passed"
)
