# CI Pipeline

Single CI workflow: `.github/workflows/ci.yml`. Triggers: push to `main`, PRs to
`main`, manual dispatch. Stale runs on the same ref are cancelled. A separate
CD workflow (`.github/workflows/cd.yml`) runs after successful CI pushes to
`main` to release (see [`../RELEASING.md`](../RELEASING.md) and
[`release.md`](release.md)). CD uses the builtin `GITHUB_TOKEN`; release pushes
intentionally do not trigger follow-up CI/CD runs, and failed draft creation is
resumed manually via rerun/`workflow_dispatch`.

## Job graph

```mermaid
flowchart LR
    pl["python-lint<br/>(ruff + mypy + ty + bandit + format/lock)"]
    pu["python-unit<br/>(pytest)"]
    pvm["python-version-matrix<br/>(py 3.13-3.15)"]
    pg["python-gui<br/>(xvfb, PySide6)"]
    pp["python-perf<br/>(benchmarks)"]
    gl["go-lint<br/>(golangci-lint)"]
    gt["go-test"]
    ml["mojo-lint<br/>(mblack)"]
    mt["mojo-test<br/>(pure + interop)"]
    ig["integration<br/>(4 CLIs, 4 cases)"]
    we["web-e2e<br/>(playwright)"]
    bn["binaries<br/>(release assets + smoke tests)"]

    pl --> pvm
    pl --> pg
    pu --> pg
    pvm --> pg
    pl --> pp
    pu --> pp
    pvm --> pp
    pg --> pp
    ml --> mt
    pl --> mt
    pu --> mt
    pvm --> mt
    pg --> ig
    gl --> ig
    gt --> ig
    mt --> ig
    pvm --> ig
    ig --> bn
    pg --> we
    gl --> we
    gt --> we
    mt --> we
    pvm --> we
    we --> bn
    pp --> bn
```

- `python-lint`, `python-unit`, `go-lint`, `go-test`, `mojo-lint` start
  immediately and run in parallel.
- `python-lint` installs the python env with `uv sync --locked`, so a stale
  committed `python/uv.lock` fails instead of being silently rewritten before
  `make lint-python` checks it. `go-lint` installs pinned, checksum-verified
  golangci-lint with checkout credentials disabled.
- `python-version-matrix` re-runs the python unit suite on 3.13/3.14/3.15
  (compatibility guard); gated on `python-lint`.
- `mojo-lint` feeds `mojo-test`: unit tests only run on lint-clean mojo code.
  `mojo-test` additionally waits for the python flavour to be lint-clean and
  unit-green (incl. the version matrix) first (mojo wraps the python
  library).
- `python-gui` waits for the python flavour and the version matrix too
  (GUI tests are slow).
- `python-perf` waits until the full python suite is green (`python-lint`,
  `python-unit`, `python-version-matrix`, `python-gui`); benchmarks only need
  the python lib, no timing gates. It still runs independently of the other
  flavours.
- `web-e2e` runs parallel to `integration`: same gate (all flavour lints+units
  green), builds its own go CLI so all four web engines execute under
  playwright.
- `integration` needs all flavour jobs green (`python-perf` runs independently).
- `binaries` runs last and is the PR merge gate for packages: it waits for
  `integration`, `web-e2e` and `python-perf` so a failing test job skips the
  expensive package build. Once everything is green it runs
  `make build-release-assets test-release-assets`, staging versioned assets in
  `dist/release/` (Go cross binaries, Mojo `.tar.gz` bundle with runtime libs,
  Python wheel/sdist, `SHA256SUMS.txt`) and smoke-testing them (Go host binary,
  clean `ubuntu:26.04` container for Mojo, fresh temp virtualenvs for wheel and
  sdist). It uploads `dist/release/` as the
  `packages-linux-amd64` run artifact (14-day retention). Broken/non-portable
  packages fail this job and block merge; CD runs the exact same targets and
  attaches the assets to the draft GitHub Release (no PyPI/Docker publishing in
  v1). This job also compiles the pure Mojo CLI.

## Jobs

| Job         | What it does                                              |
|-------------|-----------------------------------------------------------|
| python-lint | `make lint-python` (ruff+mypy+ty+bandit+format/lock check) + `make lint-tests` (ruff+mypy+ty+format on tests/web/tools) + `make test-release` |
| python-version-matrix | `make`-equivalent pytest unit run on Python 3.13–3.15 (compatibility guard) |
| python-unit | `make test-python-unit` (pytest, GUI tests excluded)      |
| python-gui  | `xvfb-run make test-python-gui` (PySide6 under Xvfb)      |
| python-perf | `make test-perf` (pytest-benchmark; uploads SVG/JSON artifacts) |
| go-lint     | `make lint-go` (golangci-lint + gofmt check + tidy diff)  |
| go-test     | `make test-go`                                            |
| mojo-lint   | `make lint-mojo` (mblack)                                 |
| mojo-test   | `make test-mojo` (Mojo TestSuite, pure + CPython interop) |
| integration | see below                                                 |
| web-e2e     | `make test-web` (streamlit unit + playwright e2e; chromium install + `make build-go` in-job) |
| binaries    | `make build-release-assets test-release-assets` (Go cross binaries, Linux Mojo `.tar.gz` bundle with runtime libs, python wheel/sdist, SHA256SUMS; Go host + clean ubuntu:26.04 Mojo container + fresh-venv wheel/sdist smoke tests); uploads `dist/release/` as `packages-linux-amd64`, 14-day retention |

### Integration job

Runs all four CLIs on four cases (and checks all four `--version` outputs match
root `VERSION`):

```
canonical   TX = 2152,1932        RX = 1752,1900
single TX   TX = 1900             RX = 1752,1900
no RX       TX = 2152,1932        no rx flag
n=3 TX      TX = 2152,1932,1980   RX = 1752,1900
bands default (5 MHz)
```

Each CLI writes its results via `--output_file` as JSON (shared schema,
see `docs/json-contract.md`):

```json
{
  "tx_list": [2152.0, 1932.0],
  "rx_list": [1752.0, 1900.0],
  "IM3": [{"cf": 1712.0, "min": 1704.5, "max": 1719.5}],
  "IM5": [{"cf": 1492.0, "min": 1479.5, "max": 1504.5}]
}
```

The tests (`tests/test_integration.py`, plain pytest) assert:

1. canonical: each flavour's IM centre-frequency set equals the known
   truth `{1492, 1712, 1932, 2152, 2372, 2592}` MHz, all four flavours
   agree, `(cf, min, max)` row sets match, row counts match known
   per-flavour dedupe semantics (python/mojo 4/10, go 4/6),
2. echo: `tx_list`/`rx_list` in the payload round-trip the inputs,
3. no-RX case: python/mojo echo `[]`, go injects `[1900]` (known),
   centre frequencies still agree,
4. n=3 case: 27 centres and row sets agree everywhere, counts differ
   only by go dedupe (15/57 vs 12/27), and
5. single-TX case: go emits one self-product, python/mojo none (known).

This catches missing values *and* spurious extras — any computation drift
between flavours fails with the exact diff.

## Local reproduction

Everything CI runs is a Makefile target:

```bash
uv sync --group dev --group web           # root env: mojo toolchain + editable pim-calculator + web deps
uv sync --project python --group dev --extra gui   # python env (all test targets self-ensure extras)
make lint                  # python: ruff+mypy+ty+bandit+format/lock, tests/web/tools: ruff+mypy+ty+format,
                           # mojo: mblack, go: golangci-lint
make test-release          # release automation unit tests
make test-python-unit      # fast unit tests
make test-python-gui       # GUI tests (needs a display or xvfb-run)
make test-perf             # performance benchmarks (histograms + JSON in python/.benchmarks/)
make test-go
make test-mojo
make build-release-assets test-release-assets  # versioned assets in dist/release + smoke tests

# web UI (unit + playwright e2e) — self-contained, downloads
# chromium into ~/.cache on first run:
make test-web
```

Integration case by hand:

```bash
make build-go
( cd python && uv run --project . PIM_Calculator 2152,1932 --rx_list=1752,1900 )
./dist/pim_calc-go -tx_band "5,5" -rx_list "1752,1900" -rx_band "5,5" 2152,1932
( cd mojo && uv run mojo run -I . -D version="$(cat ../VERSION)" pim_calc_py.mojo 2152,1932 -r 1752,1900 )
( cd mojo && uv run mojo run -I . -D version="$(cat ../VERSION)" cli.mojo 2152,1932 -r 1752,1900 )
```

Note the go CLI requires every band list explicitly (`-tx_band`, `-rx_band`);
the python/mojo CLIs auto-expand a missing band default to 5 MHz per carrier.
The mojo directory has two flavours: `pim_calc_py.mojo` is the CPython-interop
wrapper around the python library; `cli.mojo` (+ `pim_calc.mojo`) is the pure
native port with zero Python imports.

Or just run the whole comparison as CI does:

```bash
make test-integration
```

## Environment notes

- Python is pinned to **3.15** (latest 3.15.x) via root `.python-version`; uv
  honours it both locally and in CI (downloads a managed interpreter if the
  runner lacks one).
- Root `pyproject.toml` pins the Mojo toolchain (`mojo==1.3.0`) and installs
  `pim-calculator` editable from `python/` — this is what the mojo jobs use.
- `python/` has its own lockfile; CI syncs it per job with uv caching.
- Coverage: the python unit job emits `coverage.xml` (uploaded as the
  `coverage-python` artifact); go prints per-package `go test -cover`
  summaries. Mojo's TestSuite has no coverage tooling.
- Go version comes from `go/go.mod` via `setup-go`.
- The `binaries` job uses Docker (available on GitHub-hosted `ubuntu-latest`)
  to run the staged Mojo `.tar.gz` bundle in a clean `ubuntu:26.04` image with
  no repo `.venv` / `LD_LIBRARY_PATH`; wheel and sdist are installed in fresh
  temporary venvs outside the repo. Locally without Docker,
  `test-release-assets` uses a bundled-libs fallback with an `$ORIGIN` RUNPATH
  check, while CI requires the container test and fails if it fails.
- GUI job installs the X/GL system packages listed by the `gui` stage of
  `python/Dockerfile` (same package list the docker image relies on,
  including `libegl1`/`libgl1` required by PySide6).
