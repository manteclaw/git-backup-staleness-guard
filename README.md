# git-backup-staleness-guard

Alert when a git repo's last commit — or last successful push — is older
than a threshold you set.

A backup that silently stopped is worse than no backup at all: the cron
job died, the laptop was replaced, the push started failing — and you only
find out the day you reach for the backup. This guard makes the silence
loud. Run it from cron, CI, or a shell check; it prints one line per repo
with a clear `OK` / `STALE` status and exits non-zero when anything is
stale.

## What's in here

| File | What it does |
|---|---|
| `staleness-guard.py` | The checker. Commit mode (age of HEAD) and push mode (HEAD fully pushed + newest pushed commit within threshold), JSON output, optional config file, opt-in auto-commit. |
| `test_staleness_guard.py` | Self-tests. Builds real temporary git repos (fresh, backdated, dirty, cloned with an upstream) and verifies statuses and exit codes. |

## Quick start

```bash
# Check two repos against the default 48h threshold:
python3 staleness-guard.py ~/myproject ~/notes

# Tighter threshold, machine-readable output:
python3 staleness-guard.py --threshold-hours 24 --json ~/myproject

# Push mode: a commit that never left the machine does not count:
python3 staleness-guard.py --mode push ~/myproject

# Config file for a fleet of repos:
python3 staleness-guard.py --config guard-config.json
```

Example output:

```
OK         /home/user/myproject  last-commit-age=3h 12m
STALE      /home/user/notes  last-commit-age=9d 4h  (newest commit is older than the threshold)
```

Exit codes: `0` = everything OK, `1` = something is stale / unpushed /
has no commits, `2` = a path errored (missing, not a git repo, bad config).

Cron, hourly, yell only when it matters:

```cron
7 * * * * python3 /path/to/staleness-guard.py --threshold-hours 48 ~/myproject ~/notes || echo "backup staleness check failed"
```

## Config file

```json
{
  "repos": ["~/myproject", "~/notes"],
  "threshold_hours": 48,
  "mode": "commit",
  "auto_commit": false
}
```

Command-line flags override the config file.

## Auto-commit (opt-in, off by default)

`--auto-commit` stages **everything** in a dirty working tree and commits
it (message: `auto-commit by git-backup-staleness-guard`, plus a timestamp)
before the staleness check runs. It exists for unattended machines that
should keep snapshotting their own work even when nobody remembers to
commit.

Be clear-eyed about what it does:

- It is **off by default** and only runs when you pass the flag (or set
  `"auto_commit": true` in the config).
- It commits whatever is in the tree — including files you may not want in
  history. Keep your `.gitignore` honest.
- It **never pushes**. Combine it with `--mode push` if you want an alert
  when those auto-commits stop reaching the remote.

## Limits

- Stdlib-only Python 3.9+; drives the `git` CLI via subprocess, so git
  must be installed and on `PATH`.
- Commit mode measures the newest commit's *committer* date. A repo that
  is actively used but rarely committed will read as stale — that is the
  point, but tune the threshold to your workflow.
- Push mode needs an upstream configured for the current branch
  (`git push -u`). No upstream is reported as `NO-UPSTREAM`, not `OK`.
- It checks local state only. It does not verify that a remote is
  reachable, that a pushed backup is restorable, or that anyone reads the
  alert — wire the exit code to something that reaches a human.
- Auto-commit uses your existing git identity config; it does not set one.

## License

MIT — see `LICENSE`.

---
<!-- manteclaw-funnel -->
**More from Manteclaw:** free MCP server with 100 tools (no API key) — add `https://manteclaw-mcp-lite.fly.dev/mcp` to your MCP client. Paid per-call x402 APIs (signed receipts, five chains): https://manteclaw-x402.fly.dev/ · Offline dev-tool bundles: [Protocol Dev Toolkit](https://payhip.com/b/ek1vQ) and more at https://payhip.com/Manteclaw
