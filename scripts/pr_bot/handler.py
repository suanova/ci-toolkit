"""Command execution, PR sync helpers and notification helpers."""

from __future__ import annotations

import re

from .approvals import (
    DEFAULT_BOT_LOGIN,
    compute_approvals,
    is_bot,
    marker_tree_sha,
)
from .commands import parse_commands
from .owners import owners_for_files, union_owners

LGTM_LABEL = "lgtm"
APPROVED_LABEL = "approved"
HOLD_LABEL = "do-not-merge/hold"
WIP_LABEL = "do-not-merge/work-in-progress"

DEFAULT_LABEL_COLORS = {
    LGTM_LABEL: "0e8a16",
    APPROVED_LABEL: "0e8a16",
    HOLD_LABEL: "b60205",
    WIP_LABEL: "b60205",
}

_WIP_RE = re.compile(r"(?i)(?:^|\W)WIP(?:\W|$)|\[WIP\]")


def label_names(pr: dict) -> set[str]:
    return {label.get("name") for label in (pr.get("labels") or []) if label.get("name")}


def _ensure_label(api, name: str) -> None:
    api.ensure_label(name, DEFAULT_LABEL_COLORS.get(name, "ededed"))


def post_once(api, number: int, prefix: str, body: str) -> bool:
    for comment in api.list_issue_comments_all(number):
        if (comment.get("body") or "").startswith(prefix):
            return False
    api.post_comment(number, body)
    return True


def _changed_files_owners(api, pr: dict):
    files = api.list_pull_files_all(pr["number"])
    paths = [f.get("filename") for f in files if f.get("filename")]
    base_ref = (pr.get("base") or {}).get("ref") or "main"
    owners_by_file = owners_for_files(api, base_ref, paths)
    return paths, owners_by_file, union_owners(owners_by_file)


def recompute_approved(api, pr: dict, owners_by_file) -> bool:
    number = pr["number"]
    issue_comments = api.list_issue_comments_all(number)
    review_comments = api.list_review_comments_all(number)
    reviews = api.list_reviews_all(number)
    author = ((pr.get("user") or {}).get("login") or "").lower()
    result = compute_approvals(
        {path: owners.approvers for path, owners in owners_by_file.items()},
        issue_comments,
        review_comments,
        reviews,
        author,
    )
    labels = label_names(pr)
    if result.approved and APPROVED_LABEL not in labels:
        _ensure_label(api, APPROVED_LABEL)
        api.add_labels(number, [APPROVED_LABEL])
    elif not result.approved and APPROVED_LABEL in labels:
        api.remove_label(number, APPROVED_LABEL)
    return result.approved


def handle_comment(api, event: dict, trusted_bot_login: str = DEFAULT_BOT_LOGIN) -> None:
    comment = event.get("comment") or {}
    user = comment.get("user") or {}
    if is_bot(user):
        return
    issue = event.get("issue") or {}
    if issue.get("pull_request") is None:
        return
    number = int(issue.get("number") or 0)
    if not number:
        return
    commands = parse_commands(comment.get("body") or "")
    if not commands:
        return

    pr = api.get_pull(number)
    actor = (user.get("login") or "").lower()
    author = ((pr.get("user") or {}).get("login") or "").lower()
    _, owners_by_file, all_owners = _changed_files_owners(api, pr)
    labels = label_names(pr)
    need_recompute = False

    for cmd in commands:
        if cmd.name == "lgtm":
            if actor == author:
                api.post_comment(number, "you cannot LGTM your own PR.")
            elif actor not in all_owners.lgtm_capable:
                api.post_comment(
                    number,
                    f"@{actor} is not a reviewer or approver in OWNERS for the changed files.",
                )
            else:
                _ensure_label(api, LGTM_LABEL)
                api.add_labels(number, [LGTM_LABEL])
                api.add_assignees(number, [actor])
                tree_sha = (
                    ((api.get_commit(pr["head"]["sha"]) or {}).get("commit") or {})
                    .get("tree", {})
                    .get("sha")
                )
                if tree_sha:
                    api.post_comment(number, f"<!-- lgtm-tree-sha:{tree_sha.lower()} -->")
                labels.add(LGTM_LABEL)
        elif cmd.name == "lgtm-cancel":
            if actor == author or actor in all_owners.lgtm_capable:
                api.remove_label(number, LGTM_LABEL)
                labels.discard(LGTM_LABEL)
                # Clear the tree marker so a manual UI re-add on the same
                # commit cannot reuse the stale marker.
                api.post_comment(number, "<!-- lgtm-tree-sha:cleared -->")
        elif cmd.name in ("approve", "approve-cancel"):
            need_recompute = True
        elif cmd.name == "hold":
            _ensure_label(api, HOLD_LABEL)
            api.add_labels(number, [HOLD_LABEL])
            labels.add(HOLD_LABEL)
        elif cmd.name == "unhold":
            api.remove_label(number, HOLD_LABEL)
            labels.discard(HOLD_LABEL)
        elif cmd.name == "cc" and cmd.arg:
            api.request_reviewers(number, [cmd.arg])
        elif cmd.name == "assign" and cmd.arg:
            api.add_assignees(number, [cmd.arg])

    if need_recompute:
        pr = api.get_pull(number)
        recompute_approved(api, pr, owners_by_file)


def handle_sync(
    api,
    number: int,
    event_name: str,
    action: str,
    trusted_bot_login: str = DEFAULT_BOT_LOGIN,
) -> None:
    pr = api.get_pull(number)
    labels = label_names(pr)
    title = pr.get("title") or ""
    if _WIP_RE.search(title):
        if WIP_LABEL not in labels:
            _ensure_label(api, WIP_LABEL)
            api.add_labels(number, [WIP_LABEL])
            labels.add(WIP_LABEL)
    elif WIP_LABEL in labels:
        api.remove_label(number, WIP_LABEL)
        labels.discard(WIP_LABEL)

    if LGTM_LABEL in labels:
        _validate_lgtm(api, pr, number, labels, trusted_bot_login)

    _, owners_by_file, _ = _changed_files_owners(api, pr)
    recompute_approved(api, pr, owners_by_file)


def _validate_lgtm(
    api,
    pr: dict,
    number: int,
    labels: set[str],
    trusted_bot_login: str,
) -> None:
    """Fail closed when lgtm has no trusted marker or the content changed."""
    comments = api.list_issue_comments_all(number)
    marker = marker_tree_sha(comments, trusted_bot_login)
    tree_sha = (
        ((api.get_commit(pr["head"]["sha"]) or {}).get("commit") or {})
        .get("tree", {})
        .get("sha")
    )
    if marker is None:
        api.remove_label(number, LGTM_LABEL)
        labels.discard(LGTM_LABEL)
        post_once(
            api,
            number,
            "LGTM label is invalid",
            "LGTM label is invalid (missing trusted tree marker) and has been removed. Please /lgtm again.",
        )
    elif marker != (tree_sha or "").lower():
        api.remove_label(number, LGTM_LABEL)
        labels.discard(LGTM_LABEL)
        api.post_comment(number, "<!-- lgtm-tree-sha:cleared -->")
        api.post_comment(number, "New changes are detected. LGTM label has been removed.")
        assignees = [
            a.get("login")
            for a in (pr.get("assignees") or [])
            if a.get("login") and not is_bot(a)
        ]
        if assignees:
            api.request_reviewers(number, assignees)
