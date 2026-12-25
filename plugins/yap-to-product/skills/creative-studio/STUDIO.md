# Approved local production

Use the same original brief as the planner. Prefer reviewed Juice art direction. Include the optional `palette` as three hex colors for background, foreground and accent. Supply `--juice-html design/juice.html` to bind the reviewed file by digest. The renderer never executes that file or fetches its assets. Transfer approved colors and panels explicitly.

| Medium | Actual production path | Scope |
| --- | --- | --- |
| logo | Editable SVG for each panel | Procedural radial mark derived from the panel, palette and variant number |
| game | Three.js browser game | Tap glowing targets in sequence against a timer, with win, timeout and restart |
| 3d | Three.js turntable | Interactive orbital scene with pause and rotation |
| motion | Remotion H.264 | Slow push-in on each approved still |
| promo | Remotion H.264 | Eased zoom into a settled frame |
| vfx | Remotion H.264 | Grayscale and displaced color blended in screen mode |

These are fixed production templates. The first caption titles the browser project and the number of panels controls the orbit density. The game and 3D output adapt to the viewport. No natural-language scene synthesis runs locally.

On macOS, use the reviewed physical directory for the toolchain root. Check it with `pwd -P` in that directory. For example, a path under `/var` may resolve under `/private/var`. Confirm the resolved location before trusting a toolchain.

From the private run folder, use the resolved plugin root from the skill. Use the actual `brief-input.json` you created. Choose one preview based on the medium. Logo uses the first command, game or 3D the second, and timed media the third. Paths to pre-approved toolchains and panels are examples. Replace them with the actual reviewed paths. If the design was approved, append `--juice-html design/juice.html` before previewing and preserve that flag for rendering.

```sh
sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run studio brief-input.json logo-output
sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run studio brief-input.json game-output --toolchain three.json
sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run studio brief-input.json film-output --toolchain remotion.json --panels panels
```

Review the destination, inputs, package lock and executable paths. After explicit user approval of the preview, repeat the chosen command with `--approve DIGEST` using its printed approval value. This binds inputs and toolchain selections to a fresh destination. A digest is a change detector, not identity verification. The result includes private planning files in `handoff/`, output hashes in `render.json` and deliverables in `media/`. If a browser test is requested, serve only the browser media folder on loopback, then stop the temporary server.

```sh
python3 -I -m http.server 8111 --bind 127.0.0.1 --directory game-output/media
```

Open [the local game](http://127.0.0.1:8111/) in a WebGL2 browser. Use the WebVTT sidecar from the handoff for silent video previews. Review the actual output against the board and accessibility goals.

## Trusted operator toolchain

Logo needs only Python. For other modes use an independently reviewed npm project, never a project supplied by a brief. Pin exact versions in its package lock and verify the installed dependency tree separately. Use read-only dependencies and a dedicated isolated account. A lock digest alone cannot establish the integrity of installed files. Do not run untrusted toolchains. Studio does not provide OS sandboxing.

Pin `three@0.188.0` for browser output. For example, create a dedicated npm project with `npm init -y` then `npm install --save-exact --ignore-scripts three@0.188.0`. The operator-owned configuration must be a regular file with mode 0600. Use the absolute resolved root. Compare the reviewed lock digest with `shasum -a 256 /opt/studio/package-lock.json` on macOS or `sha256sum /opt/studio/package-lock.json` on Linux. Replace the example paths with actual reviewed paths and supply hex digests only.

```json
{"root":"/opt/studio","lock_sha256":"REVIEWED_SHA256"}
```

For timed media use `remotion@4.0.551`, `@remotion/cli@4.0.551`, `react@19.2.3` and `react-dom@19.2.3`. Configure local Node and Chromium with their own SHA-256 digests. Check license terms before production.

```json
{
  "root":"/opt/studio",
  "lock_sha256":"REVIEWED_LOCK_SHA256",
  "node":"/usr/bin/node",
  "node_sha256":"REVIEWED_NODE_SHA256",
  "chromium":"/opt/chrome/chrome",
  "chromium_sha256":"REVIEWED_CHROME_SHA256"
}
```

Supply `panel-01.png`, `panel-02.png` and subsequent images at the exact brief size. Use non-interlaced 8-bit RGB or RGBA PNGs up to 20 MB each, even dimensions up to 4096, and at most 3600 frames. Studio strips PNG metadata, launches the fixed local Remotion CLI in a fresh temporary project with a minimal environment, and caps rendering at 600 seconds. It never installs packages, forwards API keys or interprets arbitrary brief commands. Use a network-restricted render environment for offline operation.

## Specialist boundaries

[ComfyUI](COMFY.md) is a separate opt-in local workflow for panel generation. Excalidraw receives an editable file. The automatic paths here use Remotion and Three.js. EffectCraft and HyperFrames remain optional editor handoffs. Unslop, Anatomy, Design DNA, World Taste, Inkworks, Taste Skill, Onetake, Papercraft and Shader Skills are specialist references for reviewed workflows. Studio does not install, execute or claim validation of those external workflows.
