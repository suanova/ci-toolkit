"""GitHub REST helpers for the PR bot (standard library only)."""

from __future__ import annotations

import base64
import urllib.parse

from repo_agent.github_api import GitHub, GitHubError

MAX_PULL_FILES = 3000


class TruncatedPullFilesError(GitHubError):
    def __init__(self, message: str):
        super().__init__(0, message)


class TruncatedCheckRunsError(GitHubError):
    def __init__(self, message: str):
        super().__init__(0, message)


class PRBotGitHub(GitHub):
    def list_pull_files_all(self, number: int):
        files = self._paginate(
            f"/repos/{self.repo}/pulls/{number}/files", per_page=100, max_pages=None
        )
        if len(files) >= MAX_PULL_FILES:
            raise TruncatedPullFilesError(
                f"pull request has at least {MAX_PULL_FILES} files; file list is truncated"
            )
        return files

    def list_issue_comments_all(self, number: int):
        return self._paginate(
            f"/repos/{self.repo}/issues/{number}/comments", per_page=100, max_pages=None
        )

    def delete_comment(self, comment_id: int) -> None:
        self.request(
            "DELETE",
            f"/repos/{self.repo}/issues/comments/{comment_id}",
            quiet_404=True,
        )

    def list_review_comments_all(self, number: int):
        return self._paginate(
            f"/repos/{self.repo}/pulls/{number}/comments", per_page=100, max_pages=None
        )

    def list_reviews_all(self, number: int):
        return self._paginate(
            f"/repos/{self.repo}/pulls/{number}/reviews", per_page=100, max_pages=None
        )

    def get_commit(self, ref: str):
        return self.request("GET", f"/repos/{self.repo}/commits/{ref}")

    def list_open_pulls(self):
        return self._paginate(
            f"/repos/{self.repo}/pulls?state=open", per_page=100, max_pages=10
        )

    def get_contents(self, path: str, ref: str):
        encoded = urllib.parse.quote(path, safe="/")
        query = urllib.parse.urlencode({"ref": ref})
        data = self.request(
            "GET",
            f"/repos/{self.repo}/contents/{encoded}?{query}",
            quiet_404=True,
        )
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        content = data.get("content") or ""
        if data.get("encoding") == "base64":
            return base64.b64decode(content).decode("utf-8", "replace")
        return content

    def list_check_runs_latest(self, ref: str):
        # Bound the loop: a misbehaving response (always a full page) must not
        # grow the list without limit. Reaching the limit is reported as an
        # error so the gate fails closed instead of treating a partial list as
        # complete.
        runs = []
        page = 1
        total = None
        truncated = False
        while page <= 20:
            data = self.request(
                "GET",
                f"/repos/{self.repo}/commits/{ref}/check-runs"
                f"?filter=latest&per_page=100&page={page}",
            ) or {}
            if data.get("total_count") is not None:
                total = int(data["total_count"])
            batch = data.get("check_runs") or []
            if not batch:
                break
            runs.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        else:
            truncated = True
        if truncated or (total is not None and len(runs) < total):
            raise TruncatedCheckRunsError(
                f"check run list truncated after {len(runs)} runs (total {total})"
            )
        return runs

    def get_combined_status(self, ref: str):
        return self.request("GET", f"/repos/{self.repo}/commits/{ref}/status") or {}

    def add_labels(self, number: int, labels: list[str]) -> None:
        if not labels:
            return
        self.request(
            "POST",
            f"/repos/{self.repo}/issues/{number}/labels",
            {"labels": labels},
        )

    def remove_label(self, number: int, label: str) -> None:
        encoded = urllib.parse.quote(label, safe="")
        self.request(
            "DELETE",
            f"/repos/{self.repo}/issues/{number}/labels/{encoded}",
            quiet_404=True,
        )

    def ensure_label(self, name: str, color: str = "ededed", description: str = "") -> None:
        encoded = urllib.parse.quote(name, safe="")
        if self.request("GET", f"/repos/{self.repo}/labels/{encoded}", quiet_404=True):
            return
        body = {"name": name, "color": color}
        if description:
            body["description"] = description
        try:
            self.request("POST", f"/repos/{self.repo}/labels", body)
        except GitHubError as exc:
            if exc.status != 422:
                raise

    def add_assignees(self, number: int, users: list[str]) -> None:
        if not users:
            return
        self.request(
            "POST",
            f"/repos/{self.repo}/issues/{number}/assignees",
            {"assignees": users},
        )

    def request_reviewers(self, number: int, users: list[str]) -> None:
        if not users:
            return
        self.request(
            "POST",
            f"/repos/{self.repo}/pulls/{number}/requested_reviewers",
            {"reviewers": users},
        )

    def merge_pull(self, number: int, sha: str, merge_method: str = "squash"):
        return self.request(
            "PUT",
            f"/repos/{self.repo}/pulls/{number}/merge",
            {"sha": sha, "merge_method": merge_method},
        )
