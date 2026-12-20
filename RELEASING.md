# Releasing

Automated semver releases run in GitHub Actions after green CI on `main`.
GitHub Release notes are the changelog; CD creates a **draft** release and a
human publishes it.

## Version and bump rules

- Root `VERSION` is the single source of truth (`X.Y.Z`). `tools/release.py`
  syncs both `pyproject.toml` files, the `pim-calculator==X.Y.Z` pin, and both
  `uv.lock` files.
- Go receives the version via `-ldflags`, Mojo via `-D version=X.Y.Z`, Python
  from installed package metadata. All CLIs support `--version`.
- Bumps: `feat:` minor, `fix:`/`perf:` patch, breaking (`!` or
  `BREAKING CHANGE` body) major (minor on `0.x`). `docs:`, `test:`, `chore:`,
  `ci:`, `build:` and non-conventional titles do not release.
- Changes only to docs, tests, workflows or Markdown never release.
- Manual override: bump `VERSION`, run `python tools/release.py --apply`, and
  commit the synced files.

## Flow

After a PR merges to `main` and CI is green:

```mermaid
flowchart LR
    CI["CI green on main"] --> CD["CD via workflow_run or workflow_dispatch"]
    CD --> BUMP["release.py --ci:<br/>local commit + tag"]
    BUMP --> TEST["build + smoke-test assets"]
    TEST --> PUSH["release.py --push:<br/>atomic commit + tag push"]
    PUSH --> DRAFT["draft GitHub Release"]
    DRAFT --> HUMAN["human publishes"]
```

1. CD checks `origin/main` and GitHub Releases. If a reachable `vX.Y.Z` tag has
   no release (including a draft), it checks out that tag, rebuilds assets and
   recreates the missing draft. If `main` is ahead, it queues a follow-up CD run.
   Otherwise it continues only when `HEAD == origin/main`.
2. `release.py --ci` applies the bump to `VERSION`, pyprojects and locks,
   creates a local `chore(release): vX.Y.Z` commit (if changed) and a local
   annotated tag. It does **not** push.
3. CD runs `make build-release-assets test-release-assets` on the bumped tree.
   Failure here leaves the remote untouched — no tag or version is burned.
4. `release.py --push vX.Y.Z` checks the local tag points at `HEAD` and runs
   `git push --atomic origin HEAD:main refs/tags/vX.Y.Z`.
5. CD creates a draft GitHub Release with generated notes and `dist/release/*`.
   Existing releases are never modified; a human publishes the draft.
6. With no `vX.Y.Z` tag yet, the first run bootstraps the current `VERSION`
   (currently `v0.4.1`).

CD uses the builtin `GITHUB_TOKEN` (`contents: write`, `actions: write`).
GitHub suppresses follow-up workflow runs for pushes made with `GITHUB_TOKEN`,
so the release commit intentionally gets no new CI run; CD already smoke-tested
the bumped assets before pushing. If draft creation fails after the push, rerun
CD or use `workflow_dispatch` to resume.

## Release assets

`make build-release-assets` stages into `dist/release/`:

- Go cross-compiled binaries: `linux-amd64`, `linux-arm64`, `darwin-amd64`,
  `darwin-arm64`, `windows-amd64.exe`. Only `linux-amd64` is runtime-tested;
  the rest are compile/format checks only.
- Mojo `.tar.gz` bundle `pim_calc-mojo-pure-vX.Y.Z-linux-amd64.tar.gz` containing
  the pure `linux-amd64` binary and runtime `.so` libraries next to it
  (`$ORIGIN` RUNPATH); tested with `--version` and the canonical case in a clean
  `ubuntu:26.04` container (`--platform linux/amd64`, no repo `.venv` or
  `LD_LIBRARY_PATH`).
- Python wheel and sdist; each installed in a fresh temporary virtualenv outside
  the repo and smoke-tested (`--version`, canonical JSON).
- `SHA256SUMS.txt`.

CI's `binaries` job runs the same build+smoke tests on PRs and uploads
`dist/release/` as an artifact. CD rebuilds and tests the bumped version before
attaching assets to the draft release. No PyPI or Docker publishing in v1.

## Repository settings

- **`main` protection**: keep only `Block force pushes` and
  `Restrict deletions` (optionally `Require conversation resolution`). Do not
  enable PR requirement, required status checks, signed commits, or push
  restrictions: GitHub Actions cannot be added to bypass lists on personal
  repositories, and the release commit has no follow-up checks.
- **`v*` tags**: do not enable `Restrict creations`/`Restrict updates`;
  force-push/deletion protection is fine.
- No custom secrets or PATs. Optional: set default workflow permissions to
  read-only; CD requests write only in its job.
- Runner needs Docker and `gh`; keep `go/go.mod`, root `.python-version`, and
  CD's Python version in sync.

## Local commands

```bash
python tools/release.py          # dry-run: print the plan, write nothing
python tools/release.py --apply  # sync version files + locks only
make test-release                # release tool tests
make build-release-assets test-release-assets
```

`--ci` and `--push TAG` require `GITHUB_ACTIONS=true` and are for CD only.

## Troubleshooting

- **CD did not run**: CI must succeed on a `push` to `main`; trigger CD manually
  with `workflow_dispatch`.
- **CD skipped**: no releasable commits, only docs/tests/workflow/Markdown
  changes, `VERSION` below the last tag, or `main` moved.
- **Draft missing**: rerun CD or `workflow_dispatch`; resume checks out the tag,
  rebuilds/tests assets, creates the missing draft, then queues a follow-up run
  if `main` is ahead.
- **Push rejected**: the atomic push left nothing on the remote. On a personal
  repo the bot cannot bypass protection — keep only force-push/deletion rules
  on `main`, allow tag creation, then rerun CD.
- **Asset test failed**: nothing was pushed; fix and rerun CD.
- **Tag on a different commit**: CD refuses to move tags; handle manually only
  as a deliberate maintenance action.
