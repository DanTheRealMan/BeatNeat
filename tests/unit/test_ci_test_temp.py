"""Self-hosted CI cleans only the temporary directories created by its test job."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"


def test_self_hosted_jobs_isolate_both_pytest_invocations() -> None:
    workflow = WORKFLOW.read_text("utf-8")
    jobs = yaml.safe_load(workflow)["jobs"]
    # Nested pytest runs must not inherit the parent's --basetemp and clear it.
    assert "PYTEST_ADDOPTS" not in workflow
    for name in ("test-shards", "test-unit", "test-stateful"):
        steps = jobs[name]["steps"]
        setup = next(step for step in steps if step.get("id") == "test_temp")
        fallback, lane = [step for step in steps if "uv run pytest" in step.get("run", "")]
        cleanup = steps[-1]
        assert steps.index(setup) < steps.index(fallback) < steps.index(lane)
        assert setup["if"] == "runner.environment == 'self-hosted'"
        assert 'mktemp -d "${RUNNER_TEMP:?}/pytest.XXXXXXXX"' in setup["run"]
        assert cleanup["if"] == (
            "always() && runner.environment == 'self-hosted' "
            "&& steps.test_temp.outcome == 'success'"
        )
        assert setup["env"]["SYSTEM_TEMP"] == cleanup["env"]["SYSTEM_TEMP"] == "/tmp"
        for step in (fallback, lane, cleanup):
            assert step["env"]["TEST_TEMP"] == "${{ steps.test_temp.outputs.dir }}"
        assert 'if [ -n "$TEST_TEMP" ]' in fallback["run"]
        assert fallback["if"] == "matrix.shard == 'unit'"
        assert "if" not in lane
        assert '--shard "${{ matrix.shard }}"' in lane["run"]
        assert '--basetemp="$TEST_TEMP/sqlite"' in fallback["run"]
        assert '"${base[@]}"' in fallback["run"]
        assert "if ($env:TEST_TEMP)" in lane["run"]
        assert '$common += "--basetemp=$env:TEST_TEMP/lane"' in lane["run"]
        assert lane["run"].count("uv run pytest @common") == 2
        assert "if ($qtRecord) { uv run python -m scripts.ci_qt_batches @common } else {" in (
            " ".join(lane["run"].split())
        )


def _bash() -> Path:
    if os.name == "nt":
        git = shutil.which("git")
        if git and (bash := Path(git).parents[1] / "bin/bash.exe").is_file():
            return bash
        pytest.skip("Git Bash is unavailable")
    if sys.platform == "linux" and Path("/bin/bash").is_file():
        return Path("/bin/bash")
    pytest.skip("The Linux runner steps require Bash with mapfile -d")


def test_job_cleanup_is_scoped_and_repeatable(tmp_path: Path) -> None:
    steps = yaml.safe_load(WORKFLOW.read_text("utf-8"))["jobs"]["test-unit"]["steps"]
    setup = next(step for step in steps if step.get("id") == "test_temp")
    cleanup = steps[-1]
    assert setup["shell"] == cleanup["shell"] == "bash"
    runner = tmp_path / "runner temp"
    system = tmp_path / "tmp"
    runner.mkdir()
    system.mkdir()
    output = tmp_path / "output"
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(RUNNER_TEMP=runner.name, SYSTEM_TEMP=system.name, GITHUB_OUTPUT=output.name)

    def run(script: str, *, check: bool = True) -> int:
        return subprocess.run(
            [_bash(), "--noprofile", "--norc", "-eo", "pipefail"],
            cwd=tmp_path,
            env=env,
            input=script,
            text=True,
            check=check,
        ).returncode

    evidence = runner / "mp3-cleaner-test-evidence"
    evidence.mkdir()
    keep = [system / "qa-older", system / "mp3-cleaner-older", system / "other"]
    for path in keep:
        path.mkdir()
    if os.name != "nt":
        keep.append(system / "qa-existing\nfolder")
        keep[-1].mkdir()
    for attempt in range(2):
        output.write_text("", encoding="utf-8")
        run(setup["run"])
        directory = output.read_text("utf-8").strip().removeprefix("dir=")
        root = tmp_path / directory
        assert root.parent == runner and root.is_dir()
        for subdir in ("lane", "sqlite"):
            (root / subdir).mkdir()
        if not attempt:
            keep.append(system / "qa-file")
            keep[-1].touch()
            keep.append(system / "other" / "mp3-cleaner-nested")
            keep[-1].mkdir()
        for path in (system / "qa-new one", system / "mp3-cleaner-new"):
            path.mkdir()
            (path / "scratch").touch()
        if os.name != "nt":
            link = system / "qa-link"
            link.symlink_to(evidence, target_is_directory=True)
        env["TEST_TEMP"] = evidence.relative_to(tmp_path).as_posix()
        assert run(cleanup["run"], check=False) != 0
        assert evidence.is_dir()
        env["TEST_TEMP"] = directory
        run(cleanup["run"])
        if os.name != "nt":
            assert link.is_symlink()
            link.unlink()
        assert list(runner.iterdir()) == [evidence]
        assert set(system.rglob("*")) == set(keep)
