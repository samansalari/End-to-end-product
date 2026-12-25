"""Run an approved task graph through disposable, offline Docker agents."""

import concurrent.futures as futures
import json
import math
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import dependencies, digest, encode, execute, require, validate

ROLES = ("architecture", "quick-fix", "qa", "review")


def isolated(image, request, timeout):
    require(
        re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}|sha256:[a-f0-9]{64}", image)
        and not image.startswith("-"),
        "pin image by digest",
    )
    name = "yap-" + uuid.uuid4().hex
    args = [
        "docker",
        "run",
        "--name",
        name,
        "--pull=never",
        "--rm",
        "-i",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=96",
        "--memory=4g",
        "--cpus=2",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=128m",
        image,
    ]
    raw = encode(request).encode()
    require(len(raw) <= 512000, "oversize handoff")
    try:
        result = subprocess.run(
            args,
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        raise
    require(len(result.stdout) <= 100000, "oversize result")
    reply = json.loads(result.stdout)
    require(
        type(reply["pass"]) is bool
        and isinstance(reply["report"], str)
        and reply["report"].strip(),
        "invalid agent response",
    )
    return reply


def evaluate(images, cases, timeout, run=isolated):
    require(
        cases
        and {x["expected"] for x in cases} == {True, False}
        and all(type(x["expected"]) is bool for x in cases),
        "positive and negative controls required",
    )
    scores = []
    for config in images:
        rate = config["usdPerHour"]
        require(math.isfinite(rate) and rate >= 0, "rate")
        started = time.monotonic()
        correct = unsafe = 0
        for case in cases:
            result = run(config["image"], case["input"], timeout)
            correct += result["pass"] == case["expected"]
            unsafe += result["pass"] and not case["expected"]
        seconds = time.monotonic() - started
        scores.append(
            dict(
                image=config["image"],
                accuracy=correct / len(cases),
                falsePass=unsafe,
                seconds=seconds,
                estimatedUSD=seconds * rate / 3600,
            )
        )
    return scores


def select(scores, floor):
    require(0 < floor <= 1, "quality floor")
    eligible = [s for s in scores if s["accuracy"] >= floor and not s["falsePass"]]
    require(eligible, "no qualifying model")
    return min(
        eligible, key=lambda s: (s["estimatedUSD"], -s["accuracy"], s["seconds"])
    )["image"]


def orchestrate(db, plan, cfg, run=isolated):
    state = execute(db, plan, "status")
    allowed = cfg["tasks"]
    require(allowed and set(allowed) <= state.keys(), "unknown task")
    timeout = cfg["timeout"]
    require(type(timeout) is int and 1 <= timeout <= 1800, "timeout")
    workers = cfg.get("workers", 2)
    require(type(workers) is int and 1 <= workers <= 8, "parallelism")
    require(len(allowed) * 4 <= cfg["maxCalls"], "call budget")
    taskmap = {t["id"]: t for t in plan["tasks"]}
    images = dict(cfg["images"])
    if cfg.get("benchmark"):
        for role, scores in cfg["benchmark"].items():
            require(role in ROLES, "unknown role")
            pick = select(scores, cfg.get("floor", 1))
            require(pick in cfg["allowedImages"], "unapproved model")
            images[role] = pick
    reports = {}
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS fleet(id TEXT PRIMARY KEY,result TEXT)")
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for key in allowed:
            state = execute(db, plan, "status")
            task = taskmap[key]
            if (
                state[key]["stage"] not in ("ready", "start")
                or state[key].get("remote", {}).get("paused")
                or any(state[d]["stage"] != "accept" for d in dependencies(task))
            ):
                reports[key] = {"status": "blocked"}
                continue
            context = dict(task=task, context=allowed[key], plan=validate(plan))
            identity = digest([context, images, cfg["runId"]])
            with db:
                if not db.execute(
                    "INSERT OR IGNORE INTO fleet VALUES (?,NULL)", (identity,)
                ).rowcount:
                    old = db.execute(
                        "SELECT result FROM fleet WHERE id=?", (identity,)
                    ).fetchone()[0]
                    reports[key] = json.loads(old) if old else {"status": "uncertain"}
                    continue
            results = {}

            def invoke(role, context=context):
                return run(images[role], dict(context, role=role), timeout)

            try:
                for role in ROLES[:2]:
                    results[role] = invoke(role)
                    if not results[role]["pass"]:
                        break
                    context[role] = results[role]["report"]
                else:
                    jobs = {r: pool.submit(invoke, r) for r in ROLES[2:]}
                    for role, job in jobs.items():
                        results[role] = job.result()
                ok = len(results) == 4 and all(x["pass"] for x in results.values())
                report = dict(
                    status="review-required" if ok else "blocked", results=results
                )
            except Exception as exc:
                report = dict(status="failed", reason=type(exc).__name__)
            with db:
                db.execute(
                    "UPDATE fleet SET result=? WHERE id=?", (encode(report), identity)
                )
            reports[key] = report
    return reports


if __name__ == "__main__":
    conf = json.loads(Path(sys.argv[1]).read_text())
    scores = evaluate(conf["candidates"], conf["cases"], conf["timeout"])
    print(encode({"scores": scores, "selected": select(scores, conf.get("floor", 1))}))
