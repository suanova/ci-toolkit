import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.handler import (
    APPROVED_LABEL,
    HOLD_LABEL,
    LGTM_LABEL,
    WIP_LABEL,
    handle_comment,
    handle_sync,
)

TREE_A = "a" * 40
TREE_B = "b" * 40


class FakeHandlerAPI:
    def __init__(self, pr, owners_text=None, tree=TREE_A):
        self.pr = pr
        self.owners_text = owners_text if owners_text is not None else "approvers:\n  - alice\n  - author\nreviewers:\n  - bob\n"
        self.tree = tree
        self.labels = [dict(item) if isinstance(item, dict) else {"name": item} for item in pr.get("labels", [])]
        self.pr["labels"] = self.labels
        self.comments = []
        self.review_comments = []
        self.reviews = []
        self.assignees = []
        self.review_requests = []
        self.added_labels = []
        self.removed_labels = []
        self.ensured_labels = []
        self.requested_reviewers = []
        self.next_id = 100

    def get_pull(self, number):
        return self.pr

    def get_contents(self, path, ref):
        if path in ("OWNERS", ".github/OWNERS"):
            return self.owners_text
        return None

    def list_pull_files_all(self, number):
        return [{"filename": "a.txt"}]

    def list_issue_comments_all(self, number):
        return self.comments

    def list_review_comments_all(self, number):
        return self.review_comments

    def list_reviews_all(self, number):
        return self.reviews

    def get_commit(self, ref):
        return {"commit": {"tree": {"sha": self.tree}}}

    def ensure_label(self, name, color="ededed", description=""):
        self.ensured_labels.append(name)

    def add_labels(self, number, labels):
        self.added_labels.extend(labels)
        for label in labels:
            if label not in [l["name"] for l in self.labels]:
                self.labels.append({"name": label})

    def remove_label(self, number, label):
        self.removed_labels.append(label)
        self.labels = [l for l in self.labels if l["name"] != label]
        self.pr["labels"] = self.labels

    def add_assignees(self, number, users):
        self.assignees.extend(users)

    def request_reviewers(self, number, users):
        self.requested_reviewers.extend(users)

    def delete_comment(self, comment_id):
        self.comments = [c for c in self.comments if int(c.get("id") or 0) != int(comment_id)]

    def post_comment(self, number, body):
        self.next_id += 1
        self.comments.append(
            {
                "id": self.next_id,
                "user": {"login": "github-actions[bot]", "type": "Bot"},
                "body": body,
                "created_at": f"2026-01-01T00:00:{self.next_id % 60:02d}Z",
            }
        )


def make_pr(labels=(), title="Feature", author="author"):
    return {
        "number": 7,
        "state": "open",
        "title": title,
        "user": {"login": author, "type": "User"},
        "head": {"sha": "headsha"},
        "base": {"ref": "main"},
        "labels": [{"name": l} for l in labels],
        "assignees": [],
    }


def comment_event(login, body, typ="User"):
    return {
        "issue": {"number": 7, "pull_request": {}},
        "comment": {"user": {"login": login, "type": typ}, "body": body},
    }


def fire(api, login, body, typ="User"):
    event = comment_event(login, body, typ)
    api.next_id += 1
    api.comments.append(
        {
            "id": api.next_id,
            "user": dict(event["comment"]["user"]),
            "body": body,
            "created_at": f"2026-01-01T00:00:{api.next_id % 60:02d}Z",
        }
    )
    handle_comment(api, event)


class HandleCommentTests(unittest.TestCase):
    def test_lgtm_by_reviewer_adds_label_assignee_marker(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "bob", "/lgtm")
        self.assertIn(LGTM_LABEL, api.added_labels)
        self.assertEqual(api.assignees, ["bob"])
        self.assertTrue(
            any(
                f"LGTM label has been added." in x["body"]
                and f"Git tree hash: {TREE_A}" in x["body"]
                for x in api.comments
            )
        )

    def test_lgtm_author_and_non_owner_rejected(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "author", "/lgtm")
        self.assertEqual(api.comments[-1]["body"], "you cannot LGTM your own PR.")
        self.assertNotIn(LGTM_LABEL, api.added_labels)
        api = FakeHandlerAPI(make_pr())
        fire(api, "mallory", "/lgtm")
        self.assertIn("not a reviewer or approver", api.comments[-1]["body"])
        self.assertEqual(api.added_labels, [])

    def test_lgtm_from_code_fence_ignored(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "bob", "```\n/lgtm\n```")
        self.assertEqual(api.added_labels, [])
        self.assertEqual([c for c in api.comments if c["user"]["login"] == "github-actions[bot]"], [])

    def test_lgtm_cancel_by_author(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]))
        fire(api, "author", "/lgtm cancel")
        self.assertIn(LGTM_LABEL, api.removed_labels)

    def test_approve_recompute_and_non_approver(self):
        api = FakeHandlerAPI(make_pr(author="dave"))
        fire(api, "mallory", "/approve")
        self.assertNotIn(APPROVED_LABEL, api.added_labels)
        api = FakeHandlerAPI(make_pr(author="dave"))
        fire(api, "alice", "/approve")
        self.assertIn(APPROVED_LABEL, api.added_labels)

    def test_hold_and_cc_assign(self):
        api = FakeHandlerAPI(make_pr(labels=[HOLD_LABEL]))
        fire(api, "alice", "/hold cancel\n/cc @bob\n/assign carol")
        self.assertIn(HOLD_LABEL, api.removed_labels)
        self.assertEqual(api.requested_reviewers, ["bob"])
        self.assertEqual(api.assignees, ["carol"])

    def test_bot_comment_ignored(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "github-actions[bot]", "/lgtm", typ="Bot")
        self.assertEqual(api.added_labels, [])


class HandleSyncTests(unittest.TestCase):
    def test_tree_change_removes_lgtm(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_B)
        api.comments.append(
            {
                "id": 1,
                "user": {"login": "github-actions[bot]", "type": "Bot"},
                "body": f"<!-- lgtm-tree-sha:{TREE_A} -->",
                "created_at": "2026-01-01T00:00:00Z",
            }
        )
        api.pr["assignees"] = [{"login": "bob", "type": "User"}]
        handle_sync(api, 7, "pull_request_target", "synchronize")
        self.assertIn(LGTM_LABEL, api.removed_labels)
        self.assertTrue(any("New changes are detected" in c["body"] for c in api.comments))
        self.assertEqual(api.requested_reviewers, ["bob"])

    def test_same_tree_keeps_lgtm(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_A)
        api.comments.append(
            {
                "id": 1,
                "user": {"login": "github-actions[bot]", "type": "Bot"},
                "body": f"<!-- lgtm-tree-sha:{TREE_A} -->",
                "created_at": "2026-01-01T00:00:00Z",
            }
        )
        handle_sync(api, 7, "pull_request_target", "synchronize")
        self.assertNotIn(LGTM_LABEL, api.removed_labels)

    def test_forged_marker_ignored_and_missing_marker_fails_closed(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_A)
        api.comments.append(
            {
                "id": 1,
                "user": {"login": "mallory", "type": "User"},
                "body": f"<!-- lgtm-tree-sha:{TREE_A} -->",
                "created_at": "2026-01-01T00:00:00Z",
            }
        )
        handle_sync(api, 7, "pull_request_target", "synchronize")
        self.assertIn(LGTM_LABEL, api.removed_labels)

    def test_cancel_clears_marker_so_manual_readd_fails_closed(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "bob", "/lgtm")
        fire(api, "bob", "/lgtm cancel")
        api.pr["labels"].append({"name": LGTM_LABEL})
        api.labels = api.pr["labels"]
        handle_sync(api, 7, "pull_request_target", "labeled")
        self.assertIn(LGTM_LABEL, api.removed_labels)

    def test_manual_lgtm_label_without_marker_removed_on_labeled(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_A)
        handle_sync(api, 7, "pull_request_target", "labeled")
        self.assertIn(LGTM_LABEL, api.removed_labels)

    def test_wip_label_added_and_removed(self):
        api = FakeHandlerAPI(make_pr(title="WIP: feature"))
        handle_sync(api, 7, "pull_request_target", "edited")
        self.assertIn(WIP_LABEL, api.added_labels)
        api = FakeHandlerAPI(make_pr(labels=[WIP_LABEL], title="feature"))
        handle_sync(api, 7, "pull_request_target", "edited")
        self.assertIn(WIP_LABEL, api.removed_labels)

    def test_review_sync_recomputes_approved(self):
        api = FakeHandlerAPI(make_pr(author="dave"))
        handle_sync(api, 7, "pull_request_review", "submitted")
        self.assertNotIn(APPROVED_LABEL, [l["name"] for l in api.pr["labels"]])
        api.reviews.append(
            {"id": 4, "user": {"login": "alice", "type": "User"}, "state": "APPROVED", "body": "", "submitted_at": "2026-01-01T00:00:00Z"}
        )
        handle_sync(api, 7, "pull_request_review", "submitted")
        self.assertIn(APPROVED_LABEL, api.added_labels)
        self.assertIn(APPROVED_LABEL, [l["name"] for l in api.pr["labels"]])


class HandlerReviewFixTests(unittest.TestCase):
    def test_label_names_case_insensitive(self):
        from pr_bot.handler import label_names

        self.assertEqual(label_names({"labels": [{"name": "LGTM"}, {"name": "Approved"}]}), {"lgtm", "approved"})

    def test_post_once_ignores_spoofed_prefix(self):
        from pr_bot.handler import post_once

        api = FakeHandlerAPI(make_pr())
        api.comments.append({"id": 1, "user": {"login": "mallory", "type": "User"}, "body": "prefix: fake", "created_at": "2026-01-01T00:00:00Z"})
        self.assertTrue(post_once(api, 7, "prefix:", "real notice"))
        self.assertEqual(len(api.comments), 2)

    def test_cc_422_is_reported_not_crashed(self):
        from repo_agent.github_api import GitHubError
        from pr_bot.handler import handle_comment

        class RejectingAPI(FakeHandlerAPI):
            def request_reviewers(self, number, users):
                raise GitHubError(422, "not a collaborator")

        api = RejectingAPI(make_pr())
        fire(api, "bob", "/cc @outsider")
        self.assertTrue(any("could not request review" in c["body"] for c in api.comments))

    def test_review_body_commands_are_dispatched(self):
        api = FakeHandlerAPI(make_pr())
        event = {"review": {"user": {"login": "bob", "type": "User"}, "body": "/lgtm", "state": "COMMENTED"}}
        handle_sync(api, 7, "pull_request_review", "submitted", event=event)
        self.assertIn(LGTM_LABEL, api.added_labels)


class SecondReviewFixTests(unittest.TestCase):
    def test_dismissed_review_does_not_reexecute_commands(self):
        api = FakeHandlerAPI(make_pr())
        event = {"review": {"user": {"login": "bob", "type": "User"}, "body": "/lgtm", "state": "DISMISSED"}}
        handle_sync(api, 7, "pull_request_review", "dismissed", event=event)
        self.assertNotIn(LGTM_LABEL, api.added_labels)

    def test_closed_pr_commands_ignored(self):
        pr = make_pr()
        pr["state"] = "closed"
        api = FakeHandlerAPI(pr)
        fire(api, "bob", "/lgtm")
        self.assertEqual(api.added_labels, [])

    def test_owners_parse_error_removes_approved_label(self):
        api = FakeHandlerAPI(make_pr(labels=[APPROVED_LABEL]), owners_text="approvers: [bad\n")
        handle_sync(api, 7, "pull_request_target", "labeled")
        self.assertIn(APPROVED_LABEL, api.removed_labels)

    def test_wip_word_in_middle_of_title_not_wip(self):
        api = FakeHandlerAPI(make_pr(title="fix: WIP label detection"))
        handle_sync(api, 7, "pull_request_target", "edited")
        self.assertNotIn(WIP_LABEL, api.added_labels)


class RenameApprovalTests(unittest.TestCase):
    def test_rename_requires_approval_from_both_paths_owners(self):
        class RenameAPI(FakeHandlerAPI):
            def __init__(self, pr):
                super().__init__(pr)
                self.files = [{"filename": "docs/policy.yaml", "previous_filename": "security/policy.yaml"}]

            def list_pull_files_all(self, number):
                return self.files

            def get_contents(self, path, ref):
                return {
                    "security/OWNERS": "approvers:\n  - alice\n",
                    "docs/OWNERS": "approvers:\n  - bob\n",
                }.get(path)

        api = RenameAPI(make_pr(author="dave"))
        fire(api, "alice", "/approve")
        self.assertNotIn(APPROVED_LABEL, api.added_labels)
        fire(api, "bob", "/approve")
        self.assertIn(APPROVED_LABEL, api.added_labels)


class ThirdReviewFixTests(unittest.TestCase):
    def test_review_lgtm_on_older_commit_rejected(self):
        class OldCommitAPI(FakeHandlerAPI):
            def get_commit(self, ref):
                if ref == "oldsha":
                    return {"commit": {"tree": {"sha": TREE_A}}}
                return {"commit": {"tree": {"sha": TREE_B}}}

        api = OldCommitAPI(make_pr(), tree=TREE_B)
        event = {"review": {"user": {"login": "bob", "type": "User"}, "body": "/lgtm",
                            "state": "COMMENTED", "commit_id": "oldsha"}}
        handle_sync(api, 7, "pull_request_review", "submitted", event=event)
        self.assertNotIn(LGTM_LABEL, api.added_labels)

    def test_tree_change_on_non_sync_event_still_requests_review(self):
        api = FakeHandlerAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_B)
        api.comments.append({"id": 1, "user": {"login": "github-actions[bot]", "type": "Bot"},
                             "body": f"<!-- lgtm-tree-sha:{TREE_A} -->", "created_at": "2026-01-01T00:00:00Z"})
        api.pr["assignees"] = [{"login": "bob", "type": "User"}]
        handle_sync(api, 7, "issue_comment", "created")
        self.assertIn(LGTM_LABEL, api.removed_labels)
        self.assertEqual(api.requested_reviewers, ["bob"])

    def test_owners_github_error_removes_approved(self):
        from repo_agent.github_api import GitHubError

        class FailingAPI(FakeHandlerAPI):
            def get_contents(self, path, ref):
                raise GitHubError(500, "boom")

        api = FailingAPI(make_pr(labels=[APPROVED_LABEL]))
        handle_sync(api, 7, "pull_request_target", "labeled")
        self.assertIn(APPROVED_LABEL, api.removed_labels)


class MarkerDeleteFailureTests(unittest.TestCase):
    def test_delete_failure_falls_back_to_cleared_sentinel(self):
        from repo_agent.github_api import GitHubError
        from pr_bot.approvals import marker_tree_sha

        class FailingDeleteAPI(FakeHandlerAPI):
            def delete_comment(self, comment_id):
                raise GitHubError(500, "boom")

        api = FailingDeleteAPI(make_pr(labels=[LGTM_LABEL]), tree=TREE_B)
        api.comments.append({
            "id": 1,
            "user": {"login": "github-actions[bot]", "type": "Bot"},
            "body": f"LGTM label has been added.  <details>Git tree hash: {TREE_A}</details>",
            "created_at": "2026-01-01T00:00:00Z",
        })
        handle_sync(api, 7, "pull_request_target", "synchronize")
        self.assertIn(LGTM_LABEL, api.removed_labels)
        self.assertIsNone(marker_tree_sha(api.comments))
        self.assertTrue(any("New changes are detected" in c["body"] for c in api.comments))


class CcAggregationTests(unittest.TestCase):
    def test_cc_multiple_users_one_request_and_one_error(self):
        from repo_agent.github_api import GitHubError

        class RejectingAPI(FakeHandlerAPI):
            def __init__(self, pr):
                super().__init__(pr)
                self.review_calls = []

            def request_reviewers(self, number, users):
                self.review_calls.append(list(users))
                raise GitHubError(422, "not a collaborator")

        api = RejectingAPI(make_pr())
        fire(api, "bob", "/cc @outsider1 @outsider2 please take a look")
        self.assertEqual(
            api.review_calls,
            [["outsider1", "outsider2"], ["outsider1"], ["outsider2"]],
        )
        errors = [c for c in api.comments if "could not request review" in c["body"]]
        self.assertEqual(len(errors), 1)
        self.assertIn("outsider1, outsider2", errors[0]["body"])

    def test_cc_mentions_with_prose_requests_only_mentions(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "bob", "/cc @bob @carol please check")
        self.assertEqual(api.requested_reviewers, ["bob", "carol"])

    def test_cc_partial_invalid_user_reports_only_failed(self):
        from repo_agent.github_api import GitHubError

        class PartialAPI(FakeHandlerAPI):
            def request_reviewers(self, number, users):
                if "outsider" in users:
                    raise GitHubError(422, "not a collaborator")
                self.requested_reviewers.extend(users)

        api = PartialAPI(make_pr())
        fire(api, "bob", "/cc @bob @outsider please check")
        self.assertEqual(api.requested_reviewers, ["bob"])
        errors = [c for c in api.comments if "could not request review" in c["body"]]
        self.assertEqual(len(errors), 1)
        self.assertIn("from outsider", errors[0]["body"])
        self.assertNotIn("from bob", errors[0]["body"])

    def test_assign_aggregation(self):
        api = FakeHandlerAPI(make_pr())
        fire(api, "bob", "/assign @carol @dave please")
        self.assertEqual(api.assignees, ["carol", "dave"])


if __name__ == "__main__":
    unittest.main()
