# Security

- **Org Configuration:** the org security configuration "Flowscripter Standard" is attached to every repo and is the default for new repos. It turns on Dependabot alerts, secret scanning with push protection, private vulnerability reporting and CodeQL default setup. Dependabot security updates are off: Dependabot can't update `bun.lock` without a per-repo `dependabot.yml`, so its security-update jobs failed on Bun repos, and the `check-bun-dependencies` and `check-rust-dependencies` workflows open the update PRs instead.
- **Security Policy:** `SECURITY.md` in this repo is the default policy for every repo without its own. It points reporters to private vulnerability reporting.

## Monthly Checks

The following workflows run on the 1st of each month and can also be started by hand.

- `security-alerts` fails when any non-archived repo has an open high or critical Dependabot alert (checked on each alert's own state, because GitHub's open-alert listing can include alerts that are already fixed), any open CodeQL or secret scanning alert, or has drifted from the org security configuration. A failing run is the signal to triage: the sweep opens (or comments on) a `ci: security-alerts failing on main` issue naming the repos, and for alerts moves it to Review for Nick to say which to fix or dismiss, as the bot token can't read them.
- `security-rescan-issue` opens one issue titled `security: monthly deep scan due YYYY-MM`. It groups repos as Needs baseline, Changed since last scan, Up to date or Deferred, using `security/scan-ledger.json`. It does nothing if the issue for that month already exists.

## Running the Deep Scans

Each repo is scanned on a clean clone of its default branch at `~/projects/flowscripter/worktrees/<repo>/security-scan`, which `security-audit.py prepare <repo>` creates or resets, so a scan is never tagged dirty and never touches a working copy. When a scan's report is finished, `security-audit.py` moves its `CLAUDE-SECURITY-*` folder to `~/.local/state/flowscripter/security-reports/<repo>/`, which is backed up and outlives the clones. It does this whenever it looks for scans, except for a repo the runner is still scanning. Every report, from the 2026-10 baselines on, is kept there, and the scan clones can be deleted at any time; only an unfinished scan, which stays in its clone until it finishes, is lost with one.

A repo's first scan is a baseline of the whole repo. A repo is scanned at most once a month: once it has a report from this month (UTC), commits merged after it wait for next month's range scan, so a busy repo such as `.github` isn't scanned again after every merge. After the baseline, each month's scan has two parts:

- **New issues:** a range scan (the plugin's scan-changes job) of the commits from the ledger's last scanned commit to HEAD. It reviews only what changed, so it costs far less than a baseline. If the ledger commit is not an ancestor of HEAD (history rewritten), the repo gets a whole-repo scan instead.
- **Earlier findings:** once the range scan's report is written, a headless Claude (not the plugin; it may only read files and write the result) checks each earlier finding that no recheck has found fixed against the current code. It writes `CLAUDE-SECURITY-RECHECK.json` in the new report folder, mapping `<report folder>/<finding id>` to `fixed`, `present` or `unclear` with the evidence. The plugin's own triage job can't do this unattended, because it always asks for confirmation.

There are two ways to run them, and they can be mixed:

- **Runner:** Nick comments `/approve` on the monthly issue and keeps `python3 scripts/security-audit.py auto --budget USD` running in a tmux session. It asks `security-audit.py next` for the next due repo and scans it in a headless `claude -p --agent claude-security:claude-security` session, whose prompt is the scan request (baseline or range, see above) with the cost accepted, then runs the recheck, and goes straight on to the next due repo. There is no daily scan count: the month's scans run back to back within the day's `--budget`, so they are usually recorded and reviewed in one round. The recheck shares the day's budget; one that isn't written runs again the next day. When nothing is ready (no approved issue, or `/park`) it checks again every 30 minutes. It exits only when every due repo is scanned. `/park` on the issue pauses it.
  - Each UTC day it spends at most `--budget` USD in total, tracked from each run's reported cost; each run gets what is left as its `--max-budget-usd`. A scan that ends without a report, usually because it used up the day's budget, waits for the next UTC day and is then continued with `claude -p --continue` and the `/claude-security continue the scan` command (the plugin resumes only from its command, not a plain request). It continues the newest scan folder without a report if it was started at the same effort (from its `.claude-security-run/scan-meta.json`), checking out that scan's commit first so merges since then don't force a fresh scan; the next month's scan covers them. Otherwise it starts a fresh scan. Delete the folder to force a fresh scan. If continuing ends without a report but not because of the budget (for example, the earlier run was interrupted before the scan launched, so there is nothing to continue), the runner deletes that folder and starts a fresh scan straight away. Any other run that ends without a report waits for the next day. A large repo can take more than one day: a medium baseline scan of `.github` finished about a third of its research agents on $15.
  - Options: `REPO` (scan only that repo, whether due or not, and exit when its report is written), `--budget USD` (per UTC day, all scans together), `--interval MINUTES` (default 30) and `--permission-mode MODE` (default `auto`).
  - The runner writes its pid, the repo it is scanning, the day's spend and whether it is idle (waiting for an approval, for the next UTC day, or for a scan to continue) to `~/.local/state/flowscripter/security-auto.json`. `security-audit.py status` reads it for the sweep: `record <repos>` when finished scans need recording and the runner is idle or not running (while it is busy, finished scans wait so the day's scans are recorded together), `runner-down` when a repo is due but the runner is not running, `scanning <repo>`, or `none: <why>`. On `runner-down`, the main session comments on the monthly issue asking Nick to start the runner, and moves it to Review.
  - Scans never run in the loop session: the plugin needs Nick's cost acceptance in the session it runs in, and a turn that uses it cannot schedule the loop's next wakeup.
- **By hand:** `python3 scripts/security-audit.py run [REPO...]` prepares each due repo (or the named ones) and opens an interactive Claude Code session there with the scan command already given. After each one it asks before starting the next, so `/usage` can be checked.

Afterwards `security-audit.py record` adds every local scan the ledger lacks, and Claude opens the ledger PR. The sweep reports this as `[security-record]`.

## Reviewing Findings

Findings are reviewed with Nick in a session, never decided by the loop alone. The monthly issue shows whose turn it is:

| When | Card | Assignee |
|---|---|---|
| Opened on the 1st | Review | Nick, to `/approve` or `/park` |
| After `/approve` or `/go`, while the runner scans | In Progress | `vectronic-claude` |
| A scan is recorded, or the runner is down while a repo is due | Review | Nick |
| Nick comments, or a review session posts its `Decided with Nick in session` comment | In Progress | `vectronic-claude` |
| Every due repo is scanned and reviewed | Review, until Nick merges the ledger PR and closes the issue | Nick |

`sweep.py transitions` makes the move back to In Progress. The main session makes the moves to Review with `sweep.py move` when it posts the comment.

After recording, the main session posts on the monthly issue exactly what `security-audit.py review-comment <repos>` prints, never its own wording. For example:

> Recorded scans: `<repo>` (`<short commit>`), ... Ledger PR: #N.
>
> **For Nick:** review the results in a session, then approve the ledger PR. Run `claude` in `~/projects/flowscripter` with:
>
> ```
> Review the YYYY-MM security scan results for <repos> as described in .github/docs/security.md (Reviewing Findings) and help me decide on each finding.
> ```

The comment is the same whether or not a scan found anything, so neither it nor the card move shows which repos have findings. Each scan gets one such comment; scans recorded while the issue already waits on Nick get their own comment and join the same review.

In the review session, Claude reads each repo's `CLAUDE-SECURITY-RESULTS.md` in `~/.local/state/flowscripter/security-reports/<repo>/` and, after a range scan, its `CLAUDE-SECURITY-RECHECK.json`, so Nick sees which earlier findings are fixed (Nick can then close their issues or advisories) and which are still present. It skips findings already in the memory file `reference_security_findings.md`, and checks each new one against the code. For each, Nick decides: a public issue (described at a high level), a private security advisory, accepted, or dismissed. Claude records the decision in `reference_security_findings.md`, raises what was decided (public issues go on the board), and ends with a `Decided with Nick in session` comment on the monthly issue that names only the repos reviewed. That comment is what moves the issue back to In Progress, so the session isn't finished without it. The ledger needs nothing from the review session: the main session records each scan in the month's ledger PR before the review is asked for. `security-audit.py due` lists what is left to scan and what is scanned but not recorded.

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
python3 scripts/security-audit.py auto [REPO] [--interval MINUTES] [--budget USD] [--permission-mode MODE]
python3 scripts/security-audit.py status
python3 scripts/security-audit.py record
python3 scripts/security-audit.py review-comment REPO...
```

`ledger-add` records a finished scan from the revision file in the scan output directory.

`alerts` and `rescan` need the tokens above, so they are normally left to the workflows.
