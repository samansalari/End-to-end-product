"""One private key file, explicit per-command credential routing. Never source as shell."""

import argparse
import json
import os
import re
import secrets
import stat
import sys
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sources import KEYS as MARKET
from yap import require

FILE = Path.home() / ".config/yap-to-product/keys.env"
TEMPLATE = HERE.parent / "keys.env.example"
KEYS = {**MARKET, "treg": "TREG_TOKEN"}
STAGE = {
    "YAP_STAGING_" + k
    for k in ("TOKEN", "HOST", "UUID", "ENV_ID", "REPO", "BRANCH", "HEALTH_HOST")
}
HOOK = {"YAP_HOOK_TOKEN", "YAP_WEBHOOK_URL", "YAP_WEBHOOK_SECRET"}
ALL = (
    set(KEYS.values())
    | STAGE
    | HOOK
    | {"JUICE_API_KEY", "YAP_GITHUB_TOKEN", "YAP_COOLIFY_TOKEN", "RAILWAY_TOKEN"}
)
SCRIPTS = (
    "market",
    "competition",
    "economics",
    "studio",
    "creative",
    "comfy",
    "juice",
    "railway",
    "delivery_hook",
    "hooks",
    "staging",
    "protected",
    "yap",
)


def secure(info, folder=False):
    kind = stat.S_ISDIR if folder else stat.S_ISREG
    require(
        kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
        "private owner-only directory/file required",
    )
    if not folder:
        require(info.st_nlink == 1 and info.st_size <= 32768, "unsafe key file")


def init(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    secure(path.parent.lstat(), True)
    text = TEMPLATE.read_text().replace(
        "YAP_WEBHOOK_SECRET=\n", "YAP_WEBHOOK_SECRET=" + secrets.token_hex(32) + "\n"
    )
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w"
    ) as f:
        f.write(text)


def read(path):
    secure(path.parent.lstat(), True)
    with os.fdopen(
        os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
    ) as f:
        secure(os.fstat(f.fileno()))
        raw = f.read(32769)
    require(len(raw) <= 32768 and raw.isascii(), "invalid key file encoding or length")
    result = {}
    for num, line in enumerate(raw.decode().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        require(
            sep
            and key in ALL
            and key not in result
            and re.fullmatch(r"[!-~]{0,4096}", value)
            and not value.startswith(("'", '"')),
            f"invalid or duplicate field on line {num}",
        )
        result[key] = value
    return {k: v for k, v in result.items() if v}


def allowed(module, args):
    require(module in SCRIPTS, "unknown module")
    if module in ("market", "competition"):
        # Pass only the providers explicitly selected in this invocation.
        flags = {a.split("=", 1)[1] for a in args if a.startswith("--live=")}
        flags.update(b for a, b in pairwise(args) if a == "--live")
        return {
            KEYS[n]
            for n in flags
            if n in KEYS and (module == "market" or n in ("apify", "tinyfish"))
        }
    if module == "juice" and "--live" in args:
        return {"JUICE_API_KEY"}
    if module == "railway":
        return {"RAILWAY_TOKEN", "YAP_WEBHOOK_SECRET"}
    if module == "delivery_hook":
        return HOOK
    if module == "staging":
        return STAGE | {"YAP_GITHUB_TOKEN"}
    if module == "hooks" and len(args) > 1 and args[1] == "listen":
        return {"YAP_WEBHOOK_SECRET"}
    if module == "yap":
        return (
            {"YAP_GITHUB_TOKEN"} if args[1:2] == ["sync"] or "--sync" in args else set()
        )
    if module in ("hooks", "protected"):
        scope = {"YAP_GITHUB_TOKEN"}
        if (
            module == "protected"
            and len(args) > 1
            and args[1] in ("apply", "coolify-check")
        ):
            scope.add("YAP_COOLIFY_TOKEN")
        return scope
    return set()


def environment(values, module, args):
    common = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ", "XDG_RUNTIME_DIR")
        if k in os.environ
    }
    env = {**common, **{k: values[k] for k in allowed(module, args) if values.get(k)}}
    if module == "protected" and args[1:2] == ["webhook-check"]:
        env["YAP_GITHUB_TOKEN"] = values.get("YAP_HOOK_TOKEN", "")
    return env


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--file",
        type=Path,
        default=FILE,
        help="absolute private path outside the checkout",
    )
    parser.add_argument(
        "command",
        choices=(
            "init",
            "setup",
            "configure",
            "status",
            "juice-check",
            "comfy-check",
            "run",
        ),
    )
    parser.add_argument("args", nargs=argparse.REMAINDER)
    opts = parser.parse_args()
    path = opts.file
    require(
        path.is_absolute() and path.resolve() == path,
        "absolute path without symlinks required",
    )
    checkout = HERE.parents[2]
    root = (
        checkout
        if (checkout / ".claude-plugin/marketplace.json").is_file()
        else HERE.parent
    )
    require(not path.is_relative_to(root), "store private keys outside the checkout")
    if opts.command == "comfy-check":
        from local_setup import check_comfy

        require(not opts.args, "no arguments expected")
        check_comfy()
        return
    if opts.command in ("setup", "configure"):
        from local_setup import SERVICES, configure, report

        if opts.command == "configure":
            require(
                len(opts.args) == 1 and opts.args[0] in SERVICES,
                "pass one service name only, never a key",
            )
        else:
            require(not opts.args, "no arguments expected")
        if not os.path.lexists(path):
            init(path)
        if opts.command == "configure":
            configure(path, opts.args[0], read)
        report(read(path))
        return
    if opts.command == "init":
        init(path)
        print(f"Created {path}. Edit it locally. Never share the contents.")
        return
    values = read(path)
    if opts.command == "status":
        print(
            json.dumps(
                {k: "configured" if k in values else "missing" for k in sorted(ALL)},
                indent=2,
            )
        )
        return
    if opts.command == "juice-check":
        from juice import request

        os.environ.clear()
        os.environ["JUICE_API_KEY"] = values.get("JUICE_API_KEY", "")
        require(
            isinstance(request("?limit=1").get("data"), list),
            "unexpected Juice response",
        )
        print("Juice authenticated. No generation requested.")
        return
    require(opts.args, "select one of " + ", ".join(SCRIPTS))
    module, *args = opts.args
    env = environment(values, module, args)
    os.execve(
        sys.executable,
        [sys.executable, "-IB", str(HERE / (module + ".py")), *args],
        env,
    )


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        raise SystemExit("Private file already exists, nothing overwritten.") from None
    except FileNotFoundError:
        raise SystemExit("Missing file. Use init to create keys.env.") from None
    except (ValueError, OSError, RuntimeError, AttributeError) as exc:
        raise SystemExit(
            str(exc)
            if type(exc) is ValueError
            else "configuration or provider check failed"
        ) from None
