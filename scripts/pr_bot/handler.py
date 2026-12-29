"""Command execution, PR sync helpers and notification helpers."""

from __future__ import annotations

import re

from repo_agent.github_api import GitHubError

from .approvals import (
    DEFAULT_BOT_LOGIN,
    compute_approvals,
    is_bot,
    marker_comment_body,
    marker_tree_sha,
    marker_value,
)
from .commands import parse_commands
from .github_api import TruncatedPullFilesError
from .owners import OwnersParseError, owners_for_files, union_owners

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

_WIP_RE = re.compile(r"(?i)^\s*(?:\[wip\]|wip(?:\W|$))")


def label_names(pr: dict) -> set[str]:
    return {
        label.get("name").lower()
        for label in (pr.get("labels") or [])
        if label.get("name")
    }


def _ensure_label(api, name: str) -> None:
    api.ensure_label(name, DEFAULT_LABEL_COLORS.get(name, "ededed"))


def post_once(
    api,
    number: int,
    prefix: str,
    body: str,
    trusted_bot_login: str = DEFAULT_BOT_LOGIN,
) -> bool:
    trusted = trusted_bot_login.lower()
    for comment in api.list_issue_comments_all(number):
        user = comment.get("user") or {}
        if not is_bot(user) or (user.get("login") or "").lower() != trusted:
            continue
        if (comment.get("body") or "").startswith(prefix):
            return False
    api.post_comment(number, body)
    return True


def _commit_tree_sha(api, ref: str) -> str:
    sha = (
        ((api.get_commit(ref) or {}).get("commit") or {})
        .get("tree", {})
        .get("sha")
    )
    return (sha or "").lower()


def _head_tree_sha(api, pr: dict) -> str:
    return _commit_tree_sha(api, pr["head"]["sha"])


def _clear_lgtm_markers(api, number: int, trusted_bot_login: str) -> None:
    trusted = trusted_bot_login.lower()
    failed = False
    for comment in api.list_issue_comments_all(number):
        user = comment.get("user") or {}
        if not is_bot(user) or (user.get("login") or "").lower() != trusted:
            continue
        if marker_value(comment.get("body") or "") is None:
            continue
        comment_id = int(comment.get("id") or 0)
        if not comment_id:
            continue
        try:
            api.delete_comment(comment_id)
        except GitHubError:
            failed = True
    if failed:
        # Deleting the marker failed; post the legacy cleared sentinel so the
        # stale marker cannot be reused, and never abort the caller.
        api.post_comment(number, "<!-- lgtm-tree-sha:cleared -->")


def _changed_files_owners(api, pr: dict):
    files = api.list_pull_files_all(pr["number"])
    # A rename touches both paths; keep them as separate keys so approval is
    # required from the owners of each (AND, not union/OR).
    paths = sorted(
        {
            path
            for f in files
            for path in (f.get("filename"), f.get("previous_filename"))
            if path
        }
    )
    base_ref = (pr.get("base") or {}).get("ref") or "main"
    owners_by_file = owners_for_files(api, base_ref, paths)
    return paths, owners_by_file, union_owners(owners_by_file)


def approval_coverage_ok(api, pr: dict) -> bool:
    _, owners_by_file, _ = _changed_files_owners(api, pr)
    number = pr["number"]
    author = ((pr.get("user") or {}).get("login") or "").lower()
    result = compute_approvals(
        {path: owners.approvers for path, owners in owners_by_file.items()},
        api.list_issue_comments_all(number),
        api.list_review_comments_all(number),
        api.list_reviews_all(number),
        author,
    )
    return result.approved


def _apply_users(api, call, number: int, users: list[str]):
    """Apply a batched user API call, falling back per user on 422.

    Returns (failed_users, error). GitHub rejects the whole request when any
    login is invalid, so retry individually to keep the valid ones and report
    only the failures in a single comment.
    """
    try:
        call(number, users)
        return [], None
    except GitHubError as exc:
        if len(users) == 1:
            return users, exc
        failed = []
        for user in users:
            try:
                call(number, [user])
            except GitHubError:
                failed.append(user)
        return failed, exc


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
    commit_id = (comment.get("commit_id") or "").strip()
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

    owner_cmds = {"lgtm", "lgtm-cancel", "approve", "approve-cancel"}
    needs_owners = any(cmd.name in owner_cmds for cmd in commands)
    pr = api.get_pull(number)
    if pr.get("state") != "open":
        return
    actor = (user.get("login") or "").lower()
    author = ((pr.get("user") or {}).get("login") or "").lower()
    labels = label_names(pr)
    owners_by_file = {}
    all_owners = None
    owners_error = None
    if needs_owners:
        try:
            _, owners_by_file, all_owners = _changed_files_owners(api, pr)
        except (OwnersParseError, TruncatedPullFilesError, GitHubError) as exc:
            owners_error = exc
            if APPROVED_LABEL in labels:
                api.remove_label(number, APPROVED_LABEL)
                labels.discard(APPROVED_LABEL)
    need_recompute = False
    cc_users: list[str] = []
    assign_users: list[str] = []

    for cmd in commands:
        if cmd.name == "lgtm":
            if owners_error is not None:
                api.post_comment(number, f"@{actor} could not load OWNERS: {owners_error}")
                continue
            if actor == author:
                api.post_comment(number, "you cannot LGTM your own PR.")
            elif actor not in all_owners.lgtm_capable:
                api.post_comment(
                    number,
                    f"@{actor} is not a reviewer or approver in OWNERS for the changed files.",
                )
            else:
                tree_sha = _head_tree_sha(api, pr)
                if not tree_sha:
                    api.post_comment(number, f"@{actor} could not read the PR head tree SHA; `lgtm` not added.")
                    continue
                if commit_id and _commit_tree_sha(api, commit_id) != tree_sha:
                    api.post_comment(
                        number,
                        f"@{actor} this review was submitted for an older commit; please `/lgtm` on the current head.",
                    )
                    continue
                _ensure_label(api, LGTM_LABEL)
                api.add_labels(number, [LGTM_LABEL])
                try:
                    api.add_assignees(number, [actor])
                except GitHubError:
                    pass
                api.post_comment(number, marker_comment_body(tree_sha))
                labels.add(LGTM_LABEL)
        elif cmd.name == "lgtm-cancel":
            if owners_error is not None:
                api.post_comment(number, f"@{actor} could not load OWNERS: {owners_error}")
                continue
            if actor == author or actor in all_owners.lgtm_capable:
                api.remove_label(number, LGTM_LABEL)
                labels.discard(LGTM_LABEL)
                # Delete the tree marker so a manual UI re-add on the same
                # commit cannot reuse the stale marker.
                _clear_lgtm_markers(api, number, trusted_bot_login)
        elif cmd.name in ("approve", "approve-cancel"):
            if owners_error is not None:
                api.post_comment(number, f"@{actor} could not load OWNERS: {owners_error}")
                continue
            need_recompute = True
        elif cmd.name == "hold":
            _ensure_label(api, HOLD_LABEL)
            api.add_labels(number, [HOLD_LABEL])
            labels.add(HOLD_LABEL)
        elif cmd.name == "unhold":
            api.remove_label(number, HOLD_LABEL)
            labels.discard(HOLD_LABEL)
        elif cmd.name == "cc" and cmd.arg:
            if cmd.arg not in cc_users:
                cc_users.append(cmd.arg)
        elif cmd.name == "assign" and cmd.arg:
            if cmd.arg not in assign_users:
                assign_users.append(cmd.arg)

    if cc_users:
        failed, error = _apply_users(api, api.request_reviewers, number, cc_users)
        if failed:
            api.post_comment(
                number,
                f"@{actor} could not request review from {', '.join(failed)}: {error}",
            )
    if assign_users:
        failed, error = _apply_users(api, api.add_assignees, number, assign_users)
        if failed:
            api.post_comment(
                number, f"@{actor} could not assign {', '.join(failed)}: {error}"
            )

    if need_recompute:
        pr = api.get_pull(number)
        recompute_approved(api, pr, owners_by_file)


def handle_sync(
    api,
    number: int,
    event_name: str,
    action: str,
    trusted_bot_login: str = DEFAULT_BOT_LOGIN,
    event: dict | None = None,
) -> None:
    pr = api.get_pull(number)
    if pr.get("state") != "open":
        return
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
        _validate_lgtm(api, pr, number, labels, trusted_bot_login, action)

    # Review bodies and inline review comments can carry commands too; a
    # dismissed review must not re-run the commands in its body.
    if event is not None and (
        (event_name == "pull_request_review" and action == "submitted")
        or event_name == "pull_request_review_comment"
    ):
        source = (event.get("review") if event_name == "pull_request_review" else event.get("comment")) or {}
        body = source.get("body") or ""
        if body:
            handle_comment(
                api,
                {
                    "issue": {"number": number, "pull_request": {}},
                    "comment": {
                        "user": source.get("user") or {},
                        "body": body,
                        "commit_id": source.get("commit_id") or "",
                    },
                },
                trusted_bot_login,
            )

    try:
        _, owners_by_file, _ = _changed_files_owners(api, pr)
    except (OwnersParseError, TruncatedPullFilesError, GitHubError):
        if APPROVED_LABEL in labels:
            api.remove_label(number, APPROVED_LABEL)
            labels.discard(APPROVED_LABEL)
        return
    recompute_approved(api, pr, owners_by_file)


def _validate_lgtm(
    api,
    pr: dict,
    number: int,
    labels: set[str],
    trusted_bot_login: str,
    action: str = "",
) -> None:
    """Fail closed when lgtm has no trusted marker or the content changed."""
    comments = api.list_issue_comments_all(number)
    marker = marker_tree_sha(comments, trusted_bot_login)
    tree_sha = _head_tree_sha(api, pr)
    if not tree_sha:
        api.remove_label(number, LGTM_LABEL)
        labels.discard(LGTM_LABEL)
        post_once(
            api,
            number,
            "PR bot: could not verify lgtm tree",
            "PR bot: could not verify the LGTM tree hash; removed `lgtm`, please `/lgtm` again.",
            trusted_bot_login,
        )
        return
    if marker is None:
        api.remove_label(number, LGTM_LABEL)
        labels.discard(LGTM_LABEL)
        _clear_lgtm_markers(api, number, trusted_bot_login)
        post_once(
            api,
            number,
            "LGTM label is invalid",
            "LGTM label is invalid (missing trusted tree marker) and has been removed. Please /lgtm again.",
            trusted_bot_login,
        )
    elif marker != tree_sha:
        api.remove_label(number, LGTM_LABEL)
        labels.discard(LGTM_LABEL)
        _clear_lgtm_markers(api, number, trusted_bot_login)
        api.post_comment(number, "New changes are detected. LGTM label has been removed.")
        author = ((pr.get("user") or {}).get("login") or "").lower()
        assignees = [
            a.get("login")
            for a in (pr.get("assignees") or [])
            if a.get("login")
            and not is_bot(a)
            and (a.get("login") or "").lower() != author
        ]
        if assignees:
            try:
                api.request_reviewers(number, assignees)
            except GitHubError:
                pass
