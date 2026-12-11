# Changelog

## 0.4.1 — 2026-12-11

- **The tests check sees what `gaps` already sees.** They used to disagree
  on screen ("has tests" vs "no tests detected"); now one shared rule
  decides, and a repo with test files but nothing to run them reports
  `warn · tests found (N files) but no runner` — unverifiable, not
  invisible. On my own fleet that turned 3 silent "no tests detected"
  rows into honest warnings (ShieldCrypt's `test/test.py`, the Clinvio
  demo app, and nucleus's 50 test files).
- **Runners for real stacks.** `npm test`, `composer test`, `phpunit` and
  `go test ./...` join tox/make/pytest — selected only by what the repo
  declares (a script, a phpunit.xml, a go.mod), never "try X on
  everything". npm's `npm init` placeholder declares no suite and falls
  through to the warning above.
- **A run that says "nothing ran" is never a pass.** A run whose output
  says so (`No tests executed`, `No tests found`, `no test files`) reports
  `warn · no tests collected` whatever exit code the runner picked — and
  a runner whose empty-run phrasing isn't in that list still passes
  (extending the list is follow-up work).

## 0.4.0 — 2026-12-11

Three new commands that finish the loop the scan starts:

- **`isitbroken why <repo>`** — the evidence behind one repo's verdict:
  failing test names, vulnerability labels, outdated packages, the CI run
  link, the git situation — without leaving the tool.
- **`isitbroken changes`** — what moved since a baseline (default: 7 days):
  status flips like `✗→✓ vigil  tests: fail → pass` and counter moves like
  `tests: 2 failed → 12 failed`, read from scan history — every scan now
  records a snapshot.
- **`isitbroken report`** — the weekly markdown digest: counts, what
  changed, what needs attention — for pasting into notes or an issue.

## 0.3.2 — 2026-12-11

- **A failing `git status` no longer crashes the git check.** When git's
  error output was whitespace only, the check raised `IndexError` and the
  row showed `error · IndexError: ...`; it now reports
  `error · git status failed`.
- **Ctrl-C cleanup no longer assumes the main thread.** Calling `main()`
  from library code on another thread turned the interrupt path into a
  `ValueError` traceback; the signal reset is now best-effort.

## 0.3.1 — 2026-12-10

Seven bugs from pointing adversarial probes, a final review pass, and the
release smoke test at it — an unreadable directory, a Ctrl-C in the middle
of a scan, hostile `--timeout` values, a false "tests failed" from a
missing test command, and three cache/import defects:

- **One unreadable directory no longer kills the whole scan.** A folder
  with restrictive permissions used to abort discovery with a raw Python
  traceback; now it's skipped (or reported as a clean `error: path not
  accessible` when it's the scan root itself).
- **Single test files collect again.** Running `pytest
  tests/test_discover.py` on its own died on a circular import that the
  full suite had been hiding through import order.
- **`--timeout` is part of the test cache key.** A `timed out after 5s`
  verdict from a quick scan could be served to a later `--timeout 120`
  run of the same commit.
- **Test verdicts from a broken environment don't stick.** "pytest not
  installed" seen in one scan was cached and shown to healthy scans
  until the next commit; only pass/fail/skip verdicts are cached now.
- **Ctrl-C exits cleanly.** Interrupting a scan printed a raw traceback
  (and could wait out stuck workers); it now prints `interrupted` and
  exits 130.
- **Hostile `--timeout` values are usage errors.** `--timeout inf`
  crashed the scan with a raw traceback and `--timeout nan` produced
  `timed out after nans` verdicts; both now exit 2 with a clear message.
- **A missing test command is a warning, not a failure.** `make test`
  invoking a command that isn't on PATH died with `Error 127` before any
  test ran and was reported as `✗ failed (exit 2)` — the suite as broken
  when it never ran; it now reports `⚠ pytest not installed`.
- Package metadata: dropped the deprecated license classifier (the SPDX
  `license` field is what PyPI reads now).

## 0.3.0 — 2026-12-09

`warn` had stopped meaning anything. Missing a README, a LICENSE, or being a
year stale all reported as warnings, so every screen was yellow and none of it
was broken. The hygiene findings became `note` instead:

- **New `note` status** (`ℹ`, dim cyan) for the hygiene findings: everything
  `git` reports (dirty, unpushed, behind, stale, no remote) and everything
  `gaps` reports (missing README, LICENSE, tests). `warn` stays for checks
  that ran but couldn't verify (a manifest pip-audit can't read, tests that
  can't run, or that collect nothing, CI with no run for HEAD) and for outdated
  packages.
- **`--strict` promotes notes too** — notes and warnings both exit 1 and widen
  `--attention`, for cron and hooks that want the unfinished things to fail.
- **JSON gets `"note"`** as a status value and a summary count, next to
  `"pass"`, `"warn"`, `"fail"`, `"skip"`, `"error"`.
- **Default exit codes are unchanged** from 0.2.x: `0` unless something failed
  or errored, `1` on fail/error, `2` on usage error. A dirty worktree still
  doesn't fail the run.

## 0.2.1 — 2026-12-09

Three fixes from running a 22-repo fleet through it — one of them was making
the tool report "broken" and "not broken" for things that are neither:

- **`deps` no longer calls a failed audit "nothing to check".** A manifest
  pip-audit can't read (`setup.py`-only, a tool-config-only `pyproject`)
  now reports `warn: can't audit (…)`, because dependencies are declared and
  unverified. Only a manifest that declares *no* dependencies still skips.
  Cache version bumped (`deps-v4`) — old "skip" verdicts would have stuck.
- **`gaps` finds tests in any language's layout.** It only knew
  `test_*.py` / `*_test.py`, so real repos were told they had no tests:
  `test/visit_status_workflow.js`, `src/test/java/FooTest.java`,
  `ShieldCrypt/test/test.py`. Now it matches the naming conventions of the
  languages side projects use, plus any source file under a `test/`,
  `tests/`, `spec/` or `__tests__` directory — while still ignoring
  fixtures and data files, so `tests/fixtures/*.yaml` alone stays "missing
  tests".
- **`1 repos` → `1 repo`** in the summary line.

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
