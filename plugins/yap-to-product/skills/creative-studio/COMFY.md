# Local ComfyUI panels

Produce one reviewed PNG for a timed storyboard panel on a machine already running trusted ComfyUI at `http://127.0.0.1:8188`. The client does not install models, start services or switch to a remote provider. A live run consumes local compute. Workflows, prompts and generated files may persist in ComfyUI history and output storage.

1. Use the approved visual direction (Juice board when available) and the panel's visual description to author a prompt. Confirm rights to the checkpoint and assets. Inspect the server, model and node implementations separately. Stop if there are untrusted extensions. A reviewed graph cannot guarantee a trustworthy server.
2. Use a trusted ComfyUI **API format** export with 1–16 nodes and numeric node IDs or author a new `workflow.json` with the approved local checkpoint name. Write data with the Write tool. Never run arbitrary code from a workflow. Use a single `CheckpointLoaderSimple` with a local `.safetensors` basename, `EmptyLatentImage` (batch 1, both axes multiples of 8 up to 2048), `KSampler` (1 to 100 steps), `VAEDecode`, `SaveImage` (simple prefix, no folders), and one or more `CLIPTextEncode` nodes. Wire the checkpoint model, positive and negative CLIP text outputs and blank latent to the sampler. Decode its samples with the checkpoint VAE and connect that image to the save node. Include all required sampler settings. Offline preview checks allowed node types and selected fields. ComfyUI performs graph validation at submission. Other node types and output formats are unsupported.
3. Preview from the private run folder with the resolved plugin root from the skill. Inspect the **entire** workflow, panel number (1 to 24), checkpoint and dimensions. Match the composition's target size. The first command runs offline. Only the second submits a job after explicit approval.

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run comfy workflow.json panels --panel 1
sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run comfy workflow.json panels --panel 1 --approve APPROVED_DIGEST
```

Replace `APPROVED_DIGEST` with the preview's `approval` value. The SHA-256 binds the parsed graph and absolute target filename. It does not identify the checkpoint contents or replace an authorization check. Use a trusted local folder. The exporter refuses to overwrite files.

4. Review `panels/panel-01.png` against the approved direction. Repeat with the next panel's graph and number. Supply the completed folder to Remotion as described in [Studio](STUDIO.md). Captions stay separate. The client accepts one non-interlaced 8-bit RGB or RGBA PNG of the expected dimensions and strips ancillary chunks, including prompt text and color profiles. Verify the color of exported images.

The client uses [ComfyUI's HTTP API](https://docs.comfy.org/development/comfyui-server/comms_routes). It sends one POST to `/prompt`, checks `/history/{prompt_id}` up to 60 times at two-second intervals and reads `/view` only for the matching successful SaveImage output. Socket timeout is 10 seconds per blocking operation. JSON replies are limited to 2 MiB and PNGs to 20 MiB. No redirects or automatic resubmission. A timeout can leave a running job, so check the recorded ID and local queue before retrying.
