#!/usr/bin/env python3
"""Smoke-test staged release assets in dist/release.

Stdlib only. Verifies checksums, runs the staged Go and Mojo binaries on the
canonical case, installs the wheel and sdist into fresh temporary virtualenvs,
and runs the Mojo binary in a clean ubuntu:26.04 container (Docker is required
in GitHub Actions; local runs without Docker fall back to bundled release libs).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

EXPECTED_CENTRES = {1492.0, 1712.0, 1932.0, 2152.0, 2372.0, 2592.0}
GO_TARGETS = (
    "linux-amd64",
    "linux-arm64",
    "darwin-amd64",
    "darwin-arm64",
    "windows-amd64",
)
MOJO_RUNTIME_LIBS = (
    "libKGENCompilerRTShared.so",
    "libAsyncRTRuntimeGlobals.so",
    "libMSupportGlobals.so",
    "libLLVMSupport.so",
)
MACHO_MAGIC = {
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xfe\xed\xfa\xce",
    b"\xca\xfe\xba\xbe",
}


def _go_asset(version: str, target: str) -> str:
    suffix = ".exe" if target.startswith("windows-") else ""
    return f"pim_calc-go-v{version}-{target}{suffix}"


def _mojo_binary(version: str) -> str:
    return f"pim_calc-mojo-pure-v{version}-linux-amd64"


def _mojo_asset(version: str) -> str:
    return f"{_mojo_binary(version)}.tar.gz"


def _wheel_asset(version: str) -> str:
    return f"pim_calculator-{version}-py3-none-any.whl"


def _sdist_asset(version: str) -> str:
    return f"pim_calculator-{version}.tar.gz"


def _run(
    cmd: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"{' '.join(cmd)} failed (exit {proc.returncode}):\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )
    combined = proc.stdout + proc.stderr
    if "Traceback (most recent call last)" in combined or "panicked at" in combined:
        raise AssertionError(f"{' '.join(cmd)} crashed:\n{combined}")
    return proc


def _minimal_env(tmp: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp),
        "LANG": "C.UTF-8",
    }
    if extra:
        env.update(extra)
    return env


def _verify_checksums(staging: Path) -> None:
    sums_path = staging / "SHA256SUMS.txt"
    assert sums_path.is_file(), f"missing {sums_path}"
    listed: set[str] = set()
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split(maxsplit=1)
        asset = staging / name
        assert asset.is_file(), f"SHA256SUMS entry missing on disk: {name}"
        actual = hashlib.sha256(asset.read_bytes()).hexdigest()
        assert actual == digest, f"checksum mismatch for {name}"
        listed.add(name)
    actual_files = {
        p.name for p in staging.iterdir() if p.is_file() and p.name != "SHA256SUMS.txt"
    }
    assert listed == actual_files, (
        f"SHA256SUMS mismatch: missing={sorted(actual_files - listed)} "
        f"extra={sorted(listed - actual_files)}"
    )


def _assert_executable_format(asset: Path, target: str) -> None:
    data = asset.read_bytes()
    assert data, f"empty cross-compiled asset: {asset.name}"
    if target.startswith("linux-"):
        assert data[:4] == b"\x7fELF", f"{asset.name}: not an ELF binary"
    elif target.startswith("windows-"):
        assert data[:2] == b"MZ", f"{asset.name}: not a PE binary"
    elif target.startswith("darwin-"):
        assert data[:4] in MACHO_MAGIC, f"{asset.name}: not a Mach-O binary"
    else:
        raise AssertionError(f"unknown Go target {target}")


def _assert_canonical_json(path: Path, expected_counts: tuple[int, int]) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    for key in ("tx_list", "rx_list", "IM3", "IM5"):
        assert key in payload, f"missing JSON key {key}"
    assert [float(x) for x in payload["tx_list"]] == [2152.0, 1932.0]
    assert [float(x) for x in payload["rx_list"]] == [1752.0, 1900.0]
    for order in ("IM3", "IM5"):
        for row in payload[order]:
            assert {"cf", "min", "max"} <= set(row), f"{order} row missing keys: {row}"
            cf, low, high = float(row["cf"]), float(row["min"]), float(row["max"])
            assert low <= cf <= high, f"{order} bad bounds: {row}"
    counts = (len(payload["IM3"]), len(payload["IM5"]))
    assert counts == expected_counts, (
        f"canonical row counts {counts}, want {expected_counts}"
    )
    centres = {float(row["cf"]) for row in payload["IM3"] + payload["IM5"]}
    assert centres == EXPECTED_CENTRES, (
        f"canonical centres {sorted(centres)}, want {sorted(EXPECTED_CENTRES)}"
    )


def _smoke_go(staging: Path, version: str) -> None:
    binary = staging / _go_asset(version, "linux-amd64")
    with tempfile.TemporaryDirectory(prefix="pim-go-smoke-") as raw_tmp:
        tmp = Path(raw_tmp)
        env = _minimal_env(tmp)
        version_proc = _run([str(binary), "--version"], tmp, env)
        assert version_proc.stdout.strip() == version, (
            f"go --version printed {version_proc.stdout!r}, want {version!r}"
        )
        out = tmp / "out.json"
        _run(
            [
                str(binary),
                "-tx_band",
                "5,5",
                "-rx_list",
                "1752,1900",
                "-rx_band",
                "5,5",
                "-output_file",
                str(out),
                "2152,1932",
            ],
            tmp,
            env,
        )
        assert out.is_file(), "go canonical run did not write JSON"
        _assert_canonical_json(out, (4, 6))


def _docker_available(docker: str) -> bool:
    proc = subprocess.run([docker, "info"], capture_output=True, text=True, check=False)
    return proc.returncode == 0


def _extract_mojo_bundle(staging: Path, version: str, dest: Path) -> Path:
    archive = staging / _mojo_asset(version)
    assert archive.is_file() and archive.stat().st_size > 0, f"missing {archive}"
    binary_name = _mojo_binary(version)
    expected = {f"{binary_name}/{binary_name}"}
    expected.update(f"{binary_name}/{lib}" for lib in MOJO_RUNTIME_LIBS)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        names: set[str] = set()
        for member in members:
            name = member.name[2:] if member.name.startswith("./") else member.name
            path = Path(name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or not path.parts
                or path.parts[0] != binary_name
            ):
                raise AssertionError(f"unexpected Mojo archive member: {member.name}")
            if member.isfile():
                names.add(name)
            elif not member.isdir():
                raise AssertionError(f"unsupported Mojo archive member: {member.name}")
        assert expected <= names, (
            f"Mojo archive missing entries: {sorted(expected - names)}"
        )
        tar.extractall(dest, filter="data")
    bundle = dest / binary_name
    for name in (binary_name, *MOJO_RUNTIME_LIBS):
        path = bundle / name
        assert path.is_file() and path.stat().st_size > 0, (
            f"missing {name} in Mojo archive"
        )
    return bundle


def _smoke_mojo_container(bundle: Path, version: str, docker: str) -> None:
    binary = f"/assets/{_mojo_binary(version)}"
    with tempfile.TemporaryDirectory(prefix="pim-mojo-smoke-") as raw_out:
        out_dir = Path(raw_out)
        version_cmd = [
            docker,
            "run",
            "--platform",
            "linux/amd64",
            "--rm",
            "-v",
            f"{bundle.resolve()}:/assets:ro",
            "ubuntu:26.04",
            binary,
            "--version",
        ]
        version_proc = _run(version_cmd, out_dir)
        assert version_proc.stdout.strip() == version, (
            f"mojo container --version printed {version_proc.stdout!r}, want {version!r}"
        )
        canonical_cmd = [
            docker,
            "run",
            "--platform",
            "linux/amd64",
            "--rm",
            "-v",
            f"{bundle.resolve()}:/assets:ro",
            "-v",
            f"{out_dir}:/out",
            "ubuntu:26.04",
            binary,
            "2152,1932",
            "-r",
            "1752,1900",
            "--output_file",
            "/out/out.json",
        ]
        _run(canonical_cmd, out_dir)
        out = out_dir / "out.json"
        assert out.is_file(), "mojo container canonical run did not write JSON"
        _assert_canonical_json(out, (4, 10))


def _has_origin_runpath(binary: Path) -> bool:
    readelf = shutil.which("readelf")
    if readelf is not None:
        proc = subprocess.run(
            [readelf, "-d", str(binary)],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in proc.stdout.splitlines():
            if "RUNPATH" in line or "RPATH" in line:
                if "$ORIGIN" in line:
                    return True
    return b"$ORIGIN" in binary.read_bytes()


def _smoke_mojo_local_fallback(bundle: Path, version: str) -> None:
    binary = bundle / _mojo_binary(version)
    assert _has_origin_runpath(binary), (
        "Mojo binary lacks $ORIGIN RUNPATH; it only works with local venv libs"
    )
    with tempfile.TemporaryDirectory(prefix="pim-mojo-local-") as raw_tmp:
        tmp = Path(raw_tmp)
        libs = tmp / "libs"
        libs.mkdir()
        local_binary = tmp / binary.name
        shutil.copy2(binary, local_binary)
        for lib in MOJO_RUNTIME_LIBS:
            shutil.copy2(bundle / lib, libs / lib)
        env = _minimal_env(tmp, {"LD_LIBRARY_PATH": str(libs)})
        version_proc = _run([str(local_binary), "--version"], tmp, env)
        assert version_proc.stdout.strip() == version, (
            f"mojo fallback --version printed {version_proc.stdout!r}, want {version!r}"
        )
        out = tmp / "out.json"
        _run(
            [
                str(local_binary),
                "2152,1932",
                "-r",
                "1752,1900",
                "--output_file",
                str(out),
            ],
            tmp,
            env,
        )
        assert out.is_file(), "mojo fallback canonical run did not write JSON"
        _assert_canonical_json(out, (4, 10))


def _smoke_mojo(staging: Path, version: str) -> None:
    with tempfile.TemporaryDirectory(prefix="pim-mojo-bundle-") as raw_tmp:
        bundle = _extract_mojo_bundle(staging, version, Path(raw_tmp))
        docker = shutil.which("docker")
        if docker is not None and _docker_available(docker):
            _smoke_mojo_container(bundle, version, docker)
            return
        if os.environ.get("GITHUB_ACTIONS") == "true":
            raise AssertionError(
                "Docker is required for the clean-container Mojo binary smoke test in CI"
            )
        print(
            "WARN: Docker unavailable; running local bundled-libs fallback for Mojo "
            "binary (CI runs the ubuntu:26.04 container test)",
            file=sys.stderr,
        )
        _smoke_mojo_local_fallback(bundle, version)


def _install_and_smoke(artifact: Path, version: str, label: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"pim-{label}-smoke-") as raw_tmp:
        tmp = Path(raw_tmp)
        venv_dir = tmp / "venv"
        venv.EnvBuilder(with_pip=False, clear=True).create(venv_dir)
        bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        cli = bin_dir / ("PIM_Calculator.exe" if os.name == "nt" else "PIM_Calculator")
        env = os.environ.copy()
        env.pop("VIRTUAL_ENV", None)
        env.pop("PYTHONPATH", None)
        _run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python),
                str(artifact),
            ],
            tmp,
            env,
        )
        clean_env = _minimal_env(tmp, {"PATH": f"{bin_dir}:/usr/bin:/bin"})
        version_proc = _run([str(cli), "--version"], tmp, clean_env)
        assert version_proc.stdout.strip() == version, (
            f"{label} --version printed {version_proc.stdout!r}, want {version!r}"
        )
        import_proc = _run(
            [
                str(python),
                "-c",
                "import PIM_Calculator; print(PIM_Calculator.__version__)",
            ],
            tmp,
            clean_env,
        )
        assert import_proc.stdout.strip() == version, (
            f"{label} package __version__ printed {import_proc.stdout!r}, "
            f"want {version!r}"
        )
        out = tmp / "out.json"
        _run(
            [
                str(cli),
                "2152,1932",
                "--rx_list=1752,1900",
                f"--output_file={out}",
            ],
            tmp,
            clean_env,
        )
        assert out.is_file(), f"{label} canonical run did not write JSON"
        _assert_canonical_json(out, (4, 10))


def check_assets(staging: Path, version: str) -> None:
    assert staging.is_dir(), f"staging dir missing: {staging}"
    expected = [_go_asset(version, target) for target in GO_TARGETS]
    expected += [_mojo_asset(version), _wheel_asset(version), _sdist_asset(version)]
    for name in expected:
        asset = staging / name
        assert asset.is_file() and asset.stat().st_size > 0, (
            f"missing or empty: {asset}"
        )
    for target in GO_TARGETS:
        _assert_executable_format(staging / _go_asset(version, target), target)
    _verify_checksums(staging)
    _smoke_go(staging, version)
    _smoke_mojo(staging, version)
    _install_and_smoke(staging / _wheel_asset(version), version, "wheel")
    _install_and_smoke(staging / _sdist_asset(version), version, "sdist")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--staging",
        type=Path,
        default=ROOT / "dist" / "release",
        help="Directory containing staged release assets",
    )
    parser.add_argument("--version", default=VERSION)
    args = parser.parse_args(argv)
    check_assets(args.staging.resolve(), args.version)
    print(f"release assets OK: {args.staging} (version {args.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
