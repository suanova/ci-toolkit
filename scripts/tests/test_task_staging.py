import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from repo_agent import gitutil
from repo_agent.task import TaskError, _stage_agent_changes


class TaskStagingTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="repo-agent-task-staging-test-")
        gitutil.git(self.repo, "init", "-q")
        gitutil.git(self.repo, "config", "user.name", "Test")
        gitutil.git(self.repo, "config", "user.email", "test@example.com")
        self.write("keep.txt", "keep\n")
        self.write("remove.txt", "remove\n")
        self.write("dir/inner.txt", "inner\n")
        gitutil.git(self.repo, "add", "-A")
        gitutil.git(self.repo, "commit", "-q", "-m", "base")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def write(self, name, content):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)

    def staged_names(self):
        return gitutil.git(
            self.repo, "diff", "--cached", "--name-status"
        ).stdout.splitlines()

    def test_deleted_files_are_removed_and_staged(self):
        self.write("keep.txt", "changed\n")
        _stage_agent_changes(self.repo, {"resolved_files": [], "deleted_files": ["remove.txt"]})
        self.assertFalse(os.path.exists(os.path.join(self.repo, "remove.txt")))
        status = self.staged_names()
        self.assertIn("D\tremove.txt", status)
        self.assertIn("M\tkeep.txt", status)

    def test_deleted_files_expands_directory(self):
        _stage_agent_changes(self.repo, {"deleted_files": ["dir"]})
        self.assertFalse(os.path.exists(os.path.join(self.repo, "dir", "inner.txt")))
        self.assertIn("D\tdir/inner.txt", self.staged_names())

    def test_deleted_files_rejects_directory_without_tracked_files(self):
        os.makedirs(os.path.join(self.repo, "scratch"))
        with self.assertRaises(TaskError):
            _stage_agent_changes(self.repo, {"deleted_files": ["scratch"]})

    def test_deleted_files_rejects_missing_path(self):
        with self.assertRaises(TaskError):
            _stage_agent_changes(self.repo, {"deleted_files": ["missing.txt"]})

    def test_deleted_files_rejects_overlap(self):
        with self.assertRaises(TaskError):
            _stage_agent_changes(
                self.repo, {"resolved_files": ["remove.txt"], "deleted_files": ["remove.txt"]}
            )


if __name__ == "__main__":
    unittest.main()
