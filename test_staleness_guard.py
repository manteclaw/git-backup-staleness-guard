#!/usr/bin/env python3
"""Self-tests for staleness-guard.py.

Builds real temporary git repos (fresh, backdated, dirty, cloned with an
upstream) and checks statuses and exit codes end to end. Uses only fake
identities and throwaway data.

Run:  python3 test_staleness_guard.py
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("staleness_guard",
                                              HERE / "staleness-guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test User",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test User",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(cwd, *args, env_extra=None, check=True):
    env = {**GIT_ENV, **(env_extra or {})}
    return subprocess.run(["git", "-C", str(cwd), *args],
                          capture_output=True, text=True, env=env, check=check)


def make_repo(path: Path, commit_date: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    # Local identity, as any real repo used with auto-commit would have.
    git(path, "config", "user.name", "Test User")
    git(path, "config", "user.email", "test@example.com")
    (path / "file.txt").write_text("hello\n", encoding="utf-8")
    git(path, "add", "file.txt")
    env = {}
    if commit_date:
        env = {"GIT_AUTHOR_DATE": commit_date, "GIT_COMMITTER_DATE": commit_date}
    git(path, "commit", "-q", "-m", "initial commit", env_extra=env)
    return path


class StalenessGuardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_fresh_repo_is_ok(self):
        repo = make_repo(self.tmp / "fresh")
        st = guard.repo_status(repo, threshold_seconds=48 * 3600)
        self.assertEqual(st["status"], "OK")
        self.assertFalse(st["dirty"])

    def test_backdated_repo_is_stale(self):
        repo = make_repo(self.tmp / "old", commit_date="2020-01-01T00:00:00")
        st = guard.repo_status(repo, threshold_seconds=48 * 3600)
        self.assertEqual(st["status"], "STALE")
        self.assertGreater(st["age_seconds"], 48 * 3600)

    def test_empty_repo_reports_no_commits(self):
        repo = self.tmp / "empty"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        st = guard.repo_status(repo, threshold_seconds=3600)
        self.assertEqual(st["status"], "NO-COMMITS")

    def test_missing_path_is_error(self):
        st = guard.repo_status(self.tmp / "nope", threshold_seconds=3600)
        self.assertEqual(st["status"], "ERROR")

    def test_dirty_tree_flagged_but_not_committed_by_default(self):
        repo = make_repo(self.tmp / "dirty")
        head_before = git(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "file.txt").write_text("changed\n", encoding="utf-8")
        st = guard.repo_status(repo, threshold_seconds=48 * 3600)
        self.assertTrue(st["dirty"])
        head_after = git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(head_before, head_after)

    def test_auto_commit_cleans_dirty_tree(self):
        repo = make_repo(self.tmp / "auto")
        head_before = git(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "new.txt").write_text("work in progress\n", encoding="utf-8")
        self.assertTrue(guard._auto_commit(repo, "test auto-commit"))
        head_after = git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(head_before, head_after)
        st = guard.repo_status(repo, threshold_seconds=48 * 3600)
        self.assertEqual(st["status"], "OK")
        self.assertFalse(st["dirty"])

    def test_push_mode_unpushed_then_ok(self):
        origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)],
                       check=True, env=GIT_ENV)
        work = make_repo(self.tmp / "work")
        git(work, "remote", "add", "origin", str(origin))
        git(work, "push", "-q", "-u", "origin", "main")
        st = guard.repo_status(work, threshold_seconds=48 * 3600, mode="push")
        self.assertEqual(st["status"], "OK")

        (work / "file.txt").write_text("unpushed work\n", encoding="utf-8")
        git(work, "commit", "-q", "-a", "-m", "not pushed yet")
        st = guard.repo_status(work, threshold_seconds=48 * 3600, mode="push")
        self.assertEqual(st["status"], "UNPUSHED")

    def test_push_mode_no_upstream(self):
        repo = make_repo(self.tmp / "local-only")
        st = guard.repo_status(repo, threshold_seconds=48 * 3600, mode="push")
        self.assertEqual(st["status"], "NO-UPSTREAM")

    def test_main_exit_codes_and_json(self):
        fresh = make_repo(self.tmp / "fresh2")
        old = make_repo(self.tmp / "old2", commit_date="2020-01-01T00:00:00")

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main([str(fresh)])
        self.assertEqual(code, 0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main([str(old)])
        self.assertEqual(code, 1)
        self.assertIn("STALE", buf.getvalue())

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main(["--json", str(fresh), str(old)])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        statuses = {r["repo"]: r["status"] for r in payload["results"]}
        self.assertEqual(statuses[str(fresh)], "OK")
        self.assertEqual(statuses[str(old)], "STALE")

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = guard.main([str(self.tmp / "missing")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
