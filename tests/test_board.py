import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "plugins/yap-to-product/scripts"))
from board import GitHub, publish
from yap import execute, validate


class Remote(GitHub):
    def __init__(self):
        super().__init__("org/repo")
        self.projects = []
        self.data = {
            k: []
            for k in [
                "/pulls",
                "/issues",
                "/labels",
                "/milestones",
                "/issues/1/sub_issues",
                "/issues/2/dependencies/blocked_by",
                "/issues/2/comments",
            ]
        }
        self.options = {}
        self.lost = False
        self.enabled = True

    def api(self, path, payload=None, method="GET"):
        if path == "graphql":
            q = payload["query"]
            v = payload["variables"].get("input", {})
            if "projectsV2(" in q:
                out = dict(
                    node=dict(
                        projectsV2=dict(
                            nodes=self.projects, pageInfo=dict(hasNextPage=False)
                        )
                    )
                )
            elif "createProjectV2(" in q:
                self.projects.append(dict(title=v["title"], closed=False, id="P"))
                out = dict(createProjectV2=dict(projectV2=dict(id="P")))
            elif "field(name:" in q:
                out = dict(
                    node=dict(
                        field=dict(
                            id="status",
                            options=[
                                dict(id=n, name=n)
                                for n in ("Todo", "In Progress", "Done")
                            ],
                        )
                    )
                )
            elif "addProjectV2ItemById(" in q:
                out = dict(addProjectV2ItemById=dict(item=dict(id=v["contentId"])))
            elif "updateProjectV2ItemFieldValue(" in q:
                self.options[v["itemId"]] = v["value"]["singleSelectOptionId"]
                out = dict(
                    updateProjectV2ItemFieldValue=dict(
                        projectV2Item=dict(id=v["itemId"])
                    )
                )
            else:
                raise AssertionError(q)
            return dict(data=out)
        path = path.removeprefix(self.prefix).split("?")[0]
        if not path:
            return dict(
                node_id="R",
                owner=dict(node_id="U"),
                full_name=self.repo,
                has_issues=self.enabled,
                archived=False,
            )
        if path == "/pulls/9":
            return dict(number=9, base=dict(repo=dict(full_name=self.repo)))
        if method == "DELETE":
            item = self.data["/issues"][int(path.split("/")[2]) - 1]
            item["labels"] = [
                x
                for x in item["labels"]
                if x["name"] != path.split("/")[-1].replace("%3A", ":")
            ]
            return {}
        if payload is None:
            return self.data[path]
        if path.endswith("/labels") and path != "/labels":
            self.data["/issues"][int(path.split("/")[2]) - 1]["labels"].extend(
                dict(name=x) for x in payload["labels"]
            )
            return {}
        num = len(self.data[path]) + 1
        if path.endswith(("blocked_by", "sub_issues")):
            row = dict(id=next(iter(payload.values())))
        else:
            row = dict(payload, number=num, id=num + 100, node_id=str(num), labels=[])
        self.data[path].append(row)
        if self.lost and path == "/issues":
            raise TimeoutError
        return row


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.r = Remote()
        self.p = json.loads((R / "example.json").read_text())
        self.p["tasks"][1].update(
            parent="catalog",
            needs=[],
            criteria=["[needs:catalog] search"],
            pr=9,
            milestone="MVP",
            labels=["feature"],
        )
        self.token = validate(self.p)
        execute(self.db, self.p, "init", approval=self.token)

    def sync(self):
        return publish(self.db, self.p, self.token, self.r)

    def test_repeat(self):
        self.assertEqual(self.sync()["tasks"]["search"]["stage"], "Blocked")
        self.sync()
        self.assertEqual(len(self.r.projects), 1)
        for k, v in self.r.data.items():
            if k not in ("/labels", "/pulls"):
                self.assertEqual(len(v), 2 if k == "/issues" else 1, k)
        self.assertEqual(
            self.r.data["/issues/2/dependencies/blocked_by"], [{"id": 101}]
        )
        self.assertEqual(self.r.data["/issues/1/sub_issues"], [{"id": 102}])

    def test_transition(self):
        self.sync()
        execute(self.db, self.p, "start", "catalog", {"branch": "dev"})
        self.sync()
        self.assertEqual(self.r.options["1"], "In Progress")
        self.assertEqual(
            self.r.data["/issues"][0]["labels"], [dict(name="yap:in-progress")]
        )

    def test_lost(self):
        self.r.lost = True
        with self.assertRaises(TimeoutError):
            self.sync()
        self.r.lost = False
        self.sync()
        self.assertEqual(len(self.r.data["/issues"]), 2)

    def test_missing_after_timeout(self):
        self.r.lost = True
        with self.assertRaises(TimeoutError):
            self.sync()
        self.r.data["/issues"].clear()
        with self.assertRaises(ValueError):
            self.sync()

    def test_disabled(self):
        self.r.enabled = False
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse(self.r.projects)

    def test_duplicate(self):
        self.sync()
        self.r.data["/issues"] *= 2
        with self.assertRaises(ValueError):
            self.sync()

    def test_inferred_block(self):
        with self.assertRaises(ValueError):
            execute(self.db, self.p, "start", "search", {"branch": "test"})

    def test_parent_cycle(self):
        self.p["tasks"][0]["parent"] = "search"
        with self.assertRaises(ValueError):
            validate(self.p)

    def test_pr_ignored(self):
        self.sync()
        self.r.data["/issues"][0]["pull_request"] = {}
        with self.assertRaises(ValueError):
            self.sync()

    def test_no_consent(self):
        with self.assertRaises(ValueError):
            publish(self.db, self.p, "", self.r)
        self.assertFalse(self.r.projects)

    def test_partial_graphql(self):
        with (
            patch.object(
                GitHub, "api", return_value={"data": {"node": {}}, "errors": [{}]}
            ),
            self.assertRaises(ValueError),
        ):
            GitHub("org/repo").query("query")

    def test_detect_branch(self):
        self.r.data["/pulls"] = [
            dict(number=9, head=dict(ref="feature", repo={"full_name": "org/repo"}))
        ]
        execute(self.db, self.p, "start", "catalog", {"branch": "feature"})
        self.r.data["/issues/1/comments"] = []
        self.sync()
        self.assertIn("#9", self.r.data["/issues/1/comments"][0]["body"])
