import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.owners import (
    OwnersParseError,
    ancestor_dirs,
    owners_for_files,
    parse_owners,
    union_owners,
)


class FakeContentsApi:
    def __init__(self, files):
        self.files = files
        self.calls = []

    def get_contents(self, path, ref):
        self.calls.append((path, ref))
        return self.files.get(path)


class OwnersParserTests(unittest.TestCase):
    def test_parse_lists_comments_and_lowercase(self):
        owners = parse_owners(
            """
# owners
approvers:
  - Zhujian7  # comment
  - "@Alice"
reviewers: [Bob, 'carol']
"""
        )
        self.assertEqual(owners.approvers, {"zhujian7", "alice"})
        self.assertEqual(owners.reviewers, {"bob", "carol"})
        self.assertEqual(owners.lgtm_capable, {"zhujian7", "alice", "bob", "carol"})

    def test_rejects_unsupported_syntax(self):
        with self.assertRaises(OwnersParseError):
            parse_owners("filters:\n  - foo\n")
        with self.assertRaises(OwnersParseError):
            parse_owners("approvers:\n\t- foo\n")
        with self.assertRaises(OwnersParseError):
            parse_owners("approvers:\n  - foo\napprovers:\n  - bar\n")
        with self.assertRaises(OwnersParseError):
            parse_owners("approvers:\n  nested: value\n")
        with self.assertRaises(OwnersParseError):
            parse_owners("approvers:\n  - [a, b]\n")

    def test_hierarchy_and_base_ref(self):
        api = FakeContentsApi(
            {
                "OWNERS": "approvers:\n  - root\n",
                "a/OWNERS": "reviewers:\n  - sub\n",
                "a/.github/OWNERS": "approvers:\n  - ignored\n",
            }
        )
        result = owners_for_files(api, "base-sha", ["a/b/file.txt", "root.txt"])
        self.assertEqual(result["a/b/file.txt"].approvers, {"root"})
        self.assertEqual(result["a/b/file.txt"].reviewers, {"sub"})
        self.assertEqual(result["root.txt"].approvers, {"root"})
        self.assertEqual(result["root.txt"].reviewers, set())
        self.assertTrue(all(ref == "base-sha" for _, ref in api.calls))
        merged = union_owners(result)
        self.assertEqual(merged.approvers, {"root"})
        self.assertEqual(merged.reviewers, {"sub"})

    def test_github_owners_fallback_and_missing(self):
        api = FakeContentsApi({".github/OWNERS": "approvers:\n  - root\n"})
        result = owners_for_files(api, "main", ["a/file.txt"])
        self.assertEqual(result["a/file.txt"].approvers, {"root"})
        empty = owners_for_files(FakeContentsApi({}), "main", ["a/file.txt"])
        self.assertEqual(empty["a/file.txt"].approvers, set())
        self.assertEqual(ancestor_dirs("a/b/c.txt"), [".", "a", "a/b"])


class OwnersUnindentedTests(unittest.TestCase):
    def test_unindented_sequence_items(self):
        owners = parse_owners("approvers:\n- alice\nreviewers:\n- bob\n")
        self.assertEqual(owners.approvers, {"alice"})
        self.assertEqual(owners.reviewers, {"bob"})


class OwnersDashTests(unittest.TestCase):
    def test_dash_without_space_rejected(self):
        with self.assertRaises(OwnersParseError):
            parse_owners("approvers:\n-alice\n")


class EmeritusAndSubdirOwnersTests(unittest.TestCase):
    def test_emeritus_approvers_is_ignored(self):
        owners = parse_owners(
            "approvers:\n  - alice\nreviewers:\n  - bob\n"
            "emeritus_approvers:\n  - carol\n"
        )
        self.assertEqual(owners.approvers, {"alice"})
        self.assertEqual(owners.reviewers, {"bob"})
        self.assertNotIn("carol", owners.lgtm_capable)
        inline = parse_owners("approvers: [alice]\nemeritus_approvers: [carol]\n")
        self.assertEqual(inline.approvers, {"alice"})
        self.assertNotIn("carol", inline.lgtm_capable)
        empty = parse_owners("approvers: [alice]\nemeritus_approvers: []\n")
        self.assertEqual(empty.approvers, {"alice"})

    def test_unsupported_subdir_owners_falls_back_to_ancestors(self):
        api = FakeContentsApi({
            "OWNERS": "approvers:\n  - alice\n",
            "deployments/OWNERS": "filters:\n  - path: foo\n",
        })
        result = owners_for_files(api, "main", ["deployments/a.yml"])
        self.assertEqual(result["deployments/a.yml"].approvers, {"alice"})

    def test_malformed_root_owners_still_fails_closed(self):
        api = FakeContentsApi({"OWNERS": "filters:\n  - path: foo\n"})
        with self.assertRaises(OwnersParseError):
            owners_for_files(api, "main", ["a.yml"])
        api = FakeContentsApi({".github/OWNERS": "filters:\n  - path: foo\n"})
        with self.assertRaises(OwnersParseError):
            owners_for_files(api, "main", ["a.yml"])


if __name__ == "__main__":
    unittest.main()
