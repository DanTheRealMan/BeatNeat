"""Tests for the guided installer's explicit dependency routes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zipfile import ZipFile

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
)

from beatneat.installer import cli, flows
from beatneat.installer.environment import CommandResult, InstallerEnvironment
from beatneat.installer.flows import EXIT_OK, EXIT_ROLLED_BACK, run_install
from beatneat.installer.layout import Manifest
from beatneat.installer.options import (
    AnswersError,
    InstallOptions,
    ToolChoice,
    options_from_answers,
)
from beatneat.installer.planner import Detected, plan_tools
from beatneat.installer.program_archive import fetch_program_archive
from beatneat.installer.programs import DOWNLOAD_PAGES, ProgramArchive, program_archive
from beatneat.installer.system import RealSystemActions, SandboxSystemActions
from beatneat.installer.tools import FPCALC, ToolStatus, find_tool
from beatneat.installer.transaction import StepFailed
from beatneat.providers.http import HttpResponse, ProviderHttpError, UrllibTransport


def test_cli_options_expose_the_same_program_routes_and_explicit_archive_consent() -> None:
    parsed = cli.build_parser().parse_args(
        ["--yes", "install", "--program-route", "auto", "--archive-program", "ffmpeg"]
    )
    assert parsed.program_route == "auto"
    assert parsed.archive_program == ["ffmpeg"]
    route = cli.build_parser().parse_args(["programs", "--program-route", "link-only"])
    assert route.program_route == "link-only"


def test_changing_program_route_only_updates_setup_manifest(
    make_env: Callable[[], InstallerEnvironment],
) -> None:
    session = make_session(make_env())
    session.layout.root.mkdir(parents=True)
    session.layout.marker.write_text("synthetic managed setup", encoding="utf-8")
    session.layout.write_manifest(Manifest(root=str(session.layout.root), python="synthetic"))
    assert flows.run_programs(session, route="link-only") == 0
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.options["program_route"] == "link-only"
    assert not session.env.locations.database_path.exists()
    assert not session.layout.pointer_path.exists()


def test_auto_keeps_manager_preference_and_requires_an_explicit_archive_choice() -> None:
    detected = Detected(package_manager="winget", platform="win32", machine="AMD64")
    options = options_from_answers({})
    assert options.program_route == "auto"
    assert plan_tools(options, detected)["ffmpeg"].manager == "winget"

    detected.package_manager = None
    assert plan_tools(options, detected)["ffmpeg"].action == "skip"
    options.tools["ffmpeg"] = ToolChoice("archive")
    pin = plan_tools(options, detected)["ffmpeg"].archive
    assert pin is not None
    assert pin.distributor == "Gyan.dev"
    assert pin.version == "9.1"


def test_program_route_round_trips_and_restricts_plans() -> None:
    detected = Detected(package_manager="brew", platform="darwin", machine="arm64")
    options = options_from_answers({"program_route": "link-only"})
    assert options.to_json()["program_route"] == "link-only"
    assert all(tool.action == "skip" for tool in plan_tools(options, detected).values())
    with pytest.raises(AnswersError, match="program_route"):
        options_from_answers({"program_route": ["auto"]})
    options = options_from_answers(
        {"program_route": "package-manager-only", "tools": {"fpcalc": "archive"}}
    )
    with pytest.raises(AnswersError, match="package manager only"):
        plan_tools(options, detected)


def test_macos_ffmpeg_archive_remains_unavailable() -> None:
    options = options_from_answers({"tools": {"ffmpeg": "archive"}})
    detected = Detected(platform="darwin", machine="arm64")
    with pytest.raises(AnswersError, match="No verified download"):
        plan_tools(options, detected)


def test_find_fpcalc_refuses_older_copy_without_hiding_its_location(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    env: InstallerEnvironment = make_env()
    fake = sandbox / "fpcalc.exe"
    fake.write_bytes(b"synthetic")
    monkeypatch.setattr("beatneat.installer.tools.probe_version", lambda *_args: ("1.6.1", None))
    found = find_tool(FPCALC, env, explicit=str(fake))
    assert found.found and found.path == str(fake) and not found.usable
    assert "1.6.2" in (found.problem or "")


@pytest.mark.parametrize(
    ("name", "platform", "machine", "publisher"),
    [
        ("ffmpeg", "win32", "AMD64", "Gyan.dev"),
        ("ffmpeg", "linux", "x86_64", "FFmpeg-Builds"),
        ("ffmpeg", "linux", "aarch64", "FFmpeg-Builds"),
        ("ffmpeg", "darwin", "arm64", None),
        ("ffmpeg", "darwin", "x86_64", None),
        ("ffmpeg", "win32", "ARM64", None),
        ("fpcalc", "win32", "AMD64", "AcoustID"),
        ("fpcalc", "linux", "x86_64", "AcoustID"),
        ("fpcalc", "linux", "aarch64", "AcoustID"),
        ("fpcalc", "darwin", "arm64", "AcoustID"),
        ("fpcalc", "darwin", "x86_64", "AcoustID"),
        ("fpcalc", "win32", "ARM64", None),
    ],
)
def test_archive_matrix_uses_exact_publisher_pins(
    name: str, platform: str, machine: str, publisher: str | None
) -> None:
    pin = program_archive(name, platform, machine)
    if publisher is None:
        assert pin is None
        return
    assert pin is not None and pin.distributor == publisher
    url = urlsplit(pin.url)
    assert url.scheme == "https" and url.port is None and not url.query
    assert url.hostname in {"github.com", "www.gyan.dev"}
    assert "latest" not in url.path and pin.size > 0
    assert len(bytes.fromhex(pin.sha256)) == 32
    assert bool(pin.signed_path) is (url.hostname == "github.com")


def test_archive_install_rolls_back_its_copy_after_a_later_failure(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_environment(sandbox, machine, faults=("step:launchers.write",), platform="win32")
    session = make_session(env)
    source = sandbox / "source"
    make_minimal_source(source, "0.8.57")
    response = sandbox / "official-fpcalc.zip"
    with ZipFile(response, "w") as archive:
        archive.writestr("fpcalc.exe", b"synthetic fpcalc")
    data = response.read_bytes()
    pin = ProgramArchive(
        "AcoustID",
        "1.6.2",
        "LGPL-2.1-or-later",
        "https://example.invalid/fpcalc.zip",
        len(data),
        sha256(data).hexdigest(),
    )
    monkeypatch.setattr("beatneat.installer.planner.program_archive", lambda *_args: pin)
    monkeypatch.setattr("beatneat.installer.steps.program_archive", lambda *_args: pin)
    fetched: list[Path] = []

    def fetch(_pin: ProgramArchive, target: Path, *_args: Any, **_kwargs: Any) -> None:
        target.write_bytes(data)
        fetched.append(target)

    monkeypatch.setattr("beatneat.installer.steps.fetch_program_archive", fetch)
    options = InstallOptions(
        tools={"fpcalc": ToolChoice("archive"), "ffmpeg": ToolChoice("skip")},
    )
    code = run_install(session, options, source=source)
    assert code == EXIT_ROLLED_BACK
    assert fetched and not any(path.exists() for path in fetched)
    assert not session.layout.root.exists()
    assert any("tools.archive" in line and "undone" in line for line in session.log.lines)


def test_setup_keeps_an_existing_manager_package_even_if_the_executable_is_missing(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    system = SandboxSystemActions(env)
    retained = system._package_folder(FPCALC.packages["winget"]) / "owner-file"
    retained.parent.mkdir(parents=True)
    retained.write_bytes(b"original fake package")
    session = make_session(env)
    source = make_minimal_source(sandbox / "source", "0.8.57")
    options = InstallOptions(
        tools={"fpcalc": ToolChoice("install"), "ffmpeg": ToolChoice("skip")},
    )
    assert run_install(session, options, source=source) == EXIT_OK
    assert retained.read_bytes() == b"original fake package"
    manifest = session.layout.read_manifest()
    assert manifest is not None
    assert manifest.tools["fpcalc"].choice == "skip"
    assert not manifest.tools["fpcalc"].installed_by_setup
    assert "Point at a copy" in session.console.out.getvalue()
    assert DOWNLOAD_PAGES["fpcalc"] in session.console.out.getvalue()


@pytest.mark.parametrize(
    ("bytes_sent", "interrupted"), [(b"wrong", False), (b"sh", False), (b"sh", True)]
)
def test_unverified_archive_is_deleted_without_network(
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    monkeypatch: pytest.MonkeyPatch,
    bytes_sent: bytes,
    interrupted: bool,
) -> None:
    correct = b"bytes"
    pin = ProgramArchive(
        "Synthetic distributor",
        "1.0",
        "GPL-3.0",
        "https://example.invalid/fixture.zip",
        len(correct),
        sha256(correct).hexdigest(),
    )
    target = sandbox / "archive"
    env = replace(make_env(), offline=False, sandbox=None)

    def download(
        _self: UrllibTransport, request: Any, receive: Callable[[bytes], None]
    ) -> HttpResponse:
        assert request.maximum_response_bytes == len(correct)
        receive(bytes_sent)
        if interrupted:
            raise ProviderHttpError("Synthetic interruption", status=None, retryable=True)
        return HttpResponse(status=200, headers={}, body=b"")

    monkeypatch.setattr(UrllibTransport, "download", download)
    with pytest.raises(StepFailed) as exc:
        fetch_program_archive(pin, target, env, lambda _size: None)
    assert "Point at a copy" in exc.value.hint
    assert not target.exists()


def test_winget_output_uses_the_redactable_process_capture(
    make_env: Callable[[], InstallerEnvironment], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.installer.system.shutil.which", lambda name: name)

    def runner(command: list[str], *, interactive: bool, **_kwargs: Any) -> CommandResult:
        assert not interactive
        assert "--disable-interactivity" in command
        return CommandResult(tuple(command), 0, "synthetic output", "")

    actions = RealSystemActions(make_env().with_runner(runner))
    output = actions.package_command("winget", "install", "Synthetic.Tool")
    assert output.stdout == "synthetic output"


def test_automatic_setup_skips_an_existing_unusable_copy() -> None:
    found = ToolStatus("fpcalc", True, "fpcalc", "1.5.1", problem="Requires 1.6.2 or newer.")
    detected = Detected(package_manager="apt", platform="linux", machine="x86_64")
    detected.tools["fpcalc"] = found
    plan = plan_tools(InstallOptions(), detected)["fpcalc"]
    assert plan.action == "skip"
    assert "Requires 1.6.2 or newer" in plan.note


def test_setup_skips_an_old_manager_candidate() -> None:
    detected = Detected(
        package_manager="apt",
        platform="linux",
        machine="x86_64",
        package_versions={"fpcalc": "1.5.1"},
    )
    options = InstallOptions()
    plan = plan_tools(options, detected)["fpcalc"]
    assert plan.action == "skip"
    assert "1.5.1" in plan.note and "1.6.2" in plan.note
    assert "verified archive" in plan.note
    detected.package_versions["fpcalc"] = "1.6.2"
    assert plan_tools(options, detected)["fpcalc"].action == "install"


@pytest.mark.parametrize(
    ("manager", "executable", "output", "version"),
    [
        ("apt", "apt-cache", "libchromaprint-tools:\n  Candidate: 1:1.5.1-2\n", "1.5.1"),
        ("apt", "apt-cache", "libchromaprint-tools:\n  Candidate: (none)\n", None),
        ("dnf", "dnf", "1.5.1\n1.5.1\n", "1.5.1"),
        ("pacman", "pacman", "Name : chromaprint\nVersion : 1.6.2-1\n", "1.6.2"),
        ("winget", "winget", "Name\nVersion\n--------\n1.6.2\n1.5.1\n", "1.6.2"),
        ("brew", "brew", '{"formulae":[{"versions":{"stable":"1.6.2"}}]}', "1.6.2"),
    ],
)
def test_candidate_version_reads_manager_metadata_without_installing(
    make_env: Callable[[], InstallerEnvironment],
    monkeypatch: pytest.MonkeyPatch,
    manager: str,
    executable: str,
    output: str,
    version: str | None,
) -> None:
    monkeypatch.setattr("beatneat.installer.system.shutil.which", lambda name: name)

    def runner(command: list[str], *, interactive: bool, **_kwargs: Any) -> CommandResult:
        assert command[0] == executable
        assert FPCALC.packages[manager] in command
        assert not {"install", "upgrade", "update"}.intersection(command)
        assert not interactive
        return CommandResult(tuple(command), 0, output, "")

    actions = RealSystemActions(replace(make_env().with_runner(runner), offline=False))
    assert actions.package_candidate_version(manager, FPCALC.packages[manager]) == version
