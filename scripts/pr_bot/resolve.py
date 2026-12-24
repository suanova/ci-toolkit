"""Resolve a GitHub event payload to a pull request number."""

from __future__ import annotations


def event_sha(event_name: str, event: dict) -> str:
    if event_name == "workflow_run":
        return str((event.get("workflow_run") or {}).get("head_sha") or "")
    if event_name == "check_run":
        run = event.get("check_run") or {}
        suite = run.get("check_suite") or {}
        return str(run.get("head_sha") or suite.get("head_sha") or "")
    if event_name == "status":
        return str(event.get("sha") or "")
    return ""


def resolve_pr_number(api, event_name: str, event: dict, repo: str) -> int:
    if event_name in ("pull_request_review", "pull_request_review_comment"):
        pr = event.get("pull_request") or {}
        head_repo = (pr.get("head") or {}).get("repo") or {}
        if (head_repo.get("full_name") or "") != repo:
            return 0
        return int(pr.get("number") or 0)
    if event_name == "pull_request_target":
        pr = event.get("pull_request") or {}
        return int(pr.get("number") or 0)
    if event_name == "issue_comment":
        issue = event.get("issue") or {}
        if issue.get("pull_request") is None:
            return 0
        return int(issue.get("number") or 0)
    sha = event_sha(event_name, event)
    if not sha:
        return 0
    pulls = api.get_commit_pulls(sha) or []
    open_pulls = [p for p in pulls if p.get("state") == "open"]
    if open_pulls:
        return int(open_pulls[0].get("number") or 0)
    # listPullRequestsAssociatedWithCommit can come back empty for PR head
    # commits (and fork PRs); fall back to matching head.sha across open PRs.
    list_open = getattr(api, "list_open_pulls", None)
    if list_open:
        for pr in list_open():
            head = pr.get("head") or {}
            if (head.get("sha") or "").lower() == sha.lower():
                return int(pr.get("number") or 0)
    return 0
