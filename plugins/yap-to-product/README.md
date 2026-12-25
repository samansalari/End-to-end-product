# Yap to Product 0.3.0-rc.1 | local evaluation

Independent experimental fork of Armitanemati/yap-to-product at 6dd83749eac5d885365d4b5ca8a824cf1e3da4fc. Original MIT licence included. This fork adds a local SQLite ledger to the planning skill. Use a disposable test project. No remote installation, Jira credentials, network writes or deployment are required by the CLI.

## Try locally from this folder

Python 3.11+ on Linux or macOS, no pip dependencies.

    python3 -B -m unittest discover -s tests -v
    python3 -I plugins/yap-to-product/scripts/yap.py example.json preview

For Claude Code, in a clean test profile with no conflicting plugin installed, use the absolute path to the extracted folder containing .claude-plugin/marketplace.json.

    /plugin marketplace add /absolute/path/to/yap
    /plugin install yap-to-product@yap-local

Check that the skill and agent load before use. The original public marketplace installs the upstream version. This package has not been exercised inside Claude Code.

## Operator guide

Copy example.json outside the plugin and edit it first. Use stable IDs and one immutable plan per site/project. Review preview before copying its digest. Commands below assume a reviewed plan and references, never use sample evidence as real evidence.

    engine=plugins/yap-to-product/scripts/yap.py
    python3 -I "$engine" plan.json init --approve REVIEWED_DIGEST
    python3 -I "$engine" plan.json status
    python3 -I "$engine" plan.json start catalog --proof '{"branch":"feature/catalog"}'
    python3 -I "$engine" plan.json audit

Each next command takes ACTION TASK --proof JSON. Provide exactly these fields. Use the same 40-character lowercase Git commit SHA throughout. Fields marked * require the string pass: followed by a real evidence reference. No tokens, personal information or raw logs.

|Action|Fields|
|---|---|
|start|branch (all dependencies must be accepted)|
|built|commit, build*|
|verify|commit, tests*, security*, acceptance*|
|review|commit, reviewer, review_url*|
|release|commit, rollback, backup_restore*, staging*, monitoring, approval*|
|live|commit, deployment, health*|
|accept|commit, accepted_by*|
|rework|reason (from built through live, invalidates prior gate progress)|

Optional Jira pairing uses reserve TASK --approve REVIEWED_DIGEST then bind TASK --proof with issue, site and marker. Read plugins/yap-to-product/skills/yap-to-product/references/control.md before use. A reservation without a confirmed result remains locked for investigation. No automatic reset, cross-machine coordination, plan migration or remote API client exists. Each site/project uses one local database under ~/.yap-local. Back up the database with all writers stopped. Restore only to an isolated profile and reconcile remote changes before any writes.

## Limits and release checklist

The ledger validates sequence, fields and revision consistency. Anyone controlling the local account can alter records or fabricate evidence. The digest identifies a plan, it does not authenticate a person. Claude and other clients can bypass the CLI. Enforce permissions and deployment checks in the actual services. No CI results have been verified externally. The supplied GitHub workflow only tests this repository.

Before production, demonstrate in a sandbox:
- Fresh Claude Code install and agent permissions, including blocked actions and hostile ticket text.
- Jira issue creation, readback, timeout reconciliation, permission denial and human-only transitions using a restricted identity.
- Protected CI verifying actual signed-in reviewers and the deployed revision, with independent staging health checks and rollback rehearsal.
- Tested backups, recovery time, schema upgrades, multi-device conflict handling and plan revisions.
- Repeatable model evaluation on representative briefs with expected tickets and zero unauthorised writes.
