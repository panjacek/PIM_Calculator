# Versioning (Semver)

Status: **automated via CD.** Root `VERSION` is the single source of truth for
one repo version (strict `X.Y.Z`). Releases are computed from conventional
commits and tagged `vX.Y.Z` after green CI on `main`; release notes and staged
assets live in a draft GitHub Release that a human publishes. No `CHANGELOG.md`
exists. Full operational rules and troubleshooting: [`../RELEASING.md`](../RELEASING.md);
short overview: [`release.md`](release.md).

## Current state

| Component | Where version lives | Current |
|---|---|---|
| repo source of truth | root `VERSION` | `0.4.1` |
| root dev manifest | root `pyproject.toml` version + `pim-calculator==X.Y.Z` pin | `0.4.1` |
| python package | `python/pyproject.toml` version | `0.4.1` |
| python runtime/UI | `importlib.metadata.version("pim-calculator")` -> `__version__` | derived |
| qt gui | imports `__version__` (no literal) | derived |
| go | `PIM_Calculator.Version`, injected via `-ldflags -X` from `VERSION` | derived |
| mojo (both CLIs) | `get_defined_string["version", "dev"]`, injected via `-D version=$(VERSION)` | derived |
| locks | `uv.lock`, `python/uv.lock` | synced by release tool |
| tags/releases | CD creates annotated `vX.Y.Z` + draft GitHub Release | none yet; first CD run tags `v0.4.1` as baseline |

All CLIs support `--version` printing exactly `X.Y.Z`; the web header shows the
version. Data/schema versions remain independent from the package version.

## Decisions

- **Single repo version** across flavours (`vX.Y.Z` covers Python, Go, Mojo):
  flavours ship together; revisit per-flavour versions if Mojo becomes a
  standalone project.
- **Bump rules:** conventional commits; `feat` -> minor, `fix`/`perf` -> patch,
  breaking (`!` or `BREAKING CHANGE`/`BREAKING-CHANGE`) -> major when major >= 1,
  minor on `0.x`; docs/tests/chore/ci/build/non-conventional -> no bump.
  Strongest wins. Changes only to docs/tests/workflow/Markdown never release.
- **Manual override:** bump root `VERSION` above the last tag, run
  `python tools/release.py --apply` to sync both `pyproject.toml` files and both
  `uv.lock` files, and commit those changes in the PR; routine manual
  bumps/tags are not part of the flow.
- **Changelog:** GitHub Release notes generated from commits; no changelog file
  or manual tag-message release notes.
- **Packaging:** release assets (Go binaries, Linux Mojo `.tar.gz` bundle with
  runtime libs, Python wheel/sdist, checksums) are built and smoke-tested in CI
  and attached to the draft release; no PyPI/Docker publishing in v1.
- **First release:** bootstrap with no tag tags the current `VERSION` as a
  baseline; subsequent runs use normal bump rules.

History: the earlier manual exploration questions (one vs per-flavour versions,
manual tag messages, tag-pending `0.4.1`) were resolved by the automated flow
above; previous manual alignment to `0.4.1` is now maintained by
`tools/release.py`.
