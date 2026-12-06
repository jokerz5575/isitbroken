# isitbroken

> One command that tells you which of your side projects are actually broken — not just dirty.

`isitbroken` scans a folder of git repositories and reports which projects actually
still **work** — running their test suites and dependency audits — not just which ones
have uncommitted changes. Local-first, cached, parallel. No daemon, no account, no GUI.

## Status

Early development — **milestone 1** (scaffold + git health check) done.
Not yet published to PyPI.

## Usage

```bash
isitbroken ~/code                # scan a folder
isitbroken doctor --json ~/code  # machine-readable output
isitbroken check ~/code/myrepo   # single repo
isitbroken --strict ~/code       # exit 1 on warnings too (cron/hooks)
```

### Checks

| Check  | Reports | Status |
|--------|---------|--------|
| `git`  | dirty / unpushed / behind / stale (>30d) / no remote | ✅ done |
| `tests`| runs pytest per repo, cached by commit hash + deps mtime | ⏳ milestone 2 |
| `deps` | pip-audit vulnerabilities + outdated packages | ⏳ milestone 3 |
| `gaps` | missing README / LICENSE / tests dir | ⏳ milestone 3 |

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
