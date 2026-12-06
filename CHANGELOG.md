# Changelog

## 0.1.1 — 2026-12-06

Rewrote the README — it doubles as the PyPI description, and the old one read
like marketing copy. Now it opens with the actual problem, shows real output,
and explains what the checks do in plain terms. Documentation only, no code
changes.

## 0.1.0 — 2026-12-06

First release. Four checks, one command:

- **`git`** — dirty / unpushed / behind / stale / no remote
- **`tests`** — actually runs pytest (or tox / `make test`) per repo, cached by
  commit hash + dependency-manifest mtimes + worktree fingerprint, so a stale
  pass can never mask a real failure
- **`deps`** — pip-audit vulnerabilities (`requirements.txt`, or project mode:
  pyproject / Pipfile / poetry) + outdated packages in the repo venv
- **`gaps`** — missing README / LICENSE / test files

Also: parallel scans with per-check timeouts, SQLite result cache, rich table
(auto-compact on narrow terminals), `--json`, `--attention`, `--strict`,
exit codes for cron/hooks, `python -m isitbroken`.
