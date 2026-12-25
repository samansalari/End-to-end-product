"""Start the actual Railway Dockerfile without credentials on a loopback-only port."""

import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_railway import REPO, request, send

name = "yap-poc-" + secrets.token_hex(6)
key = secrets.token_hex(32)
sha = os.environ["GITHUB_SHA"]
subprocess.run(
    ["docker", "build", "-f", "Dockerfile.railway", "-t", name, "."], check=True
)
try:
    subprocess.run(
        [
            "docker",
            "run",
            "--detach",
            "--rm",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=32m",
            "--memory=128m",
            "--pids-limit=32",
            "--name",
            name,
            "-p",
            "127.0.0.1::8080",
            "-e",
            "YAP_REPO=" + REPO,
            "-e",
            "YAP_POC_SHA=" + sha,
            "-e",
            "YAP_WEBHOOK_SECRET",
            name,
        ],
        env={**os.environ, "YAP_WEBHOOK_SECRET": key},
        check=True,
    )
    port = int(
        subprocess.check_output(["docker", "port", name, "8080/tcp"], text=True)
        .strip()
        .split(":")[-1]
    )
    addr = "127.0.0.1", port
    for _ in range(40):
        try:
            code, health = request(addr, "/health")
            break
        except OSError:
            time.sleep(0.25)
    else:
        raise RuntimeError("listener not ready")
    assert code == 200 and health["commit"] == sha and health["platform"] == "local"
    assert request(addr, "/demo")[1]["synthetic"] is True
    assert send(addr, secret=key.encode())[0] == 202
    assert send(addr, valid=False, secret=key.encode())[0] == 400
    print("Railway image started, example pipeline and local webhook verified")
finally:
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    subprocess.run(["docker", "image", "rm", name], capture_output=True)
