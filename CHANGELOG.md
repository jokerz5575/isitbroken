# Changelog

## 0.2.0 — 2026-12-07

New **`ci`** check — the fourth question ("is CI red?") finally has an
answer:

- **`ci`** — last GitHub Actions run for the current branch, matched to your
  exact commit: `passed 2d ago` / `failed 171d ago` / `run in progress` /
  `no run for HEAD` / `runs skipped`. Uses `GH_TOKEN`/`GITHUB_TOKEN` or the
  token `gh` already holds, anonymous on public repos. Every unknowable
  state — no workflows, non-GitHub remote, rate limited, offline — reports
  `skip`, never a guess. Conclusive verdicts cache by commit hash; a push is
  what triggers a run, so the key is exact.
- `--no-ci` flag, symmetric with `--no-tests` / `--no-deps`.
- The dogfood CI job now passes `GITHUB_TOKEN` so the self-scan can query
  the API with auth.

Testing it on my own repos turned up `nucleus` (CI red for 171 days) and
`ShieldCrypt` (221 days) — green nowhere, noticed by no one.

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
