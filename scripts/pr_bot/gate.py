"""Gate evaluation and squash auto-merge."""

from __future__ import annotations

import time

from repo_agent.github_api import GitHubError

from .handler import APPROVED_LABEL, LGTM_LABEL, post_once

ALLOWED_CONCLUSIONS = {"success", "neutral", "skipped"}
MERGEABLE_RETRIES = 3
DEFAULT_OWN_CHECK_NAMES = ("Resolve PR", "Evaluate PR")


def _own_names(names) -> set[str]:
    return {str(n).strip().lower() for n in (names or []) if str(n).strip()}


def _is_own_check(run: dict, current_run_id: str, own_names: set[str]) -> bool:
    if current_run_id and f"/actions/runs/{current_run_id}/" in (run.get("details_url") or ""):
        return True
    name = (run.get("name") or "").lower()
    if name in own_names:
        return True
    # Reusable workflow check names may be prefixed with the caller job name.
    return any(name.endswith(" / " + own) for own in own_names)


def latest_check_runs(runs: list[dict], current_run_id: str = "", own_names=None) -> list[dict]:
    own = _own_names(own_names) or _own_names(DEFAULT_OWN_CHECK_NAMES)
    selected: dict[tuple, dict] = {}
    for run in runs:
        if _is_own_check(run, current_run_id, own):
            continue
        app = run.get("app") or {}
        key = (app.get("id"), run.get("name"))
        prev = selected.get(key)
        if prev is None or (
            str(run.get("created_at") or run.get("completed_at") or ""),
            int(run.get("id") or 0),
        ) > (
            str(prev.get("created_at") or prev.get("completed_at") or ""),
            int(prev.get("id") or 0),
        ):
            selected[key] = run
    return list(selected.values())


def _conclusions_ok(runs: list[dict]) -> tuple[bool, str]:
    for run in runs:
        if run.get("status") != "completed":
            return False, f"check-pending:{run.get('name')}"
        if run.get("conclusion") not in ALLOWED_CONCLUSIONS:
            return False, f"check-failed:{run.get('name')}:{run.get('conclusion')}"
    return True, ""


def checks_ok(runs: list[dict], current_run_id: str = "", own_names=None) -> tuple[bool, str]:
    latest = latest_check_runs(runs, current_run_id, own_names)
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
    pr = api.get_pull(number)
    if pr.get("state") != "open" or pr.get("draft"):
        return "not-open-or-draft"

    labels = {l.get("name") for l in (pr.get("labels") or []) if l.get("name")}
    if LGTM_LABEL not in labels or APPROVED_LABEL not in labels:
        return "missing-labels"
    if any(name and name.startswith("do-not-merge/") for name in labels):
        return "do-not-merge"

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

    status_doc = api.get_combined_status(head_sha)
    status_total = status_doc.get("total_count")
    if status_total is None:
        status_total = len(status_doc.get("statuses") or [])
    status_ok, status_why = statuses_ok(status_doc)
    if not skip_checks:
        latest = latest_check_runs(
            api.list_check_runs_latest(head_sha), current_run_id, own_check_names
        )
        if not latest and int(status_total or 0) == 0:
            return "no-check-runs"
        if latest:
            ok, why = _conclusions_ok(latest)
            if not ok:
                return why
    if not status_ok:
        return status_why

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
