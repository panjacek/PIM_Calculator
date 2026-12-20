"""Unit tests for the automated semver release tool (tools/release.py)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import release

ROOT = Path(__file__).resolve().parent.parent
RELEASE_BODY = "BREAKING CHANGE: dropped old API"


def _plan(
    *,
    version: str | None = "0.5.0",
    tag: str | None = "v0.5.0",
    bump: str | None = "minor",
    reason: str = "conventional commit bump: minor",
    last_tag: str | None = "v0.4.1",
    commits: list[release.Commit] | None = None,
    changed_paths: list[str] | None = None,
) -> release.Plan:
    return release.Plan(
        version=version,
        tag=tag,
        bump=bump,
        reason=reason,
        last_tag=last_tag,
        commits=commits or [],
        changed_paths=changed_paths or [],
    )


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo_with_remote(tmp_path: Path, name: str = "repo") -> tuple[Path, Path]:
    remote = tmp_path / f"{name}-remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Release Test")
    return repo, remote


def _write_release_files(repo: Path, version: str) -> None:
    (repo / "VERSION").write_text(f"{version}\n")
    (repo / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nversion = "{version}"\n'
        f'dependencies = ["pim-calculator=={version}"]\n'
    )
    (repo / "python").mkdir(exist_ok=True)
    (repo / "python" / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nversion = "{version}"\n'
    )


class TestParseCommit:
    def test_feat_breaking_bang(self) -> None:
        commit = release.parse_commit("feat(tui)!: new layout")
        assert commit.kind == "feat"
        assert commit.breaking is True
        assert commit.description == "new layout"

    def test_breaking_body_marker(self) -> None:
        commit = release.parse_commit("fix: drop legacy flag", RELEASE_BODY)
        assert commit.kind == "fix"
        assert commit.breaking is True

    def test_breaking_dash_marker(self) -> None:
        commit = release.parse_commit("chore: drop old", "BREAKING-CHANGE: gone")
        assert commit.breaking is True

    def test_nonconventional_ignored_even_with_marker(self) -> None:
        commit = release.parse_commit("update stuff", RELEASE_BODY)
        assert commit.kind is None
        assert release.bump_for([commit], "0.4.1") is None


class TestBumpRules:
    def test_feat_wins_over_fix(self) -> None:
        commits = [
            release.parse_commit("fix: bug"),
            release.parse_commit("feat: new"),
        ]
        assert release.bump_for(commits, "0.4.1") == "minor"

    def test_breaking_0x_is_minor(self) -> None:
        commits = [release.parse_commit("feat: drop old", RELEASE_BODY)]
        assert release.bump_for(commits, "0.4.1") == "minor"

    def test_breaking_1x_is_major(self) -> None:
        commits = [release.parse_commit("fix!: drop old")]
        assert release.bump_for(commits, "1.2.3") == "major"

    def test_fix_and_perf_patch(self) -> None:
        assert release.bump_for([release.parse_commit("fix: x")], "0.4.1") == "patch"
        assert release.bump_for([release.parse_commit("perf: x")], "0.4.1") == "patch"

    @pytest.mark.parametrize(
        "subject",
        ["docs: update", "test: add", "chore: deps", "ci: workflow", "build: x"],
    )
    def test_non_release_types(self, subject: str) -> None:
        assert release.bump_for([release.parse_commit(subject)], "0.4.1") is None

    def test_next_version_resets_lower_parts(self) -> None:
        assert release.next_version("1.2.3", "major") == "2.0.0"
        assert release.next_version("1.2.3", "minor") == "1.3.0"
        assert release.next_version("1.2.3", "patch") == "1.2.4"
        assert release.next_version("1.2.3", None) is None


class TestDecideVersion:
    def test_manual_bump(self) -> None:
        assert release.decide_version("0.5.0", "0.4.1", None, False) == "0.5.0"

    def test_lower_than_tag_skips(self) -> None:
        assert release.decide_version("0.3.9", "0.4.1", "minor", True) is None

    def test_same_version_needs_bump_and_code(self) -> None:
        assert release.decide_version("0.4.1", "0.4.1", None, True) is None
        assert release.decide_version("0.4.1", "0.4.1", "minor", False) is None
        assert release.decide_version("0.4.1", "0.4.1", "minor", True) == "0.5.0"


class TestReleasePaths:
    @pytest.mark.parametrize(
        "path",
        [
            "docs/versioning.md",
            "tests/test_release.py",
            ".github/workflows/ci.yml",
            "README.md",
            "python/PIM_Calculator/tests/test_pim_calc.py",
            "go/PIM_Calculator/pim_calc_test.go",
            "mojo/test_pim_calc.mojo",
            "LICENSE",
            ".gitignore",
            "coverage.xml",
            "coverage.out",
            "tmp_ui_error.png",
        ],
    )
    def test_non_release_paths(self, path: str) -> None:
        assert release.is_release_path(path) is False

    @pytest.mark.parametrize(
        "path",
        [
            "VERSION",
            "pyproject.toml",
            "python/pyproject.toml",
            "python/PIM_Calculator/pim_calc.py",
            "go/PIM_Calculator/pim_calc.go",
            "mojo/cli.mojo",
            "web/app.py",
        ],
    )
    def test_release_paths(self, path: str) -> None:
        assert release.is_release_path(path) is True


class TestBuildPlan:
    def test_initial_baseline_when_no_tag(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(release, "current_version", lambda: "0.4.1")

        def no_tag() -> str:
            raise SystemExit("no vX.Y.Z tag found")

        monkeypatch.setattr(release, "last_tag", no_tag)
        plan = release.build_plan()
        assert plan.version == "0.4.1"
        assert plan.tag == "v0.4.1"
        assert plan.bump is None
        assert plan.last_tag is None
        assert plan.commits == []
        assert plan.changed_paths == []
        assert "initial" in plan.reason

    def test_manual_bump_without_commits_releases(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(release, "current_version", lambda: "0.5.0")
        monkeypatch.setattr(release, "last_tag", lambda: "v0.4.1")
        monkeypatch.setattr(release, "commits_since", lambda tag: [])
        monkeypatch.setattr(release, "changed_paths", lambda tag: [])
        plan = release.build_plan()
        assert plan.version == "0.5.0"
        assert plan.tag == "v0.5.0"
        assert plan.bump is None
        assert "manual" in plan.reason

    def test_same_version_without_bump_skips(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(release, "current_version", lambda: "0.4.1")
        monkeypatch.setattr(release, "last_tag", lambda: "v0.4.1")
        monkeypatch.setattr(release, "commits_since", lambda tag: [])
        monkeypatch.setattr(
            release, "changed_paths", lambda tag: ["python/PIM_Calculator/pim_calc.py"]
        )
        plan = release.build_plan()
        assert plan.version is None
        assert plan.tag is None

    def test_feat_without_code_changes_skips(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(release, "current_version", lambda: "0.4.1")
        monkeypatch.setattr(release, "last_tag", lambda: "v0.4.1")
        monkeypatch.setattr(
            release, "commits_since", lambda tag: [release.parse_commit("feat: docs")]
        )
        monkeypatch.setattr(release, "changed_paths", lambda tag: ["docs/guide.md"])
        plan = release.build_plan()
        assert plan.version is None
        assert plan.bump == "minor"
        assert "code" in plan.reason

    def test_feat_with_code_releases(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(release, "current_version", lambda: "0.4.1")
        monkeypatch.setattr(release, "last_tag", lambda: "v0.4.1")
        monkeypatch.setattr(
            release, "commits_since", lambda tag: [release.parse_commit("feat: new")]
        )
        monkeypatch.setattr(
            release, "changed_paths", lambda tag: ["python/PIM_Calculator/pim_calc.py"]
        )
        plan = release.build_plan()
        assert plan.version == "0.5.0"
        assert plan.tag == "v0.5.0"
        assert plan.bump == "minor"


class TestVersionFiles:
    def test_update_version(self, tmp_path: Path) -> None:
        path = tmp_path / "VERSION"
        path.write_text("0.4.1\n")
        release.update_version("0.5.0", path)
        assert path.read_text() == "0.5.0\n"

    def test_update_pyproject_updates_version_and_dependency_pin(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "pyproject.toml"
        path.write_text((ROOT / "pyproject.toml").read_text())
        release.update_pyproject("9.9.9", path)
        text = path.read_text()
        assert 'version = "9.9.9"' in text
        assert "pim-calculator==9.9.9" in text

    def test_update_python_pyproject(self, tmp_path: Path) -> None:
        path = tmp_path / "pyproject.toml"
        path.write_text((ROOT / "python" / "pyproject.toml").read_text())
        release.update_pyproject("9.9.9", path)
        assert 'version = "9.9.9"' in path.read_text()

    def test_update_pyproject_missing_version_line_errors(self, tmp_path: Path) -> None:
        path = tmp_path / "pyproject.toml"
        path.write_text('[project]\nname = "x"\n')
        with pytest.raises(ValueError, match="no version"):
            release.update_pyproject("0.5.0", path)

    def test_apply_plan_writes_both_manifests_and_both_locks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        version_file = tmp_path / "VERSION"
        version_file.write_text("0.4.1\n")
        root_pyproject = tmp_path / "pyproject.toml"
        root_pyproject.write_text(
            '[project]\nname = "x"\nversion = "0.4.1"\n'
            'dependencies = ["pim-calculator==0.4.1"]\n'
        )
        py_pyproject = tmp_path / "python" / "pyproject.toml"
        py_pyproject.parent.mkdir()
        py_pyproject.write_text('[project]\nname = "x"\nversion = "0.4.1"\n')
        calls: list[tuple[list[str], Path]] = []

        def fake_run(cmd: list[str], cwd: Path = release.ROOT) -> None:
            calls.append((cmd, cwd))

        monkeypatch.setattr(release, "ROOT", tmp_path)
        monkeypatch.setattr(release, "VERSION_FILE", version_file)
        monkeypatch.setattr(release, "PYPROJECT_FILES", (root_pyproject, py_pyproject))
        monkeypatch.setattr(release, "_run", fake_run)
        release.apply_plan(_plan(version="0.5.0", tag="v0.5.0"))
        assert version_file.read_text() == "0.5.0\n"
        assert 'version = "0.5.0"' in root_pyproject.read_text()
        assert "pim-calculator==0.5.0" in root_pyproject.read_text()
        assert 'version = "0.5.0"' in py_pyproject.read_text()
        assert calls == [
            (["uv", "lock"], tmp_path),
            (["uv", "lock", "--project", "python"], tmp_path),
        ]

        skip = _plan(version=None, tag=None, bump=None, reason="no release")
        release.apply_plan(skip)
        assert len(calls) == 2


class TestGithubOutputs:
    def test_release_and_skip_outputs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        output = tmp_path / "output.txt"
        summary = tmp_path / "summary.md"
        monkeypatch.setenv("GITHUB_OUTPUT", str(output))
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        release.write_github_outputs(_plan(version="0.5.0", tag="v0.5.0"))
        release.write_github_outputs(
            _plan(
                version=None,
                tag=None,
                bump=None,
                reason="no releasable conventional commits",
            )
        )
        assert output.read_text() == (
            "released=true\nversion=0.5.0\ntag=v0.5.0\nreleased=false\n"
        )
        summary_text = summary.read_text()
        assert "## Release v0.5.0" in summary_text
        assert "## Release skipped" in summary_text
        assert "no releasable conventional commits" in summary_text

    def test_unset_paths_are_noop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        release.write_github_outputs(_plan())


class TestGuards:
    def test_ci_environment_requires_actions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        with pytest.raises(SystemExit, match="GitHub Actions"):
            release.ensure_ci_environment()

    def test_ensure_current_main_rejects_different_commit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo_a, remote = _init_git_repo_with_remote(tmp_path, "a")
        (repo_a / "file").write_text("one\n")
        _git(repo_a, "add", "file")
        _git(repo_a, "commit", "-m", "one")
        _git(repo_a, "remote", "add", "origin", str(remote))
        _git(repo_a, "push", "-u", "origin", "main")

        repo_b = tmp_path / "b"
        _git(tmp_path, "clone", str(remote), str(repo_b))
        _git(repo_b, "config", "user.email", "test@example.com")
        _git(repo_b, "config", "user.name", "Release Test")
        (repo_b / "file").write_text("two\n")
        _git(repo_b, "add", "file")
        _git(repo_b, "commit", "-m", "two")
        _git(repo_b, "push", "origin", "main")

        monkeypatch.setattr(release, "ROOT", repo_a)
        with pytest.raises(SystemExit, match="origin/main"):
            release.ensure_current_main()

        monkeypatch.setattr(release, "ROOT", repo_b)
        release.ensure_current_main()

    def test_ensure_clean_rejects_modified_tracked_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo, _remote = _init_git_repo_with_remote(tmp_path)
        (repo / "tracked.txt").write_text("clean\n")
        _git(repo, "add", "tracked.txt")
        _git(repo, "commit", "-m", "initial")
        monkeypatch.setattr(release, "ROOT", repo)
        release.ensure_clean()
        (repo / "tracked.txt").write_text("dirty\n")
        with pytest.raises(SystemExit, match="not clean"):
            release.ensure_clean()


class TestCommitTagAndPush:
    def test_commit_and_tag_commands_and_commit_condition(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded: list[tuple[str, ...]] = []

        def fake_git(*args: str) -> str:
            recorded.append(args)
            return ""

        monkeypatch.setattr(release, "_git", fake_git)
        monkeypatch.setattr(release, "_local_tag_commit", lambda tag: None)
        monkeypatch.setattr(release, "_has_staged_changes", lambda: True)
        release.commit_and_tag(_plan(version="0.5.0", tag="v0.5.0"))
        assert ("add", *release.RELEASE_FILES) in recorded
        assert ("commit", "-m", "chore(release): v0.5.0") in recorded
        assert (
            "tag",
            "-a",
            "v0.5.0",
            "-m",
            "Release v0.5.0",
        ) in recorded
        assert all(cmd[0] != "push" for cmd in recorded)

        recorded.clear()
        monkeypatch.setattr(release, "_has_staged_changes", lambda: False)
        release.commit_and_tag(_plan(version="0.5.0", tag="v0.5.0"))
        assert all(cmd[0] != "commit" for cmd in recorded)
        assert all(cmd[0] != "push" for cmd in recorded)

    def test_push_release_command_and_validation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded: list[tuple[str, ...]] = []

        def fake_git(*args: str) -> str:
            recorded.append(args)
            if args[:2] == ("rev-parse", "HEAD"):
                return "abc123\n"
            return ""

        monkeypatch.setattr(release, "_git", fake_git)
        monkeypatch.setattr(release, "_local_tag_commit", lambda tag: "abc123")
        release.push_release("v0.5.0")
        assert recorded[-1] == (
            "push",
            "--atomic",
            "origin",
            "HEAD:main",
            "refs/tags/v0.5.0",
        )

        recorded.clear()
        with pytest.raises(SystemExit, match="invalid release tag"):
            release.push_release("bad-tag")
        assert recorded == []

        monkeypatch.setattr(release, "_local_tag_commit", lambda tag: None)
        with pytest.raises(SystemExit, match="does not exist"):
            release.push_release("v0.5.0")

        monkeypatch.setattr(release, "_local_tag_commit", lambda tag: "other")
        with pytest.raises(SystemExit, match="points at"):
            release.push_release("v0.5.0")

    def test_commit_tag_then_atomic_push(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo, remote = _init_git_repo_with_remote(tmp_path)
        _write_release_files(repo, "0.4.1")
        (repo / "uv.lock").write_text("lock\n")
        (repo / "python" / "uv.lock").write_text("lock\n")
        _git(
            repo,
            "add",
            "VERSION",
            "pyproject.toml",
            "python/pyproject.toml",
            "uv.lock",
            "python/uv.lock",
        )
        _git(repo, "commit", "-m", "initial")
        _git(repo, "remote", "add", "origin", str(remote))
        _git(repo, "push", "-u", "origin", "main")

        _write_release_files(repo, "0.5.0")
        monkeypatch.setattr(release, "ROOT", repo)
        tag = "v0.5.0"
        plan = _plan(version="0.5.0", tag=tag)
        release.commit_and_tag(plan)

        # Local tag/commit only: remote is unchanged until push_release.
        assert _git(tmp_path, "--git-dir", str(remote), "log", "-1", "--format=%s") == (
            "initial"
        )
        assert _git(tmp_path, "--git-dir", str(remote), "tag", "--list") == ""

        release.push_release(tag)
        assert _git(tmp_path, "--git-dir", str(remote), "log", "-1", "--format=%s") == (
            "chore(release): v0.5.0"
        )
        assert (
            _git(tmp_path, "--git-dir", str(remote), "cat-file", "-t", "v0.5.0")
            == "tag"
        )
        assert _git(tmp_path, "--git-dir", str(remote), "rev-parse", "main") == _git(
            tmp_path, "--git-dir", str(remote), "rev-parse", "v0.5.0^{commit}"
        )

        # Existing tag at the same commit is left untouched (no new commit).
        release.commit_and_tag(plan)
        release.push_release(tag)
        assert _git(tmp_path, "--git-dir", str(remote), "log", "-1", "--format=%s") == (
            "chore(release): v0.5.0"
        )

        # Existing tag pointing at a different commit is an error.
        (repo / "VERSION").write_text("0.5.1\n")
        _git(repo, "add", "VERSION")
        _git(repo, "commit", "-m", "later change")
        with pytest.raises(SystemExit, match="already exists"):
            release.commit_and_tag(_plan(version="0.5.0", tag="v0.5.0"))


class TestCli:
    @pytest.mark.parametrize(
        "argv",
        [
            ["--apply", "--ci"],
            ["--apply", "--push", "v0.5.0"],
            ["--ci", "--push", "v0.5.0"],
        ],
    )
    def test_mutually_exclusive_flags(self, argv: list[str]) -> None:
        with pytest.raises(SystemExit):
            release.main(argv)

    def test_push_requires_actions(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        with pytest.raises(SystemExit, match="GitHub Actions"):
            release.main(["--push", "v0.5.0"])

    def test_apply_skipped_plan_leaves_files_untouched(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        skip = _plan(version=None, tag=None, bump=None, reason="no release")
        called = False

        def fail_apply(plan: release.Plan) -> None:
            nonlocal called
            called = True

        monkeypatch.setattr(release, "build_plan", lambda: skip)
        monkeypatch.setattr(release, "apply_plan", fail_apply)
        assert release.main(["--apply"]) == 0
        assert called is False
