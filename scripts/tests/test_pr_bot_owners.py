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


if __name__ == "__main__":
    unittest.main()
