import os
import shutil
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from repo_agent import gitutil
from repo_agent.resolve import _attempt, mark_action_comment_in_progress


class ResolveFlowTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="repo-agent-resolve-test-")
        gitutil.git(self.repo, "init", "-q")
        gitutil.git(self.repo, "config", "user.name", "Test")
        gitutil.git(self.repo, "config", "user.email", "test@example.com")
        self.write("file.txt", "line1\nbase\nline3\n")
        gitutil.git(self.repo, "add", "file.txt")
        gitutil.git(self.repo, "commit", "-q", "-m", "base")
        base_sha = gitutil.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        gitutil.git(self.repo, "checkout", "-q", "-b", "target")
        self.write("file.txt", "line1\ntarget\nline3\n")
        gitutil.git(self.repo, "add", "file.txt")
        gitutil.git(self.repo, "commit", "-q", "-m", "target change")
        target_sha = gitutil.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        gitutil.git(self.repo, "update-ref", "refs/remotes/origin/release-2.0", target_sha)
        gitutil.git(self.repo, "checkout", "-q", "-b", "source", base_sha)
        self.write("file.txt", "line1\nsource\nline3\n")
        gitutil.git(self.repo, "add", "file.txt")
        gitutil.git(self.repo, "commit", "-q", "-m", "source change")
        self.source_sha = gitutil.git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.agent = os.path.join(self.repo, "fake_claude.py")
        with open(self.agent, "w", encoding="utf-8") as fh:
            fh.write(f"""#!{sys.executable}
import json, pathlib
for path in pathlib.Path('.').rglob('*'):
    if not path.is_file() or '.git' in path.parts:
        continue
    try:
        text = path.read_text()
    except Exception:
        continue
    if '<<<<<<<' in text:
        path.write_text('line1\\nsource\\nline3\\n')
print(json.dumps({{"type": "result", "structured_output": {{"status": "success", "summary": "resolved fake"}}}}))
""")
        os.chmod(self.agent, os.stat(self.agent).st_mode | stat.S_IEXEC)

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def write(self, name, content):
        with open(os.path.join(self.repo, name), "w", encoding="utf-8") as fh:
            fh.write(content)

    def test_attempt_resolves_conflict(self):
        llm = {"base_url": "https://example.invalid", "model": "m", "api_key": "k"}
        ok, state, wt, summary, resolved = _attempt(
            self.repo,
            "owner/repo",
            "release-2.0",
            [self.source_sha],
            1,
            "PR title",
            self.agent,
            llm,
            "",
            "",
        )
        try:
            self.assertTrue(ok, state)
            self.assertEqual(state, "resolved")
            self.assertEqual(resolved, ["file.txt"])
            with open(os.path.join(wt, "file.txt"), encoding="utf-8") as fh:
                self.assertIn("source", fh.read())
            message = gitutil.commit_message(wt, "HEAD")
            self.assertIn(f"(cherry picked from commit {self.source_sha})", message)
            self.assertIn("Assisted-by: Claude Code", message)
            self.assertIn("resolved fake", summary)
        finally:
            if wt:
                gitutil.worktree_remove(self.repo, wt)

    def test_attempt_without_llm_fails_cleanup(self):
        ok, reason, wt, _summary, _resolved = _attempt(
            self.repo,
            "owner/repo",
            "release-2.0",
            [self.source_sha],
            1,
            "PR title",
            self.agent,
            {"base_url": "", "model": "", "api_key": ""},
            "",
            "",
        )
        self.assertFalse(ok)
        self.assertIn("not configured", reason)
        self.assertEqual(wt, "")


class ResolveCommentTests(unittest.TestCase):
    def test_mark_action_failure_comment_in_progress(self):
        class FakeApi:
            def __init__(self):
                self.comments = [
                    {
                        "id": 11,
                        "user": {"login": "suanova-bot[bot]"},
                        "body": "Backport-action failed... unable to cherry-pick ... run-1",
                    },
                    {
                        "id": 12,
                        "user": {"login": "someone"},
                        "body": "Backport-action unable to cherry-pick run-1",
                    },
                ]
                self.updated = []

            def list_issue_comments(self, number):
                return self.comments

            def update_comment(self, comment_id, body):
                self.updated.append((comment_id, body))

        api = FakeApi()
        mark_action_comment_in_progress(api, 7, "run-1", ["release-2.1"])
        self.assertEqual(len(api.updated), 1)
        comment_id, body = api.updated[0]
        self.assertEqual(comment_id, 11)
        self.assertIn("`release-2.1`", body)
        self.assertIn("encountered conflicts", body)
        self.assertIn("attempting automatic resolution", body)


if __name__ == "__main__":
    unittest.main()
