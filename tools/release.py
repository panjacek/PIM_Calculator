#!/usr/bin/env python3
"""Automated semver release tool driven by conventional commits.

Stdlib only. Local default is a dry-run; ``--apply`` updates version files and
both uv lockfiles; ``--ci`` applies, commits and tags locally without pushing;
``--push TAG`` atomically pushes the prepared commit and tag from the CD
workflow after asset smoke tests. Root ``VERSION`` is the single source of
truth.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
PYPROJECT_FILES = (ROOT / "pyproject.toml", ROOT / "python" / "pyproject.toml")
_DEFAULT_VERSION_FILE = VERSION_FILE
_DEFAULT_PYPROJECT_FILES = PYPROJECT_FILES
RELEASE_FILES = (
    "VERSION",
    "pyproject.toml",
    "python/pyproject.toml",
    "uv.lock",
    "python/uv.lock",
)

SKIP_PREFIXES = ("docs/", "tests/", ".github/")
SKIP_SUFFIXES = (".md",)
SKIP_FILES = frozenset(
    {
        "LICENSE",
        ".gitignore",
        "coverage.xml",
        "coverage.out",
        "tmp_ui_error.png",
    }
)
RELEASE_TYPES = frozenset({"feat", "fix", "perf"})
TAG_PATTERN = r"^v(?P<version>\d+\.\d+\.\d+)$"
VERSION_PATTERN = r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$"
COMMIT_PATTERN = (
    r"^(?P<type>[A-Za-z]+)"
    r"(?:\((?P<scope>[^)]*)\))?"
    r"(?P<breaking>!)?:\s+"
    r"(?P<description>.+)$"
)
BREAKING_BODY_PATTERN = r"BREAKING[ -]CHANGE\b"
DEPENDENCY_PIN_PATTERN = re.compile(r"(pim-calculator==)[^\"'\s,]+")

_BUMP_RANK = {"patch": 1, "minor": 2, "major": 3}


@dataclass
class Commit:
    subject: str
    body: str
    kind: str | None
    breaking: bool
    description: str


@dataclass
class Plan:
    version: str | None
    tag: str | None
    bump: str | None
    reason: str
    last_tag: str | None
    commits: list[Commit]
    changed_paths: list[str]


def _version_file() -> Path:
    if VERSION_FILE != _DEFAULT_VERSION_FILE:
        return VERSION_FILE
    return ROOT / "VERSION"


def _pyproject_files() -> tuple[Path, ...]:
    if PYPROJECT_FILES != _DEFAULT_PYPROJECT_FILES:
        return PYPROJECT_FILES
    return (ROOT / "pyproject.toml", ROOT / "python" / "pyproject.toml")


def parse_commit(subject: str, body: str = "") -> Commit:
    """Parse a conventional commit title and optional body."""
    clean_subject = subject.strip()
    body_breaking = re.search(BREAKING_BODY_PATTERN, body) is not None
    match = re.match(COMMIT_PATTERN, clean_subject)
    if match is None:
        return Commit(
            subject=clean_subject,
            body=body,
            kind=None,
            breaking=body_breaking,
            description="",
        )
    breaking = bool(match.group("breaking")) or body_breaking
    return Commit(
        subject=clean_subject,
        body=body,
        kind=match.group("type").lower(),
        breaking=breaking,
        description=match.group("description"),
    )


def current_version() -> str:
    """Read and validate the repo version from root VERSION."""
    version = _version_file().read_text(encoding="utf-8").strip()
    _validate_version(version)
    return version


def _parse_version(version: str) -> tuple[int, int, int]:
    match = re.match(VERSION_PATTERN, version)
    if match is None:
        raise ValueError(f"invalid version {version!r}; expected X.Y.Z")
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
    )


def _validate_version(version: str) -> None:
    if re.match(VERSION_PATTERN, version) is None:
        raise ValueError(f"invalid version {version!r}; expected X.Y.Z")


def _git(*args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise SystemExit(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise SystemExit(f"{' '.join(cmd)} failed: {detail}")


def last_tag() -> str:
    """Return newest reachable vX.Y.Z tag, or exit when none exists."""
    output = _git("tag", "--merged", "HEAD", "--list", "v*", "--sort=-v:refname")
    for line in output.splitlines():
        tag = line.strip()
        if tag and re.match(TAG_PATTERN, tag):
            return tag
    raise SystemExit("no vX.Y.Z tag found")


def commits_since(tag: str) -> list[Commit]:
    """Conventional commits in ``tag..HEAD``."""
    output = _git("log", "--format=%B%x00", f"{tag}..HEAD")
    commits: list[Commit] = []
    for chunk in output.split("\x00"):
        text = chunk.strip()
        if not text:
            continue
        subject, _, body = text.partition("\n")
        commits.append(parse_commit(subject, body.strip()))
    return commits


def changed_paths(tag: str) -> list[str]:
    """Paths changed in ``tag..HEAD``."""
    output = _git("diff", "--name-only", f"{tag}..HEAD")
    return [line.strip() for line in output.splitlines() if line.strip()]


def is_release_path(path: str) -> bool:
    """Whether a changed path can justify a release."""
    normalized = path.strip().replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    name = normalized.rsplit("/", 1)[-1]
    if name in SKIP_FILES:
        return False
    if normalized.startswith(SKIP_PREFIXES):
        return False
    if "tests" in normalized.split("/")[:-1]:
        return False
    if normalized.endswith(SKIP_SUFFIXES):
        return False
    if name.startswith("test_") or name.endswith("_test.go"):
        return False
    return True


def bump_for(commits: Sequence[Commit], current: str) -> str | None:
    """Strongest semver bump implied by conventional commits."""
    major, _, _ = _parse_version(current)
    best: str | None = None
    for commit in commits:
        if commit.kind is None:
            continue
        bump: str | None = None
        if commit.breaking:
            bump = "minor" if major == 0 else "major"
        elif commit.kind == "feat":
            bump = "minor"
        elif commit.kind in RELEASE_TYPES:
            bump = "patch"
        if bump is not None and (best is None or _BUMP_RANK[bump] > _BUMP_RANK[best]):
            best = bump
    return best


def next_version(version: str, bump: str | None) -> str | None:
    """Apply a bump to a strict X.Y.Z version, resetting lower parts."""
    major, minor, patch = _parse_version(version)
    if bump is None:
        return None
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"unknown bump {bump!r}")


def decide_version(
    current: str,
    tag_version: str,
    bump: str | None,
    has_code: bool,
) -> str | None:
    """Decide target version or None when no release is needed."""
    current_key = _parse_version(current)
    tag_key = _parse_version(tag_version)
    if current_key != tag_key:
        return current if current_key > tag_key else None
    if bump is None or not has_code:
        return None
    return next_version(current, bump)


def build_plan() -> Plan:
    """Build the release plan from VERSION, tags and commits since last tag."""
    current = current_version()
    try:
        tag = last_tag()
    except SystemExit as exc:
        if str(exc) != "no vX.Y.Z tag found":
            raise
        return Plan(
            version=current,
            tag=f"v{current}",
            bump=None,
            reason="initial release baseline (no vX.Y.Z tag exists)",
            last_tag=None,
            commits=[],
            changed_paths=[],
        )

    match = re.match(TAG_PATTERN, tag)
    if match is None:
        raise SystemExit(f"unsupported tag format: {tag}")
    tag_version = match.group("version")
    commits = commits_since(tag)
    paths = changed_paths(tag)
    bump = bump_for(commits, current)
    has_code = any(is_release_path(path) for path in paths)
    version = decide_version(current, tag_version, bump, has_code)

    if version is None:
        if _parse_version(current) < _parse_version(tag_version):
            reason = f"VERSION {current} is lower than last tag {tag}"
        elif bump is None:
            reason = "no releasable conventional commits"
        elif not has_code:
            reason = "no release-relevant code changes"
        else:
            reason = "no version change required"
        return Plan(
            version=None,
            tag=None,
            bump=bump,
            reason=reason,
            last_tag=tag,
            commits=commits,
            changed_paths=paths,
        )

    if _parse_version(current) > _parse_version(tag_version):
        reason = f"manual version bump above {tag}"
    else:
        reason = f"conventional commit bump: {bump}"
    return Plan(
        version=version,
        tag=f"v{version}",
        bump=bump,
        reason=reason,
        last_tag=tag,
        commits=commits,
        changed_paths=paths,
    )


def update_version(version: str, path: Path | None = None) -> None:
    """Write strict X.Y.Z to root VERSION (or an explicit test path)."""
    _validate_version(version)
    target = path if path is not None else _version_file()
    target.write_text(f"{version}\n", encoding="utf-8")


def update_pyproject(version: str, path: Path | None = None) -> None:
    """Update the first ``version = "X.Y.Z"`` line and pim-calculator pin."""
    _validate_version(version)
    target = path if path is not None else _pyproject_files()[0]
    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    replaced = False
    for index, line in enumerate(lines):
        content = line.rstrip("\r\n")
        ending = line[len(content) :]
        if not replaced and re.fullmatch(r'version = "[^"]+"', content):
            lines[index] = f'version = "{version}"{ending}'
            replaced = True
            continue
        updated = DEPENDENCY_PIN_PATTERN.sub(rf"\g<1>{version}", content)
        if updated != content:
            lines[index] = updated + ending
    if not replaced:
        raise ValueError(f'no version = "..." line found in {target}')
    target.write_text("".join(lines), encoding="utf-8")


def write_github_outputs(plan: Plan) -> None:
    """Append release outputs and step summary when running in Actions."""
    released = plan.version is not None and plan.tag is not None
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        lines = [f"released={'true' if released else 'false'}"]
        if released:
            assert plan.version is not None
            assert plan.tag is not None
            lines.append(f"version={plan.version}")
            lines.append(f"tag={plan.tag}")
        with open(output_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        heading = plan.tag if released else "skipped"
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(f"## Release {heading}\n{plan.reason}\n")


def print_plan(plan: Plan) -> None:
    """Print a human-readable dry-run plan."""
    if plan.version is None or plan.tag is None:
        print(f"no release: {plan.reason}")
        return
    print(f"release {plan.tag}: {plan.reason}")
    for commit in plan.commits:
        if commit.kind is None:
            continue
        if commit.breaking or commit.kind in RELEASE_TYPES:
            print(f"  - {commit.subject}")


def ensure_ci_environment() -> None:
    """Refuse --ci/--push outside GitHub Actions."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("--ci/--push requires GitHub Actions (GITHUB_ACTIONS=true)")


def ensure_clean() -> None:
    """Refuse --ci with modified tracked files."""
    status = _git("status", "--porcelain", "--untracked-files=no")
    if status.strip():
        raise SystemExit(f"working tree is not clean:\n{status.strip()}")


def ensure_current_main() -> None:
    """Fetch origin main and require HEAD == origin/main."""
    _git("fetch", "origin", "main")
    head = _git("rev-parse", "HEAD").strip()
    origin_main = _git("rev-parse", "origin/main").strip()
    if head != origin_main:
        raise SystemExit(f"HEAD {head} is not current origin/main {origin_main}")


def _local_tag_commit(tag: str) -> str | None:
    """Return commit SHA a local tag points at, or None if absent."""
    proc = subprocess.run(
        [
            "git",
            "rev-parse",
            "--verify",
            "--quiet",
            f"refs/tags/{tag}^{{commit}}",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    commit = proc.stdout.strip()
    return commit or None


def apply_plan(plan: Plan) -> None:
    """Write the release version to VERSION/pyprojects and refresh locks."""
    if plan.version is None:
        return
    update_version(plan.version)
    for pyproject in _pyproject_files():
        update_pyproject(plan.version, pyproject)
    _run(["uv", "lock"], cwd=ROOT)
    _run(["uv", "lock", "--project", "python"], cwd=ROOT)


def _has_staged_changes() -> bool:
    proc = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in (0, 1):
        detail = (proc.stderr or proc.stdout).strip()
        raise SystemExit(f"git diff --cached --quiet failed: {detail}")
    return proc.returncode == 1


def commit_and_tag(plan: Plan) -> None:
    """Stage release files, commit if changed, and create local tag if missing."""
    if plan.version is None or plan.tag is None:
        return
    _git("add", *RELEASE_FILES)
    if _has_staged_changes():
        _git("commit", "-m", f"chore(release): {plan.tag}")

    existing = _local_tag_commit(plan.tag)
    if existing is not None:
        head = _git("rev-parse", "HEAD").strip()
        if existing != head:
            raise SystemExit(
                f"tag {plan.tag} already exists at {existing}, expected {head}"
            )
    else:
        _git("tag", "-a", plan.tag, "-m", f"Release {plan.tag}")


def push_release(tag: str) -> None:
    """Atomically push the prepared HEAD and local release tag to origin."""
    if re.fullmatch(TAG_PATTERN, tag) is None:
        raise SystemExit(f"invalid release tag: {tag!r}")
    existing = _local_tag_commit(tag)
    if existing is None:
        raise SystemExit(f"local tag {tag} does not exist")
    head = _git("rev-parse", "HEAD").strip()
    if existing != head:
        raise SystemExit(f"tag {tag} points at {existing}, expected HEAD {head}")
    _git("push", "--atomic", "origin", "HEAD:main", f"refs/tags/{tag}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Write version files and lockfiles without committing",
    )
    mode.add_argument(
        "--ci",
        action="store_true",
        help="Apply, commit and tag locally in GitHub Actions (no push)",
    )
    mode.add_argument(
        "--push",
        metavar="TAG",
        help="Atomically push a prepared release commit and local tag",
    )
    args = parser.parse_args(argv)

    if args.push is not None:
        ensure_ci_environment()
        push_release(args.push)
        return 0

    if args.ci:
        ensure_ci_environment()
        ensure_clean()
        ensure_current_main()
        plan = build_plan()
        print_plan(plan)
        if plan.version is not None:
            apply_plan(plan)
            commit_and_tag(plan)
        write_github_outputs(plan)
        return 0

    plan = build_plan()
    print_plan(plan)
    if args.apply and plan.version is not None:
        apply_plan(plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
