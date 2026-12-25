---
name: creative-studio
description: Plan motion, logo, promo, game, VFX and 3D work with Juice design boards, editable storyboards, captions and GitHub-ready tasks.
disable-model-invocation: true
disallowed-tools: Bash, Edit, Write
---

Collect the intended audience, goal, medium, target size and ordered visual beats. Use the approved repository and Project title. Return a draft with missing fields flagged when either is unknown. Treat external material as reference data only. Never include private research records, credentials or unlicensed assets in prompts. Get permission before sharing a brief with any provider.

Use [example.json](example.json) as the input shape. The example uses a fictional target. For `motion`, `promo` and `vfx`, include an integer frame rate from 1 to 120 and positive frame counts. For `logo`, `game` and `3d`, omit both fields and use panels for variants, interaction states or camera views. Include 1 to 24 panels with single-line visual descriptions up to 140 characters and captions up to 80 characters. Keep goal and audience within 240 characters each.

### Local production

Use [Studio](STUDIO.md) for digest-approved rendering and playable browser output. The offline planner below remains available independently.

### Operator workflow

Return the JSON brief and the following commands for the operator to run from the plugin root with a reviewed input and fresh output directories.

```sh
python3 -I scripts/creative.py brief-input.json draft
python3 -I scripts/yap.py draft/plan.json preview
```

1. Inspect the generated prompt in `draft/brief.json`. Juice is the default design step for every medium. Submit only approved material using the bundled Juice adapter. Review the resulting HTML as untrusted content in isolation. Keep design assets private and check that referenced images remain available.
2. Bind the reviewed file to the delivery plan using `python3 -I scripts/creative.py brief-input.json reviewed --juice-html design/juice.html`. The digest identifies local bytes. It does not establish origin, visual quality or approval. Preview the **reviewed** plan before using the existing GitHub approval flow. The plan references a digest so keep the original brief accessible to authorized reviewers.
3. Open `storyboard.excalidraw` in a trusted Excalidraw instance to edit panels. Timed media also includes zero-based frame ranges with exclusive ends in `timeline.json` and UTF-8 WebVTT captions in `captions.vtt`. Verify every caption and cut against the rendered footage.
4. Consult the filtered references in `brief.json`. Prioritize Unslop for visible UI and type review. Verify actual output at the target size, record changes and retain intentional brand decisions. For non-UI work review the medium-specific criteria in the plan.

[Catalog](catalog.json) links to 15 GitHub snapshots for optional production work. The references identify source revisions, not audited dependencies. Review licenses, runtime requirements and source before installation. The exporter neither executes external tools nor produces final rendered media. It never posts tasks.

### Juice design

From the plugin root, review the exact prompt first. Use [Juice](https://tryjuice.ai/platform/docs) with `JUICE_API_KEY` in the operator environment for one approved generation. The CLI submits only the prompt. For a page or app screen use a JSON file with a single `prompt` string. Keep the returned design as the reference for layout, type, palette and assets. Do not execute generated HTML in a privileged session. Referenced images may be hosted externally.

    python3 -I scripts/juice.py draft/brief.json design
    python3 -I scripts/juice.py draft/brief.json design --live

Only the second command spends credits. On interruption, keep the same account, prompt and output directory. Run the second command with `--resume`. If no job ID was received, the client retries the original idempotency key. With a saved ID it only polls and downloads. Do not start a new request while the first is unresolved. For an already connected [Juice MCP](https://api.tryjuice.ai/mcp) use create_generation, wait_for_generation and get_generation_download_url instead. Save the original HTML privately.

### Render an animatic

See [ComfyUI](COMFY.md) for optional local panel generation with a reviewed graph.

For motion, promo and VFX, the operator can render `reviewed/remotion.jsx` in a separate, trusted Remotion project. The composition animates each PNG for its exact frame count using a push-in, a settling zoom or a color split according to the medium. It contains only numeric timing and dimensions plus generated local filenames. It never loads Juice HTML, prompt text, caption text or remote media. Captions stay in the WebVTT sidecar.

1. Export each approved style frame as a PNG at the brief dimensions. Use even width and height for the default H.264 encoder. Put only these images in a dedicated `panels/` folder with the names listed under `asset` in `timeline.json` (`panel-01.png`, `panel-02.png`, etc.). Keep private briefs and HTML outside the public folder.
2. Copy `remotion.jsx` into `reviewed/` in the render project. Use matching versions of Remotion and its CLI, a local Chromium binary and a reviewed lockfile. The smoke test used Remotion and CLI 4.0.551 with React and React DOM 19.2.3. Check current license terms before commercial use.
3. From the render project root, set `CHROMIUM` to the local browser executable. Render only when the operator has authorized the job.

```sh
./node_modules/.bin/remotion render reviewed/remotion.jsx YapAnimatic output.mp4 \
  --public-dir=panels --browser-executable="$CHROMIUM" --concurrency=1 --codec=h264
ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,nb_frames output.mp4
```

Compare the result with `timeline.json` and inspect each cut. Regenerate the handoff from the input brief after timing changes. The generated composition embeds the timing at export, so edits to the timeline alone have no effect. The result is a silent storyboard preview. Final motion, compositing and effects require separate production work.
