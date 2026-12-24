import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.approvals import compute_approvals, marker_tree_sha


def c(id, login, body, at="2026-01-01T00:00:00Z", typ="User"):
    return {"id": id, "user": {"login": login, "type": typ}, "body": body, "created_at": at}


def review(id, login, state, at="2026-01-01T00:00:00Z", body=""):
    return {
        "id": id,
        "user": {"login": login, "type": "User"},
        "state": state,
        "body": body,
        "submitted_at": at,
    }


class MarkerTests(unittest.TestCase):
    def test_trusted_bot_marker_only(self):
        sha = "a" * 40
        comments = [
            c(1, "attacker", f"<!-- lgtm-tree-sha:{sha} -->"),
            c(2, "github-actions[bot]", f"<!-- lgtm-tree-sha:{sha} -->", typ="Bot"),
        ]
        self.assertEqual(marker_tree_sha(comments), sha)
        forged_only = [c(1, "attacker", f"<!-- lgtm-tree-sha:{sha} -->")]
        self.assertIsNone(marker_tree_sha(forged_only))

    def test_latest_trusted_marker_wins(self):
        a, b = "a" * 40, "b" * 40
        comments = [
            c(1, "github-actions[bot]", f"<!-- lgtm-tree-sha:{a} -->", at="2026-01-01T00:00:00Z", typ="Bot"),
            c(2, "github-actions[bot]", f"<!-- lgtm-tree-sha:{b} -->", at="2026-01-02T00:00:00Z", typ="Bot"),
        ]
        self.assertEqual(marker_tree_sha(comments), b)


class ApprovalTests(unittest.TestCase):
    def test_approve_cancel_changes_and_dismiss(self):
        files = {"a.txt": {"alice"}, "b.txt": {"alice", "bob"}}
        comments = [c(1, "alice", "/approve", at="2026-01-01T00:00:01Z")]
        res = compute_approvals(files, comments, [], [], author="dave")
        self.assertTrue(res.approved)

        res = compute_approvals(
            files,
            comments + [c(2, "alice", "/approve cancel", at="2026-01-01T00:00:02Z")],
            [],
            [],
            author="dave",
        )
        self.assertFalse(res.approved)

        res = compute_approvals(
            files,
            comments,
            [],
            [review(3, "alice", "CHANGES_REQUESTED", at="2026-01-01T00:00:03Z")],
            author="dave",
        )
        self.assertFalse(res.approved)

        res = compute_approvals(
            files,
            comments,
            [],
            [review(3, "alice", "APPROVED", at="2026-01-01T00:00:03Z")],
            author="dave",
        )
        self.assertTrue(res.approved)

        # GitHub REST review state casing; also an APPROVED review clears an
        # earlier CHANGES_REQUESTED from the same approver.
        res = compute_approvals(
            files,
            [],
            [],
            [
                review(5, "alice", "CHANGES_REQUESTED", at="2026-01-01T00:00:01Z"),
                review(6, "alice", "APPROVED", at="2026-01-01T00:00:02Z"),
            ],
            author="dave",
        )
        self.assertTrue(res.approved)

        dismissed = review(4, "alice", "APPROVE", at="2026-01-01T00:00:04Z")
        dismissed["dismissed_at"] = "2026-01-01T00:01:00Z"
        res = compute_approvals(files, comments, [], [dismissed], author="dave")
        self.assertTrue(res.approved)

    def test_non_approver_and_per_file_owners(self):
        files = {"a.txt": {"alice"}}
        res = compute_approvals(files, [c(1, "mallory", "/approve")], [], [], author="dave")
        self.assertFalse(res.approved)
        files = {"a.txt": {"alice"}, "b.txt": {"bob"}}
        res = compute_approvals(files, [c(1, "alice", "/approve")], [], [], author="dave")
        self.assertFalse(res.approved)

    def test_implicit_self_approval_and_cancel(self):
        files = {"a.txt": {"author"}}
        self.assertTrue(compute_approvals(files, [], [], [], author="Author").approved)
        res = compute_approvals(
            files,
            [c(1, "author", "/approve cancel")],
            [],
            [],
            author="author",
        )
        self.assertFalse(res.approved)

    def test_bots_ignored_and_review_comments_count(self):
        files = {"a.txt": {"alice"}}
        bot_comment = c(1, "dependabot[bot]", "/approve", typ="Bot")
        self.assertFalse(compute_approvals(files, [bot_comment], [], [], author="dave").approved)
        review_comment = c(2, "alice", "/approve", at="2026-01-01T00:00:01Z")
        res = compute_approvals(files, [], [review_comment], [], author="dave")
        self.assertTrue(res.approved)


class VisibleMarkerTests(unittest.TestCase):
    def test_visible_prow_marker(self):
        sha = "c" * 40
        body = f"LGTM label has been added.  <details>Git tree hash: {sha}</details>"
        self.assertEqual(marker_tree_sha([c(1, "github-actions[bot]", body, typ="Bot")]), sha)

    def test_marker_with_extra_text_is_ignored(self):
        sha = "c" * 40
        body = f"LGTM label has been added. <details>Git tree hash: {sha}</details> extra"
        self.assertIsNone(marker_tree_sha([c(1, "github-actions[bot]", body, typ="Bot")]))


class MarkerExactnessTests(unittest.TestCase):
    def test_marker_embedded_in_report_is_ignored(self):
        sha = "a" * 40
        comments = [
            c(1, "github-actions[bot]", f"report\n<!-- lgtm-tree-sha:{sha} -->\nmore", typ="Bot")
        ]
        self.assertIsNone(marker_tree_sha(comments))


if __name__ == "__main__":
    unittest.main()
