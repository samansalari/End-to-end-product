"""Evaluate a pinned GGUF model on the bundled QA cases. See MODEL.md."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "plugins/yap-to-product/scripts"))
import fleet
from yap import encode, require

BINDING = "0.3.16"


@dataclass(frozen=True)
class Model:
    variant: str
    revision: str
    sha256: str
    size: int
    repo: str = ""
    file: str = ""

    @property
    def filename(self):
        return self.file or f"qwen2.5-coder-{self.variant.lower()}-instruct-q4_k_m.gguf"

    @property
    def url(self):
        repo = self.repo or f"Qwen/Qwen2.5-Coder-{self.variant}-Instruct-GGUF"
        return f"https://huggingface.co/{repo}/resolve/{self.revision}/{self.filename}"


MODELS = {
    spec.variant: spec
    for spec in (
        Model(
            "0.5B",
            "ebb2015119c907b064c512bf053e945850b5875f",
            "1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32",
            491400064,
        ),
        Model(
            "1.5B",
            "f86cb2c1fa58255f8052cc32aeede1b7482d4361",
            "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046",
            1117320768,
        ),
        Model(
            "4B",
            "a06e946bb6b655725eafa393f4a9745d460374c9",
            "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
            2497281120,
            "unsloth/Qwen3-4B-Instruct-2507-GGUF",
            "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        ),
    )
}


def stage_model(source, target, spec):
    """Only expose a private, checked copy to the runtime."""
    digest = hashlib.sha256()
    written = 0
    with target.open("xb") as out:
        while block := source.read(1024 * 1024):
            written += len(block)
            require(written <= spec.size, "oversize GGUF")
            digest.update(block)
            out.write(block)
    require(
        written == spec.size and digest.hexdigest() == spec.sha256,
        "GGUF digest mismatch",
    )
    target.chmod(0o644)  # The non-root Docker worker must be able to read it.


def check_reply(reply):
    require(
        isinstance(reply, dict)
        and type(reply.get("pass")) is bool
        and isinstance(reply.get("report"), str)
        and reply["report"].strip(),
        "invalid agent response",
    )
    return reply


def local_worker(model, request, timeout):
    output = subprocess.check_output(
        [sys.executable, "-IB", HERE / "worker.py", model],
        input=encode(request).encode(),
        env={"OPENBLAS_NUM_THREADS": "1"},
        timeout=timeout,
    )
    require(len(output) <= 100000, "oversize result")
    return check_reply(json.loads(output))


def benchmark(candidate, run, spec, suite="extended"):
    require(suite in ("original", "extended"), "unknown QA suite")
    cases = json.loads((HERE / "qa_cases.json").read_text(encoding="utf-8"))
    if suite == "extended":
        cases.extend(
            json.loads((HERE / "qa_extended.json").read_text(encoding="utf-8"))
        )
    decisions = []
    errors = []

    def measure(image, request, timeout):
        try:
            reply = check_reply(run(image, request, timeout))
        except (json.JSONDecodeError, UnicodeDecodeError):
            error = "invalidJSON"
        except ValueError as exc:
            if str(exc) not in ("invalid agent response", "oversize result"):
                raise
            error = "invalidSchema"
        except (KeyError, TypeError):
            # Docker adapter may index a malformed object before validation.
            error = "invalidSchema"
        except subprocess.TimeoutExpired:
            error = "timeout"
        else:
            errors.append(None)
            decisions.append(reply["pass"])
            return reply
        # A missing decision never earns credit, even for a negative control.
        errors.append(error)
        decisions.append(None)
        return {"pass": False}

    (score,) = fleet.evaluate(
        [{"image": candidate, "usdPerHour": 0}], cases, 60, run=measure
    )
    results = [
        {"id": case["id"], "expected": case["expected"], "actual": actual}
        for case, actual in zip(cases, decisions, strict=True)
    ]
    for row, error in zip(results, errors, strict=True):
        if error:
            row["error"] = error
    accuracy = sum(r["actual"] is r["expected"] for r in results) / len(results)
    return {
        "model": spec.filename,
        "sha256": spec.sha256,
        "llamaCppPython": BINDING,
        "cases": results,
        "accuracy": accuracy,
        "suite": suite,
        "invalidJSON": errors.count("invalidJSON"),
        "invalidSchema": errors.count("invalidSchema"),
        "timeouts": errors.count("timeout"),
        "falsePass": score["falsePass"],
        "falseReject": sum(r["expected"] and r["actual"] is False for r in results),
        "seconds": round(score["seconds"], 3),
        "qualified": accuracy == 1 and score["falsePass"] == 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", type=Path, help="use this verified GGUF instead of downloading"
    )
    parser.add_argument(
        "--local", action="store_true", help="run without Docker isolation"
    )
    parser.add_argument("--variant", choices=MODELS, default="0.5B")
    parser.add_argument("--suite", choices=("original", "extended"), default="extended")
    args = parser.parse_args()
    spec = MODELS[args.variant]
    if args.local:
        require(
            version("llama-cpp-python") == BINDING, "wrong llama-cpp-python version"
        )
    elif not shutil.which("docker"):
        parser.error("Docker is required by default. See MODEL.md for --local.")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        model = path / "model.gguf"
        if args.local and args.model:
            model = args.model.resolve(strict=True)
            require(
                model.is_file() and model.stat().st_size == spec.size, "wrong GGUF size"
            )
            with model.open("rb") as src:
                require(
                    hashlib.file_digest(src, "sha256").hexdigest() == spec.sha256,
                    "GGUF digest mismatch",
                )
        else:
            with (
                args.model.open("rb")
                if args.model
                else urlopen(spec.url, timeout=120) as src
            ):
                stage_model(src, model, spec)
        if args.local:
            result = benchmark(str(model), local_worker, spec, args.suite)
            result["runtime"] = "local"
        else:
            for name in ["Dockerfile", "worker.py"]:
                shutil.copyfile(HERE / name, path / name)
            image = subprocess.check_output(
                ["docker", "build", "-q", tmp], text=True
            ).strip()
            result = benchmark(image, fleet.isolated, spec, args.suite)
            result.update(runtime="docker", image=image)
    print(encode(result))
    return 0 if result["qualified"] else 1


if __name__ == "__main__":
    sys.exit(main())
