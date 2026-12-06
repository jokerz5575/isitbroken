# isitbroken

> One command that tells you which of your side projects are actually broken — not just dirty.

`isitbroken` scans a folder of git repositories and reports which projects actually
still **work** — running their test suites and dependency audits — not just which ones
have uncommitted changes. Local-first, cached, parallel. No daemon, no account, no GUI.

```
$ isitbroken ~/code

  REPO        BRANCH   GIT                       TESTS      DEPS                       GAPS                        AGE   STATUS
  clean-app   main     clean                     1 passed   no known vulnerabilities   complete                    <1d   ✓ ok
  dirty-api   main     ●3 ↑1                     1 passed   no Python deps detected    missing: readme, license    <1d   ⚠ warn
  old-tool    main     ●3 no remote stale 120d   1 failed   19 vulnerabilities         missing: readme, license   120d   ✗ fail
3 repos · 1 ✓ ok · 1 ⚠ warn · 1 ✗ fail                                          (exit code 1)
```

`old-tool`'s tests fail and its pinned `requests==2.19.0` carries 19 known
CVEs — it's broken, and nothing about its git status alone would have told you.

## Status

**0.1.0 alpha published** — [pypi.org/project/isitbroken](https://pypi.org/project/isitbroken/).
Early development; feedback welcome via [GitHub issues](https://github.com/jokerz5575/isitbroken/issues).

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
isitbroken --no-cache ~/code     # re-run everything, ignore cache
isitbroken --stale-days 7 ~/code # staleness threshold (default: 30)
isitbroken --jobs 4 ~/code       # parallel workers (default: auto)
isitbroken --timeout 60 ~/code   # per-check timeout in seconds (default: 120)
```

### Checks

| Check  | Reports | Status |
|--------|---------|--------|
| `git`  | dirty / unpushed / behind / stale (>30d) / no remote | ✅ done |
| `tests`| runs pytest/tox/make test per repo, cached by commit hash + deps mtime + worktree fingerprint; `deps not installed` and `no tests collected` are warns, not failures | ✅ done |
| `deps` | pip-audit vulnerabilities (`requirements.txt`, or project mode: pyproject/Pipfile/poetry) + outdated packages in the repo venv, cached by manifest content | ✅ done |
| `gaps` | missing README / LICENSE / test files | ✅ done |

A repo with no detected test suite reports `skip`, not `ok` — "nothing checked"
isn't the same as "verified working". A fresh clone whose dependencies aren't
installed reports `deps not installed (missing X)` instead of a bogus failure.

### Caching

Test results are cached in SQLite (`~/.cache/isitbroken/cache.sqlite3`) keyed by
commit hash + dependency-manifest mtimes + worktree fingerprint: any edit to
tracked content or untracked source files invalidates the verdict, so a stale
pass can never mask a real failure. Dependency audits cache on requirements-file
content. Unchanged repos re-report instantly; `--no-cache` forces a full re-run.

Exit codes: `0` healthy (or only warnings), `1` something failed/errored
(`--strict`: warnings also fail), `2` usage error.

## Development

```bash
uv sync --dev        # install deps
uv run pytest        # run the test suite
uv run isitbroken .  # dogfood on this repo
uv build             # build sdist + wheel (twine check passes)
```

CI runs tests on Python 3.11–3.13 and dogfoods the tool on itself
(`.github/workflows/ci.yml`, active once the GitHub repo exists).

## License

Apache 2.0 — see [LICENSE](LICENSE).
