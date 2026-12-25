"""Check the configured service or revert a local immutable release pointer."""

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapters import check, get


def monitor(host, expected, count=3, interval=5):
    check(
        re.fullmatch("[0-9a-f]{40}", expected) and 1 <= count <= 120,
        "invalid monitor input",
    )
    for i in range(count):
        if i:
            time.sleep(interval)
        result = get(host, "/health")
        check(
            result.get("status") == "ok" and result.get("commit") == expected,
            "service unhealthy or wrong revision",
        )
    return expected


def switch(root, current, target):
    check(
        all(re.fullmatch("[a-f0-9]{40}", x) for x in (current, target))
        and current != target,
        "bad target",
    )
    link = root / "current"
    check(
        link.is_symlink() and os.readlink(link) == current, "unexpected active revision"
    )
    dest = root / target
    check(
        dest.is_dir()
        and not dest.is_symlink()
        and (dest / "REVISION").read_text().strip() == target,
        "missing release",
    )
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        temp = Path(tmp) / "next"
        temp.symlink_to(target)
        os.replace(temp, link)


def rollback(root, host, current, target):
    import fcntl

    with (root / ".release-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        switch(root, current, target)
        try:
            monitor(host, target)
        except Exception as e:
            raise RuntimeError(
                "Pointer changed but rollback health not confirmed. Stop and inspect service."
            ) from e


if __name__ == "__main__":
    policy = json.loads((Path.home() / ".yap-protected/policy.json").read_text())
    command, sha = sys.argv[1:]
    if command == "monitor":
        print(monitor(policy["health_host"], sha, 12))
    elif command == "rollback":
        check(sha == policy["deployed"], "unexpected revision")
        rollback(
            Path(policy["release_root"]), policy["health_host"], sha, policy["previous"]
        )
        print("Rollback health confirmed")
    else:
        raise SystemExit("monitor or rollback required")
