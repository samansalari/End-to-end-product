"""Reconcile an approved ledger with GitHub.com using REST and Projects v2."""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import dependencies, digest, execute, require, validate

STAGES = {
    "start": "In Progress",
    "built": "Code Review",
    "verify": "Testing",
    "review": "Ready to Deploy",
    "release": "Ready to Deploy",
    "live": "Production",
    "accept": "Done",
}


class GitHub:
    def __init__(self, repo):
        self.repo = repo
        self.prefix = "repos/" + repo

    def api(self, path, payload=None, method="GET"):
        cmd = ["gh", "api", "--hostname", "github.com", path]
        if method == "DELETE":
            cmd.extend(["--method", "DELETE"])
        if payload is not None:
            cmd.extend(["--method", "POST", "--input", "-"])
        env = dict(os.environ, GH_PROMPT_DISABLED="1")
        if env.get("YAP_GITHUB_TOKEN"):
            env["GH_TOKEN"] = env["YAP_GITHUB_TOKEN"]
        proc = subprocess.run(
            cmd,
            input=json.dumps(payload).encode() if payload is not None else None,
            capture_output=True,
            timeout=45,
            env=env,
        )
        require(
            proc.returncode == 0,
            "GitHub request failed at "
            + path.split("?")[0]
            + "; check permissions and reconcile before retry",
        )
        return json.loads(proc.stdout or b"{}")

    def remove_label(self, path, name):
        from urllib.parse import quote

        self.api(
            self.prefix + path + "/labels/" + quote(name, safe=""), method="DELETE"
        )

    def query(self, query, **variables):
        response = self.api("graphql", dict(query=query, variables=variables))
        require(
            not response.get("errors") and response.get("data"),
            "GraphQL denied or partial result",
        )
        return response["data"]

    def rows(self, path):
        for page in range(1, 1001):
            rows = self.api(
                self.prefix
                + path
                + ("&" if "?" in path else "?")
                + f"per_page=100&page={page}"
            )
            require(isinstance(rows, list), "unexpected page")
            yield from rows
            if len(rows) < 100:
                return
        raise ValueError("incomplete listing")

    def post(self, path, **body):
        return self.api(self.prefix + path, body)

    def project(self, title, db):
        info = self.api(self.prefix)
        require(
            info["full_name"] == self.repo
            and info["has_issues"]
            and not info["archived"],
            "Enable Issues and verify repository",
        )
        owner = info["owner"]["node_id"]
        cursor = None
        matches = []
        while True:
            page = self.query(
                """query($owner:ID!,$cursor:String){node(id:$owner){... on ProjectV2Owner{projectsV2(first:50,after:$cursor){nodes{id title closed} pageInfo{hasNextPage endCursor}}}}}""",
                owner=owner,
                cursor=cursor,
            )["node"]["projectsV2"]
            matches.extend(p for p in page["nodes"] if p["title"] == title)
            if not page["pageInfo"]["hasNextPage"]:
                break
            cursor = page["pageInfo"]["endCursor"]
        require(
            len(matches) <= 1 and not any(p["closed"] for p in matches),
            "ambiguous or closed project",
        )
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS project_binding(title TEXT PRIMARY KEY, node TEXT)"
            )
            saved = db.execute(
                "SELECT node FROM project_binding WHERE title=?", (title,)
            ).fetchone()
            if not matches:
                require(not saved, "project missing or uncertain; reconcile first")
                db.execute("INSERT INTO project_binding VALUES (?,NULL)", (title,))
        if matches:
            pid = matches[0]["id"]
            require(not saved or saved[0] in (None, pid), "project identity changed")
        else:
            pid = self.query(
                """mutation($input:CreateProjectV2Input!){createProjectV2(input:$input){projectV2{id}}}""",
                input=dict(ownerId=owner, title=title, repositoryId=info["node_id"]),
            )["createProjectV2"]["projectV2"]["id"]
        with db:
            db.execute(
                "INSERT OR REPLACE INTO project_binding VALUES (?,?)", (title, pid)
            )
        field = self.query(
            """query($id:ID!){node(id:$id){... on ProjectV2{field(name:"Status"){... on ProjectV2SingleSelectField{id options{id name}}}}}}""",
            id=pid,
        )["node"]["field"]
        opts = {o["name"].lower(): o["id"] for o in field["options"]}
        require(
            {"todo", "in progress", "done"} <= opts.keys(),
            "Project needs Todo, In Progress and Done",
        )
        return pid, field["id"], opts

    def stage(self, project, issue, name):
        pid, field, options = project
        fallback = (
            "todo"
            if name in ("Ready", "Backlog", "Ideas", "Blocked")
            else "in progress"
        )
        option = options.get(name.lower(), options[fallback])
        item = self.query(
            """mutation($input:AddProjectV2ItemByIdInput!){addProjectV2ItemById(input:$input){item{id}}}""",
            input=dict(projectId=pid, contentId=issue["node_id"]),
        )["addProjectV2ItemById"]["item"]["id"]
        result = self.query(
            """mutation($input:UpdateProjectV2ItemFieldValueInput!){updateProjectV2ItemFieldValue(input:$input){projectV2Item{id}}}""",
            input=dict(
                projectId=pid,
                itemId=item,
                fieldId=field,
                value=dict(singleSelectOptionId=option),
            ),
        )
        require(
            result["updateProjectV2ItemFieldValue"]["projectV2Item"]["id"] == item,
            "status not confirmed",
        )


def publish(db, plan, approval, client=None):
    filename = db.execute("PRAGMA database_list").fetchone()[2]
    if not filename:
        return reconcile(db, plan, approval, client)
    import fcntl

    with open(filename + ".sync-lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return reconcile(db, plan, approval, client)


def reconcile(db, plan, approval, client=None):
    token = validate(plan)
    require(token == approval, "preview digest changed")
    state = execute(db, plan, "status")
    repo = plan["repo"]
    client = client or GitHub(repo)
    branches = {}
    for _, _, raw in execute(db, plan, "audit"):
        e = json.loads(raw)
        if e.get("action") == "start":
            branches[e["id"]] = e["proof"]["branch"]
    project = client.project(plan["project"], db)
    issues = [i for i in client.rows("/issues?state=all") if "pull_request" not in i]
    milestones = {m["title"]: m["number"] for m in client.rows("/milestones?state=all")}
    labels = {x["name"].lower() for x in client.rows("/labels")}
    found = {}
    result = {}
    for task in plan["tasks"]:
        key = task["id"]
        marker = "yap-" + digest([repo, plan["project"], key])[:32]
        tag = "<!-- " + marker + " -->"
        hits = [i for i in issues if tag in (i["body"] or "")]
        require(len(hits) <= 1, "duplicate marker " + key)
        entry = state[key]
        if entry["sync"] == "linked":
            require(
                hits and entry["issue"] == repo + "#" + str(hits[0]["number"]),
                "missing or changed binding",
            )
        if not hits:
            require(
                entry["sync"] == "local", "unconfirmed creation; check remote " + key
            )
            require(
                not any(
                    i["title"].casefold() == task["title"].casefold() for i in issues
                ),
                "title conflict " + key,
            )
            body = (
                tag
                + "\n## Acceptance criteria\n"
                + "\n".join("- [ ] " + c for c in task["criteria"])
            )
            args = dict(title=task["title"], body=body)
            if "milestone" in task:
                title = task["milestone"]
                if title not in milestones:
                    milestones[title] = client.post("/milestones", title=title)[
                        "number"
                    ]
                args["milestone"] = milestones[title]
            execute(db, plan, "reserve", key, {}, token)
            issue = client.post("/issues", **args)
            require(tag in (issue["body"] or ""), "creation not confirmed")
            issues.append(issue)
        else:
            issue = hits[0]
        ref = repo + "#" + str(issue["number"])
        if entry["sync"] != "linked":
            execute(db, plan, "bind", key, dict(repo=repo, marker=marker, issue=ref))
        found[key] = issue
        result[key] = dict(issue=ref)
    for task in plan["tasks"]:
        key = task["id"]
        i = found[key]
        path = "/issues/" + str(i["number"])
        needs = dependencies(task)
        if needs:
            existing = {x["id"] for x in client.rows(path + "/dependencies/blocked_by")}
            for dep in sorted(needs):
                if found[dep]["id"] not in existing:
                    client.post(
                        path + "/dependencies/blocked_by", issue_id=found[dep]["id"]
                    )
        if "parent" in task:
            children = "/issues/" + str(found[task["parent"]]["number"]) + "/sub_issues"
            if not any(x["id"] == i["id"] for x in client.rows(children)):
                client.post(children, sub_issue_id=i["id"])
        pr = task.get("pr")
        if not pr and key in branches:
            from urllib.parse import urlencode

            matches = [
                x
                for x in client.rows(
                    "/pulls?"
                    + urlencode(
                        dict(state="all", head=repo.split("/")[0] + ":" + branches[key])
                    )
                )
                if (x["head"].get("repo") or {}).get("full_name") == repo
                and x["head"]["ref"] == branches[key]
            ]
            require(len(matches) <= 1, "ambiguous PR for branch")
            if matches:
                pr = matches[0]["number"]
        if pr:
            pull = client.api(client.prefix + "/pulls/" + str(pr))
            require(
                pull["base"]["repo"]["full_name"] == repo and pull["number"] == pr,
                "PR mismatch",
            )
            note = "Related to #" + str(pr) + " (delivery tracking)"
            if not any(x["body"] == note for x in client.rows(path + "/comments")):
                client.post(path + "/comments", body=note)
        stage = STAGES.get(state[key]["stage"], task.get("bucket", "Ready"))
        if state[key]["stage"] == "ready" and any(
            state[d]["stage"] != "accept" for d in needs
        ):
            stage = "Blocked"
        if (
            state[key].get("remote", {}).get("paused")
            and state[key]["stage"] != "accept"
        ):
            stage = "Blocked"
        label = "yap:" + stage.lower().replace(" ", "-")
        desired = {label, *task.get("labels", [])}
        have = {x["name"] for x in i["labels"]}
        for name in sorted(desired):
            if name.lower() not in labels:
                client.post("/labels", name=name, color="3956ad")
                labels.add(name.lower())
        if desired - have:
            client.post(path + "/labels", labels=sorted(desired - have))
        for old in have - desired:
            if old in {
                "yap:" + s.lower().replace(" ", "-")
                for s in (*STAGES.values(), "Ideas", "Ready", "Backlog", "Blocked")
            }:
                client.remove_label(path, old)
        client.stage(project, i, stage)
        result[key]["stage"] = stage
    return dict(project=project[0], tasks=result)
