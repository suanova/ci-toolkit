import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.gate import checks_ok, evaluate_gate, latest_check_runs, statuses_ok
from repo_agent.github_api import GitHubError


def pr_doc(labels=("lgtm", "approved"), mergeable=True, state="open", draft=False, behind=False):
    return {
        "number": 7,
        "state": state,
        "draft": draft,
        "user": {"login": "dave", "type": "User"},
        "base": {"ref": "main"},
        "mergeable": mergeable,
        "mergeable_state": "behind" if behind else ("clean" if mergeable else "dirty"),
        "head": {"sha": "headsha"},
        "labels": [{"name": name} for name in labels],
    }


def run(id, name, status="completed", conclusion="success", details="", app_id=1):
    return {
        "id": id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "details_url": details,
        "app": {"id": app_id},
    }


class FakeAPI:
    def __init__(self, prs, checks=None, status=None, error=None):
        self.prs = list(prs)
        self.checks = checks or []
        self.status = status if status is not None else {"total_count": 0, "state": "pending"}
        self.error = error
        self.repo = "o/r"
        self.comments = [
            {
                "id": 0,
                "user": {"login": "github-actions[bot]", "type": "Bot"},
                "body": "<!-- lgtm-tree-sha:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa -->",
                "created_at": "2026-01-01T00:00:00Z",
            }
        ]
        self.merged = []
        self.get_pull_calls = 0

    def request(self, method, path, body=None, quiet_404=False):
        return {"workflow_id": "wf-1"}

    def get_commit(self, ref):
        return {"commit": {"tree": {"sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}}

    def get_contents(self, path, ref):
        if path == "OWNERS":
            return "approvers:\n  - alice\nreviewers:\n  - bob\n"
        return None

    def list_pull_files_all(self, number):
        return [{"filename": "a.txt"}]

    def list_review_comments_all(self, number):
        return []

    def list_reviews_all(self, number):
        return [
            {
                "id": 1,
                "user": {"login": "alice", "type": "User"},
                "state": "APPROVED",
                "body": "",
                "submitted_at": "2026-01-01T00:00:00Z",
            }
        ]

    def get_pull(self, number):
        self.get_pull_calls += 1
        if len(self.prs) > 1:
            return self.prs.pop(0)
        return self.prs[0]

    def list_check_runs_latest(self, ref):
        return self.checks

    def get_combined_status(self, ref):
        return self.status

    def list_issue_comments_all(self, number):
        return self.comments

    def post_comment(self, number, body):
        self.comments.append({"body": body, "user": {"login": "github-actions[bot]", "type": "Bot"}})

    def merge_pull(self, number, sha, merge_method="squash"):
        if self.error:
            raise self.error
        self.merged.append((number, sha, merge_method))
        return {"merged": True}


class GateTests(unittest.TestCase):
    def test_excludes_own_check_runs_by_run_id_and_name(self):
        lookup = lambda rid: "wf-own" if rid in ("999", "777") else "wf-other"
        runs = [
            run(1, "ci", details="https://github.com/o/r/actions/runs/999/job/1"),
            run(2, "pr-bot", status="in_progress", conclusion=None,
                details="https://github.com/o/r/actions/runs/777/job/1"),
            run(3, "lint", conclusion="success"),
        ]
        latest = latest_check_runs(
            runs, current_run_id="999", own_names=["pr-bot"], workflow_lookup=lookup
        )
        self.assertEqual([r["name"] for r in latest], ["lint"])
        ok, why = checks_ok(
            runs, current_run_id="999", own_names=["pr-bot"], workflow_lookup=lookup
        )
        self.assertTrue(ok, why)

    def test_excludes_default_and_prefixed_own_checks(self):
        lookup = lambda rid: "wf-own" if rid in ("999", "777", "778") else "wf-other"
        runs = [
            run(1, "Resolve PR", status="in_progress", conclusion=None,
                details="https://github.com/o/r/actions/runs/777/job/1"),
            run(2, "pr-bot / Evaluate PR", status="queued", conclusion=None,
                details="https://github.com/o/r/actions/runs/778/job/1"),
            run(3, "ci", conclusion="success",
                details="https://github.com/o/r/actions/runs/888/job/1"),
        ]
        ok, why = checks_ok(runs, current_run_id="999", workflow_lookup=lookup)
        self.assertTrue(ok, why)

    def test_latest_dedupes_failed_then_passed(self):
        runs = [
            run(10, "ci", conclusion="failure", app_id=1),
            run(11, "ci", conclusion="success", app_id=1),
            run(12, "other", conclusion="pending", status="in_progress", app_id=2),
        ]
        ok, why = checks_ok(runs)
        self.assertFalse(ok)
        self.assertIn("other", why)
        ok, why = checks_ok(runs[:2])
        self.assertTrue(ok, why)

    def test_zero_commit_status_is_clean(self):
        self.assertTrue(statuses_ok({"total_count": 0, "state": "pending"})[0])
        self.assertTrue(statuses_ok({"total_count": 1, "state": "success"})[0])
        self.assertFalse(statuses_ok({"total_count": 1, "state": "pending"})[0])

    def test_merges_when_green(self):
        api = FakeAPI([pr_doc()], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, current_run_id="555", sleep=lambda _: None), "merged")
        self.assertEqual(api.merged, [(7, "headsha", "squash")])

    def test_labels_hold_and_draft(self):
        api = FakeAPI([pr_doc(labels=("lgtm",))])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "missing-labels")
        api = FakeAPI([pr_doc(labels=("lgtm", "approved", "do-not-merge/hold"))])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "do-not-merge")
        api = FakeAPI([pr_doc(draft=True)])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "not-open-or-draft")

    def test_mergeable_retry_and_unknown(self):
        api = FakeAPI(
            [pr_doc(mergeable=None), pr_doc(mergeable=None), pr_doc(mergeable=True)],
            checks=[run(1, "ci")],
        )
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "merged")
        self.assertEqual(api.get_pull_calls, 4)
        api = FakeAPI([pr_doc(mergeable=None)] * 5, checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "mergeable-unknown")
        self.assertEqual(api.merged, [])

    def test_behind_comments_once_and_no_merge(self):
        api = FakeAPI([pr_doc(behind=True)], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "behind")
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "behind")
        self.assertEqual(
            len([c for c in api.comments if c["body"].startswith("PR bot: branch is behind")]), 1
        )
        self.assertEqual(api.merged, [])

    def test_legacy_status_only_is_enough_with_zero_check_runs(self):
        api = FakeAPI(
            [pr_doc()], checks=[], status={"total_count": 1, "state": "success"}
        )
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "merged")
        api = FakeAPI(
            [pr_doc()], checks=[], status={"total_count": 1, "state": "pending"}
        )
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "commit-status:pending")

    def test_skip_checks_allows_zero_runs(self):
        api = FakeAPI([pr_doc()], checks=[])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "no-check-runs")
        self.assertEqual(
            evaluate_gate(api, 7, skip_checks=True, sleep=lambda _: None), "merged"
        )

    def test_merge_uses_separate_merge_api(self):
        api = FakeAPI([pr_doc()], checks=[run(1, "ci")])
        merge_api = FakeAPI([pr_doc()])
        evaluate_gate(api, 7, sleep=lambda _: None, merge_api=merge_api)
        self.assertEqual(merge_api.merged, [(7, "headsha", "squash")])
        self.assertEqual(api.merged, [])

    def test_merge_failure_comments_once_per_reason(self):
        api = FakeAPI(
            [pr_doc()],
            checks=[run(1, "ci")],
            error=GitHubError(405, "review required"),
        )
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "merge-failed")
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "merge-failed")
        notices = [c for c in api.comments if "review required" in c["body"]]
        self.assertEqual(len(notices), 1)


class LatestRunTests(unittest.TestCase):
    def test_newer_in_progress_run_beats_older_completed(self):
        older = run(4, "ci", conclusion="success", app_id=1)
        older["completed_at"] = "2026-01-01T00:01:00Z"
        newer = run(5, "ci", status="in_progress", conclusion=None, app_id=1)
        newer["completed_at"] = None
        ok, why = checks_ok([older, newer])
        self.assertFalse(ok)
        self.assertIn("ci", why)


class GateLabelCaseTests(unittest.TestCase):
    def test_lowercase_matching_existing_label_names(self):
        api = FakeAPI([pr_doc(labels=("LGTM", "Approved"))], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "merged")


class GateStaleLgtmTests(unittest.TestCase):
    def test_stale_lgtm_marker_blocks_merge(self):
        api = FakeAPI([pr_doc()], checks=[run(1, "ci")])
        api.comments[0]["body"] = "<!-- lgtm-tree-sha:" + "b" * 40 + " -->"
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "stale-lgtm")
        self.assertEqual(api.merged, [])

    def test_two_workflows_same_job_name_both_checked(self):
        def lookup(run_id):
            return {"100": "wf-a", "200": "wf-b"}.get(run_id, "")

        runs = [
            run(1, "test", conclusion="success", details="https://github.com/o/r/actions/runs/100/job/1"),
            run(2, "test", conclusion="failure", details="https://github.com/o/r/actions/runs/200/job/2"),
        ]
        latest = latest_check_runs(runs, workflow_lookup=lookup)
        self.assertEqual(len(latest), 2)


class GateAdmissionRecheckTests(unittest.TestCase):
    def test_hold_added_during_mergeable_retry_blocks_merge(self):
        held = pr_doc(labels=("lgtm", "approved", "do-not-merge/hold"), mergeable=True)
        api = FakeAPI([pr_doc(mergeable=None), held], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "do-not-merge")
        self.assertEqual(api.merged, [])

    def test_external_app_same_name_is_not_own_check(self):
        external = run(2, "Resolve PR", conclusion="failure", app_id=2)
        external["app"]["slug"] = "external-app"
        self.assertEqual(len(latest_check_runs([external])), 1)


class GateFinalChecksTests(unittest.TestCase):
    def test_hold_added_before_merge_blocks(self):
        held = pr_doc(labels=("lgtm", "approved", "do-not-merge/hold"))
        api = FakeAPI([pr_doc(), held], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "do-not-merge")
        self.assertEqual(api.merged, [])

    def test_head_change_before_merge_blocks(self):
        moved = pr_doc()
        moved["head"] = {"sha": "newhead"}
        api = FakeAPI([pr_doc(), moved], checks=[run(1, "ci")])
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "head-changed")
        self.assertEqual(api.merged, [])

    def test_approval_unverified_blocks(self):
        api = FakeAPI([pr_doc()], checks=[run(1, "ci")])
        api.list_reviews_all = lambda n: []
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "approval-unverified")

    def test_malformed_owners_fails_closed(self):
        api = FakeAPI([pr_doc()], checks=[run(1, "ci")])
        api.get_contents = lambda path, ref: "approvers:\n-alice\n" if path == "OWNERS" else None
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "approval-unverified")

    def test_failed_workflow_lookup_does_not_collapse_runs(self):
        runs = [
            run(10, "test", conclusion="failure",
                details="https://github.com/o/r/actions/runs/100/job/1"),
            run(11, "test", conclusion="success",
                details="https://github.com/o/r/actions/runs/200/job/1"),
        ]
        latest = latest_check_runs(runs, workflow_lookup=lambda rid: "")
        self.assertEqual(len(latest), 2)


class GateDoNotMergeLabelTests(unittest.TestCase):
    def test_exact_do_not_merge_label_blocks(self):
        api = FakeAPI(
            [pr_doc(labels=("lgtm", "approved", "do-not-merge"))],
            checks=[run(1, "ci")],
        )
        self.assertEqual(evaluate_gate(api, 7, sleep=lambda _: None), "do-not-merge")
        self.assertEqual(api.merged, [])


if __name__ == "__main__":
    unittest.main()
