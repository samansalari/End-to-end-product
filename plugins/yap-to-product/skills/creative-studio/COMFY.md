# Local ComfyUI panels

Produce one reviewed PNG for a timed storyboard panel on a machine already running trusted ComfyUI at `http://127.0.0.1:8188`. The client does not install models, start services or switch to a remote provider. A live run consumes local compute. Workflows, prompts and generated files may persist in ComfyUI history and output storage.

1. Use the approved Juice style board and the panel's visual description to author a prompt. Confirm rights to the checkpoint and assets. Inspect the server, model and node implementations separately. Disable untrusted extensions. A reviewed graph cannot guarantee a trustworthy server.
2. In ComfyUI export **API format** JSON, with numeric node IDs. Use a single `CheckpointLoaderSimple` with a local `.safetensors` basename, `EmptyLatentImage` (batch 1, both axes multiples of 8 up to 2048), `KSampler` (1 to 100 steps), `VAEDecode`, `SaveImage` (simple prefix, no folders), and one or more `CLIPTextEncode` nodes. Include all required links and inputs. ComfyUI performs graph validation. Other node types and output formats are unsupported.
3. Preview from the plugin root with a private destination. Inspect the **entire** workflow, panel number (1 to 24), checkpoint and dimensions. Match the composition's target size. The first command runs offline. Only the second submits a job after explicit approval.

```sh
python3 -I scripts/comfy.py workflow.json panels --panel 1
python3 -I scripts/comfy.py workflow.json panels --panel 1 --approve APPROVED_DIGEST
```

Replace `APPROVED_DIGEST` with the preview's `approval` value. The SHA-256 binds the parsed graph and absolute target filename. It does not identify the checkpoint contents or replace an authorization check. Use a trusted local folder. The exporter refuses to overwrite files.

4. Review `panels/panel-01.png` against the approved direction. Repeat with the next panel's graph and number. Supply the completed folder to Remotion as described in [SKILL.md](SKILL.md). Captions stay separate. The client accepts one non-interlaced 8-bit RGB or RGBA PNG of the expected dimensions and strips ancillary chunks, including prompt text and color profiles. Verify the color of exported images.

The client uses [ComfyUI's HTTP API](https://docs.comfy.org/development/comfyui-server/comms_routes). It sends one POST to `/prompt`, checks `/history/{prompt_id}` up to 60 times at two-second intervals and reads `/view` only for the matching successful SaveImage output. Socket timeout is 10 seconds per blocking operation. JSON replies are limited to 2 MiB and PNGs to 20 MiB. No redirects or automatic resubmission. A timeout can leave a running job, so check the recorded ID and local queue before retrying.
