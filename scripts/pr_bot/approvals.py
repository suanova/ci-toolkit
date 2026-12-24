"""Stateless approval / lgtm-marker computation."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from .commands import parse_commands

LGTM_MARKER_RE = re.compile(
    r"<!--\s*lgtm-tree-sha:\s*([0-9a-fA-F]{40,64}|cleared)\s*-->"
)
DEFAULT_BOT_LOGIN = "github-actions[bot]"


def is_bot(user: dict | None) -> bool:
    if not user:
        return False
    login = (user.get("login") or "").lower()
    return user.get("type") == "Bot" or login.endswith("[bot]")


def marker_tree_sha(
    comments: list[dict], trusted_login: str = DEFAULT_BOT_LOGIN
) -> str | None:
    trusted = trusted_login.lower()
    found: list[tuple[str, int, str]] = []
    for comment in comments:
        user = comment.get("user") or {}
        if not is_bot(user):
            continue
        if (user.get("login") or "").lower() != trusted:
            continue
        body = (comment.get("body") or "").strip()
        # Only accept a standalone marker comment, so another report posted by
        # the shared github-actions identity cannot be mistaken for a marker.
        match = LGTM_MARKER_RE.fullmatch(body)
        if match:
            found.append(
                (
                    str(comment.get("created_at") or ""),
                    int(comment.get("id") or 0),
                    match.group(1).lower(),
                )
            )
    if not found:
        return None
    found.sort(key=lambda item: (item[0], item[1]))
    latest = found[-1][2]
    return None if latest == "cleared" else latest


@dataclass
class ApprovalResult:
    approved: bool
    state: dict[str, str] = field(default_factory=dict)
    approving_users: set[str] = field(default_factory=set)


def _event_key(item: dict, kind_order: int):
    stamp = item.get("created_at") or item.get("submitted_at") or ""
    return (str(stamp), int(item.get("id") or 0), kind_order)


def compute_approvals(
    files_owners: dict[str, set[str]],
    issue_comments: list[dict],
    review_comments: list[dict],
    reviews: list[dict],
    author: str,
) -> ApprovalResult:
    """Recompute approval state from comments + reviews chronologically.

    ``files_owners`` maps each changed file to its OWNERS approver logins.
    Only approvers listed for a file count for that file; the PR author is
    treated as implicitly approving files they own unless they cancelled.
    """
    events: list[tuple[tuple, int, str, dict]] = []
    for c in issue_comments:
        events.append((_event_key(c, 0), 0, "issue_comment", c))
    for c in review_comments:
        events.append((_event_key(c, 1), 0, "review_comment", c))
    for r in reviews:
        events.append((_event_key(r, 2), 0, "review", r))
    events.sort(key=lambda item: item[0])

    state: dict[str, str] = {}

    def apply_commands(user: str, body: str) -> None:
        for cmd in parse_commands(body):
            if cmd.name == "approve":
                state[user] = "approve"
            elif cmd.name == "approve-cancel":
                state[user] = "cancel"

    for _key, _order, kind, item in events:
        user_obj = item.get("user") or {}
        if is_bot(user_obj):
            continue
        login = (user_obj.get("login") or "").lower()
        if not login:
            continue
        if kind in ("issue_comment", "review_comment"):
            apply_commands(login, item.get("body") or "")
        else:
            review_state = str(item.get("state") or "").upper()
            if review_state == "DISMISSED" or item.get("dismissed_at"):
                continue
            apply_commands(login, item.get("body") or "")
            if review_state in ("APPROVE", "APPROVED"):
                state[login] = "approve"
            elif review_state == "CHANGES_REQUESTED":
                state[login] = "cancel"

    author_l = author.lower()
    explicit = {user for user, action in state.items() if action == "approve"}
    approving = set(explicit)
    if author_l and state.get(author_l) != "cancel":
        approving.add(author_l)

    file_ok = {}
    for path, approvers in files_owners.items():
        approvers_l = {a.lower() for a in approvers}
        file_ok[path] = any(
            user in approvers_l
            and (state.get(user) == "approve" or user == author_l)
            for user in approving
        )

    approved = bool(files_owners) and all(file_ok.values())
    return ApprovalResult(approved=approved, state=state, approving_users=approving)
