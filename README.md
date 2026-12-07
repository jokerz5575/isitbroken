# isitbroken

I have a couple dozen side projects in one folder and no idea which of them
still work. Finding out meant going through them one at a time — do the tests
pass, are there vulnerable dependencies, is there uncommitted work sitting
around? The multi-repo tools out there only read git state: they tell you a
project is dirty, not that it's broken.

`isitbroken` runs those checks across the whole folder in one command.

```
$ isitbroken ~/code

  REPO        BRANCH   GIT                       TESTS      DEPS                       CI              GAPS                        AGE   STATUS
  clean-app   main     clean                     1 passed   no known vulnerabilities   not on GitHub   complete                    <1d   ✓ ok
  dirty-api   main     ●3 ↑1                     1 passed   no Python deps detected    not on GitHub   missing: readme, license    <1d   ⚠ warn
  old-tool    main     ●3 no remote stale 120d   1 failed   19 vulnerabilities         no remote       missing: readme, license   120d   ✗ fail
3 repos · 1 ✓ ok · 1 ⚠ warn · 1 ✗ fail                                          (exit code 1)
```

`old-tool`'s tests fail and its pinned `requests==2.19.0` carries 19 known
CVEs — nothing in its git status would have told you.

---

## What it does

Run `isitbroken ~/code` and you get a line per repo: what git thinks of it,
whether the tests pass, what the dependency audit turned up, what CI last
said, and what the project is missing.

- **git** — dirty, unpushed, behind, stale (no commit in 30 days), no remote.
- **tests** — runs the suite for real: pytest, or tox / `make test` if that's
  what the repo uses.
- **deps** — pip-audit for known CVEs plus outdated packages in the repo's own
  venv. Reads `requirements.txt`, or pyproject/Pipfile/poetry when there isn't
  one.
- **ci** — the last GitHub Actions run for your branch, matched to your exact
  commit: `passed 2d ago`, `failed 171d ago`, `no run for HEAD`. Uses your
  `gh` login when there is one, works anonymously on public repos.
- **gaps** — missing README, LICENSE, or tests.

A repo with no test suite reports `skip`, not `ok` — "nothing checked" isn't
the same as "verified working". A fresh clone whose dependencies aren't
installed reports `deps not installed (missing X)` instead of a failure,
because it isn't one. CI works the same way: no workflows, a non-GitHub
remote, or a rate-limited API reports `skip`, not a guess.

---

## Install

```bash
uv tool install isitbroken   # or: pipx install isitbroken
# or from source:
uv sync --dev && uv run isitbroken .
```

## Usage

```bash
isitbroken ~/code                # scan a folder
isitbroken doctor --json ~/code  # machine-readable output
isitbroken check ~/code/myrepo   # single repo
isitbroken --strict ~/code       # exit 1 on warnings too (cron/hooks)
isitbroken --attention ~/code    # only repos that need attention
isitbroken --no-tests ~/code     # don't run test suites
isitbroken --no-deps ~/code      # skip the network dependency audit
isitbroken --no-ci ~/code        # skip the GitHub Actions check
isitbroken --no-cache ~/code     # re-run everything, ignore cache
isitbroken --stale-days 7 ~/code # staleness threshold (default: 30)
isitbroken --jobs 4 ~/code       # parallel workers (default: auto)
isitbroken --timeout 60 ~/code   # per-check timeout in seconds (default: 120)
```

Exit codes: `0` healthy (or only warnings), `1` something failed/errored
(`--strict`: warnings also fail), `2` usage error.

---

## Caching

Everything is local — no daemon, no account, no telemetry. Test results cache
in SQLite (`~/.cache/isitbroken/cache.sqlite3`) keyed by commit hash +
dependency-manifest mtimes + worktree fingerprint, so any edit to tracked
content or untracked source files throws the old verdict away: a stale pass
can't mask a real failure. Dependency audits cache on requirements-file
content; CI status caches on the commit hash, since a push is what triggers
a run. Unchanged repos re-report instantly; `--no-cache` forces a full run.

---

## Development

```bash
uv sync --dev        # install deps
uv run pytest        # run the test suite
uv run isitbroken .  # dogfood on this repo
uv build             # build sdist + wheel (twine check passes)
```

CI runs tests on Python 3.11–3.13 and scans this repo with itself.
Bug reports: [github.com/jokerz5575/isitbroken/issues](https://github.com/jokerz5575/isitbroken/issues).

---

## License

Apache 2.0 — see [LICENSE](https://github.com/jokerz5575/isitbroken/blob/main/LICENSE)
and [NOTICE](https://github.com/jokerz5575/isitbroken/blob/main/NOTICE).
Copyright 2026 Schmidt Peter Daniel.
