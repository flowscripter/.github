# Security

- **Org Configuration:** the org security configuration "Flowscripter Standard" is attached to every repo and is the default for new repos. It turns on Dependabot alerts and security updates, secret scanning with push protection, private vulnerability reporting and CodeQL default setup.
- **Security Policy:** `SECURITY.md` in this repo is the default policy for every repo without its own. It points reporters to private vulnerability reporting.

## Monthly Checks

The following workflows run on the 1st of each month and can also be started by hand.

- `security-alerts` fails when any non-archived repo has an open high or critical Dependabot alert, any open CodeQL or secret scanning alert, or has drifted from the org security configuration. A failing run is the signal to triage.
- `security-rescan-issue` opens one issue titled `security: monthly deep scan due YYYY-MM`. It groups repos as Needs baseline, Changed since last scan, Up to date or Deferred, using `security/scan-ledger.json`. It does nothing if the issue for that month already exists.

## Running the Deep Scans

Each repo is scanned on a clean clone of its default branch at `~/projects/flowscripter/worktrees/<repo>/security-scan`, which `security-audit.py prepare <repo>` creates or resets, so a scan is never tagged dirty and never touches a working copy. There are two ways to run them, and they can be mixed:

- **Runner:** Nick comments `/approve` on the monthly issue and keeps `python3 scripts/security-audit.py auto` running in a tmux session. Every 30 minutes it asks `security-audit.py next` for the next due repo and scans it in a headless `claude -p --agent claude-security:claude-security` session, whose prompt is the scan request with the cost accepted. At most 3 scans run per UTC day, counted from the local scan reports, so a month's scans spread over a few days. `/park` on the issue stops it. If a scan writes no report, for example because it hit the budget, the runner stops instead of retrying. When started again, it continues that scan with `claude -p --continue` and the `/claude-security continue the scan` command (the plugin resumes only from its command, not a plain request) if the scan folder without a report was started at the same effort on the commit now checked out (from its `.claude-security-run/scan-meta.json`), and starts a fresh scan otherwise. Delete the folder to force a fresh scan.
  - Options: `--interval MINUTES` (default 30), `--budget USD` (passed to `--max-budget-usd` for each scan), `--permission-mode MODE` (default `auto`) and `--once` (check once, scan at most one repo, then exit; use it to try the setup).
  - The runner writes its pid and the repo it is scanning to `~/.local/state/flowscripter/security-auto.json`. `security-audit.py status` reads it for the sweep: `record <repos>` when finished scans need recording, `runner-down` when a repo is due but the runner is not running, `scanning <repo>`, or `none: <why>`. On `runner-down`, the main session comments on the monthly issue asking Nick to start the runner.
  - Scans never run in the loop session: the plugin needs Nick's cost acceptance in the session it runs in, and a turn that uses it cannot schedule the loop's next wakeup.
- **By hand:** `python3 scripts/security-audit.py run [REPO...]` prepares each due repo (or the named ones) and opens an interactive Claude Code session there with the scan command already given. After each one it asks before starting the next, so `/usage` can be checked.

Afterwards `security-audit.py record` adds every local scan the ledger lacks, and Claude opens the ledger PR and proposes issues for new findings. The sweep reports this as `[security-record]`. `security-audit.py due` lists what is left to scan and what is scanned but not recorded.

`security-alerts` uses `AUDIT_REPO_TOKEN`. `security-rescan-issue` needs an org secret `CLAUDE_CREATE_TICKET_TOKEN`: a fine-grained personal access token created by the machine account, with the flowscripter org as resource owner, and Issues (read and write), Contents (read) and Metadata (read) permissions. Both tokens expire, so renew them before then.

## Scan Ledger

`security/scan-ledger.json` records, for each repo, the scan effort, and the commit and date of the last `claude-security` scan. It holds no findings and no finding counts: the repos are public, and even a count would show where an unfixed problem is. `ledger-add` prints the counts so they can be kept locally with the scan report. Repos missing from the ledger are listed as needing a baseline scan. A repo with status `deferred` is skipped.

`security-audit.py` is used to manage the ledger:

```bash
python3 scripts/security-audit.py alerts
python3 scripts/security-audit.py rescan
python3 scripts/security-audit.py ledger-add REPO CLAUDE-SECURITY-REVISION-SHA.json
python3 scripts/security-audit.py due
python3 scripts/security-audit.py prepare REPO
python3 scripts/security-audit.py run [REPO...]
python3 scripts/security-audit.py next
python3 scripts/security-audit.py auto [--once] [--interval MINUTES] [--budget USD] [--permission-mode MODE]
python3 scripts/security-audit.py status
python3 scripts/security-audit.py record
```

`ledger-add` records a finished scan from the revision file in the scan output directory.

`alerts` and `rescan` need the tokens above, so they are normally left to the workflows.
