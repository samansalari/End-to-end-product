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
