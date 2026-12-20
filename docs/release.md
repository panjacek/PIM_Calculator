# Release Process — Overview

Quick overview; full rules and troubleshooting are in
[`../RELEASING.md`](../RELEASING.md), versioning details in
[`versioning.md`](versioning.md).

## Flow after merge to `main`

```mermaid
flowchart LR
    PR["PR merged to main"] --> CI["CI green on push to main"]
    CI --> CD["CD: compute conventional-commit bump"]
    CD --> BUMP["update VERSION, pyprojects + locks<br/>local commit + tag"]
    BUMP --> TEST["build + smoke-test release assets"]
    TEST --> PUSH["atomic push of commit + tag"]
    PUSH --> DRAFT["draft GitHub Release"]
    DRAFT --> HUMAN["human publishes"]
```

- CD runs after green CI on `main` (or manually via `workflow_dispatch`).
- If a reachable `vX.Y.Z` tag has no GitHub Release, CD resumes it: checks out
  the tag, rebuilds/tests assets, and recreates the missing draft. If `main` is
  ahead, it queues a follow-up CD run.
- Normal flow: `release.py --ci` prepares a **local** bump commit + tag, assets
  are built and smoke-tested, then `release.py --push` atomically pushes commit
  and tag. Failed package tests never publish a tag.
- CD uses builtin `GITHUB_TOKEN`; release pushes intentionally do not trigger
  another CI/CD run. If draft creation fails, rerun CD or use `workflow_dispatch`.
- First run without any tag bootstraps the current `VERSION` (currently
  `v0.4.1`).

## Versioning

Root `VERSION` is the source of truth (`X.Y.Z`). `tools/release.py --apply`
syncs both `pyproject.toml` files, the `pim-calculator==X.Y.Z` pin, and both
`uv.lock` files. Go/Mojo get the version at build time; Python from installed
package metadata. All CLIs support `--version`.

| Commit | Bump |
|---|---|
| `feat:` | minor |
| `fix:` / `perf:` | patch |
| breaking (`!` or `BREAKING CHANGE`) | major (minor on `0.x`) |
| `docs:`, `test:`, `chore:`, `ci:`, `build:` | none |

Docs/tests/workflows/Markdown-only changes never release. Manual override: bump
`VERSION`, run `python tools/release.py --apply`, commit synced files.

## Assets

- Go: `linux-amd64`, `linux-arm64`, `darwin-amd64`, `darwin-arm64`,
  `windows-amd64.exe`. Only `linux-amd64` is runtime-tested; others are
  compile/format checks only.
- Mojo `.tar.gz` bundle `pim_calc-mojo-pure-vX.Y.Z-linux-amd64.tar.gz` with the
  pure `linux-amd64` binary + runtime libs (`$ORIGIN` RUNPATH); tested in clean
  `ubuntu:26.04` container.
- Python wheel + sdist; installed and smoke-tested in fresh temp venvs.
- `SHA256SUMS.txt`.

PR CI's `binaries` job runs the same build+smoke tests and uploads an artifact.
CD rebuilds/tests the bumped version and attaches assets to the draft release.
No PyPI or Docker publishing in v1.

## Local preview

```bash
python tools/release.py            # dry-run
python tools/release.py --apply    # sync version files + locks
make test-release                  # release tool tests
make build-release-assets test-release-assets
```
