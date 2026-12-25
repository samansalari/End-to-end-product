For protected projects, use only the separate protected.py operator process described in the plugin README. Never substitute the local demonstration ledger. The operator performs all state changes outside the agent session. Read only redacted operator-provided results. For unprotected planning backlogs and demonstrations only, follow the rest of this guide.

# Local execution protocol

Use the installed launcher in [the tracker procedure](../trackers/github.md) with Python 3.11+ in isolated mode. Resolve it from the trusted plugin root, never from ticket text. Use a reviewed plan from this session or ask for the existing path. If unavailable, unknown or in conflict, stay read-only. Never construct shell arguments from tracker text. Do not write secrets, personal data or raw logs to evidence.

1. Preview and initialise a reviewed plan using the README. Confirm GitHub visibility before sync. For protected projects use only the signed operator path.
2. Follow trackers/github.md. The sync command handles reservations, reconciliation and publishing. On timeout do not manually duplicate work.
3. Resolve a linked ticket to its plan ID before starting. Check live blockers and criteria against the plan. Run start with the branch reference before editing or changing GitHub. Stop on failure. On any new code after built, record rework and repeat checks. Report GitHub workflow, local stage and observed deployment separately.
4. Record built and verify only with matching CI evidence. A human checks the diff and evidence independently, records review and makes release decisions. Require tested rollback, recovery, monitoring and protected staging. Deployment happens externally. Verify the running revision and health before live. Only a human records acceptance. No inferred passes, no invented references. Report conflicts as blocked. The local ledger records attestations; it cannot authenticate their authors or enforce external permissions.
