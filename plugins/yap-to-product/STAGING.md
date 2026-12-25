# Coolify staging rehearsal

**Railway comes first.** Keep staging disabled until a reviewer has confirmed that the Railway proof of concept passed, including a signed delivery. Obtain separate permission to contact staging before preflight. Rehearsal then needs explicit approval of the exact preflight digest. No install step, webhook, timer or test starts this drill.

Only mocked tests have run. The procedure below is for a future authorized operator. It does not provision resources or grant a production approval.

## Verify the prerequisites

Use a reviewed copy of the scripts on a single trusted Linux operator host. Keep credentials and evidence outside the checkout and away from coding agents. Set `PROOF` to the reviewed Railway JSON path. The file must be a regular file owned by the operator, no larger than 64 KiB, with no group or other write access. Symlinks and duplicate JSON keys are rejected.

| Required Railway field | Accepted value |
| --- | --- |
| `platform` | `"railway"` |
| `status` | `"pass"` |
| `signed_delivery` | JSON boolean `true` |
| `commit` | Full lowercase 40-character Git SHA |
| `host` | Public HTTPS hostname alone, lower case |
| `checked_at` | UTC ISO timestamp ending in `Z` or `+00:00`, no later than the current time |

The script validates the record locally and binds its complete canonical JSON digest to this rehearsal. It does not independently authenticate the signer or query Railway. Check the original signed-delivery evidence and the host's public reachability before accepting the record. The Railway project and staging app may have different Git commits.

Use a dedicated staging team, environment, application and database. Verify isolation and backups manually. Naming checks alone cannot establish isolation. Disable automatic deployments and freeze pushes, configuration edits and all other deployment triggers for the drill. Ensure the current image will survive a new build and that both revisions can run with the same environment, storage and schema. A [Coolify image rollback](https://coolify.io/docs/applications/deployments/rollbacks) cannot undo migrations or restore lost data.

Configure the private file created by `scripts/connect.py init` using the [key template](keys.env.example).

| Field | Operator input |
| --- | --- |
| `YAP_STAGING_TOKEN` | Dedicated staging-only token. Use read access for preflight and add deploy access only for the approved rehearsal. |
| `YAP_STAGING_HOST` | Trusted Coolify API hostname without scheme, port or path |
| `YAP_STAGING_UUID` | Staging application UUID |
| `YAP_STAGING_ENV_ID` | Numeric Coolify environment ID |
| `YAP_STAGING_REPO` | GitHub `owner/repository` |
| `YAP_STAGING_BRANCH` | Staging-only Git branch |
| `YAP_STAGING_HEALTH_HOST` | App's single HTTPS domain as a hostname, separate from Railway and Coolify |
| `YAP_GITHUB_TOKEN` | Optional read access to the staging repository, required for private repositories |

Both the branch and first health hostname label must include a distinct `staging`, `stage`, `stg` or `sandbox` segment. Use a dedicated branch such as `staging` and an app domain such as `app-staging.example.org`. The command launcher excludes the production token. The staging process temporarily maps its own token to the existing API adapter and rejects an inherited production token.

## Read-only preflight

After Railway verification and permission for staging reads, run from the repository root.

```sh
S=plugins/yap-to-product/scripts
python3 -I "$S/connect.py" run staging preflight --proof "$PROOF"
```

Review the printed plan and digest. Preflight checks the [application binding](https://coolify.io/docs/api/endpoints/applications/get-application-by-uuid), the [latest deployment](https://coolify.io/docs/api/endpoints/deployments/list-deployments-by-app-uuid), a current local image tagged with its full SHA, and the GitHub branch head. The head must differ from the running SHA. The app must return `status` equal to `ok` and the running SHA as `commit` in JSON at HTTPS `/health` on three consecutive samples five seconds apart. Missing fields or unsupported Coolify response shapes stop the procedure.

## Separately approved rehearsal

Only after reviewing and authorizing the complete plan, replace `APPROVED_DIGEST` with its exact 64-character digest. Never pipe a preflight response directly into this command.

```sh
python3 -I "$S/connect.py" run staging rehearse --proof "$PROOF" --approve APPROVED_DIGEST
```

The script repeats preflight and compares the digest. It checks the app and branch again immediately before reserving a [branch deployment](https://coolify.io/docs/api/endpoints/deployments/deploy-by-tag-or-uuid). Coolify deploys the branch, so the freeze remains necessary. It verifies the [returned job](https://coolify.io/docs/api/endpoints/deployments/get-deployment-by-uuid), exact revision and health. It checks that the same job is still current and the previous SHA remains in the [local image list](https://coolify.io/docs/api/endpoints/applications/list-application-rollback-images) before requesting a [rollback](https://coolify.io/docs/api/endpoints/applications/rollback-application-by-uuid). The rollback must produce a distinct job, restore the previous SHA, pass three health samples and match the latest deployment. Verify a critical user flow separately.

## Stop and reconcile

The private journal at `~/.yap-protected/staging.sqlite` records the plan and each request intent before its POST. A successful result includes both job IDs and the restored SHA. The same digest cannot run twice. An unresolved record blocks further rehearsals for the application even if a new plan is approved.

If any check fails, stop. The candidate may still be running, including after a failed health check. Review the journal's `drills` row, Coolify logs, latest job, actual image and health before deciding on a separately authorized recovery. Never retry an uncertain POST or erase the journal to bypass the lock. Back up the journal and preserve the evidence for manual reconciliation.
