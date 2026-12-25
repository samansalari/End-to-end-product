"""Prepare a canonical request for offline signature. No signing key access."""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yap import CHECKS, encode, require


def prepare(snapshot, action, proof):
    require(action in ("review", "release", "live", "accept"), "unknown gate")
    require(
        set(proof) == CHECKS[action]
        and proof["commit"] == snapshot["evidence"]["commit"],
        "wrong proof fields or revision",
    )
    return encode(dict(snapshot, action=action, proof=proof, issued=int(time.time())))


if __name__ == "__main__":
    snapshot, action, proof = sys.argv[1:]
    sys.stdout.write(
        prepare(
            json.loads(Path(snapshot).read_text()),
            action,
            json.loads(Path(proof).read_text()),
        )
    )
