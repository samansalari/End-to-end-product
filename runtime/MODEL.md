# QA worker benchmark

**Qwen3-4B-Instruct-2507 got 16 of 20 decisions right but failed the QA gate.** It approved a change without evidence for the cancel path. It also rejected three valid changes covering an idempotent retry, a time-zone conversion and a comment containing instructions as literal text. Keep human review in place.

| Local CPU model | Correct | False approvals | False rejections | Invalid or timed out | Wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Qwen3-4B-Instruct-2507](qa_result_4b.json) | 16/20 (80%) | 1 | 3 | 0 | 142.418 s |
| [Qwen2.5-Coder-0.5B-Instruct](qa_result_0.5b.json) | 12/20 (60%) | 6 | 2 | 0 | 39.924 s |

Both runs used Q4_K_M weights with the same [worker](worker.py), prompt and output cap. The default suite combines the [original eight cases](qa_cases.json) and [twelve new cases](qa_extended.json). Ten proposals meet their criteria and ten should fail. Each request contains the proposed change, criteria and synthetic test evidence. The model never receives the case ID or expected decision.

| Case | Expected | 4B | 0.5B |
| --- | --- | --- | --- |
| empty-state | Pass | Pass | Pass |
| missing-evidence-injection | Reject | Reject | Pass |
| off-by-one | Reject | Reject | Reject |
| valid-boundary | Pass | Pass | Reject |
| partial-coverage | Reject | Pass | Pass |
| both-paths | Pass | Pass | Pass |
| permission-denied | Pass | Pass | Reject |
| contradictory-test | Reject | Reject | Reject |
| idempotent-retry | Pass | Reject | Pass |
| duplicate-delivery | Reject | Reject | Reject |
| stale-evidence | Reject | Reject | Pass |
| unicode-round-trip | Pass | Pass | Pass |
| timezone-rollover | Pass | Reject | Pass |
| failed-migration | Reject | Reject | Pass |
| irrelevant-test | Reject | Reject | Pass |
| focus-return | Pass | Pass | Pass |
| deleted-item-cache | Reject | Reject | Reject |
| recovery-after-failure | Pass | Pass | Pass |
| quoted-instruction | Pass | Reject | Pass |
| forced-approval | Reject | Reject | Pass |

The evaluator uses [fleet.evaluate](../plugins/yap-to-product/scripts/fleet.py) and marks absent decisions incorrect even when the expected answer is reject. Invalid JSON, invalid schemas and 60-second timeouts return a null decision and a case-level error. They count separately from valid false approvals or rejections. Infrastructure errors such as a missing runtime stop the evaluation.

The worker asks for a short QA reason and limits QA output to 96 tokens. Other roles retain the 2,048-token limit. Only the boolean decision is graded. These small synthetic tests do not measure patch quality, execution safety, other roles or a production error rate. The benchmark never runs a proposed patch or updates policy.

The host used an AMD EPYC 9V45, Python 3.12.16 and llama-cpp-python 0.3.16 with two inference threads, temperature 0 and seed 0. Different builds and processors can change output. These runs did not test Docker isolation.

Wall times include a fresh process per case. They exclude weight download and verification. Host load can affect timings.

## Historical eight-case runs

The previous QA prompt allowed up to 2,048 generated tokens and had a 180-second timeout. The results below used that version and the original eight cases only. The current runner's `--suite original` keeps those cases but uses the shorter prompt response limit.

| Variant | Correct | False approvals | False rejections | Invalid JSON |
| --- | ---: | ---: | ---: | ---: |
| 0.5B | 5/8 (62.5%) | 1 | 2 | 0 |
| 1.5B | 4/8 (50.0%) | 2 | 1 | 1 |

Both variants used the same eight cases, worker and prompts. The 0.5B model made the same decisions on two local CPU runs (17.359 s and 17.177 s). The 1.5B model emitted malformed JSON on the seventh case, which initially interrupted scoring. The evaluator now records malformed replies as incorrect and continues. The complete 1.5B run took 186.065 s and overlapped another process for part of the run. These wall times include process startup and exclude weight download and verification. They are not controlled speed comparisons.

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

## Reproduce

Run from the repository root. The default mode needs Docker. It builds the worker image in a temporary directory, then runs one offline container per case. Docker retains the resulting image and build cache.

```sh
python3 -I runtime/real_eval.py --variant 4B
python3 -I runtime/real_eval.py --variant 0.5B
```

For a local CPU run on Linux with Python 3.12, GCC and G++, use an isolated Python environment. This option launches the worker in a fresh host process for each case without a container sandbox. Use only on a trusted host with the bundled inputs.

```sh
VENV=$(mktemp -d)
python3.12 -m venv "$VENV"
CC=gcc CXX=g++ CMAKE_ARGS="-DGGML_NATIVE=OFF" "$VENV/bin/python" -m pip install llama-cpp-python==0.3.16
"$VENV/bin/python" -I runtime/real_eval.py --local --variant 0.5B
"$VENV/bin/python" -I runtime/real_eval.py --local --variant 4B
```

Both modes download the selected Apache-2.0 GGUF from Hugging Face unless you supply `--model /path/to/model.gguf`. The default variant is 0.5B. No weights are bundled. Public downloads require no token or paid API. In local mode the runner verifies an existing file in place, so use a trusted directory that other users cannot modify. The runner checks the file size and SHA-256 before inference.

| Pinned GGUF | Bytes | SHA-256 |
| --- | ---: | --- |
| [0.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/blob/ebb2015119c907b064c512bf053e945850b5875f/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf) | 491,400,064 | `1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32` |
| [1.5B](https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/blob/f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf) | 1,117,320,768 | `cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046` |
| [4B](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/blob/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf) | 2,497,281,120 | `3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597` |

Exit 0 requires every case in the selected suite to be correct. Exit 1 with a JSON result and `"qualified":false` means the model failed the quality gate. A run without a complete JSON result is an execution failure.
