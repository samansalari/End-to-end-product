# GitHub Issues and Projects
Use the bundled README for commands. Confirm exact owner/repository, visibility and unique owner-level Project title. Show a preview and ask for publication approval. Use the reviewed sync path only. The operator may explicitly enable automatic stage publication. Use issue numbers and source links, never assume an issue number is a pull request. Update the local ledger only from verified work. Do not close issues, force merges or treat labels as release evidence. Preserve the stable task ID and hidden marker. If results are ambiguous, report the conflict and stop.

## Publishing from local Claude Code

Only use this procedure for a user-confirmed, unprotected planning backlog. For a protected project or unclear trust boundary stop after a draft or preview and follow [control.md](../references/control.md). The independent operator retains all protected state changes. Keep private evidence, secret values and deployment permissions out of the backlog.

1. Check [local setup](../../setup/SKILL.md). Use the installed [example schema](../../../example.json). Save a new `plan.json` privately outside Git with the approved repo, Project and stable task IDs. Use the private working directory for all commands. Do not ask the user to run the following commands.
2. Run the preview. Show the target, visibility, all proposed issues, dependencies, board changes and digest. Confirm there is no conflicting existing board or unrelated plan. Request explicit approval of that exact publication before either write.

       /bin/sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run yap plan.json preview

3. Only for the approved backlog, replace DIGEST below with the exact 64-character lowercase hex digest from preview. If the payload changes, preview it again and renew approval. The first command binds local state. The second writes to GitHub Issues and Projects using gh. Stop if either fails.

       /bin/sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run yap plan.json init --approve DIGEST
       /bin/sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run yap plan.json sync --approve DIGEST

4. Report only verified results. Preserve the same ledger and plan on a partial sync. Reconcile the approved plan before retrying. Do not run a listener or provision hosting. Outbound publishing works without an inbound webhook.
