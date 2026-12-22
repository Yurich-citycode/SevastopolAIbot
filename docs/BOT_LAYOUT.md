# Bot layout and GitHub cleanup decision

## Two bot instances — keep these paths

| Role | Canonical path in the bot repository | Storage and release rule |
|---|---|---|
| Main/server bot | Repository root: `sevastopolaibot.py`, `route_core.py`, `alive_map.py`, root `requirements.txt`, `deploy/` | Keep existing root paths while the server updater expects them. No production deployment from TEST commits. Runtime/server revision is not independently verified yet. |
| TEST bot | `citycode_clone/` | Keep as an isolated TEST copy until the feature set is accepted and common modules can safely be extracted. Use separate test token, admin IDs, `STATE_FILE`, `BACKUP_DIR`; payment and publication flags off. Empty `SPREADSHEET_ID` uses the bundled read-only data snapshot. |

There should not be a third bot implementation. `testwidgetsbot/` is an older experiment, not the active TEST bot; audit its remaining use before archival/removal. `citycode_clone` is intentionally not renamed because the Colab notebook and update instructions use that path.

## Current GitHub snapshot

- Default `main` currently contains the public website shell (`README.md`, `suggest.html`, `alive-maps.html`, route specification and `.nojekyll`), **not the bot source**.
- Working/release-candidate branch is `arena/34896a7b-sevastopolaibot`, currently at `c32e5e3`; it contains both root bot and `citycode_clone/` and merges the `main` website baseline without deleting its pages. Draft PR **#36** proposes this unified tree; it is not merged.
- `pages-preview` is the live GitHub Pages source (`/docs`). Do not delete or rename it until the site has been moved and verified.
- `Sergeich` has six unique commits beyond the shared bot base. Its admin people/search/export work is represented in the current clone; its event-parser removals are **not** copied because the Master Spec requires event workflows/moderation and removal would reduce coverage. Keep this branch until all unique release changes are compared and either integrated or explicitly archived.
- `testroutes09.12` has eight unique commits and an older route sandbox plus checksummed code archive. Do not delete it before confirming which route implementation/history is retained.

## Safe final shape

1. Keep two bot directories in one canonical bot tree: root main bot + `citycode_clone/` TEST bot.
2. Keep the website files intact and preserve the active Pages source while preparing a reviewable integration into `main`.
3. Maintain only the current TEST/release-candidate branch for bot work; remove stale bot branches only after their unique commits are integrated or preserved in an agreed archive/tag. Keep the Pages branch until migration verification.
4. Merge to `main` and change the server only after TEST acceptance; server deploy remains a separate, manually approved step.

## What is not yet proven

- The production server's active commit and configuration.
- Live Telegram end-to-end behavior (no TEST token was available in the workspace).
- Whether the old updater package and `testwidgetsbot/` are still consumed by a server/operator workflow.
