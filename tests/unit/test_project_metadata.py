"""Release metadata regressions."""

import ast
import re
import tomllib
from pathlib import Path

import yaml
from tests.ci_matrix import ci_rows

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _document(relative_path: str) -> str:
    """A document with the pages it was split into (0.8.36, part SP: ``docs/user-guide.md`` and
    ``docs/user-guide/**``)."""

    path = PROJECT_ROOT / relative_path
    folder = path.with_suffix("")
    pages = sorted(folder.rglob("*.md")) if folder.is_dir() else []
    return "\n".join(item.read_text(encoding="utf-8") for item in (path, *pages))


REPOSITORY_URL = "https://github.com/DanTheRealMan/beatneat"
# The same explicit opt-in applies to runner selection, scheduling and private-only jobs.
CI_PRIVATE = (
    "github.event.repository.visibility == 'private' && "
    """contains(fromJSON('["docker","docker-laptop","both"]'), vars.CI_RUNNER_POOL) && """
    "toJSON(github.event.repository.fork) == 'false' && "
    "(github.event_name != 'pull_request' || "
    "github.event.pull_request.head.repo.full_name == github.repository)"
)
CI_RUNNER_POOL = (
    "vars.CI_RUNNER_POOL == 'both' && ((endsWith(github.run_number, '0') || "
    "endsWith(github.run_number, '2') || endsWith(github.run_number, '4') || "
    "endsWith(github.run_number, '6') || endsWith(github.run_number, '8')) && 'docker' || "
    "'docker-laptop') || vars.CI_RUNNER_POOL"
)
CI_SELF_HOSTED = (
    """fromJSON(format('["self-hosted", "Linux", "X64", "{0}"]', """ + CI_RUNNER_POOL + "))"
)
CI_RUNS_ON = "${{ " + CI_PRIVATE + " && " + CI_SELF_HOSTED + " || 'ubuntu-22.04' }}"
DUAL = (
    "github.event.repository.visibility == 'private' && "
    "toJSON(github.event.repository.fork) == 'false' && "
    "vars.CI_RUNNER_POOL == 'docker-laptop' && github.event_name == 'push' && "
    "github.ref != format('refs/heads/{0}', github.event.repository.default_branch) && "
    "contains(github.event.head_commit.message, '[dual-qt]')"
)
SPLIT_RUNNER = (
    "${{ " + DUAL + " && matrix.remote && "
    """fromJSON('["self-hosted", "Linux", "X64", "docker"]') || """ + CI_RUNS_ON[4:]
)
CI_ATTEST = (
    "github.event_name == 'push' && github.event.repository.visibility == 'public' && "
    "toJSON(github.event.repository.fork) == 'false' && "
    "github.repository == 'DanTheRealMan/BeatNeat'"
)
CI_SHARD_JOBS = ["test-shards", "test-unit", "test-stateful"]
QUALITY_INPUTS = [*CI_SHARD_JOBS, "test-public"]
CI_POOLED_JOBS = ["already-tested", "test-unit", "test-stateful", "quality"]


def _jobs_running_on(workflow: str, runs_on: object) -> list[str]:
    jobs = yaml.safe_load(workflow)["jobs"]
    return [name for name, job in jobs.items() if job.get("runs-on") == runs_on]


def test_readme_links_repository_files_relatively_and_keeps_the_project_urls() -> None:
    """0.8.x (unreleased; part Y7): README.md links the repository's files with relative
    paths, so they open in whichever GitHub repository or fork is viewed (absolute links
    pointed at one repository's snapshot and could be "Not Found" elsewhere). The project
    URLs stay absolute: they name the public repository."""

    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    metadata = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project_urls = metadata["project"]["urls"]

    assert "](docs/" in readme
    assert f"{REPOSITORY_URL}/blob/" not in readme and f"{REPOSITORY_URL}/tree/" not in readme
    assert project_urls["Homepage"] == REPOSITORY_URL
    assert project_urls["Repository"] == REPOSITORY_URL
    assert project_urls["Documentation"] == f"{REPOSITORY_URL}/blob/master/docs/user-guide.md"


def test_readme_offers_the_windows_setup_before_source_installation() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    installer = (PROJECT_ROOT / "packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    name = re.search(r"(?m)^OutputBaseFilename=(.+)$", installer)
    assert name
    asset = name[1].replace("{#AppVersion}", "<version>") + ".exe"
    setup, source = readme.split("git clone", 1)
    assert asset in setup and f"{REPOSITORY_URL}/releases)" in setup
    assert "SmartScreen" in setup and "Unknown publisher" in setup
    assert (
        setup.index("**More info**")
        < setup.index("check the file name")
        < setup.index("**Run anyway**")
    )
    assert "install.ps1" in source
    assert "source only" not in readme
    for server in ("Plex", "Kodi", "Navidrome", "Jellyfin", "Emby"):
        assert server in readme


def test_first_run_explains_the_short_path_to_identification() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    first = readme.split("\n### First run\n", 1)[1].split("\n#", 1)[0]
    assert 1 <= len(re.findall(r"(?m)^\d+\. ", first)) <= 4
    assert first.index("**Get Chromaprint**") < first.index("**Connect account…**")
    assert first.index("**Allow online lookups**") < first.index("**Connect account…**")
    assert first.index("**Connect account…**") < first.index("**Scan the music folders now**")
    assert "free" in first and "Built in" in first
    assert "**More > Process to approval (1)**" in first


def test_monthly_updates_are_grouped_by_ecosystem() -> None:
    document = yaml.safe_load((PROJECT_ROOT / ".github/dependabot.yml").read_text("utf-8"))
    assert document["version"] == 2
    updates = document["updates"]
    assert sorted(update["package-ecosystem"] for update in updates) == ["github-actions", "uv"]
    for update in updates:
        assert update["directory"] == "/"
        assert update["schedule"]["interval"] == "monthly"
        assert list(update["groups"].values()) == [{"patterns": ["*"]}]
        assert update["open-pull-requests-limit"] == 1


def test_dependabot_runs_once_per_pull_request_and_spares_release_capacity() -> None:
    workflow = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    events = workflow.get("on", workflow.get(True))
    assert events["push"] == {"branches": ["**", "!dependabot/**"]}
    assert "pull_request" in events and events["pull_request"] is None
    assert workflow["jobs"]["test-public"]["strategy"]["max-parallel"] == (
        "${{ startsWith(github.head_ref || github.ref_name, 'dependabot/') && 2 || 17 }}"
    )


def test_sdist_excludes_project_local_uv_caches() -> None:
    metadata = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert "/.uv-cache*" in metadata["tool"]["hatch"]["build"]["targets"]["sdist"]["exclude"]


def test_release_configuration_enforces_byte_stable_archives_and_package_gates() -> None:
    attributes = (PROJECT_ROOT / ".gitattributes").read_text(encoding="utf-8")
    metadata = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    dev_dependencies = metadata["dependency-groups"]["dev"]
    build_requirements = metadata["build-system"]["requires"]

    assert attributes == "* text=auto eol=lf\n"
    assert any(dependency.startswith("bandit") for dependency in dev_dependencies)
    assert any(dependency.startswith("pip-audit") for dependency in dev_dependencies)
    assert "uv run pip-audit" in workflow
    assert '$auditRequirements = Join-Path $env:RUNNER_TEMP "audit-requirements.txt"' in workflow
    assert "--output-file $auditRequirements" in workflow
    assert "pip-audit -r $auditRequirements" in workflow
    assert "uv run bandit" in workflow
    assert build_requirements == ["hatchling==1.33.0"]
    assert "hatchling==1.33.0" in dev_dependencies
    for target in ("wheel", "sdist"):
        assert (
            metadata["tool"]["hatch"]["build"]["targets"][target]["core-metadata-version"] == "2.4"
        )
    assert "uv build --no-build-isolation --wheel --sdist" in workflow
    assert re.search(r"uses:\s+\S+@v\d+", workflow) is None
    assert _jobs_running_on(workflow, CI_RUNS_ON) == CI_POOLED_JOBS
    assert workflow.count("runs-on:") == 8
    assert "windows-2025" not in workflow
    assert "windows-latest" not in workflow
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in workflow
    pins = {
        "astral-sh/setup-uv": "36300bab3f61b84e19f32b6bd26b7897f3c7e951",
        "actions/setup-python": "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",
        "actions/upload-artifact": "cf430e030ddbb5b0abf93d22962f4752f3646cd9",
        "actions/download-artifact": "9000827ccba6bdab643e8b6fd33ac0654aef8333",
        "actions/attest": "1e69f48acb82d1966a394da916b4c1698aa569d6",
    }
    for action, sha in pins.items():
        assert f"{action}@{sha}" in workflow
    for path in (PROJECT_ROOT / ".github/workflows").glob("*.yml"):
        for job in yaml.safe_load(path.read_text("utf-8"))["jobs"].values():
            for step in job.get("steps", []):
                action, _, ref = step.get("uses", "").partition("@")
                if action in pins:
                    assert ref == pins[action], (path.name, action)
    assert 'version: "0.12.1"' in workflow
    assert 'python-version: "3.12.10"' in workflow
    assert "verify_release_artifacts.py --tree HEAD" in workflow
    assert "wheel-smoke/bin/python" in workflow
    assert "uv pip install --python $python $wheel.FullName" in workflow
    assert "--no-deps" not in workflow
    assert '"wheel-smoke/Scripts/python.exe" -m pip install' not in workflow
    assert "generate_release_evidence.py" in workflow
    assert "bom.cdx.json" in workflow
    assert "attestations: write" in workflow


def test_ci_runs_exhaustive_timed_shards_and_combines_coverage() -> None:
    config = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text("utf-8"))
    assert "subprocess" in config["tool"]["coverage"]["run"]["patch"]
    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert re.search(r"(?m)^  test-shards:\s*$", workflow)
    assert re.search(r"(?m)^  quality:\s*$", workflow)
    assert "name: Tests (${{ matrix.shard }})" in workflow
    assert "name: Combined coverage, quality, security, and artifacts" in workflow
    assert len(ci_rows(yaml.safe_load(workflow)["jobs"]["test-public"])) == 19
    assert "lane: parallel-unit" in workflow
    assert "lane: parallel-integration" in workflow
    assert "lane: serial-stateful" in workflow
    assert "lane: serial-qt" in workflow
    assert '"--timeout=180"' in workflow
    assert (
        'if ("${{ matrix.lane }}" -eq "serial-qt") { $common += "--timeout-method=thread"'
        in " ".join(workflow.split())
    )
    assert workflow.count("--timeout-method") == 1
    assert "--ci-current-test-file=$qtRecord" in workflow
    assert 'Get-Content -LiteralPath "$qtRecord-main.txt"' in workflow
    assert '"--durations=50"' in workflow
    assert '"--junitxml=junit-${{ matrix.shard }}.xml"' in workflow
    assert (
        'uv run pytest @common -n "${{ matrix.workers }}" --dist worksteal --max-worker-restart=0'
        in workflow
    )
    # 0.7.95: the test processes skip fsync on the shared runner disk (libeatmydata).
    assert "apt-get install -y -qq --no-install-recommends eatmydata" in workflow
    assert "$env:LD_PRELOAD = $eatmydata.FullName" in workflow
    assert '"--ci-shard-count=$($selection.shard_count)",' in workflow
    config_ci = yaml.safe_load(workflow)
    assert config_ci["env"]["CI_DURATIONS"] == (
        "${{ github.event.repository.visibility == 'public' && "
        "'.github/ci-public-durations.json' || '.github/ci-test-durations.json' }}"
    )
    assert '"--ci-shard-durations=$env:CI_DURATIONS"' in workflow
    assert "--previous $env:CI_DURATIONS" in workflow
    assert config_ci["jobs"]["quality"]["needs"] == QUALITY_INPUTS
    assert 'Join-Path $env:RUNNER_TEMP "mp3-cleaner-test-evidence"' in workflow
    assert "coverage combine --keep $testEvidence" in workflow
    assert "scripts/verify_coverage.py coverage.json" in workflow
    assert "scripts/ci_test_timings.py @junitFiles" in workflow
    assert "ci-test-durations-next.json" in workflow


def test_only_the_private_push_can_split_qt_and_the_other_matrices_stay_serial() -> None:
    jobs = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    for name in CI_SHARD_JOBS:
        split = name == "test-shards"
        assert jobs[name]["runs-on"] == (SPLIT_RUNNER if split else CI_RUNS_ON)
        special = DUAL + " && 6 || " if split else ""
        assert jobs[name]["strategy"]["max-parallel"] == (
            "${{ " + special + CI_PRIVATE + " && 1 || 8 }}"
        )
        assert jobs[name]["concurrency"] == {
            "group": "${{ " + DUAL + " && format('dual-{0}-{1}', "
            "(matrix.remote && 'pc' || 'laptop'), "
            "(matrix.second && vars.CI_QT_TWO_SLOTS == 'verified' && 'b' || 'a')) || "
            "format('single-{0}-{1}', github.run_id, matrix.shard) }}",
            "queue": "max",
        }
    entries = ci_rows(jobs["test-shards"])
    for job in CI_SHARD_JOBS:
        for row in ci_rows(jobs[job]):
            assert type(row["remote"]) is bool and type(row["second"]) is bool
            if job != "test-shards":
                assert not row["remote"] and not row["second"]
    assert [e["shard"] for e in entries if e.get("remote")] == ["qt-1", "qt-3", "qt-5"]
    assert [e["shard"] for e in entries if e.get("second")] == ["qt-2", "qt-3", "qt-4"]
    assert all(e["lane"] == "serial-qt" for e in entries if e.get("remote") or e.get("second"))


def test_only_serial_qt_gets_the_longer_job_budget() -> None:
    jobs = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    # A shared runner completed only 68% in two hours, and the slowest part took 110 minutes on
    # GitHub's own runners for 0.9.9. Keep every per-test watchdog.
    for name in QUALITY_INPUTS:
        job = jobs[name]
        assert job["timeout-minutes"] == "${{ matrix.lane == 'serial-qt' && 240 || 120 }}"
        lane = next(
            step["run"] for step in job["steps"] if "--ci-shard-index=" in step.get("run", "")
        )
        assert '"--timeout=180"' in lane
        assert '"--timeout-method=thread"' in lane


def test_only_unit_delays_the_stateful_shards_and_its_failure_does_not_skip_them() -> None:
    jobs = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    groups = {
        "test-shards": ["integration", "qt-1", "qt-2", "qt-3", "qt-4", "qt-5"],
        "test-unit": ["unit", "unit-automation-1", "unit-automation-2", "unit-rest"],
        "test-stateful": ["stateful-1", "stateful-2"],
    }
    base = jobs["test-shards"]
    assert "github.event.repository.visibility != 'public'" in base["if"]
    for name, expected in groups.items():
        job = jobs[name]
        assert [entry["shard"] for entry in ci_rows(job)] == expected
        assert job["strategy"]["fail-fast"] is False
        assert job["needs"] == (
            ["already-tested", "test-unit"] if name == "test-stateful" else "already-tested"
        )
        # A status check overrides the implicit success() after a failed or skipped job.
        assert job["if"] == base["if"]
        assert "!cancelled() && needs.already-tested.outputs.tested != 'true'" in job["if"]
        assert "needs.test-unit.result" not in job["if"] and "success()" not in job["if"]
        for key in ("name", "steps", "env", "timeout-minutes"):
            assert job[key] == base[key]

    for consumer in ("quality", "linux-desktop-smoke"):
        assert jobs[consumer]["needs"] == (
            QUALITY_INPUTS if consumer == "quality" else list(groups)
        )
        for name in groups:
            assert f"needs.{name}.result == 'success'" in jobs[consumer]["if"]


def test_public_groups_start_independently_and_reserve_three_runners() -> None:
    jobs = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    hosted = jobs["test-public"]
    assert hosted["runs-on"] == "ubuntu-22.04"
    assert hosted["needs"] == "already-tested"
    assert hosted["if"] == (
        "!cancelled() && needs.already-tested.outputs.tested != 'true' && "
        "github.event.repository.visibility == 'public'"
    )
    for key in ("name", "steps", "env", "timeout-minutes"):
        assert hosted[key] == jobs["test-shards"][key]
    assert hosted["strategy"]["fail-fast"] is False
    assert hosted["strategy"]["max-parallel"].endswith("|| 17 }}")
    assert hosted["concurrency"] == {
        "group": "${{ format('hosted-{0}-{1}', github.run_id, matrix.slot || matrix.shard) }}",
        "queue": "max",
    }
    slots: dict[str, list[str]] = {}
    for row in ci_rows(hosted):
        slots.setdefault(row.get("slot", row["shard"]), []).append(row["shard"])
    assert len(slots) + 3 == 20
    assert [v for v in slots.values() if len(v) > 1] == [
        ["stateful-1", "integration"],
        ["stateful-2", "unit-rest"],
    ]
    assert jobs["quality"]["if"].startswith(
        "!cancelled() && ((github.event.repository.visibility == 'public' && "
        "needs.test-public.result == 'success') || "
        "(github.event.repository.visibility != 'public' && "
        "needs.test-shards.result == 'success' && needs.test-unit.result == 'success' && "
        "needs.test-stateful.result == 'success')) && "
    )


def test_ci_passes_the_selected_file_list_to_every_worker_or_stops_before_pytest() -> None:
    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    step = _ci_step(workflow, "Run test lane with timings, timeout, and branch coverage")
    assert (
        'scripts/ci_test_plan.py --lane "${{ matrix.lane }}" --shard "${{ matrix.shard }}"' in step
    )
    assert (
        step.index("ci_test_plan.py")
        < step.index("if ($LASTEXITCODE -ne 0")
        < step.index("Set-Content test-files.txt")
    )
    assert step.index('"@test-files.txt"') < step.index("uv run pytest @common")
    assert '"--ci-shard-index=$($selection.shard_index)"' in step
    assert "COVERAGE_FILE: .coverage.${{ matrix.shard }}" in workflow
    jobs = yaml.safe_load(workflow)["jobs"]
    parallel = [
        entry
        for name in CI_SHARD_JOBS
        for entry in ci_rows(jobs[name])
        if entry["lane"].startswith("parallel-")
    ]
    assert {entry["shard"]: entry["workers"] for entry in parallel} == {
        "unit": 2,
        "unit-automation-1": 2,
        "unit-automation-2": 2,
        "unit-rest": 3,
        "integration": 2,
    }
    # Only the planner determines case indices and counts, including automation's two halves.
    assert '--layout "$env:CI_LAYOUT" --selection' in step
    assert "$files = @($selection.files)" in step
    from scripts.ci_test_plan import shards_for_layout

    for layout in ("private", "public"):
        active = CI_SHARD_JOBS if layout == "private" else ["test-public"]
        entries = [e for name in active for e in ci_rows(jobs[name])]
        parts = shards_for_layout(layout)
        assert sorted((e["shard"], e["lane"], e["workers"]) for e in entries) == sorted(
            (s.name, s.lane, s.workers) for s in parts
        )
        count = 2 if layout == "private" else 3
        assert {
            s.name: (s.shard_index, s.shard_count)
            for s in parts
            if s.lane.startswith("parallel-") and (s.shard_index, s.shard_count) != (0, 1)
        } == {f"unit-automation-{i + 1}": (i, count) for i in range(count)}
    assert "uv sync --frozen --all-groups --extra plugins" in workflow
    tools = _ci_step(workflow, "Install MKVToolNix (the Matroska tool checks)")
    assert "if: matrix.shard == 'unit'" in tools


def test_linux_desktop_smoke_runs_only_on_the_existing_private_linux_runners() -> None:
    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(workflow)["jobs"]["linux-desktop-smoke"]
    assert job["runs-on"] == "${{ " + CI_SELF_HOSTED + " }}"
    assert job["needs"] == CI_SHARD_JOBS
    assert "needs.test-shards.result == 'success'" in job["if"]
    assert job["if"].endswith(" && " + CI_PRIVATE)
    assert 0 < job["timeout-minutes"] <= 20
    assert job["permissions"] == {"contents": "read"}
    assert job["env"]["CI_EVIDENCE_ROOT"] == ""
    assert job["env"]["QT_QPA_PLATFORM"] == "offscreen"
    assert "container" not in job and "services" not in job

    checkout, uv, python, run = job["steps"]
    assert checkout["with"]["persist-credentials"] is False
    assert uv["with"] == {"version": "0.12.1", "enable-cache": False}
    assert python["with"] == {"python-version": "3.12.10"}
    assert "mktemp -d /tmp/mp3-cleaner-linux-smoke.XXXXXXXX" in run["run"]
    assert 'env -i "PATH=$PATH"' in run["run"]
    assert "NETRC=$smoke_dir/netrc" in run["run"]
    assert "UV_CREDENTIALS_DIR=$smoke_dir/uv-credentials" in run["run"]
    assert "UV_CACHE_DIR=$smoke_dir/uv-cache" in run["run"]
    assert "UV_PROJECT_ENVIRONMENT=$smoke_dir/venv" in run["run"]
    assert "uv sync --frozen --all-groups --python 3.12.10" in run["run"]
    assert "uv run --no-sync --offline --no-env-file python" in run["run"]
    assert 'scripts/installed_desktop_smoke.py --temporary-root "$smoke_dir"' in run["run"]
    serialized = yaml.safe_dump(job)
    assert "${{ secrets." not in serialized and "/ci-evidence" not in serialized
    assert "upload-artifact" not in serialized and "docker run" not in serialized


def test_macos_desktop_smoke_is_manual_bounded_and_runs_the_installed_app() -> None:
    workflow = (PROJECT_ROOT / ".github/workflows/macos-smoke.yml").read_text(encoding="utf-8")
    parsed = yaml.safe_load(workflow)
    assert parsed.get("on", parsed.get(True)) == {"workflow_dispatch": None}
    assert parsed["permissions"] == {"contents": "read"}
    assert set(parsed["jobs"]) == {"smoke"}
    job = parsed["jobs"]["smoke"]
    assert job["runs-on"] == "macos-15"
    assert job["timeout-minutes"] == 30
    assert "if" not in job and "services" not in job and "container" not in job
    checkout, python, uv, verify = job["steps"]
    assert checkout["with"]["persist-credentials"] is False
    assert python["with"] == {"python-version": "3.12.10", "architecture": "arm64"}
    assert uv["with"] == {"version": "0.12.1", "enable-cache": False}
    assert all(
        re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", step["uses"]) for step in (checkout, python, uv)
    )

    run = verify["run"]
    assert 'test "$(uname -m)" = arm64' in run
    assert 'mktemp -d "$RUNNER_TEMP/mp3-cleaner-macos-smoke.XXXXXXXX"' in run
    assert 'env -i "PATH=$PATH"' in run
    assert "QT_QPA_PLATFORM=offscreen" in run
    assert "uv sync --frozen --all-groups --python 3.12.10" in run
    assert "uv run --no-sync --offline --no-env-file python" in run
    assert 'scripts/installed_desktop_smoke.py --temporary-root "$smoke_dir"' in run
    assert "tests/unit/db/test_writer_lease.py" in run
    assert "tests/unit/application/test_linux_recovery_retirement.py" in run
    assert "${{ secrets." not in workflow and "upload-artifact" not in workflow


def test_ci_artifacts_expire_within_a_week() -> None:
    """0.8.15: artifacts count against the account's Actions storage (0.5 GB); 90 days of the
    shards' evidence held 2.2 GB and GitHub reported the storage full."""

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    uploads = re.findall(
        r"(?ms)^      - name: [^\n]*\n(?:        [^\n]*\n)*?        uses: actions/upload-artifact@"
        r".*?(?=^      - name:|^  [a-z-]+:|\Z)",
        workflow,
    )
    assert len(uploads) == 3
    retention = [re.search(r"retention-days: (\d+)", upload) for upload in uploads]
    assert all(match is not None for match in retention)
    assert [int(match.group(1)) for match in retention if match] == [3, 7, 1]


def _ci_step(workflow: str, name: str) -> str:
    match = re.search(
        rf"(?ms)^      - name: {re.escape(name)}\n.*?(?=^      - name:|^  [a-z-]+:|\Z)", workflow
    )
    assert match is not None, name
    return match.group(0)


def test_ci_runs_on_github_hosted_runners_in_a_public_repository() -> None:
    """A public repository's jobs run on GitHub-hosted ubuntu-22.04 runners (free there, and the
    Ubuntu release of the self-hosted image); a private one keeps the self-hosted runners. On a
    GitHub-hosted runner the test lanes install the libraries the self-hosted image carries, and a
    fork's pull request runs the jobs, which on the self-hosted runners it never does."""

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert _jobs_running_on(workflow, CI_RUNS_ON) == CI_POOLED_JOBS

    install = _ci_step(workflow, "Install the system libraries (GitHub-hosted runner)")
    assert "if: runner.environment == 'github-hosted'" in install
    dockerfile_packages = {
        "ffmpeg",
        "eatmydata",
        "libgl1",
        "libegl1",
        "libopengl0",
        "libxkbcommon0",
        "libxkbcommon-x11-0",
        "libfontconfig1",
        "libdbus-1-3",
        "libglib2.0-0",
        "libxcb-cursor0",
        "libxcb-xinerama0",
    }
    assert dockerfile_packages <= set(install.split())
    assert workflow.index(install) < workflow.index(
        _ci_step(workflow, "Run test lane with timings, timeout, and branch coverage")
    )

    jobs = yaml.safe_load(workflow)["jobs"]
    assert "github.event.repository.visibility == 'public'" in jobs["test-public"]["if"]
    assert jobs["quality"]["if"].endswith(
        "(github.event_name != 'pull_request' || "
        "github.event.pull_request.head.repo.full_name == github.repository || "
        "github.event.repository.visibility == 'public')"
    )


def test_every_workflow_is_safe_for_public_copies_and_untrusted_pull_requests() -> None:
    """Review new triggers, runner expressions and privileged jobs before allowing them."""
    folder = PROJECT_ROOT / ".github/workflows"
    paths = sorted(path for path in folder.iterdir() if path.suffix in {".yml", ".yaml"})
    assert {"ci.yml", "docker-headless-smoke.yml", "macos-smoke.yml"} <= {p.name for p in paths}
    for path in paths:
        workflow = yaml.safe_load(path.read_text("utf-8"))
        events = workflow.get("on", workflow.get(True))  # YAML 1.1 reads "on" as True.
        assert set(events) <= {"push", "pull_request", "workflow_dispatch"}, path
        assert workflow["permissions"] == {"contents": "read"}, path
        assert not re.search(r"\bsecrets\b", yaml.safe_dump(workflow), re.IGNORECASE), path
        for name, job in workflow["jobs"].items():
            identity = (path.name, name)
            runner = job["runs-on"]
            if identity == ("ci.yml", "test-shards"):
                assert runner == SPLIT_RUNNER, identity
            elif path.name == "ci.yml" and name in CI_POOLED_JOBS:
                assert runner == CI_RUNS_ON, identity
            elif identity == ("ci.yml", "linux-desktop-smoke"):
                assert job["if"] == (
                    "!cancelled() && needs.test-shards.result == 'success' && "
                    "needs.test-unit.result == 'success' && needs.test-stateful.result == "
                    "'success' && " + CI_PRIVATE
                )
            elif identity == ("docker-headless-smoke.yml", "docker-headless-smoke"):
                assert job["if"] == CI_PRIVATE
            else:
                assert runner in ("ubuntu-22.04", "macos-15", "windows-2025"), identity

            permissions = job.get("permissions", workflow["permissions"])
            if identity in {("ci.yml", "attest"), ("windows-setup.yml", "attest")}:
                if path.name == "ci.yml":
                    assert job["if"] == CI_ATTEST
                else:
                    assert "github.event_name == 'workflow_dispatch'" in job["if"]
                    assert "github.event.repository.visibility == 'public'" in job["if"]
                assert permissions == {
                    "contents": "read",
                    "id-token": "write",
                    "attestations": "write",
                }
            elif identity == ("pages.yml", "deploy"):
                assert permissions == {"pages": "write", "id-token": "write"}
                assert job["environment"]["name"] == "github-pages"
            else:
                assert isinstance(permissions, dict) and set(permissions.values()) <= {"read"}
            if identity != ("pages.yml", "deploy"):
                assert "environment" not in job, identity
            assert "uses" not in job, identity
            for step in job["steps"]:
                if action := step.get("uses"):
                    assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", action), identity
                    if action.startswith("actions/checkout@"):
                        assert step["with"]["persist-credentials"] is False


def test_only_public_pushes_attest_the_verified_artifacts_without_running_source() -> None:
    jobs = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    upload = jobs["quality"]["steps"][-1]
    assert upload["if"] == CI_ATTEST
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["path"] == "dist/"
    job = jobs["attest"]
    assert job["needs"] == "quality"
    download, attest = job["steps"]
    assert download["uses"].startswith("actions/download-artifact@")
    assert download["with"] == {"name": upload["with"]["name"], "path": "dist/"}
    assert attest["uses"].startswith("actions/attest@")
    assert attest["with"]["sbom-path"] == "dist/release-evidence/bom.cdx.json"


def test_ci_hands_shard_evidence_through_the_runners_shared_volume() -> None:
    """0.8.17: the eight self-hosted runners share the Docker volume ci-evidence; the lanes hand
    their evidence to the quality job there, since this plan's 0.5 GB of artifact storage a month
    was used up in November 2026. An artifact is the fallback for a runner without the volume."""

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert re.search(r"(?m)^env:\n(?:  #[^\n]*\n)*  CI_EVIDENCE_ROOT: /ci-evidence$", workflow)

    keep = _ci_step(
        workflow, "Keep per-test timings and shard coverage on the runners' shared volume"
    )
    assert "id: keep\n" in keep
    assert "if: always()" in keep
    assert "continue-on-error: true" in keep  # a failure falls back to the upload
    assert "$env:GITHUB_RUN_ID/shards/${{ matrix.shard }}" in keep
    upload = _ci_step(workflow, "Upload per-test timings and shard coverage")
    assert "if: always() && steps.keep.outputs.volume != 'true'" in upload
    assert workflow.index(keep) < workflow.index(upload)

    collect = _ci_step(workflow, "Collect shard evidence from the runners' shared volume")
    download = _ci_step(workflow, "Download shard evidence")
    every_lane = _ci_step(workflow, "Every lane's evidence is here")
    combine = _ci_step(workflow, "Combine and enforce coverage")
    assert "if: steps.evidence.outputs.missing != ''" in download
    assert 'scripts.ci_shard_evidence check $testEvidence --layout "$env:CI_LAYOUT"' in every_lane
    assert "if ($LASTEXITCODE -ne 0)" in every_lane
    assert combine.count("if ($LASTEXITCODE -ne 0)") == 3
    positions = [workflow.index(step) for step in (collect, download, every_lane, combine)]
    assert positions == sorted(positions)

    keep_combined = _ci_step(
        workflow, "Keep combined coverage and timing evidence on the runners' shared volume"
    )
    upload_combined = _ci_step(workflow, "Upload combined coverage and timing evidence")
    assert "continue-on-error: true" in keep_combined
    assert "AddDays(-7)" in keep_combined  # the volume keeps a week of runs
    assert "if: steps.keep_combined.outputs.volume != 'true'" in upload_combined

    assert 'scripts/ci_test_plan.py --layout "$env:CI_LAYOUT" --list-shards' in collect
    assert "if ($LASTEXITCODE -ne 0" in collect
    assert "Select-String -Path .github/workflows/ci.yml" not in workflow
    assert yaml.safe_load(workflow)["env"]["CI_LAYOUT"] == (
        "${{ github.event.repository.visibility == 'public' && 'public' || 'private' }}"
    )
    assert "format('test-evidence-{0}', matrix.shard)" in workflow
    assert "'test-evidence-*'" in download


def test_ci_keeps_the_same_primary_pool_for_reruns() -> None:

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(workflow)["jobs"]
    self_hosted = [
        name for name, job in jobs.items() if "self-hosted" in str(job.get("runs-on", ""))
    ]

    assert self_hosted == ["already-tested", *CI_SHARD_JOBS, "linux-desktop-smoke", "quality"]
    for name in self_hosted:
        assert str(jobs[name]["runs-on"]).count(CI_RUNNER_POOL) == 1, name
        assert "github.run_attempt" not in jobs[name]["runs-on"]
    assert "vars.CI_RUNNER_POOL || 'docker'" not in workflow
    assert "CI_RUNNER_POOL" in _document("docs/testing-ci-release.md")


def test_distributed_evidence_has_a_private_attempt_and_cannot_overwrite_other_lanes() -> None:
    workflow = yaml.safe_load((PROJECT_ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    assert workflow["env"]["CI_DUAL_QT"] == "${{ " + DUAL + " && 'true' || 'false' }}"
    shard = workflow["jobs"]["test-shards"]["steps"]
    seal = next(s for s in shard if "ci_shard_evidence seal" in s.get("run", ""))
    keep = next(s for s in shard if s.get("id") == "keep")
    upload = next(s for s in shard if "actions/upload-artifact" in s.get("uses", ""))
    assert shard.index(seal) < shard.index(keep) < shard.index(upload)
    assert seal["if"] == "env.CI_DUAL_QT == 'true'"
    assert "matrix.remote" in keep["run"]
    assert "dual-{0}-{1}" in upload["with"]["name"]
    assert "evidence-${{ matrix.shard }}.json" in upload["with"]["path"]
    quality = workflow["jobs"]["quality"]["steps"]
    collect = next(s for s in quality if s.get("id") == "evidence")
    download = next(s for s in quality if "actions/download-artifact" in s.get("uses", ""))
    verify = next(s for s in quality if "ci_shard_evidence verify" in s.get("run", ""))
    combine = next(s for s in quality if "coverage combine" in s.get("run", ""))
    assert (
        quality.index(collect)
        < quality.index(download)
        < quality.index(verify)
        < quality.index(combine)
    )
    for step in (keep, collect):
        assert "attempt-$env:GITHUB_RUN_ATTEMPT" in step["run"]
    assert "dual-{0}-*" in download["with"]["pattern"]
    assert download["with"]["merge-multiple"] == "${{ env.CI_DUAL_QT != 'true' }}"


def test_ci_runs_one_test_run_per_self_hosted_pool_at_a_time() -> None:
    """0.8.62 (T0998): two runs on one pool at once exhausted that PC's WSL VM and every job of
    both was abandoned. On the self-hosted runners a run waits for the run before it on the
    same pool (the pool its jobs' runs-on choose), never cancelling it. In a public repository
    (GitHub-hosted runners) a newer run of a branch still cancels the one it supersedes."""

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    concurrency = yaml.safe_load(workflow)["concurrency"]
    group = " ".join(str(concurrency["group"]).split())
    assert group == (
        "${{ " + CI_PRIVATE + " && format('tests-{0}', " + CI_RUNNER_POOL + ") || "
        "startsWith(github.head_ref || github.ref_name, 'dependabot/') && 'ci-dependabot' || "
        "format('mp3-cleaner-ci-{0}-{1}', github.workflow, "
        "github.event.pull_request.number || github.ref) }}"
    )
    assert concurrency["cancel-in-progress"] == (
        "${{ !(" + CI_PRIVATE + ") && "
        "!startsWith(github.head_ref || github.ref_name, 'dependabot/') }}"
    )
    for name, job in yaml.safe_load(workflow)["jobs"].items():
        assert ("concurrency" in job) == (name in QUALITY_INPUTS)
    assert "tests-<pool>" in _document("docs/testing-ci-release.md")


def test_ci_skips_a_default_branch_push_of_a_commit_already_tested_on_another_branch() -> None:
    """0.8.15: a release fast-forwards master to a commit its branch just tested; that push's
    test jobs are skipped when an earlier full run passed, and run whenever the check can't tell."""

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    job = re.search(r"(?ms)^  already-tested:\n(.*?)(?=^  [a-z-]+:\n)", workflow)
    assert job is not None
    body = job.group(1)
    # Only a push to the default branch checks; every other event runs the tests directly.
    assert (
        "if: github.event_name == 'push' && "
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
    ) in body
    assert "permissions:\n      actions: read\n" in body
    assert "head_sha=$env:GITHUB_SHA&status=success" in body
    # A run on the same branch may itself have skipped its tests; forks' pull requests skip them.
    assert "$_.head_branch -ne $env:GITHUB_REF_NAME" in body
    assert '$_.event -in @("push", "workflow_dispatch")' in body
    assert '$_.conclusion -eq "success"' in body
    # A pass from the other layout or with a missing group must run again.
    assert '$env:CI_LAYOUT -eq "public"' in body
    assert 'if ($env:CI_LAYOUT -eq "public") { 11 } else { 5 }' in body
    assert 'if ($env:CI_LAYOUT -eq "public") { $names += "unit-automation-3" }' in body
    assert '"/jobs?per_page=100"' in body
    assert "Compare-Object" in body
    assert "Combined coverage, quality, security, and artifacts" in body
    # A failed check never skips anything.
    assert '$tested = "false"' in body
    assert "} catch {" in body
    assert '"tested=$tested" | Out-File -FilePath $env:GITHUB_OUTPUT' in body

    shards = re.search(r"(?ms)^  test-shards:\n(.*?)(?=^    runs-on:)", workflow)
    assert shards is not None
    assert "needs: already-tested" in shards.group(1)
    assert "!cancelled() && needs.already-tested.outputs.tested != 'true' &&" in shards.group(1)
    assert "github.event.pull_request.head.repo.full_name == github.repository" in shards.group(1)
    # quality needs the shards and runs only when every one passed, so it is skipped with them.
    # Its own `!cancelled()` matters: GitHub skips every job downstream of a skipped job (here
    # already-tested, on every branch push) unless its condition has a status check, and 0.8.15
    # to 0.8.17's first runs skipped the quality job that way.
    quality = re.search(r"(?ms)^  quality:\n(.*?)(?=^    runs-on:)", workflow)
    assert quality is not None
    assert yaml.safe_load(workflow)["jobs"]["quality"]["needs"] == QUALITY_INPUTS
    assert "!cancelled() &&" in quality.group(1)
    assert "github.event.pull_request.head.repo.full_name == github.repository" in quality.group(1)


def test_only_the_current_console_entry_point_is_published() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    assert project["scripts"] == {
        "beatneat": "beatneat.__main__:main",
    }


def test_packaging_uses_the_approved_beatneat_icons() -> None:
    from hashlib import sha256

    assets = PROJECT_ROOT / "src/beatneat/assets"
    expected = {
        "beatneat.ico": "ea26b791866d1f8a4e05e2159683f993081ae6d51aff5f97d6951fe7b711b0bf",
        "beatneat-icon.svg": "b3966f4e2a8ef99d1b7e0fb1f0e336584df29e0440cd941465f264a4e6a6a5d0",
    }
    for filename, digest in expected.items():
        assert sha256((assets / filename).read_bytes()).hexdigest() == digest
    for filename in ("beatneat.spec", "beatneat.iss"):
        assert "beatneat.ico" in (PROJECT_ROOT / "packaging/windows" / filename).read_text(
            encoding="utf-8"
        )


def test_the_windows_program_can_export_the_playback_bridge() -> None:
    """The export joins source files, which the frozen program holds only when they are named."""
    from beatneat.automation import bridge_export

    spec = (PROJECT_ROOT / "packaging/windows/beatneat.spec").read_text(encoding="utf-8")
    modules = (
        bridge_export.file_locations,
        bridge_export.loopback_http,
        bridge_export.playback_bridge,
    )
    for module in modules:
        assert f'"{Path(str(module.__file__)).name}"' in spec


def test_windows_licenses_cover_qt_and_only_require_installed_distributions() -> None:
    """The setup workflow syncs the default environment without the browser test group."""
    lock = tomllib.loads((PROJECT_ROOT / "uv.lock").read_text("utf-8"))
    dependencies: dict[str, set[str]] = {}
    for package in lock["package"]:
        dependencies.setdefault(package["name"], set()).update(
            item["name"] for item in package.get("dependencies", ())
        )
    runtime = set()
    pending = {"beatneat"}
    while pending:
        name = pending.pop()
        runtime.add(name)
        pending.update(dependencies[name] - runtime)

    spec = (PROJECT_ROOT / "packaging/windows/beatneat.spec").read_text("utf-8")
    [names] = [
        ast.literal_eval(node.value)
        for node in ast.parse(spec).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "RUNTIME_DISTRIBUTIONS"
    ]
    required = {name.lower().replace("_", "-") for name in names}
    assert dependencies["pyside6"] <= required
    assert required <= runtime


def test_windows_packaging_is_pinned_per_user_licensed_and_keeps_fpcalc_external() -> None:
    metadata = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev_dependencies = metadata["dependency-groups"]["dev"]
    spec = (PROJECT_ROOT / "packaging/windows/beatneat.spec").read_text(encoding="utf-8")
    installer = (PROJECT_ROOT / "packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    notices = (PROJECT_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")

    assert "pyinstaller==6.22.3" in dev_dependencies
    assert 'build_executable("BeatNeat Desktop", console=False)' in spec
    assert 'build_executable("beatneat", console=True)' in spec
    assert 'build_executable("mp3-cleaner"' not in spec
    assert "license_data()" in spec
    assert "fpcalc" not in spec.casefold()
    assert "PrivilegesRequired=lowest" in installer
    assert "{localappdata}\\Programs\\BeatNeat" in installer
    assert 'AppUserModelID: "{#AppUserModelID}"' in installer
    assert '#define AppUserModelID "DanTheRealMan.MP3Cleaner"' in installer
    assert "THIRD_PARTY_NOTICES.md" in installer
    assert "not bundled" in notices
    assert (PROJECT_ROOT / "src/beatneat/assets/beatneat.ico").is_file()
    build_script = (PROJECT_ROOT / "scripts/build_windows.py").read_text(encoding="utf-8")
    evidence_script = (PROJECT_ROOT / "scripts/generate_release_evidence.py").read_text(
        encoding="utf-8"
    )
    assert "_generate_release_evidence" in build_script
    assert '"CycloneDX"' in evidence_script
    assert '"https://slsa.dev/provenance/v1"' in evidence_script


def test_setup_only_installs_the_current_console_and_explains_the_change() -> None:
    windows = PROJECT_ROOT / "packaging/windows"
    setup = (windows / "beatneat.iss").read_text(encoding="utf-8")
    assert "SolidCompression=yes" in setup and "LZMADictionarySize=65536" in setup
    lines = [line for line in setup.splitlines() if line.startswith('Source: "{#BundleRoot}')]
    assert [line.split(";")[0] for line in lines] == [
        r'Source: "{#BundleRoot}\{#AppExeName}"',
        r'Source: "{#BundleRoot}\beatneat.exe"',
        r'Source: "{#BundleRoot}\_internal\*"',
    ]
    assert all(
        'DestDir: "{app}"' in line and "uninsneveruninstall" not in line for line in lines[:2]
    )
    assert all("mp3-cleaner.exe" not in line for line in lines)
    assert r'DestDir: "{app}\_internal"' in lines[2]
    assert "function UpdateReadyMemo" in setup
    assert "mp3-cleaner.exe" in setup and "use beatneat.exe" in setup
    assert " -RetireDigest " in setup
    builder = (PROJECT_ROOT / "scripts/build_windows.py").read_text(encoding="utf-8")
    assert 'bundle / "mp3-cleaner.exe"' not in builder


def test_windows_version_resource_matches_project_version() -> None:
    metadata = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project_version = metadata["project"]["version"]
    numeric_version = (*map(int, project_version.split(".")), 0)
    resource = (PROJECT_ROOT / "packaging/windows/version_info.txt").read_text(encoding="utf-8")

    assert f"filevers={numeric_version}," in resource
    assert f"prodvers={numeric_version}," in resource
    assert f"StringStruct('FileVersion', '{project_version}')" in resource
    assert f"StringStruct('ProductVersion', '{project_version}')" in resource


def test_release_policy_documents_exist_and_state_current_safety_boundaries() -> None:
    required = {
        "competitor-parity.md": ("Implemented", "Prohibited"),
        "metadata-policy.md": ("decision", "manifest ID", "source removal"),
        "privacy.md": ("absolute paths", "credentials"),
        "providers.md": ("AcoustID", "Cover Art Archive", "Apple public catalog"),
        "plugins.md": ("not implemented", "permissions"),
    }

    for filename, phrases in required.items():
        content = (PROJECT_ROOT / "docs" / filename).read_text(encoding="utf-8")
        for phrase in phrases:
            assert phrase.casefold() in content.casefold()

    competitor = (PROJECT_ROOT / "docs" / "competitor-parity.md").read_text(encoding="utf-8")
    obsolete_claims = (
        "no production executor is exposed",
        "no image-byte download",
        "apply, rollback, undo, recovery | deferred",
    )
    assert all(claim not in competitor.casefold() for claim in obsolete_claims)

    banner = (PROJECT_ROOT / "src/beatneat/ui/theme.py").read_text(encoding="utf-8")
    assert "safe transaction mode" in banner.casefold()
    assert "no mp3 files are changed" not in banner.casefold()


def test_ui_design_contract_indexes_operational_bulk_apply_and_research() -> None:
    ui_docs = PROJECT_ROOT / "docs" / "ui"
    ui_index = (ui_docs / "README.md").read_text(encoding="utf-8")
    design_spec = (ui_docs / "design-spec.md").read_text(encoding="utf-8")
    project_readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    status = (PROJECT_ROOT / "docs" / "project-status.md").read_text(encoding="utf-8")

    assert "docs/ui/README.md" in project_readme
    assert "implemented interface contract" in ui_index.casefold()
    assert "bounded bulk apply/undo" in ui_index.casefold()
    assert "bulk apply/undo is operational" in ui_index.casefold()
    assert "operational bounded original-album" in ui_index.casefold()
    assert "amber is reserved for controls and summaries that change files" in ui_index.casefold()
    assert "](design-spec.md)" in ui_index
    assert "structured provenance" in ui_index.casefold()
    assert "token dict + regenerated qss" in design_spec.casefold()
    # Self-contained: the public specification links no private artifact.
    assert "claude.ai" not in design_spec and "C:\\" not in design_spec
    # 0.8.58: Review D replaced the pipeline ribbon; the status page names the two halves.
    assert "library · prepare" in status.casefold()
    assert "pipeline ribbon" not in status.casefold()
    assert "mp3-cleaner-ui.html" not in ui_index + design_spec


def test_windows_installer_version_comes_from_project_metadata() -> None:
    installer = (PROJECT_ROOT / "packaging" / "windows" / "beatneat.iss").read_text(
        encoding="utf-8"
    )
    builder = (PROJECT_ROOT / "scripts" / "build_windows.py").read_text(encoding="utf-8")

    assert '#define AppVersion "' not in installer
    assert 'f"/DAppVersion={version}"' in builder
    assert "VersionInfoVersion={#AppVersion}" in installer.splitlines()


def test_windows_setup_uses_one_app_identity_and_recovers_the_program_handoff() -> None:
    installer = (PROJECT_ROOT / "packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    runtime = (PROJECT_ROOT / "src/beatneat/ui/startup_launch.py").read_text(encoding="utf-8")
    assert "AppId={{5F0549C5-7E3A-4E79-9D79-9A862553A4E7}" in installer
    assert "DanTheRealMan.MP3Cleaner" in runtime
    assert 'Source: "brand-upgrade.ps1"; Flags: dontcopy' in installer
    assert installer.count('AppUserModelID: "{#AppUserModelID}"') == 2
    assert "UsePreviousAppDir=no" in installer
    assert "Problem := BrandStep('Recover', '');" in installer
    assert "Result := BrandStep('Prepare', WizardDirValue);" in installer
    assert installer.index("BrandStep('Publish'") < installer.index("BrandStep('Commit'")
    assert "if Step = ssPostInstall then" in installer


def test_windows_setup_never_announces_a_failed_handoff_as_success() -> None:
    """Inno treats a post-install exception as a warning and still runs checked entries."""
    setup = (PROJECT_ROOT / "packaging/windows/beatneat.iss").read_text(encoding="utf-8")
    run = setup.split("[Run]", 1)[1].split("[UninstallDelete]", 1)[0]
    post = setup.split("procedure CurStepChanged", 1)[1].split("procedure CurPageChanged", 1)[0]
    assert "RaiseException(Problem)" not in post
    assert post.index("BrandStep('Commit'") < post.index("BrandComplete := Problem = ''")
    assert post.index("if not BrandComplete") < post.index("BrandStep('Recover'")
    assert post.index("BrandStep('Recover'") < post.index("SuppressibleMsgBox")
    assert "Check: ReadyToLaunch" in run
    assert "function ReadyToLaunch: Boolean;" in setup and "Result := BrandComplete;" in setup
    assert "function ShouldSkipPage(PageID: Integer): Boolean;" in setup
    assert "Result := (PageID = wpFinished) and not BrandComplete;" in setup
    assert "function GetCustomSetupExitCode: Integer;" in setup
    assert "if BrandComplete then Result := 0 else Result := 20;" in setup


def test_external_developer_and_ai_handoff_documents_have_required_contracts() -> None:
    required = {
        "AGENTS.md": (
            "source of truth",
            "do not inspect",
            "synthetic",
            "quality gates",
        ),
        "CONTRIBUTING.md": (
            "python 3.12",
            "test-driven",
            "pull request",
            "security",
        ),
        "docs/developer-guide.md": (
            "tech stack",
            "repository map",
            "architecture",
            "first session",
        ),
        "docs/project-status.md": (
            "implemented",
            "known limitations",
            "backlog",
            "github issues",
        ),
        "docs/testing-ci-release.md": (
            "pytest-qt",
            "coverage",
            "self-hosted",
            "release artifacts",
        ),
    }

    for relative_path, phrases in required.items():
        content = _document(relative_path)
        for phrase in phrases:
            assert phrase.casefold() in content.casefold()

    agents = (PROJECT_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    contributing = (PROJECT_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "application databases" in agents
    assert "uv run beatneat doctor" not in contributing
    assert "graphifyy==0.9.26" in contributing
    assert "tree-sitter==0.25.2" in contributing
    assert "uv run --isolated --no-project" in contributing

    handoff = (PROJECT_ROOT / "docs/developer-guide.md").read_text(encoding="utf-8")
    assert "uv run beatneat doctor" not in handoff
    assert "inventory.sqlite3" in handoff
    assert "beatneat.jsonl" in handoff

    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "release candidate" not in readme.casefold()
    assert "docs/developer-guide.md" in readme
    assert "docs/project-status.md" in readme
    assert "docs/testing-ci-release.md" in readme
    assert "--cov-branch" in readme
    assert "mypy --strict src" in readme

    architecture = (PROJECT_ROOT / "docs/architecture.md").read_text(encoding="utf-8")
    assert "does not pin a validated address" not in architecture.casefold()

    testing = (PROJECT_ROOT / "docs/testing-ci-release.md").read_text(encoding="utf-8")
    testing_casefold = testing.casefold()
    assert "uv run python -m compileall -q src tests" in testing
    assert '--tree "$candidate_tree"' in testing
    assert "--tree HEAD" not in testing
    assert "isolated application state" in testing_casefold
    assert "uat evidence record" in testing_casefold
    assert "graphifyy==0.9.26" in testing
    assert "tree-sitter==0.25.2" in testing
    for relative_path in (
        "tests/unit/application/test_metadata_mutation.py",
        "tests/unit/application/test_artwork_mutation.py",
        "tests/integration/test_file_transaction_recovery.py",
        "tests/integration/test_artwork_recovery.py",
        "tests/integration/test_file_projection.py",
        "tests/integration/test_artwork_projection.py",
    ):
        assert (PROJECT_ROOT / relative_path).is_file()

    workflow = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "& $python -m beatneat --version" in workflow
    assert "isolated wheel version/entry-point smoke" in testing

    competitor = (PROJECT_ROOT / "docs/competitor-parity.md").read_text(encoding="utf-8")
    assert "six Windows-safe naming presets" in competitor

    for relative_path in (
        "docs/developer-guide.md",
        "docs/development.md",
        "docs/project-status.md",
        "docs/user-guide.md",
    ):
        diagnostics = _document(relative_path)
        assert "WAL" in diagnostics
