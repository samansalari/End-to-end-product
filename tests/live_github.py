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
