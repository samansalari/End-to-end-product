# Local Claude Code setup

Select a local Code session on your Mac. Run `/yap-to-product:setup`. No deployment is required. Use Python 3.11+ from python.org or Homebrew. The installed launcher looks in the usual Apple Silicon and Intel paths. Claude can run the steps with your normal tool permissions.

Use `/yap-to-product:setup juice` or name one of `exa`, `parallel`, `apify`, `tinyfish`, `treg`, `github`. Enter the key **only** in the macOS dialog titled Yap to Product. The dialog masks input. Selecting Save replaces that service's value. The file itself is plaintext at `~/.config/yap-to-product/keys.env` with owner-only access. Do not paste it into a prompt, share it or commit it. An agent running as the same user can technically access this file. Protect it with local access controls and keep production credentials on a separate operator account.

To check Juice sign-in use `/yap-to-product:setup check-juice`. For local ComfyUI launch the server separately and use `/yap-to-product:setup comfy`. These checks do not generate content. Use `/yap-to-product:start` with a brief for the combined workflow. No webhook is needed to send an approved plan to GitHub. To stop using a previous PoC endpoint, disable its GitHub webhook before retiring that endpoint.

## Optional manual setup and operator reference

The following examples are for a trusted checkout with Python 3.11 or later. Run them from the plugin directory. Use a separate trusted Linux operator account for hosting, protected automation and release rehearsal. Process environment filtering does not isolate processes running under the same OS account.

## One local file

    python3 -I scripts/connect.py init
    python3 -I scripts/connect.py status

Edit **~/.config/yap-to-product/keys.env** privately. The [template](keys.env.example) lists the fields. The first command creates a random webhook key and an owner-only file. It will not replace an existing file. Status checks presence without testing authentication. Never source this file, paste it into a chat, send it to a tool, commit it or upload it to Railway. Only the explicitly selected program receives its required keys. Supply one literal KEY=value per line, no quotes or shell expansions. An alternative location must be an absolute path outside the checkout in a private directory without symlinks. Pass `--file /private/path/keys.env` before the command.

| Operation | Values used |
| --- | --- |
| Search or page extraction | EXA_API_KEY, PARALLEL_API_KEY, APIFY_TOKEN, TINYFISH_API_KEY or TREG_TOKEN, selected by the live flags |
| Juice | JUICE_API_KEY |
| Create a new PoC service | RAILWAY_TOKEN from a dedicated empty Railway project and the generated YAP_WEBHOOK_SECRET |
| Register and verify the Issues webhook | YAP_HOOK_TOKEN, YAP_WEBHOOK_URL, YAP_WEBHOOK_SECRET |
| Tracker and protected operations | YAP_GITHUB_TOKEN, plus the separate YAP_COOLIFY_TOKEN only for approved release operations |
| Optional later staging rehearsal | YAP_STAGING_* fields and read-only GitHub access, see [STAGING.md](STAGING.md) |

Run commands through `connect.py run MODULE` instead of directly invoking `MODULE.py` when using the key file. A provider call can incur charges. Only use approved inputs and spending limits. Use fresh private output paths. The following commands are independent examples.

    python3 -I scripts/connect.py juice-check
    python3 -I scripts/connect.py run juice draft/brief.json design --live
    python3 -I scripts/connect.py run market discover brief.json discovery --live exa --live parallel --limit 2
    python3 -I scripts/connect.py run market discover public-pages.json pages --live apify --limit 1
    python3 -I scripts/connect.py run competition watch.json history --live tinyfish
    python3 -I scripts/connect.py run economics model.json economics.json

Juice check reads the generation list without printing private results or starting a job. Design generation spends credits. For the Apify example supply exactly one approved public HTTPS URL in `urls`. The direct crawler differs from Google News imports. The optional scheduler in [ANALYSIS.md](skills/market-research/ANALYSIS.md) needs explicit operator setup. No recurring charges start on installation.

## Railway first

This proof exercises an isolated HTTP receiver and a deterministic private-data-free sample. It does not host Claude Code, operate on production data, provision a GPU, invoke external AI providers or run a deployment worker.

1. Use a new empty Railway project with one environment and a project token. Allow Railway to access only the selected GitHub repository. Keep unrelated services and secrets out of the project. Set `RAILWAY_TOKEN` in the private file. The targeted source is the public repository's main branch. Inspect the output before creating anything.

        python3 -I scripts/connect.py run railway OWNER/REPO
        python3 -I scripts/connect.py run railway OWNER/REPO --approve DIGEST

2. The second command uses the [Railway API](https://docs.railway.com/integrations/api/manage-services) to create a service with a public Railway domain. It sends only the repo slug and webhook secret to the service. Railway hosting may incur ongoing charges and linking a GitHub source can enable redeployment on later pushes. Inspect the source settings and pause automatic deployments if undesired. Inspect Railway after any error before retrying. No failed deployment is retried by the client. Alternatively, connect the repository from the dashboard using the root railway.json and Dockerfile.railway. In that case set the same YAP_WEBHOOK_SECRET as a Railway service secret. Never set GitHub, AI or Coolify tokens on this endpoint.
3. Wait for `GET /health` to return the expected repository, full Git commit, platform railway and webhook_enabled true. `GET /demo` produces synthetic market estimates, the number of creative tasks and the timeline length. No provider is called. Cross-check the actual revision against the approved revision because a branch can advance. Put the returned `https://HOST/github` into YAP_WEBHOOK_URL. Use a fine-grained GitHub token scoped to the single repository with Webhooks read/write for registration. Read permission is sufficient to verify. No issue write is needed.
4. Use a reviewed matching checkout. Preview registration, then supply that digest. Existing hooks are left untouched. The command adds one JSON Issues webhook with TLS verification. It does not write tickets.

        python3 -I scripts/connect.py run delivery_hook register OWNER/REPO FULL_COMMIT_SHA
        python3 -I scripts/connect.py run delivery_hook register OWNER/REPO FULL_COMMIT_SHA --approve DIGEST

5. Wait for GitHub's automatic ping or a normal Issues event, then match the latest accepted delivery against the listener's signed receipt.

        python3 -I scripts/connect.py run delivery_hook verify OWNER/REPO FULL_COMMIT_SHA --hook-id NUMBER --proof /private/railway-proof.json

The verifier checks HTTPS health, the sample output, repository, revision, hook settings, the GitHub delivery ID and a nonce-bound response. A ping demonstrates reachability and authentication. To exercise the Issues path, verify again after an authorised issue change and check the evidence event is issues. A failure does not approve staging. Keep the local proof private. The proof file is a record for review, not a signed production release.

The container runs as a non-root user on Railway's assigned PORT. It uses ephemeral SQLite with a single replica. Redeployment can discard receipts. For an independent re-test, use a new delivery and a fresh evidence filename. Do not configure this PoC as a durable production queue. After evaluation disable the test webhook before removing its target, review incurred usage and revoke temporary credentials. Staging is a separate action described in [STAGING.md](STAGING.md).
