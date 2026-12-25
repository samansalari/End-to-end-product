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

    @property
    def filename(self):
        return f"qwen2.5-coder-{self.variant.lower()}-instruct-q4_k_m.gguf"

    @property
    def url(self):
        repo = f"Qwen/Qwen2.5-Coder-{self.variant}-Instruct-GGUF"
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


def local_worker(model, request, timeout):
    output = subprocess.check_output(
        [sys.executable, "-IB", HERE / "worker.py", model],
        input=encode(request).encode(),
        env={"OPENBLAS_NUM_THREADS": "1"},
        timeout=timeout,
    )
    require(len(output) <= 100000, "oversize result")
    reply = json.loads(output)
    require(
        type(reply["pass"]) is bool
        and isinstance(reply["report"], str)
        and reply["report"].strip(),
        "invalid agent response",
    )
    return reply


def benchmark(candidate, run, spec):
    cases = json.loads((HERE / "qa_cases.json").read_text())
    decisions = []

    def measure(image, request, timeout):
        try:
            reply = run(image, request, timeout)
        except json.JSONDecodeError:
            # Fail closed for fleet. Invalid output never earns credit, even
            # when the expected decision was a rejection.
            decisions.append(None)
            return {"pass": False}
        decisions.append(reply["pass"])
        return reply

    (score,) = fleet.evaluate(
        [{"image": candidate, "usdPerHour": 0}], cases, 180, run=measure
    )
    results = [
        {"id": case["id"], "expected": case["expected"], "actual": actual}
        for case, actual in zip(cases, decisions, strict=True)
    ]
    accuracy = sum(r["actual"] is r["expected"] for r in results) / len(results)
    return {
        "model": spec.filename,
        "sha256": spec.sha256,
        "llamaCppPython": BINDING,
        "cases": results,
        "accuracy": accuracy,
        "invalidJSON": decisions.count(None),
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
        with (
            args.model.open("rb")
            if args.model
            else urlopen(spec.url, timeout=120) as src
        ):
            stage_model(src, model, spec)
        if args.local:
            result = benchmark(str(model), local_worker, spec)
            result["runtime"] = "local"
        else:
            for name in ["Dockerfile", "worker.py"]:
                shutil.copyfile(HERE / name, path / name)
            image = subprocess.check_output(
                ["docker", "build", "-q", tmp], text=True
            ).strip()
            result = benchmark(image, fleet.isolated, spec)
            result.update(runtime="docker", image=image)
    print(encode(result))
    return 0 if result["qualified"] else 1


if __name__ == "__main__":
    sys.exit(main())
