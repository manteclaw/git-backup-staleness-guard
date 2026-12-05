#!/usr/bin/env python3
"""git-backup-staleness-guard — alert when a repo's last commit goes stale.

A backup that silently stopped is worse than no backup at all: you only
find out when you reach for it. This tool checks one or more local git
repos and reports whether the newest commit (or, in push mode, the newest
*pushed* commit) is older than a configurable threshold. It exits non-zero
when anything is stale, so it drops straight into cron, CI, or a shell
prompt check.

Optionally — and only when you explicitly ask — it can auto-commit a dirty
working tree so an unattended machine keeps snapshotting its own work.
Auto-commit is OFF by default and never pushes.

Stdlib-only Python 3; git is driven via subprocess.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_THRESHOLD_HOURS = 48.0
AUTO_COMMIT_MESSAGE = "auto-commit by git-backup-staleness-guard"


# --------------------------------------------------------------------------
# git helpers
# --------------------------------------------------------------------------

def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=check,
    )


def _is_repo(path: Path) -> bool:
    if not path.is_dir():
        return False
    r = _git(path, "rev-parse", "--git-dir", check=False)
    return r.returncode == 0


def _head_commit_time(repo: Path) -> int | None:
    """Committer timestamp of HEAD, or None if the repo has no commits."""
    r = _git(repo, "log", "-1", "--format=%ct", check=False)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    return int(r.stdout.strip())


def _upstream_state(repo: Path) -> tuple[str | None, bool]:
    """Return (upstream ref, head_is_fully_pushed). upstream None = no upstream."""
    r = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}",
             check=False)
    if r.returncode != 0:
        return None, False
    upstream = r.stdout.strip()
    counts = _git(repo, "rev-list", "--left-right", "--count", "HEAD...@{upstream}",
                  check=False)
    if counts.returncode != 0:
        return upstream, False
    ahead = int(counts.stdout.split()[0])
    return upstream, ahead == 0


def _is_dirty(repo: Path) -> bool:
    r = _git(repo, "status", "--porcelain", check=False)
    return r.returncode == 0 and bool(r.stdout.strip())


def _auto_commit(repo: Path, message: str) -> bool:
    """Stage everything and commit. Returns True if a commit was created."""
    if not _is_dirty(repo):
        return False
    _git(repo, "add", "-A")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
    _git(repo, "commit", "-m", f"{message} ({stamp})")
    return True


# --------------------------------------------------------------------------
# core check
# --------------------------------------------------------------------------

def humanize_age(seconds: float) -> str:
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def repo_status(path: str | Path, threshold_seconds: float,
                mode: str = "commit", now: float | None = None) -> dict:
    """Status dict for one repo. Status is one of OK / STALE / UNPUSHED /
    NO-COMMITS / NO-UPSTREAM / ERROR."""
    now = time.time() if now is None else now
    p = Path(path).expanduser()
    result = {
        "repo": str(p),
        "mode": mode,
        "status": "ERROR",
        "last_commit_ts": None,
        "age_seconds": None,
        "age_human": None,
        "threshold_seconds": threshold_seconds,
        "dirty": None,
        "detail": "",
    }
    if not p.is_dir():
        result["detail"] = "path does not exist or is not a directory"
        return result
    if not _is_repo(p):
        result["detail"] = "not a git repository"
        return result

    result["dirty"] = _is_dirty(p)
    head_ts = _head_commit_time(p)
    if head_ts is None:
        result["status"] = "NO-COMMITS"
        result["detail"] = "repository has no commits yet"
        return result

    if mode == "push":
        upstream, fully_pushed = _upstream_state(p)
        if upstream is None:
            result["status"] = "NO-UPSTREAM"
            result["last_commit_ts"] = head_ts
            result["detail"] = "HEAD has no upstream branch; nothing is backed up remotely"
            return result
        up_ts_r = _git(p, "log", "-1", "--format=%ct", upstream, check=False)
        ref_ts = int(up_ts_r.stdout.strip()) if up_ts_r.stdout.strip() else head_ts
        result["last_commit_ts"] = ref_ts
        age = now - ref_ts
        result["age_seconds"] = age
        result["age_human"] = humanize_age(age)
        if not fully_pushed:
            result["status"] = "UNPUSHED"
            result["detail"] = "HEAD has commits that are not on the upstream branch"
        elif age > threshold_seconds:
            result["status"] = "STALE"
            result["detail"] = "newest pushed commit is older than the threshold"
        else:
            result["status"] = "OK"
        return result

    # commit mode (default)
    result["last_commit_ts"] = head_ts
    age = now - head_ts
    result["age_seconds"] = age
    result["age_human"] = humanize_age(age)
    if age > threshold_seconds:
        result["status"] = "STALE"
        result["detail"] = "newest commit is older than the threshold"
    else:
        result["status"] = "OK"
    return result


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict):
        raise ValueError("config must be a JSON object")
    return cfg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Alert when a git repo's last commit (or last push) is "
                    "older than a threshold. Exit 0 = all OK, 1 = stale, "
                    "2 = error.")
    ap.add_argument("repos", nargs="*", help="repo paths to check")
    ap.add_argument("--config", help="JSON config file: "
                    '{"repos": [...], "threshold_hours": 48, '
                    '"mode": "commit", "auto_commit": false}')
    ap.add_argument("--threshold-hours", type=float, default=None,
                    help=f"max allowed commit age in hours "
                         f"(default {DEFAULT_THRESHOLD_HOURS:g})")
    ap.add_argument("--mode", choices=["commit", "push"], default=None,
                    help="commit: age of HEAD commit. push: HEAD must be fully "
                         "pushed and the newest pushed commit within threshold.")
    ap.add_argument("--auto-commit", action="store_true",
                    help="OPT-IN: if a repo's working tree is dirty, stage "
                         "everything and commit before checking. Never pushes. "
                         "Off by default.")
    ap.add_argument("--auto-commit-message", default=AUTO_COMMIT_MESSAGE,
                    help="commit message for --auto-commit")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args(argv)

    cfg: dict = {}
    if args.config:
        try:
            cfg = load_config(args.config)
        except (OSError, ValueError) as exc:
            print(f"error: cannot load config: {exc}", file=sys.stderr)
            return 2

    repos = list(cfg.get("repos", [])) + list(args.repos)
    if not repos:
        ap.error("no repos given (pass paths or --config)")

    threshold_hours = args.threshold_hours
    if threshold_hours is None:
        threshold_hours = float(cfg.get("threshold_hours", DEFAULT_THRESHOLD_HOURS))
    threshold_seconds = threshold_hours * 3600
    mode = args.mode or cfg.get("mode", "commit")
    auto_commit = args.auto_commit or bool(cfg.get("auto_commit", False))

    results = []
    committed = []
    for repo in repos:
        p = Path(repo).expanduser()
        if auto_commit and _is_repo(p) and _auto_commit(p, args.auto_commit_message):
            committed.append(str(p))
        results.append(repo_status(p, threshold_seconds, mode=mode))

    if args.json:
        print(json.dumps({"results": results, "auto_committed": committed},
                         indent=2))
    else:
        for r in results:
            age = r["age_human"] if r["age_human"] is not None else "-"
            dirty = " dirty" if r["dirty"] else ""
            line = f"{r['status']:<10} {r['repo']}  last-commit-age={age}{dirty}"
            if r["detail"]:
                line += f"  ({r['detail']})"
            print(line)
        for c in committed:
            print(f"AUTO-COMMIT {c}")

    if any(r["status"] == "ERROR" for r in results):
        return 2
    if any(r["status"] != "OK" for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
