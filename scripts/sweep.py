#!/usr/bin/env python3
"""Mechanical parts of the flowscripter sweep, as JSON for the sweep skill.

  sweep.py scope [--days N]      in-scope repos
  sweep.py board                 project 4 Status field, options and items
  sweep.py prs                   open PRs by the bot and by Nick, org-wide: draft, merge state, review decision,
                                 checks, auto-merge, assignees, Nick's review request and the Refs they carry
  sweep.py thread REPO NUMBER    an issue and every PR referencing it, with comments.
                                 Bodies and titles from untrusted authors are replaced by author, link and length.
  sweep.py transitions           deterministic board moves (see docs/project-board.md), and the Review and
                                 Verification cards ordered by the open issues each unblocks
  sweep.py move REPO NUMBER STATUS [--by sweep|main] [--reason TEXT]
                                 add the issue to the board if needed, set its Status, issue status and assignee,
                                 and append the move to transitions.jsonl. Refuses Review or Verification unless
                                 our newest comment on the issue has a **For Nick:** line
  sweep.py reconcile [--apply]   badges, types and assignees below, from one board read
  sweep.py badges [--apply]      open issues whose issue status doesn't match their card; --apply fixes them
  sweep.py types [--apply]       open issues on the board with no issue type that a form heading or marker
                                 identifies; --apply sets it
  sweep.py assignees [--apply]   open issues whose assignee doesn't show whose turn it is; --apply fixes them
  sweep.py release REPO          latest tag, package version and npm dist-tags.latest
  sweep.py metrics [FILE]        time per stage and fix round trips from transitions.jsonl

API budget: one paged GraphQL board query per run gives every card's issue and the PRs that reference it
(from the issue's cross-references). Comments are read with REST only for issues whose own or PRs'
updatedAt changed since the last run (cache: ~/.local/state/flowscripter/sweep-cache.json). On a rate
limit, a command prints {"error": "rate_limited", ...} and exits 3.

Judgement (what an ask means, whether a comment is a question, flakes) stays with the model.
"""
import base64
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

ORG = "flowscripter"
PROJECT = 4
PROJECT_ID = "PVT_kwDOAmWn-s4BlVVW"
NICK = "vectronic"
BOT = "vectronic-claude"
TRUSTED = {NICK, BOT}
MARKER = "<!-- flowscripter-agent:v1 -->"
FOR_NICK = "**For Nick:**"
DECIDED = re.compile(r"\A\s*(?:\*\*)?Decided with Nick in session")
SUBISSUE = re.compile(r"<!-- flowscripter-subissue:([^ ]+) -->")
RESCAN = "<!-- flowscripter-security-rescan:"
BOT_ERA = "2026-10-01T00:00:00Z"
COMMAND = re.compile(r"(?m)^\s*/(approve|go|park|revise)\b(.*)$")
STALE_DAYS = 3
METRICS = os.path.expanduser("~/.local/state/flowscripter/transitions.jsonl")
GH_TIMEOUT = 120
REFS = re.compile(r"(?i)\brefs\s+(?:%s/([\w.-]+))?#(\d+)\b" % ORG)
# Board Status -> org issue status. Done is left to GitHub: closing an issue sets it, and the loop never
# sets Done, Not planned or Duplicate, because those close the issue.
BADGE = {"Backlog": "Backlog", "Spec": "Todo", "Plan": "Todo", "In Progress": "In progress",
         "Review": "In review", "Verification": "In review"}
# Whose turn it is, by board Status. Spec and Plan are Nick's only while a docs PR has his review requested.
TURN = {"Backlog": None, "In Progress": BOT, "Review": NICK, "Verification": NICK}
TYPE_HINTS = [("<!-- flowscripter-ci-failure:", "Bug"), ("<!-- flowscripter-security:", "Bug"),
              ("<!-- flowscripter-subissue:", "Task"),
              ("### What happened", "Bug"), ("### Done when", "Task"), ("### Acceptance criteria", "Change")]


class RateLimited(RuntimeError):
    pass


def gh(*args):
    try:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=GH_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError("gh %s timed out after %ss" % (" ".join(args[:3]), GH_TIMEOUT)) from None
    if p.returncode != 0:
        msg = (p.stderr.strip().splitlines() or ["gh failed"])[0]
        if "rate limit" in (p.stderr + p.stdout).lower():
            raise RateLimited(msg)
        raise RuntimeError(msg)
    return p.stdout


def gh_json(*args):
    return json.loads(gh(*args) or "null")


def gh_pages(path):
    """REST list endpoint, all pages, as one list."""
    out = gh("api", "--paginate", path, "--jq", ".[] | tojson")
    return [json.loads(line) for line in out.split("\n") if line.strip()]


# Pure functions: no I/O, covered by test_sweep.py.

def is_ours(c):
    """A comment counts as the bot's when the bot wrote it, or Nick's account wrote it with the marker before the bot account existed."""
    return c["author"] == BOT or (c["author"] == NICK and c["at"] < BOT_ERA and MARKER in (c.get("body") or ""))


# semantic-release comments on released PRs with PUSH_TO_MAIN_TOKEN, which is Nick's token
RELEASE_NOTE = re.compile(r"^:tada: This (?:PR|issue) (?:is included in|has been resolved in) version ")


def is_nicks(c):
    """Nick's comments and non-approving reviews. An approval is his merge, not an ask, and a semantic-release
    note posted with his token is not his either."""
    return (c["author"] == NICK and not is_ours(c) and not (c.get("kind") == "review" and c.get("state") == "APPROVED")
            and not RELEASE_NOTE.match(c.get("body") or ""))


def nick_review(comments):
    """Nick's newest submitted review: {state, at, url}, or None."""
    reviews = [c for c in comments if c["author"] == NICK and c.get("kind") == "review"]
    r = max(reviews, key=lambda c: c["at"], default=None)
    return {"state": r.get("state"), "at": r["at"], "url": r.get("url")} if r else None


def redact(c):
    """Untrusted text never reaches the model: keep who, where and how long."""
    if c["author"] in TRUSTED:
        return c
    return {"author": c["author"], "at": c["at"], "url": c.get("url"), "length": len(c.get("body") or ""),
            "untrusted": True}


def redact_title(item):
    """Issue or PR summary with its title dropped unless a trusted author wrote it."""
    if item.get("author") in TRUSTED:
        return item
    return dict(item, title=None, title_length=len(item.get("title") or ""), untrusted=True)


def excerpt(body, limit=200):
    """First non-blank line of a comment, cut to limit characters."""
    line = next((ln.strip() for ln in (body or "").splitlines() if ln.strip()), "")
    return line if len(line) <= limit else line[:limit - 3] + "..."


def summarize(comments):
    """comments: issue and PR comments and reviews, each {author, at, body}. Returns the trust facts the transitions use."""
    ours = [c for c in comments if is_ours(c)]
    nicks = [c for c in comments if is_nicks(c)]
    last_ours = max((c["at"] for c in ours), default="")
    last_nick = max((c["at"] for c in nicks), default="")
    commands = []
    for c in sorted(nicks, key=lambda c: c["at"]):
        if c["at"] > last_ours:
            commands += [{"command": m.group(1), "detail": m.group(2).strip(), "at": c["at"], "url": c.get("url")}
                         for m in COMMAND.finditer(c.get("body") or "")]
    ever = [m.group(1) for c in sorted(nicks, key=lambda c: c["at"]) for m in COMMAND.finditer(c.get("body") or "")]
    parked = bool(ever) and ever[-1] == "park"
    newest_ours = max(ours, key=lambda c: c["at"], default=None)
    decided = (newest_ours is not None and newest_ours["author"] == BOT
               and DECIDED.match(newest_ours.get("body") or "") is not None
               and FOR_NICK not in (newest_ours.get("body") or "")
               and newest_ours["at"] > last_nick)
    newest_nick = max(nicks, key=lambda c: c["at"], default=None)
    for_nick = (newest_ours is not None and newest_ours["author"] == BOT
                and FOR_NICK in (newest_ours.get("body") or "") and newest_ours["at"] > last_nick)
    return {
        "bot_commented": bool(ours),
        "last_ours": last_ours or None,
        "last_nick": last_nick or None,
        "last_nick_url": newest_nick.get("url") if newest_nick else None,
        "last_nick_excerpt": excerpt(newest_nick.get("body")) if newest_nick else None,
        "nick_last_word": bool(last_nick) and last_nick > last_ours,
        "commands": commands,
        "latest_command": commands[-1]["command"] if commands else None,
        "parked": parked,
        "decided_in_session": decided,
        "for_nick": for_nick,
        "nick_review": nick_review(comments),
        "untrusted_authors": sorted({c["author"] for c in comments if c["author"] not in TRUSTED}),
    }


def for_nick_missing(issue_author, comments):
    """Why the card can't be left with Nick yet, or None. Our newest comment on the issue must carry the For Nick
    line. A bot proposal we haven't commented on is itself the ask."""
    ours = [c for c in comments if is_ours(c)]
    if not ours:
        return None if issue_author == BOT else "we have not commented on the issue"
    newest = max(ours, key=lambda c: c["at"])
    if FOR_NICK not in (newest.get("body") or ""):
        return "our newest comment (%s) has no %s line" % (newest.get("url") or newest["at"], FOR_NICK)
    return None


def subissue_parent(issue):
    """Parent ref for a bot-opened sub-issue, or None. Only the bot's own issues can carry the marker."""
    if issue["author"] != BOT:
        return None
    m = SUBISSUE.search(issue.get("body") or "")
    return m.group(1) if m else None


def docs_prs(prs, kind):
    """PRs titled docs(<kind>): among prs, as (merged, open)."""
    ours = [p for p in prs if (p.get("title") or "").startswith("docs(%s):" % kind)]
    return [p for p in ours if p["state"] == "MERGED"], [p for p in ours if p["state"] == "OPEN"]


def transition(card, issue, facts, prs=(), now=None):
    """Deterministic move for one issue, or None.

    card: {status} or None when the issue is not on the board.
    issue: {repo, number, author, state, body, updated, sub_issues: [total, closed], sub_issues_verifying}.
    facts: summarize() output.
    prs: index_refs() summaries of the PRs that reference the issue.
    now: the time the stale check compares against, default the current time.
    Returns {to, report, reason}; to=None means no move, report is a needs-tag or None.
    """
    status = card["status"] if card else None
    sub = subissue_parent(issue)
    if issue["state"] != "OPEN":
        if status not in (None, "Done"):
            return {"to": "Done", "report": None, "reason": "issue closed"}
        return None
    if status == "Done":
        return {"to": None, "report": "decision", "reason": "card is Done but the issue is still open"}
    if facts["latest_command"] == "park" and status != "Backlog":
        return {"to": "Backlog", "report": None, "reason": "/park by Nick"}
    if status is None:
        if issue["author"] == NICK or sub:
            report = "pickup" if not facts["bot_commented"] or facts["nick_last_word"] else None
            return {"to": "Backlog", "report": report, "reason": "new issue" + (" (sub-issue of %s)" % sub if sub else "")}
        if issue["author"] == BOT:
            return {"to": "Review", "report": "fix" if facts["nick_last_word"] else None, "reason": "bot proposal"}
        return None
    if status == "Backlog":
        live = [p for p in prs if p["state"] in ("OPEN", "MERGED")]
        if live and not facts.get("parked"):
            docs = {k: any((p.get("title") or "").startswith("docs(%s):" % k) for p in live) for k in ("spec", "plan")}
            code = any(not (p.get("title") or "").startswith(("docs(spec):", "docs(plan):")) for p in live)
            to = "In Progress" if code else ("Plan" if docs["plan"] else "Spec")
            return {"to": to, "report": None,
                    "reason": "card left in Backlog after work started: %s" % ", ".join(p["url"] for p in live)}
        if issue.get("open_blockers") and facts["latest_command"] != "go":
            return None
        if facts["latest_command"] == "go" or not facts["bot_commented"]:
            return {"to": None, "report": "pickup", "reason": "/go" if facts["latest_command"] == "go" else "not picked up yet"}
        return None
    if status in ("Spec", "Plan"):
        kind = status.lower()
        merged, still_open = docs_prs(prs, kind)
        if merged and not still_open:
            if status == "Spec":
                return {"to": "Plan", "report": "plan", "reason": "spec PR merged: %s" % merged[-1]["url"]}
            return {"to": None, "report": "split", "reason": "plan PR merged: %s" % merged[-1]["url"]}
        return None
    if status == "Review" and issue["author"] == BOT and RESCAN in (issue.get("body") or "") \
            and (facts["nick_last_word"] or facts["decided_in_session"]):
        return {"to": "In Progress", "report": None,
                "reason": "monthly scan issue answered; the runner continues until the next scan needs review"}
    if status in ("Review", "Verification") and (facts["nick_last_word"] or facts["decided_in_session"]):
        cmd = facts["latest_command"]
        return {"to": "In Progress", "report": "fix" if status == "Verification" else (cmd or "fix"),
                "reason": "Nick has the last word" + (" (/%s)" % cmd if cmd else "")}
    rescan = issue["author"] == BOT and RESCAN in (issue.get("body") or "")
    total, completed = issue.get("sub_issues") or (0, 0)
    subs_pending = total - completed - (issue.get("sub_issues_verifying") or 0)
    if status == "In Progress" and total and not subs_pending and not facts["nick_last_word"] \
            and not any(p["state"] == "OPEN" for p in prs):
        return {"to": None, "report": "verify",
                "reason": "every sub-issue (%d) is closed or in Verification: check releases and cascade, then verify the parent" % total}
    if status == "In Progress" and not total:
        merged, still_open = docs_prs(prs, "plan")
        if merged and not still_open:
            return {"to": None, "report": "split", "reason": "plan PR merged with no sub-issues: %s" % merged[-1]["url"]}
    if status == "In Progress" and facts["decided_in_session"] and not rescan \
            and not any(p["state"] == "OPEN" for p in prs):
        return {"to": None, "report": "fix", "reason": "session decision with no open PR"}
    if status in ("Review", "In Progress") and prs and not any(p["state"] == "OPEN" for p in prs) \
            and not subs_pending and not facts["nick_last_word"] and not rescan:
        newest = max(prs, key=lambda p: p.get("updated") or "")
        asked_since_merge = status == "Review" and facts["for_nick"] and (facts["last_ours"] or "") > (newest.get("updated") or "")
        if newest["state"] == "MERGED" and not asked_since_merge:
            return {"to": "In Progress" if status == "Review" else None, "report": "verify",
                    "reason": "every referencing PR is merged (newest %s): check release and cascade, then verify" % newest["url"]}
    if status == "In Progress" and issue.get("updated") and not rescan and completed == total \
            and not any(p["state"] == "OPEN" for p in prs):
        newest = max([issue["updated"], facts["last_ours"] or "", facts["last_nick"] or ""]
                     + [p.get("updated") or "" for p in prs])
        idle = (now or datetime.now(timezone.utc)) - parse_ts(newest)
        if idle >= timedelta(days=STALE_DAYS):
            return {"to": None, "report": "stale",
                    "reason": "no open PR and no activity for %d days (since %s)" % (idle.days, newest)}
    if status in ("Review", "Verification") and not facts["for_nick"]:
        return {"to": None, "report": "for-nick", "reason": "waiting on Nick, but our newest comment has no For Nick line"}
    return None


def pr_refs(pr_repo, body):
    """Issues a PR body references with Refs #N (its own repo) or Refs flowscripter/<repo>#N, as {(repo, n)}."""
    return {(m.group(1) or pr_repo, int(m.group(2))) for m in REFS.finditer(body or "")}


def index_refs(prs):
    """prs: [{repo, number, state, title, url, isDraft, body}]. Returns {(repo, n): [pr summary]} by referenced issue."""
    out = defaultdict(list)
    for p in prs:
        for ref in sorted(pr_refs(p["repo"], p.get("body"))):
            out[ref].append({"repo": p["repo"], "number": p["number"], "state": p["state"].upper(),
                             "title": p["title"], "author": p.get("author"), "url": p["url"], "draft": p.get("isDraft", False),
                             "nick_requested": any(r.get("login") == NICK for r in p.get("reviewRequests") or []),
                             "updated": p.get("updatedAt")})
    return out


def parse_issue(c):
    """An ISSUE_FIELDS GraphQL node as a flat dict. prs: the org PRs whose body has Refs to this issue."""
    repo = c["repository"]["name"]
    prs, seen = [], set()
    for ev in c["timelineItems"]["nodes"]:
        s = (ev or {}).get("source") or {}
        if not s.get("number") or s["repository"]["owner"]["login"] != ORG:
            continue
        key = (s["repository"]["name"], s["number"])
        if key in seen:
            continue
        seen.add(key)
        prs.append({"repo": key[0], "number": s["number"], "state": s["state"], "title": s["title"], "url": s["url"],
                    "author": (s.get("author") or {}).get("login"), "body": s.get("body"), "isDraft": s.get("isDraft", False), "updatedAt": s["updatedAt"],
                    "reviewRequests": [{"login": (r.get("requestedReviewer") or {}).get("login")}
                                       for r in s["reviewRequests"]["nodes"]]})
    return {"id": c["id"], "repo": repo, "number": c["number"], "url": c["url"], "state": c["state"],
            "title": c["title"], "updated": c["updatedAt"], "body": c.get("body") or "",
            "author": (c.get("author") or {}).get("login"), "badge": (c.get("status") or {}).get("name"),
            "type": (c.get("issueType") or {}).get("name"), "assignees": [a["login"] for a in c["assignees"]["nodes"]],
            "open_blockers": (c.get("issueDependenciesSummary") or {}).get("blockedBy") or 0,
            "open_blocking": (c.get("issueDependenciesSummary") or {}).get("blocking") or 0,
            "sub_issues": [(c.get("subIssuesSummary") or {}).get(k) or 0 for k in ("total", "completed")],
            "parent": (c["parent"]["repository"]["name"], c["parent"]["number"]) if c.get("parent") else None,
            "parent_open": (c.get("parent") or {}).get("state") == "OPEN",
            "prs": index_refs(prs).get((repo, c["number"]), [])}


# bump when summarize() changes, so cached facts are computed again
THREAD_VERSION = "3"


def thread_key(issue):
    """Changes whenever the issue or a referencing PR changes: a comment, review, push, edit or state change."""
    return "|".join([THREAD_VERSION, issue["updated"]]
                    + sorted("%s#%s@%s" % (p["repo"], p["number"], p["updated"]) for p in issue["prs"]))


def waiting_on_nick(cards, issues, blocking):
    """Open Review and Verification cards, most unblocked first, ties in (repo, number) order.

    cards, issues: snapshot() maps. blocking: {(repo, n): [(repo, n)]} open issues each card blocks.
    unblocks lists those, then the card's open parent, whose progress waits on it too.
    """
    out = []
    for k in sorted(cards):
        i = issues.get(k)
        if cards[k]["status"] not in ("Review", "Verification") or not i or i["state"] != "OPEN":
            continue
        unblocks = sorted(blocking.get(k, ())) + ([i["parent"]] if i.get("parent_open") else [])
        out.append({"issue": "%s#%s" % k, "url": i["url"], "status": cards[k]["status"],
                    "unblocks": ["%s#%s" % u for u in unblocks]})
    return sorted(out, key=lambda w: -len(w["unblocks"]))


def stage_metrics(lines):
    """lines: transitions.jsonl records. Returns seconds per stage and fix round trips per issue."""
    by_issue = defaultdict(list)
    for r in lines:
        by_issue[r["issue"]].append(r)
    per_stage = defaultdict(list)
    round_trips = {}
    for issue, rs in by_issue.items():
        rs.sort(key=lambda r: r["ts"])
        for a, b in zip(rs, rs[1:]):
            dt = (parse_ts(b["ts"]) - parse_ts(a["ts"])).total_seconds()
            per_stage[a["to"]].append(dt)
        round_trips[issue] = sum(1 for r in rs if r["from"] in ("Review", "Verification") and r["to"] == "In Progress")
    return {
        "stage_seconds_median": {s: sorted(v)[len(v) // 2] for s, v in per_stage.items()},
        "stage_samples": {s: len(v) for s, v in per_stage.items()},
        "fix_round_trips": round_trips,
    }


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# I/O.

def cmd_scope(days=45):
    """Non-archived, non-fork repos pushed in the last days, or with an open issue by Nick or the bot."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with_issues = {k[0] for k, i in snapshot()["issues"].items() if i["state"] == "OPEN" and i["author"] in TRUSTED}
    out = []
    for r in gh_json("repo", "list", ORG, "--limit", "200", "--no-archived", "--json", "name,pushedAt,isFork"):
        if r["isFork"]:
            continue
        reason = "pushed since %s" % since[:10] if r["pushedAt"] >= since else (
            "open trusted issue" if r["name"] in with_issues else None)
        if reason:
            out.append({"name": r["name"], "pushedAt": r["pushedAt"], "reason": reason})
    return sorted(out, key=lambda r: r["name"])


def badge_for(status):
    return BADGE.get(status)


def assignee_for(status, open_pr=False):
    """Who should be assigned: NICK, BOT or None. Returns "skip" for Done or a card not on the board."""
    if status in ("Spec", "Plan"):
        return NICK if open_pr else BOT
    return TURN.get(status, "skip")


def set_assignee(repo, number, current, want):
    """Assign want and unassign the other of NICK and BOT. Anyone else assigned is left alone."""
    path = "repos/%s/%s/issues/%s/assignees" % (ORG, repo, number)
    if want and want not in current:
        gh("api", "-X", "POST", path, "-f", "assignees[]=" + want)
    drop = [a for a in (NICK, BOT) if a != want and a in current]
    if drop:
        gh("api", "-X", "DELETE", path, *sum((["-f", "assignees[]=" + a] for a in drop), []))


def has_ready_pr(prs):
    """An open, ready PR with Nick's review pending. GitHub clears the request when he submits a review."""
    return any(p["state"] == "OPEN" and not p["draft"] and p.get("nick_requested") for p in prs)


def issue_type_for(body):
    """Issue type implied by an issue form's headings or a bot marker, or None."""
    body = body or ""
    return next((t for hint, t in TYPE_HINTS if hint in body), None)


CACHE = os.path.expanduser("~/.local/state/flowscripter/sweep-cache.json")
CACHE_TTL = timedelta(hours=24)
PR_SUMMARY = """number url state title body isDraft updatedAt author { login } repository { name owner { login } }
      reviewRequests(first: 3) { nodes { requestedReviewer { ... on User { login } } } }"""
XREF_PAGE = """pageInfo { hasPreviousPage startCursor } nodes { ... on CrossReferencedEvent {
    source { ... on PullRequest { %s } } } }"""
# One issue with everything the sweep needs except comment bodies. Referencing PRs come from the issue's
# cross-references: GitHub records one whenever a PR body mentions the issue, so no repo's PR list is read.
ISSUE_FIELDS = """id number url state title updatedAt body author { login } repository { name isArchived isFork }
  status { name } issueType { name } assignees(first: 10) { nodes { login } }
  issueDependenciesSummary { blockedBy blocking } subIssuesSummary { total completed }
  parent { number state repository { name } }
  timelineItems(itemTypes: [CROSS_REFERENCED_EVENT], last: 100) { %s }""" % (XREF_PAGE % PR_SUMMARY)
BOARD_QUERY = """query($cursor: String) { organization(login: "%s") { projectV2(number: %d) {
  items(first: 50, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { id
    status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
    content { ... on Issue { %s } } } } } } }""" % (ORG, PROJECT, ISSUE_FIELDS)
OPEN_ISSUES_QUERY = """query { %s }""" % " ".join(
    """%s: search(type: ISSUE, first: 100, query: "org:%s is:issue is:open author:%s") {
      nodes { ... on Issue { number repository { name isArchived isFork } } } }""" % (alias, ORG, login)
    for alias, login in (("nick", NICK), ("bot", BOT)))
META_QUERY = """query { organization(login: "%s") { planningStatuses(first: 20) { nodes { id name } }
  projectV2(number: %d) { field(name: "Status") { ... on ProjectV2SingleSelectField { id options { id name } } } } } }""" % (ORG, PROJECT)
OPEN_PRS_QUERY = """query { %s }""" % " ".join(
    """%s: search(type: ISSUE, first: 100, query: "org:%s is:pr is:open author:%s") { issueCount nodes { ... on PullRequest {
      number url title body isDraft headRefName mergeStateStatus reviewDecision updatedAt repository { name }
      autoMergeRequest { enabledAt } assignees(first: 5) { nodes { login } }
      reviewRequests(first: 3) { nodes { requestedReviewer { ... on User { login } } } }
      commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } } } }""" % (alias, ORG, login)
    for alias, login in (("bot", BOT), ("nick", NICK)))


def graphql(query, **variables):
    args = ["api", "graphql", "-f", "query=" + query]
    for k, v in variables.items():
        if v is not None:
            args += ["-f", "%s=%s" % (k, v)]
    return gh_json(*args)["data"]


def load_cache():
    try:
        with open(CACHE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_cache(cache):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f)
    os.replace(tmp, CACHE)


def fresh(entry, now=None):
    now = now or datetime.now(timezone.utc)
    return bool(entry) and parse_ts(entry.get("at", "1970-01-01T00:00:00Z")) > now - CACHE_TTL


def meta():
    """Status field id and option ids, and the org issue status ids, cached for CACHE_TTL."""
    cache = load_cache()
    if not fresh(cache.get("meta")):
        org = graphql(META_QUERY)["organization"]
        field = org["projectV2"]["field"]
        cache["meta"] = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "status_field_id": field["id"], "options": {o["name"]: o["id"] for o in field["options"]},
                         "statuses": {s["name"]: s["id"] for s in org["planningStatuses"]["nodes"]}}
        save_cache(cache)
    return cache["meta"]


_SNAPSHOT = None


def snapshot():
    """Every board card and every other open issue by Nick or the bot, read once per process.

    Returns {"cards": {(repo, n): {item_id, status}}, "issues": {(repo, n): parse_issue()}}.
    """
    global _SNAPSHOT
    if _SNAPSHOT is not None:
        return _SNAPSHOT
    cards, issues, cursor = {}, {}, None
    while True:
        items = graphql(BOARD_QUERY, cursor=cursor)["organization"]["projectV2"]["items"]
        for n in items["nodes"]:
            c = n.get("content") or {}
            if c.get("id"):
                i = parse_issue(complete_xrefs(c))
                cards[(i["repo"], i["number"])] = {"item_id": n["id"], "status": (n.get("status") or {}).get("name")}
                issues[(i["repo"], i["number"])] = i
        if not items["pageInfo"]["hasNextPage"]:
            break
        cursor = items["pageInfo"]["endCursor"]
    found = graphql(OPEN_ISSUES_QUERY)
    missing = sorted({(i["repository"]["name"], i["number"]) for alias in ("nick", "bot") for i in found[alias]["nodes"]
                      if i and not i["repository"]["isArchived"] and not i["repository"]["isFork"]} - set(issues))
    for k, i in fetch_issues(missing).items():
        issues[k] = i
    _SNAPSHOT = {"cards": cards, "issues": issues}
    return _SNAPSHOT


def complete_xrefs(c):
    """Page back through an issue's cross-references when it has more than one page of them."""
    page = c["timelineItems"]
    while page["pageInfo"]["hasPreviousPage"]:
        q = ('query($cursor: String) { node(id: "%s") { ... on Issue { timelineItems(itemTypes: [CROSS_REFERENCED_EVENT], '
             'last: 100, before: $cursor) { %s } } } }' % (c["id"], XREF_PAGE % PR_SUMMARY))
        page = graphql(q, cursor=page["pageInfo"]["startCursor"])["node"]["timelineItems"]
        c["timelineItems"]["nodes"] = page["nodes"] + c["timelineItems"]["nodes"]
    return c


def fetch_issues(keys, extra=""):
    """Several issues in one query, as {(repo, n): parse_issue()}. extra adds fields to each issue."""
    out = {}
    for start in range(0, len(keys), 20):
        chunk = keys[start:start + 20]
        q = "query { %s }" % " ".join(
            'i%d: repository(owner: "%s", name: "%s") { issue(number: %d) { %s %s } }' % (n, ORG, repo, num, ISSUE_FIELDS, extra)
            for n, (repo, num) in enumerate(chunk))
        data = graphql(q)
        for n, key in enumerate(chunk):
            c = (data.get("i%d" % n) or {}).get("issue")
            if c:
                out[key] = dict(parse_issue(complete_xrefs(c)), raw=c)
    return out


BLOCKING = "blocking(first: 50) { nodes { number state repository { name owner { login } } } }"


def fetch_blocking(keys):
    """{(repo, n): [(repo, n)]} of the open org issues each of keys blocks, 20 issues per query."""
    out = {}
    for start in range(0, len(keys), 20):
        chunk = keys[start:start + 20]
        q = "query { %s }" % " ".join('i%d: repository(owner: "%s", name: "%s") { issue(number: %d) { %s } }'
                                      % (n, ORG, repo, num, BLOCKING) for n, (repo, num) in enumerate(chunk))
        data = graphql(q)
        for n, key in enumerate(chunk):
            nodes = (((data.get("i%d" % n) or {}).get("issue") or {}).get("blocking") or {}).get("nodes") or []
            out[key] = [(b["repository"]["name"], b["number"]) for b in nodes
                        if b and b["state"] == "OPEN" and b["repository"]["owner"]["login"] == ORG]
    return out


def set_badge(issue_id, name, statuses):
    q = "mutation($i: ID!, $s: ID!) { setIssueStatus(input: {issueId: $i, statusId: $s}) { clientMutationId } }"
    gh("api", "graphql", "-f", "query=" + q, "-f", "i=" + issue_id, "-f", "s=" + statuses[name])


def open_cards():
    s = snapshot()
    return [(s["cards"][k], i) for k, i in s["issues"].items() if k in s["cards"] and i["state"] == "OPEN"]


def cmd_badges(apply=False):
    statuses = meta()["statuses"] if apply else None
    out = []
    for card, i in open_cards():
        want = badge_for(card["status"])
        if not want or i["badge"] == want:
            continue
        if apply:
            set_badge(i["id"], want, statuses)
        out.append({"issue": "%s#%s" % (i["repo"], i["number"]), "card": card["status"], "from": i["badge"], "to": want})
    return {"applied": apply, "changes": out}


def cmd_types(apply=False):
    out = []
    for card, i in open_cards():
        want = issue_type_for(i["body"])
        if i["type"] or not want:
            continue
        if apply:
            gh("api", "-X", "PATCH", "repos/%s/%s/issues/%s" % (ORG, i["repo"], i["number"]), "-f", "type=" + want)
        out.append({"issue": "%s#%s" % (i["repo"], i["number"]), "to": want})
    return {"applied": apply, "changes": out}


def cmd_assignees(apply=False):
    out = []
    for card, i in open_cards():
        want = assignee_for(card["status"], has_ready_pr(i["prs"]))
        if want == "skip":
            continue
        ours = [a for a in i["assignees"] if a in (NICK, BOT)]
        if ours == ([want] if want else []):
            continue
        if apply:
            set_assignee(i["repo"], i["number"], i["assignees"], want)
        out.append({"issue": "%s#%s" % (i["repo"], i["number"]), "card": card["status"], "from": ours, "to": want})
    return {"applied": apply, "changes": out}


def cmd_reconcile(apply=False):
    return {"badges": cmd_badges(apply), "types": cmd_types(apply), "assignees": cmd_assignees(apply)}


PROJECT_ITEMS = """projectItems(first: 10) { nodes { id project { number }
  status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } } } }"""


def cmd_move(repo, number, to, by="sweep", reason=""):
    m = meta()
    to = next((name for name in m["options"] if name.casefold() == to.casefold()), None) or \
        sys.exit("no Status option %r; options: %s" % (to, ", ".join(m["options"])))
    issue = fetch_issues([(repo, int(number))], PROJECT_ITEMS).get((repo, int(number))) or \
        sys.exit("no issue %s#%s" % (repo, number))
    if to in ("Review", "Verification") and issue["state"] == "OPEN":
        why = for_nick_missing(issue["author"], issue_comments(repo, number))
        if why:
            sys.exit("not moving %s#%s to %s: %s. Post a comment ending with the %s line from rules.md first."
                     % (repo, number, to, why, FOR_NICK))
    item = next((n for n in issue["raw"]["projectItems"]["nodes"] if n["project"]["number"] == PROJECT), None)
    if item is None:
        q = "mutation($p: ID!, $c: ID!) { addProjectV2ItemById(input: {projectId: $p, contentId: $c}) { item { id } } }"
        item_id = gh_json("api", "graphql", "-f", "query=" + q, "-f", "p=" + PROJECT_ID, "-f", "c=" + issue["id"])[
            "data"]["addProjectV2ItemById"]["item"]["id"]
    else:
        item_id = item["id"]
    q = ("mutation($p: ID!, $i: ID!, $f: ID!, $o: String!) { updateProjectV2ItemFieldValue(input: {projectId: $p, "
         "itemId: $i, fieldId: $f, value: {singleSelectOptionId: $o}}) { clientMutationId } }")
    gh("api", "graphql", "-f", "query=" + q, "-f", "p=" + PROJECT_ID, "-f", "i=" + item_id,
       "-f", "f=" + m["status_field_id"], "-f", "o=" + m["options"][to])
    want, turn = badge_for(to), None
    if issue["state"] == "OPEN":
        if want and issue["badge"] != want:
            set_badge(issue["id"], want, m["statuses"])
        turn = assignee_for(to, has_ready_pr(issue["prs"]))
        if turn != "skip":
            set_assignee(repo, number, issue["assignees"], turn)
    rec = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "issue": "%s#%s" % (repo, number),
           "from": ((item or {}).get("status") or {}).get("name"), "to": to, "by": by, "reason": reason}
    os.makedirs(os.path.dirname(METRICS), exist_ok=True)
    with open(METRICS, "a") as f:
        f.write(json.dumps(rec) + "\n")
    return dict(rec, badge=want, assignee=turn)


def cmd_board():
    m, s = meta(), snapshot()
    cards = [{"item_id": c["item_id"], "repo": k[0], "number": k[1], "url": s["issues"][k]["url"], "status": c["status"]}
             for k, c in sorted(s["cards"].items())]
    return {"project_id": PROJECT_ID, "status_field_id": m["status_field_id"], "options": m["options"], "cards": cards}


def cmd_prs():
    """Open PRs by the bot and by Nick across the org, with what the sweep checks on each."""
    data = graphql(OPEN_PRS_QUERY)
    out, truncated = [], []
    for alias, login in (("bot", BOT), ("nick", NICK)):
        if data[alias]["issueCount"] > len(data[alias]["nodes"]):
            truncated.append(login)
        for p in data[alias]["nodes"]:
            repo = p["repository"]["name"]
            rollup = ((p["commits"]["nodes"] or [{}])[0].get("commit") or {}).get("statusCheckRollup") or {}
            out.append({"repo": repo, "number": p["number"], "url": p["url"], "title": p["title"], "author": login,
                        "draft": p["isDraft"], "branch": p["headRefName"], "merge_state": p["mergeStateStatus"],
                        "review_decision": p["reviewDecision"], "checks": rollup.get("state"),
                        "auto_merge": p["autoMergeRequest"] is not None, "updated": p["updatedAt"],
                        "assignees": [a["login"] for a in p["assignees"]["nodes"]],
                        "nick_requested": any((r.get("requestedReviewer") or {}).get("login") == NICK
                                              for r in p["reviewRequests"]["nodes"]),
                        "refs": ["%s#%s" % r for r in sorted(pr_refs(repo, p.get("body")))]})
    return {"prs": sorted(out, key=lambda p: (p["repo"], p["number"])), "truncated": truncated}


def issue_comments(repo, number):
    base = "repos/%s/%s/issues/%s/comments?per_page=100" % (ORG, repo, number)
    return [{"author": c["user"]["login"], "at": c["created_at"], "body": c["body"], "url": c["html_url"], "kind": "comment"}
            for c in gh_pages(base)]


def pr_activity(repo, number):
    out = issue_comments(repo, number)
    for r in gh_pages("repos/%s/%s/pulls/%s/reviews?per_page=100" % (ORG, repo, number)):
        if r.get("submitted_at"):
            out.append({"author": r["user"]["login"], "at": r["submitted_at"], "body": r.get("body") or "",
                        "url": r["html_url"], "kind": "review", "state": r["state"]})
    for c in gh_pages("repos/%s/%s/pulls/%s/comments?per_page=100" % (ORG, repo, number)):
        out.append({"author": c["user"]["login"], "at": c["created_at"], "body": c["body"], "url": c["html_url"],
                    "kind": "inline", "path": c.get("path"), "line": c.get("line"), "reply_to": c.get("in_reply_to_id")})
    return out


def cmd_thread(repo, number, issue=None):
    """issue: a parse_issue() record with its referencing PRs, or None to read it."""
    if issue is None:
        issue = fetch_issues([(repo, int(number))]).get((repo, int(number)))
        if issue is None:
            sys.exit("no issue %s#%s" % (repo, number))
    out = {"repo": repo, "number": int(number), "title": issue["title"], "author": issue["author"],
           "state": issue["state"], "url": issue["url"], "body": issue["body"]}
    on_issue = issue_comments(repo, number)
    everything = list(on_issue)
    prs = [redact_title(dict(p)) for p in issue["prs"]]
    for p in prs:
        activity = pr_activity(p["repo"], p["number"])
        everything += activity
        p["activity"] = [redact(c) for c in activity]
    facts = summarize(everything)
    if out["author"] not in TRUSTED:
        out = dict(redact_title(out), body=None)
    return {"issue": out, "comments": [redact(c) for c in on_issue], "prs": prs, "facts": facts}


def cached_thread(issue, cache, stats):
    """cmd_thread for issue, reused from cache while thread_key(issue) is unchanged and the entry is fresh."""
    name, key = "%s#%s" % (issue["repo"], issue["number"]), thread_key(issue)
    entry = cache.setdefault("threads", {}).get(name)
    if entry and entry.get("key") == key and fresh(entry) and "last_nick_excerpt" in entry["thread"]["facts"]:
        stats["cached"] += 1
        return entry["thread"]
    t = cmd_thread(issue["repo"], issue["number"], issue)
    cache["threads"][name] = {"key": key, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "thread": t}
    stats["read"] += 1
    return t


def verifying_subissues(s):
    """{(repo, n): count of its open sub-issues whose card is in Verification} from a snapshot()."""
    out = defaultdict(int)
    for k, i in s["issues"].items():
        if i.get("parent") and i["state"] == "OPEN" and (s["cards"].get(k) or {}).get("status") == "Verification":
            out[i["parent"]] += 1
    return out


def cmd_transitions():
    m, s, cache = meta(), snapshot(), load_cache()
    stats = {"cached": 0, "read": 0}
    moves, keep, moved = [], set(), {}
    verifying = verifying_subissues(s)
    for k, issue in sorted(s["issues"].items()):
        card = s["cards"].get(k)
        if card and card["status"] == "Done":
            continue
        if not card and (issue["state"] != "OPEN" or issue["author"] not in TRUSTED):
            continue
        keep.add("%s#%s" % k)
        t = cached_thread(issue, cache, stats)
        mv = transition(card, dict(t["issue"], open_blockers=issue["open_blockers"], sub_issues=issue["sub_issues"],
                                   sub_issues_verifying=verifying.get(k, 0), updated=issue["updated"]),
                        t["facts"], t["prs"])
        if mv:
            if mv["to"]:
                mv["option_id"] = m["options"].get(mv["to"])
                moved[k] = mv
            moves.append(dict(mv, issue="%s#%s" % k, url=issue["url"], **{"from": card["status"] if card else None},
                              item_id=card["item_id"] if card else None,
                              untrusted_authors=t["facts"]["untrusted_authors"],
                              **({"last_nick_url": t["facts"]["last_nick_url"],
                                  "last_nick_excerpt": t["facts"].get("last_nick_excerpt")}
                                 if t["facts"]["nick_last_word"] else {})))
    cache["threads"] = {n: e for n, e in cache.get("threads", {}).items() if n in keep}
    save_cache(cache)
    after = {**s["cards"], **{k: {"status": mv["to"]} for k, mv in moved.items()}}
    blockers = sorted(k for k, c in after.items() if c["status"] in ("Review", "Verification")
                      and s["issues"][k]["state"] == "OPEN" and s["issues"][k]["open_blocking"])
    return {"options": m["options"], "status_field_id": m["status_field_id"], "moves": moves, "threads": stats,
            "waiting_on_nick": waiting_on_nick(after, s["issues"], fetch_blocking(blockers)),
            "security": security_status()}


def security_status():
    """`security-audit.py status`: `record <repo>...`, `runner-down <why>`, `scanning <repo>` or `none: <why>`."""
    r = subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "security-audit.py"), "status"],
                       capture_output=True, text=True, timeout=120)
    out = (r.stdout.strip().splitlines() or [""])[0]
    return out if r.returncode == 0 and out else "none: security-audit.py status failed: " + (r.stderr.strip().splitlines() or ["?"])[-1]


def cmd_release(repo):
    out = {"repo": repo}
    try:
        out["latest_tag"] = gh_json("api", "repos/%s/%s/releases/latest" % (ORG, repo))["tag_name"]
    except RuntimeError:
        out["latest_tag"] = None
    try:
        pkg = json.loads(base64.b64decode(gh_json("api", "repos/%s/%s/contents/package.json" % (ORG, repo))["content"]))
        out["package"], out["version_on_main"] = pkg.get("name"), pkg.get("version")
        if pkg.get("name") and not pkg.get("private"):
            url = "https://registry.npmjs.org/-/package/%s/dist-tags" % pkg["name"].replace("/", "%2F")
            with urllib.request.urlopen(url, timeout=15) as r:
                out["npm_latest"] = json.load(r).get("latest")
    except (RuntimeError, OSError, ValueError, KeyError):
        pass
    return out


def cmd_metrics(path=METRICS):
    if not os.path.exists(path):
        return {"error": "no metrics file at %s" % path}
    with open(path) as f:
        return stage_metrics([json.loads(line) for line in f if line.strip()])


def rate_limited(e):
    """The error to print instead of a partial result. /rate_limit itself doesn't count against the limits."""
    out = {"error": "rate_limited", "message": str(e)}
    try:
        r = gh_json("api", "rate_limit")["resources"]
        for name in ("graphql", "core"):
            out[name] = {"remaining": r[name]["remaining"],
                         "reset": datetime.fromtimestamp(r[name]["reset"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if r["graphql"]["remaining"] > 100:
            out["note"] = "hourly budget left, so this is GitHub's per-minute limit: retry in a few minutes"
    except RuntimeError:
        pass
    return out


def main(argv):
    try:
        return run(argv)
    except RateLimited as e:
        print(json.dumps(rate_limited(e), indent=2))
        return 3


def run(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "scope":
        res = cmd_scope(int(args[1]) if args[:1] == ["--days"] else 45)
    elif cmd == "board":
        res = cmd_board()
    elif cmd == "thread" and len(args) == 2:
        res = cmd_thread(*args)
    elif cmd == "transitions":
        res = cmd_transitions()
    elif cmd == "move" and len(args) in (3, 5, 7):
        opts = dict(zip(args[3::2], args[4::2]))
        if set(opts) - {"--by", "--reason"}:
            print(__doc__)
            return 2
        res = cmd_move(*args[:3], by=opts.get("--by", "sweep"), reason=opts.get("--reason", ""))
    elif cmd == "badges" and args in ([], ["--apply"]):
        res = cmd_badges(bool(args))
    elif cmd == "types" and args in ([], ["--apply"]):
        res = cmd_types(bool(args))
    elif cmd == "assignees" and args in ([], ["--apply"]):
        res = cmd_assignees(bool(args))
    elif cmd == "reconcile" and args in ([], ["--apply"]):
        res = cmd_reconcile(bool(args))
    elif cmd == "prs":
        res = cmd_prs()
    elif cmd == "release" and len(args) == 1:
        res = cmd_release(args[0])
    elif cmd == "metrics":
        res = cmd_metrics(*args[:1])
    else:
        print(__doc__)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
