# Yap to Product 0.8.0-rc.1

Claude Code planning and delivery assistant. Independent fork of [Armitanemati/yap-to-product](https://github.com/Armitanemati/yap-to-product) at 6dd83749, MIT. Six skills and four specialised agents. The local example works offline. The protected workflow requires a separate trusted operator, a pinned plan, independent approvals, GitHub checks and a health endpoint.

## Start with 0.8

Use [one private API key file](plugins/yap-to-product/SETUP.md) on the operator host. Inside the plugin directory run:

    python3 -I scripts/connect.py init
    python3 -I scripts/connect.py status

Edit `~/.config/yap-to-product/keys.env` locally. Configure only the services you need. Keep the file out of source control. The [Railway proof of concept](plugins/yap-to-product/SETUP.md#railway-first) uses the root Dockerfile.railway, health checks, a synthetic demo and a signed GitHub webhook. [Staging](plugins/yap-to-product/STAGING.md) stays disabled until the proof is reviewed and a separate rehearsal is approved.

- [Market analysis](plugins/yap-to-product/skills/market-research/ANALYSIS.md) estimates TAM, SAM, SOM and break-even from cited inputs or explicit assumptions. A recurring monitor tracks pricing and feature mentions from selected pages.
- [Creative production](plugins/yap-to-product/skills/creative-studio/STUDIO.md) renders SVG, Three.js and Remotion projects from fixed local templates. The operator supplies the approved design, assets and trusted toolchain.
- The QA benchmark compares two real CPU models on 20 labelled decisions. Neither qualified for automatic QA.

## Automation

See [the operator guide](plugins/yap-to-product/AUTOMATION.md) for the container fleet, evaluation runner, GitHub webhook listener and Coolify integration. All services are opt-in.

## Install

In Claude Code run these commands in a clean profile. If you used the earlier local fork, remove the old yap-local entry first or use a separate profile.

    /plugin marketplace add samansalari/End-to-end-product
    /plugin install yap-to-product@yap-local

For an extracted ZIP use the absolute path to the folder containing .claude-plugin/marketplace.json instead of the repository name. Check with claude plugin details yap-to-product@yap-local. Try /yap-to-product:delivery-plan with a brief. Use /yap-to-product:delivery-review for a scoped review or /yap-to-product:delivery-release for a handoff. The main skill also handles discovery. Agent delegation depends on Claude. The quick-fix helper has Edit access. Keep production credentials, signing keys and operator state outside the agent's account.

## Market research and creative work

| Command | Outcome |
| --- | --- |
| `/yap-to-product:market-research` | [Evidence review](plugins/yap-to-product/skills/market-research/SKILL.md) with source URLs, opposing findings, gaps and a plan for a paid pilot |
| `/yap-to-product:creative-studio` | [Juice brief](plugins/yap-to-product/skills/creative-studio/SKILL.md), editable storyboard and review tasks for motion, logo, promo, game, VFX and 3D |

Search with Exa, Parallel or the free Treg organic search route. Extract selected pages with Apify or TinyFetch. The [field test](plugins/yap-to-product/skills/market-research/FIELD-TEST.md) uses saved live search results. Claims need dated human review. Keep research outside Git, use only the services you need and confirm metered calls before running them.

Try the creative handoff locally from a checkout in a fresh private working directory. Replace PLUGIN with the absolute plugin directory.

    python3 -I "$PLUGIN/scripts/creative.py" "$PLUGIN/skills/creative-studio/example.json" draft
    python3 -I "$PLUGIN/scripts/juice.py" draft/brief.json design
    python3 -I "$PLUGIN/scripts/yap.py" draft/plan.json preview

These commands make no provider calls. Juice generates HTML with explicit opt-in. [ComfyUI](plugins/yap-to-product/skills/creative-studio/COMFY.md) can generate individual PNGs on a separately configured local server. Remotion renders timed panels with a separate WebVTT file. Other [catalog entries](plugins/yap-to-product/skills/creative-studio/catalog.json) are revision-specific references for specialist work. They are not installed automatically.

See the [QA worker results](runtime/MODEL.md) for measured accuracy and failure cases. The operator guide includes read-only Coolify and GitHub webhook checks. Verify integrations on staging before enabling automation.

## GitHub Issues + Projects (default)

Install GitHub CLI (gh) and authenticate for github.com with access to the intended repository, Issues, pull requests and owner Projects. For interactive gh login use gh auth refresh -h github.com -s project if needed. Keep tokens out of plans and prompts. On a fork enable Settings → General → Features → Issues. A private board does not hide public issues.

Copy example.json to plan.json. Replace repo with the exact owner/name and project with a unique owner-level Project title. Review the plan before publishing. Use Python 3.11+ on a trusted POSIX machine from this repository root.

    S=plugins/yap-to-product/scripts
    python3 -I "$S/yap.py" plan.json preview
    python3 -I "$S/yap.py" plan.json init --approve DIGEST
    python3 -I "$S/yap.py" plan.json sync --approve DIGEST
    python3 -I "$S/yap.py" plan.json start catalog --proof '{"branch":"feature/catalog"}' --sync --approve DIGEST

Replace DIGEST with the preview digest. Preview and init stay local. Sync writes the approved backlog. Reuse sync to reconcile after interruptions. Local transitions persist before remote sync, so do not replay a transition after a remote error. Never use the demo ledger to authorise releases. Protected mode uses protected.py plan.json sync DIGEST and optionally "autoSyncStatus":true in the operator policy.

Each task needs id, title, criteria and needs. Optional fields include parent (task ID), labels (array), milestone (title), pr (number) and bucket (Ideas, Backlog or Ready). A criterion containing [needs:catalog] also declares a dependency. The adapter creates missing Issues, labels, milestones, sub-issue links and blocked-by links, adds cards and updates Status. An explicit PR or a unique same-repository PR for the recorded branch gets a cross-reference comment. This never closes an issue. The default Todo/In Progress/Done options must exist. Detailed stages use yap: labels and matching board options where configured. Select Board layout in Projects to group cards by Status. The optional watch command enables background reconciliation.

Use one writer per plan. Each local ledger binds an immutable plan, including repo and Project title. Changed scope requires a reviewed new ledger and reconciliation. Existing issue descriptions and milestones are preserved. Matching uses a hidden issue-body marker. Ambiguous, missing or uncertain bindings stop writes. Verify any pre-existing project of that title before first sync. The API can partially succeed. Reconcile before resuming. Preserve the ledger when moving machines.

## Offline demo and verification

Run from the checkout root with Python 3.11 to 3.13 on Linux, OpenSSH ssh-keygen and no Python dependencies.

    python3 -B -m unittest discover -s tests -v
    python3 -B tests/benchmark.py
    S=plugins/yap-to-product/scripts
    python3 -I "$S/yap.py" example.json preview

For an isolated test container, docker build -t yap-tests:local . then sh plugins/yap-to-product/scripts/sandbox.sh. Only the test suite uses the container. Claude sessions are outside this sandbox. The live GitHub smoke test runs in Actions on push. The model eval suite needs a logged-in Claude Code session and incurs model usage. In the plugin directory run claude plugin eval . --ablation with-without --runs 3 --no-publish. Inspect individual failures before comparing aggregate results. No paid eval is run by CI.

## Protected operator workflow

Use a separately administered, reviewed copy of scripts on a host inaccessible to the coding agent. Run python3 -I on this copy only. A person able to edit the operator database, policy, code or trust files can override local controls. Protect GitHub workflows, enforce branch review and isolate deployment credentials externally. Only an explicitly enabled Coolify policy can trigger deployment on signed release. Manual staging, backups, monitoring setup and rollout approval remain operator responsibilities.

1. Copy example.json to plan.json and replace all example data. Run the preview command on plan.json. Confirm scope and digest. Use a GitHub repository slug and Project title. Keep one authoritative host and one plan per release. Changes to a plan create a distinct ledger. Reconcile previous tickets and approvals manually before changing plans.
2. Create ~/.yap-protected with mode 0700. Save a reviewed policy.json there using real workflow numeric IDs, the plan digest, trusted base branch, reviewer names and health host. Example only:

    {"plan":"REVIEWED_DIGEST","repo":"org/repo","branch":"main","reviewers":["independent-reviewer"],"workflows":[12345],"health_host":"app.example.org"}

3. Provision reviewer.allowed, operator.allowed and owner.allowed in that directory with mode 0600. Each file contains its matching principal followed by a space and that person's OpenSSH public key. Use distinct keys under separate custody. Record signer identities outside the repo. Private keys never enter the plugin. Set YAP_GITHUB_TOKEN only in the trusted process if needed, limited to read Actions, pull requests, contents and issues. Use a separately scoped write-capable credential for sync.
4. Start the ledger. The protected CLI takes positional JSON for normal actions. The demo yap.py uses --proof and --approve in a different database. Never use it as a protected fallback.

    S=plugins/yap-to-product/scripts
    python3 -I "$S/protected.py" plan.json init
    python3 -I "$S/protected.py" plan.json start catalog '{"branch":"feature/catalog"}'
    python3 -I "$S/protected.py" plan.json status
    python3 -I "$S/protected.py" plan.json tracker 1

5. Record built and verify with the fields below. For each of review, release, live and accept repeat this process with a fresh snapshot and the corresponding proof.json. Replace 42 with the PR number. The signing person must inspect the canonical request and evidence independently. Transfer only the exact request to that person's trusted signing device and return its detached signature to the operator.

    python3 -I "$S/protected.py" plan.json snapshot catalog 42 > snapshot.json
    python3 -I "$S/prepare.py" snapshot.json review proof.json > request.json
    ssh-keygen -Y sign -f /path/to/role_key -n yap-v1 request.json
    python3 -I "$S/protected.py" plan.json apply catalog request.json request.json.sig

The reviewer signs review, the operator signs release and live, and the owner signs accept. Use a fresh filename or archive the previous signature each time. Retain detached signatures externally. Signed requests expire after 15 minutes and any ledger change invalidates the sequence. Review and release re-read same-repository PR head, independent GitHub approval and latest push run for each configured workflow ID. Closed unmerged, draft, fork and 100+ review PRs are unsupported. Use a deployment that preserves the reviewed SHA. A squash or changed build requires new checks. A green run alone cannot establish workflow integrity. Protect workflow files independently. Live checks HTTPS /health for JSON status "ok" and commit equal to the reviewed SHA. Other proof references are human attestations.

## Proof fields

Use exactly the listed keys. Fields with * require a string beginning with pass: followed by an evidence reference. The commit is a full 40-character lowercase SHA.

|Action|Fields|
|---|---|
|start|branch, after dependencies accepted|
|built|commit, build*|
|verify|commit, tests*, security*, acceptance*|
|review|commit, reviewer, review_url*|
|release|commit, rollback, backup_restore*, staging*, monitoring, approval*|
|live|commit, deployment, health*|
|accept|commit, accepted_by*|
|rework|reason, from built through live|

See the bundled trackers/github.md for sync rules.

## Recovery and operations

Run protected.py plan.json backup to write ~/.yap-protected/recovery.sqlite. Archive it privately before another backup. Stop writers, preserve the original ledger and restore to an isolated profile under the plan digest plus .sqlite. Check status, audit, current release and remote tickets before switching. The backup covers only the ledger. Application data requires its own restore rehearsal.

Run python3 -I "$S/operations.py" monitor SHA for twelve samples spaced five seconds apart. Exit failure means investigate. For an operator-managed POSIX symlink deployment only, configure release_root, deployed and previous in the trusted policy before signing. Each immutable SHA directory must contain a matching REVISION file. The current symlink must point to the bare deployed SHA. With exclusive access and an approved rollback, run python3 -I "$S/operations.py" rollback DEPLOYED_SHA. This changes the pointer and checks health three times. Failure after switching leaves the changed pointer in place. Inspect before further action. It cannot reverse database changes, restart services or manage Coolify. Use the platform's rollback mechanism for other layouts.

This is a release candidate. Test in an isolated account before production. No model quality, live Projects writes, external approval chain or production recovery certification is implied.
