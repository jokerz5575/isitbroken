# isitbroken

> One command that tells you which of your side projects are actually broken — not just dirty.

`isitbroken` scans a folder of git repositories and reports which projects actually
still **work** — running their test suites and dependency audits — not just which ones
have uncommitted changes. Local-first, cached, parallel. No daemon, no account, no GUI.

## Status

Early development — **milestone 3** (deps + gaps checks) done.
Not yet published to PyPI.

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
```

### Checks

| Check  | Reports | Status |
|--------|---------|--------|
| `git`  | dirty / unpushed / behind / stale (>30d) / no remote | ✅ done |
| `tests`| runs pytest/tox/make test per repo, cached by commit hash + deps mtime + worktree fingerprint | ✅ done |
| `deps` | pip-audit vulnerabilities (cached by requirements content) + outdated packages in the repo venv | ✅ done |
| `gaps` | missing README / LICENSE / tests | ✅ done |

Exit codes: `0` healthy (or only warnings), `1` something failed/errored
(`--strict`: warnings also fail), `2` usage error.

## Development

```bash
uv sync --dev      # install deps
uv run pytest      # run the test suite
uv run isitbroken .  # dogfood on this repo
```

## License

Apache 2.0 — see [LICENSE](LICENSE).
