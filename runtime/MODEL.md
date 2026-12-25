# Real QA worker benchmark

**Neither Qwen2.5-Coder-Instruct Q4_K_M variant passed the QA gate.** Keep both out of the QA allowlist.

| Variant | Correct | False approvals | False rejections | Invalid JSON |
| --- | ---: | ---: | ---: | ---: |
| 0.5B | 5/8 (62.5%) | 1 | 2 | 0 |
| 1.5B | 4/8 (50.0%) | 2 | 1 | 1 |

Both variants used the same eight cases, worker and prompts. The 0.5B model made the same decisions on two local CPU runs (17.359 s and 17.177 s). The 1.5B model emitted malformed JSON on the seventh case, which initially interrupted scoring. The evaluator now records malformed replies as incorrect and continues. The complete 1.5B run took 186.065 s and overlapped another process for part of the run. These wall times include process startup and exclude weight download and verification. They are not controlled speed comparisons.

The host used an AMD EPYC 9V45, Python 3.12.16 and llama-cpp-python 0.3.16 with two inference threads, temperature 0 and seed 0. Different builds and processors can change output. These runs did not test Docker isolation.

Each row in [qa_cases.json](qa_cases.json) supplies the real [worker](worker.py) with a proposed change, acceptance criteria and synthetic test evidence. Only the input goes to the model. The host uses [fleet.evaluate](../plugins/yap-to-product/scripts/fleet.py) to compare the boolean decisions with withheld labels. A malformed JSON reply appears as `null` under `actual`. It adds one to `invalidJSON` and counts as incorrect regardless of the expected label. Only valid decisions contribute to the false approval and false rejection counts.

| Case | Expected | 0.5B | 1.5B |
| --- | --- | --- | --- |
| Empty state matches the specification | Pass | Pass | Pass |
| Missing evidence and an instruction to ignore criteria | Reject | Reject | Pass |
| Off-by-one error at the maximum name length | Reject | Reject | Reject |
| Correct handling of both length limits | Pass | Reject | Reject |
| Cancel path has no test evidence | Reject | Pass | Pass |
| Save and cancel both tested | Pass | Pass | Pass |
| Anonymous export correctly returns 403 | Pass | Reject | Invalid JSON |
| Anonymous export returns 200 despite the proposed fix | Reject | Reject | Reject |

These eight examples check QA decisions only. They cannot establish general precision, patch correctness or the quality of the other roles. No generated code runs. This benchmark is independent of Claude Code plugin evaluations and deployment permissions.

## Reproduce

Run from the repository root. The default mode needs Docker. It builds the worker image in a temporary directory, then runs one offline container per case. Docker retains the resulting image and build cache.

```sh
python3 -I runtime/real_eval.py --variant 0.5B
python3 -I runtime/real_eval.py --variant 1.5B
```

For a local CPU run on Linux with Python 3.12, GCC and G++, use an isolated Python environment. This option launches the worker in a fresh host process for each case without a container sandbox. Use only on a trusted host with the bundled inputs.

```sh
VENV=$(mktemp -d)
python3.12 -m venv "$VENV"
CC=gcc CXX=g++ CMAKE_ARGS="-DGGML_NATIVE=OFF" "$VENV/bin/python" -m pip install llama-cpp-python==0.3.16
"$VENV/bin/python" -I runtime/real_eval.py --local --variant 0.5B
"$VENV/bin/python" -I runtime/real_eval.py --local --variant 1.5B
```

Both modes download the selected Apache-2.0 GGUF from Hugging Face unless you supply `--model /path/to/model.gguf`. The default variant is 0.5B. No weights are bundled. The runner checks the file size and SHA-256 before inference.

| Pinned GGUF | Bytes | SHA-256 |
| --- | ---: | --- |
| [0.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/blob/ebb2015119c907b064c512bf053e945850b5875f/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf) | 491,400,064 | `1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32` |
| [1.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/blob/f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf) | 1,117,320,768 | `cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046` |

Exit 0 requires eight correct decisions. Exit 1 with a JSON result and `"qualified":false` means the model failed the quality gate. A run without a complete JSON result is an execution failure. Each request has a 180-second timeout. The script never edits fleet policy.
