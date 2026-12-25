# Operator runbook for 0.6

These commands run from a reviewed checkout on a trusted Linux operator host. The four Claude Code agents are still available interactively. Only the separate fleet path provides a Docker boundary. Nothing starts on install. Initialise the protected plan as described in README before starting services. Use one operator host per repository. Changing policy invalidates outstanding signatures.

    S=plugins/yap-to-product/scripts
    python3 -I "$S/protected.py" plan.json status

## Signed GitHub events

Use a long random secret supplied to the listener only as YAP_WEBHOOK_SECRET (at least 32 bytes). Start two separate processes. Put a TLS reverse proxy in front of 127.0.0.1:8971/github, accept only POST, rate limit and cap request bodies at 1 MiB. Configure the repository webhook for Issues with JSON and the same secret. Never put the secret in the URL. Add "webhooks":true to the protected policy. Keep the listener isolated from credentials for Docker, deployment and GitHub.

    python3 -I "$S/hooks.py" plan.json listen 8971
    python3 -I "$S/protected.py" plan.json watch

The inbox stores an authenticated payload fingerprint, issue number and time. Duplicate payloads are ignored. The watcher polls every 15 seconds when idle, fetches current GitHub state for linked issues and stores title, state, labels and update time in the remote section of status. Use YAP_GITHUB_TOKEN for private reads. Closing or adding yap:hold pauses future transitions and queued work. Reopen and remove the label to resume. An event never grants an approval. In-flight tasks may finish. The watch loop stops on policy changes or errors. Supervise and restart after inspection. Review missed deliveries on GitHub and request redelivery if needed. Preserve the SQLite ledger, including inbox records, during recovery.

With autoSyncStatus true the watcher publishes the approved plan on startup and reconciles stage, link and hold changes through gh. The existing sync command also works independently. The ledger owns delivery stages. GitHub owns issue edits. Direct board drag operations do not overwrite local state. Project events, comments, unlinked issues and PR events are not inbound commands. Use one writer and avoid editing the ledger concurrently with sync.

## Agent fleet

From the source checkout, place a trusted, appropriately licensed small instruction model at runtime/model.gguf. No weights are bundled. Allow room for an 8192-token context within the 4 GiB per-worker limit. Review the Dockerfile before building. Keep model weights and credentials out of Git.

    docker build -t yap-worker:local runtime
    docker image inspect --format '{{.Id}}' yap-worker:local

Add the following fleet object to the existing policy. Replace each IMAGE with the printed sha256 image ID. Supply redacted file contents, constraints and test evidence in tasks. No checkout or host secrets are mounted.

    {"fleet":{"images":{"architecture":"IMAGE","quick-fix":"IMAGE","qa":"IMAGE","review":"IMAGE"},"tasks":{"catalog":"Approved brief, source excerpt and evidence"},"timeout":180,"maxCalls":4,"workers":2,"runId":"trial-1"}}

    python3 -I "$S/protected.py" plan.json fleet

For unattended scheduling set autoFleet and webhooks true and run watch. Only allowlisted tasks in ready or start with accepted dependencies run. Each task goes through architecture, proposed diff and independent QA and review. Each call starts a fresh digest-pinned, non-root, offline container with read-only root, temporary storage, no added host mounts and bounded CPU, memory, PIDs and timeout. The host process controls Docker. Do not give that socket to Claude. Reject images you do not trust. The supplied worker proposes changes based on the supplied context only. It cannot edit the repo, run the proposed patch, approve work or deploy.

The maxCalls cap is four times the allowed task count per batch. A run ID, plan, task context and selected images identify cached results. Inspect uncertain or failed results; change runId deliberately to retry. Results can contain source excerpts. Protect backups. The CLI prints reports, while watch logs statuses only. Use a fresh run after source changes.

## Compare workers

Copy runtime/evaluation.example.json outside the checkout. Set candidate image IDs and estimated infrastructure USD per hour. Add labelled positive and negative cases for one role, including representative failures. Run:

    python3 -I "$S/fleet.py" evaluations.json

The evaluator times each candidate including container startup. It chooses the cheapest candidate at or above floor with zero observed false passes. No qualifying candidate stops selection. Estimated cost excludes training, storage and provider fees. Scores evaluate binary decisions only. Inspect diff quality separately. Copy reviewed scores to fleet.benchmark.qa for QA (or the matching role), set fleet.floor and list approved IDs under fleet.allowedImages. Re-evaluate after changing models or task mix. The Claude plugin eval suite remains separate.

## Coolify

Keep autoDeploy disabled until a staging drill succeeds. Configure the existing application with the exact owner/repo and policy branch. Disable duplicate deployment triggers. Use a restricted deployment token in YAP_COOLIFY_TOKEN only for the operator applying the signed release. Add the following to the same policy before signing:

    {"coolify":{"host":"coolify.example.org","uuid":"APPLICATION_UUID","autoDeploy":true}}

Applying a signed release now triggers the Coolify v1 API after rechecking GitHub evidence, branch SHA and application metadata. The API deploys a branch. Freeze branch updates during rollout because a later commit can be selected between check and build. The worker polls the returned deployment UUID and verifies the actual commit and three HTTPS health samples. For the signed live step set deployment to the exact verified job UUID. No health or delivery failure automatically marks work live.

After any failed or uncertain trigger stop and inspect the Coolify job, running revision, health and deployments table. The release transition may already be recorded. Do not repeat a POST blindly. The deduplication key is per ledger, host, app and SHA. Reconcile externally and use rework for a corrected revision. Roll back through Coolify when required. No automatic database rollback is attempted. The CLI does not provision servers, manage TLS or install GitHub webhooks.
