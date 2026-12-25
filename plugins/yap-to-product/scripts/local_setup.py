"""Private local Claude setup. Only the fixed OS dialog handles user input."""

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from yap import require

SERVICES = {
    "juice": "JUICE_API_KEY",
    "exa": "EXA_API_KEY",
    "parallel": "PARALLEL_API_KEY",
    "apify": "APIFY_TOKEN",
    "tinyfish": "TINYFISH_API_KEY",
    "treg": "TREG_TOKEN",
    "github": "YAP_GITHUB_TOKEN",
}

DIALOG = """
on run argv
    set fieldName to item 1 of argv
    set reply to display dialog ("Save " & fieldName & " locally in keys.env? An existing value will be replaced.") with title "Yap to Product" default answer "" with hidden answer buttons {"Cancel", "Save"} default button "Save" cancel button "Cancel" giving up after 180
    if gave up of reply then return ""
    return text returned of reply
end run
"""


def ask(field):
    require(sys.platform == "darwin", "The masked setup dialog requires macOS.")
    require(field in SERVICES.values(), "unsupported field")
    try:
        # No token in process arguments, shell history, Claude output or errors.
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", DIALOG, field],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=190,
            check=False,
            env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
        )
    except (subprocess.TimeoutExpired, OSError):
        raise ValueError("Local dialog unavailable. No key saved.") from None
    raw = result.stdout.removesuffix(b"\n")
    require(result.returncode == 0 and raw, "Cancelled or unavailable. No key saved.")
    require(
        re.fullmatch(rb"[!-~]{1,4096}", raw) and not raw.startswith((b"'", b'"')),
        "Invalid key. Use a single unquoted value without spaces.",
    )
    return raw


def configure(path, name, read):
    require(name in SERVICES, "choose one supported service name")
    field = SERVICES[name]
    before = read(path)
    value = ask(field)
    # Lock the original inode, reject a concurrent edit, then atomically replace.
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb+") as source:
        fcntl.flock(source, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(
            os.path.samestat(os.fstat(source.fileno()), path.lstat())
            and read(path) == before,
            "Configuration changed. Retry setup.",
        )
        prefix = field.encode() + b"="
        lines = source.read(32769).splitlines()
        new = [
            prefix + value if row.strip().startswith(prefix) else row for row in lines
        ]
        if not any(row.startswith(prefix) for row in new):
            new.append(prefix + value)
        fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".yap-")
        tmp = Path(filename)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(b"\n".join(new) + b"\n")
                out.flush()
                os.fsync(out.fileno())
            require(
                read(tmp) == {**before, field: value.decode("ascii")},
                "Could not validate the updated configuration.",
            )
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def report(values):
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "platform": sys.platform,
                "github_cli": bool(shutil.which("gh")),
                "masked_dialog": sys.platform == "darwin",
                "services": {
                    name: "configured" if field in values else "missing"
                    for name, field in SERVICES.items()
                },
            },
            indent=2,
        )
    )


def check_comfy():
    from comfy import fetch

    try:
        result = fetch("/system_stats")
        require(
            isinstance(result.get("system"), dict)
            and isinstance(result.get("devices"), list),
            "Unexpected ComfyUI response.",
        )
    except (OSError, ValueError, ConnectionError):
        raise ValueError("Could not verify ComfyUI on 127.0.0.1:8188.") from None
    print("ComfyUI reachable on 127.0.0.1:8188. No generation requested.")
