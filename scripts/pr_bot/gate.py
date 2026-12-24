"""Gate evaluation and squash auto-merge."""

from __future__ import annotations

import re
import time

from repo_agent.github_api import GitHubError

from .approvals import marker_tree_sha
from .handler import APPROVED_LABEL, LGTM_LABEL, approval_coverage_ok, label_names, post_once
from .owners import OwnersParseError

ALLOWED_CONCLUSIONS = {"success", "neutral", "skipped"}
MERGEABLE_RETRIES = 3
DEFAULT_OWN_CHECK_NAMES = ("Resolve PR", "Evaluate PR")
_ACTION_RUN_RE = re.compile(r"/actions/runs/(\d+)")


def _own_names(names) -> set[str]:
    return {str(n).strip().lower() for n in (names or []) if str(n).strip()}


def _is_own_check(
    run: dict,
    current_run_id: str,
    own_names: set[str],
    current_workflow_id: str = "",
    workflow_lookup=None,
) -> bool:
    if current_run_id and f"/actions/runs/{current_run_id}/" in (run.get("details_url") or ""):
        return True
    slug = (run.get("app") or {}).get("slug")
    if slug and slug != "github-actions":
        return False
    name = (run.get("name") or "").lower()
    matches = name in own_names or any(name.endswith(" / " + own) for own in own_names)
    if not matches:
        return False
    # Only exclude a same-named run when it belongs to this workflow.
    if workflow_lookup is None or not current_workflow_id:
        return False
    match = _ACTION_RUN_RE.search(run.get("details_url") or "")
    return bool(match) and workflow_lookup(match.group(1)) == current_workflow_id


def latest_check_runs(
    runs: list[dict],
    current_run_id: str = "",
    own_names=None,
    workflow_lookup=None,
) -> list[dict]:
    own = _own_names(own_names) or _own_names(DEFAULT_OWN_CHECK_NAMES)
    current_wf = (
        workflow_lookup(current_run_id)
        if current_run_id and workflow_lookup is not None
        else ""
    )
    selected: dict[tuple, dict] = {}
    for run in runs:
        if _is_own_check(run, current_run_id, own, current_wf, workflow_lookup):
            continue
        app = run.get("app") or {}
        name = run.get("name")
        details = run.get("details_url") or ""
        match = _ACTION_RUN_RE.search(details)
        if match:
            # A failed lookup falls back to the run id so two unknown runs are
            # never merged into one identity (fail closed).
            workflow_id = (
                workflow_lookup(match.group(1))
                if workflow_lookup is not None
                else ""
            ) or f"run:{match.group(1)}"
        else:
            workflow_id = ""
        # Separate workflows can share app id + job name; keep them distinct
        # and dedupe only reruns of the same workflow.
        key = (app.get("id"), name, workflow_id)
        prev = selected.get(key)
        if prev is None or int(run.get("id") or 0) > int(prev.get("id") or 0):
            selected[key] = run
    return list(selected.values())


def _conclusions_ok(runs: list[dict]) -> tuple[bool, str]:
    for run in runs:
        if run.get("status") != "completed":
            return False, f"check-pending:{run.get('name')}"
        if run.get("conclusion") not in ALLOWED_CONCLUSIONS:
            return False, f"check-failed:{run.get('name')}:{run.get('conclusion')}"
    return True, ""


def checks_ok(
    runs: list[dict], current_run_id: str = "", own_names=None, workflow_lookup=None
) -> tuple[bool, str]:
    latest = latest_check_runs(runs, current_run_id, own_names, workflow_lookup)
    if not latest:
        return False, "no-check-runs"
    return _conclusions_ok(latest)


def statuses_ok(status_doc: dict) -> tuple[bool, str]:
    total = status_doc.get("total_count")
    if total is None:
        total = len(status_doc.get("statuses") or [])
    if int(total) == 0:
        return True, ""
    state = status_doc.get("state")
    if state == "success":
        return True, ""
    return False, f"commit-status:{state}"


def evaluate_gate(
    api,
    number: int,
    current_run_id: str = "",
    skip_checks: bool = False,
    own_check_names=None,
    sleep=time.sleep,
    merge_api=None,
) -> str:
    def admission_reason(doc: dict) -> str:
        if doc.get("state") != "open" or doc.get("draft"):
            return "not-open-or-draft"
        current_labels = label_names(doc)
        if LGTM_LABEL not in current_labels or APPROVED_LABEL not in current_labels:
            return "missing-labels"
        if any(
            name == "do-not-merge" or name.startswith("do-not-merge/")
            for name in current_labels
        ):
            return "do-not-merge"
        return ""

    pr = api.get_pull(number)
    reason = admission_reason(pr)
    if reason:
        return reason

    attempts = 0
    while attempts < MERGEABLE_RETRIES:
        mergeable = pr.get("mergeable")
        mergeable_state = pr.get("mergeable_state")
        if mergeable is not None and mergeable_state != "unknown":
            break
        attempts += 1
        if attempts >= MERGEABLE_RETRIES:
            return "mergeable-unknown"
        if sleep:
            sleep(attempts)
        pr = api.get_pull(number)
        reason = admission_reason(pr)
        if reason:
            return reason
    if pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
        return "conflict"
    if pr.get("mergeable_state") == "behind":
        post_once(
            api,
            number,
            "PR bot: branch is behind base",
            "PR bot: branch is behind base and cannot be merged automatically. Please update the branch.",
        )
        return "behind"

    head_sha = ((pr.get("head") or {}).get("sha") or "").strip()
    if not head_sha:
        return "missing-head"

    # Validate the approval state against the exact head being merged; the
    # label alone could be stale if sync has not run for this head.
    comments = api.list_issue_comments_all(number)
    marker = marker_tree_sha(comments)
    tree_sha = (
        ((api.get_commit(head_sha) or {}).get("commit") or {})
        .get("tree", {})
        .get("sha")
        or ""
    )
    if not tree_sha or marker is None or marker != tree_sha.lower():
        return "stale-lgtm"
    try:
        if not approval_coverage_ok(api, pr):
            return "approval-unverified"
    except (GitHubError, OwnersParseError):
        return "approval-unverified"

    status_doc = api.get_combined_status(head_sha)
    status_total = status_doc.get("total_count")
    if status_total is None:
        status_total = len(status_doc.get("statuses") or [])
    status_ok, status_why = statuses_ok(status_doc)
    if not skip_checks:
        try:
            raw_runs = api.list_check_runs_latest(head_sha)
        except GitHubError as exc:
            return f"check-runs-error:{exc.status}"
        wf_cache: dict[str, str] = {}

        def workflow_lookup(run_id: str) -> str:
            if run_id not in wf_cache:
                try:
                    data = api.request("GET", f"/repos/{api.repo}/actions/runs/{run_id}") or {}
                    wf_cache[run_id] = str(data.get("workflow_id") or "")
                except GitHubError:
                    # Empty makes the caller key by run id (fail closed).
                    wf_cache[run_id] = ""
            return wf_cache[run_id]

        latest = latest_check_runs(
            raw_runs, current_run_id, own_check_names, workflow_lookup
        )
        if not latest and int(status_total or 0) == 0:
            return "no-check-runs"
        if latest:
            ok, why = _conclusions_ok(latest)
            if not ok:
                return why
    if not status_ok:
        return status_why

    fresh = api.get_pull(number)
    reason = admission_reason(fresh)
    if reason:
        return reason
    fresh_head = ((fresh.get("head") or {}).get("sha") or "").strip()
    if fresh_head != head_sha:
        return "head-changed"

    try:
        (merge_api or api).merge_pull(number, head_sha, "squash")
    except GitHubError as exc:
        reason = exc.message or str(exc)
        post_once(
            api,
            number,
            f"PR bot: merge failed: {reason}",
            f"PR bot: merge failed: {reason}",
        )
        return "merge-failed"
    return "merged"
