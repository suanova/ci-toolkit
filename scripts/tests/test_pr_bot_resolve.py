import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.github_api import MAX_PULL_FILES, PRBotGitHub, TruncatedPullFilesError
from pr_bot.resolve import resolve_pr_number


class FakePullApi:
    def __init__(self, pulls, open_pulls=None):
        self.pulls = pulls
        self.open_pulls = open_pulls or []
        self.shas = []

    def get_commit_pulls(self, sha):
        self.shas.append(sha)
        return self.pulls

    def list_open_pulls(self):
        return self.open_pulls


class ResolveTests(unittest.TestCase):
    def test_direct_events(self):
        api = FakePullApi([])
        self.assertEqual(
            resolve_pr_number(
                api, "issue_comment", {"issue": {"number": 3, "pull_request": {}}}, "o/r"
            ),
            3,
        )
        self.assertEqual(
            resolve_pr_number(api, "issue_comment", {"issue": {"number": 3}}, "o/r"), 0
        )
        self.assertEqual(
            resolve_pr_number(api, "pull_request_target", {"pull_request": {"number": 4}}, "o/r"),
            4,
        )

    def test_fork_review_skipped_and_same_repo_allowed(self):
        api = FakePullApi([])
        event = {
            "pull_request": {
                "number": 5,
                "head": {"repo": {"full_name": "fork/r"}},
            }
        }
        self.assertEqual(resolve_pr_number(api, "pull_request_review", event, "o/r"), 0)
        event["pull_request"]["head"]["repo"]["full_name"] = "o/r"
        self.assertEqual(resolve_pr_number(api, "pull_request_review", event, "o/r"), 5)
        self.assertEqual(
            resolve_pr_number(api, "pull_request_review_comment", event, "o/r"), 5
        )
        event["pull_request"]["head"]["repo"]["full_name"] = "fork/r"
        self.assertEqual(
            resolve_pr_number(api, "pull_request_review_comment", event, "o/r"), 0
        )

    def test_event_sha_resolution(self):
        api = FakePullApi([{"number": 9, "state": "open"}])
        self.assertEqual(
            resolve_pr_number(api, "workflow_run", {"workflow_run": {"head_sha": "s1"}}, "o/r"), 9
        )
        self.assertEqual(api.shas, ["s1"])
        api = FakePullApi([{"number": 8, "state": "open"}])
        self.assertEqual(
            resolve_pr_number(
                api,
                "check_run",
                {"check_run": {"check_suite": {"head_sha": "s2"}}},
                "o/r",
            ),
            8,
        )
        api = FakePullApi([{"number": 7, "state": "open"}])
        self.assertEqual(resolve_pr_number(api, "status", {"sha": "s3"}, "o/r"), 7)

    def test_open_pull_fallback_by_head_sha(self):
        api = FakePullApi([], open_pulls=[{"number": 12, "head": {"sha": "s4"}}])
        self.assertEqual(resolve_pr_number(api, "status", {"sha": "s4"}, "o/r"), 12)

    def test_no_open_pr(self):
        api = FakePullApi([{"number": 1, "state": "closed"}])
        self.assertEqual(
            resolve_pr_number(api, "status", {"sha": "s3"}, "o/r"), 0
        )


class FilePaginationTests(unittest.TestCase):
    def test_truncated_files_fail_closed(self):
        gh = PRBotGitHub("t", "o/r")
        gh._paginate = lambda *a, **k: [{"filename": f"f{i}"} for i in range(MAX_PULL_FILES)]
        with self.assertRaises(TruncatedPullFilesError):
            gh.list_pull_files_all(1)

    def test_check_runs_use_latest_filter_and_paginate(self):
        gh = PRBotGitHub("t", "o/r")
        calls = []

        import re

        def fake_request(method, path, body=None, quiet_404=False):
            calls.append(path)
            page = int(re.search(r"[?&]page=(\d+)", path).group(1))
            if page == 1:
                return {"check_runs": [{"id": i} for i in range(100)]}
            if page == 2:
                return {"check_runs": [{"id": 100}]}
            return {"check_runs": []}

        gh.request = fake_request
        runs = gh.list_check_runs_latest("sha")
        self.assertEqual(len(runs), 101)
        self.assertTrue(all("filter=latest" in path for path in calls))


class CheckRunTruncationTests(unittest.TestCase):
    def test_total_count_exceeding_collected_fails_closed(self):
        from pr_bot.github_api import TruncatedCheckRunsError

        gh = PRBotGitHub("t", "o/r")

        def fake_request(method, path, body=None, quiet_404=False):
            if "page=1" in path:
                return {"total_count": 150, "check_runs": [{"id": i} for i in range(100)]}
            return {"total_count": 150, "check_runs": [{"id": 100}]}

        gh.request = fake_request
        with self.assertRaises(TruncatedCheckRunsError):
            gh.list_check_runs_latest("sha")


if __name__ == "__main__":
    unittest.main()
