"""External tools, system actions, the sandbox environment and the update sources."""

from __future__ import annotations

import hashlib
import io
import json
import os
import plistlib
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import traceback
import zipfile
from collections.abc import Iterator
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    add_fake_tool,
    make_environment,
    make_minimal_source,
    make_session,
)

from beatneat.application import update_check
from beatneat.installer import sources
from beatneat.installer.environment import (
    InjectedFault,
    SandboxViolation,
    parse_faults,
    run_command,
    sandbox_environment,
    sandbox_locations,
)
from beatneat.installer.flows import EXIT_OK, run_install, run_update
from beatneat.installer.options import InstallOptions, ToolChoice
from beatneat.installer.sources import (
    JsonFetcher,
    SourceError,
    copy_source_tree,
    extract_archive,
    prepare_github,
    prepare_local,
    verify_github_release,
)
from beatneat.installer.system import (
    SandboxSystemActions,
    ShortcutSpec,
    _split_windows_arguments,
    desktop_entry,
    launch_agent,
    package_manager_argv,
    read_text_shortcut,
    remove_shortcut_file,
    write_text_shortcut,
)
from beatneat.installer.tools import FFMPEG, FPCALC, find_tool, resolve_real_path
from beatneat.providers import http as provider_http

# Tools ----------------------------------------------------------------------------------------


def test_a_present_tool_is_found_with_its_version(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    path = add_fake_tool(sandbox, "fpcalc", env.platform)

    status = find_tool(FPCALC, env)

    assert status.usable and status.version == "1.6.2"
    assert os.path.normcase(str(status.path)) == os.path.normcase(str(path))


def test_a_missing_tool_and_a_missing_companion(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    assert not find_tool(FPCALC, env).found
    ffmpeg = add_fake_tool(sandbox, "ffmpeg", env.platform)
    ffmpeg.with_name("ffprobe.exe" if env.windows else "ffprobe").unlink()

    status = find_tool(FFMPEG, env)

    assert status.found and not status.usable and "ffprobe" in str(status.problem)


def test_a_path_the_user_names_must_be_the_program(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    path = add_fake_tool(sandbox, "fpcalc", env.platform)

    assert find_tool(FPCALC, env, explicit=str(path.parent)).usable
    assert not find_tool(FPCALC, env, explicit=str(sandbox / "nothing")).found


def test_a_windows_link_resolves_to_its_real_file_but_never_a_share() -> None:
    link = r"C:\Users\u\AppData\Local\Microsoft\WinGet\Links\fpcalc.exe"
    target = r"C:\Users\u\AppData\Local\Microsoft\WinGet\Packages\AcoustID\fpcalc.exe"

    assert (
        resolve_real_path(link, platform="win32", realpath=lambda p: target, is_file=lambda p: True)
        == target
    )
    assert (
        resolve_real_path(
            link, platform="win32", realpath=lambda p: "\\\\?\\" + target, is_file=lambda p: True
        )
        == target
    )
    assert (
        resolve_real_path(
            r"M:\tools\fpcalc.exe",
            platform="win32",
            realpath=lambda p: r"\\nas\tools\fpcalc.exe",
            is_file=lambda p: True,
        )
        == r"M:\tools\fpcalc.exe"
    )
    assert (
        resolve_real_path(
            link, platform="win32", realpath=lambda p: target, is_file=lambda p: False
        )
        == link
    )
    assert (
        resolve_real_path(
            "/usr/bin/fpcalc", platform="linux", realpath=lambda p: "/x", is_file=lambda p: True
        )
        == "/usr/bin/fpcalc"
    )


def test_find_tool_records_the_target_of_a_winget_link(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine, platform="win32")
    links = env.locations.winget_links
    packages = env.locations.winget_packages
    assert links is not None and packages is not None
    real = packages / "AcoustID.Chromaprint_Microsoft.Winget.Source_8wekyb3d8bbwe" / "fpcalc.exe"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"")
    real.chmod(0o755)
    links.mkdir(parents=True)
    link = links / "fpcalc.exe"
    link.write_bytes(b"")
    link.chmod(0o755)
    env.tool_search_path = str(links)

    followed = find_tool(FPCALC, env, realpath=lambda p: str(real) if p == str(link) else p)
    unresolved = find_tool(FPCALC, env, realpath=lambda p: p)

    assert followed.path == str(real) and followed.via_link == str(link)
    assert unresolved.path == str(real) and unresolved.via_link == str(link)


def test_a_real_symbolic_link_is_followed_on_windows(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    target = sandbox / "real" / ("fpcalc.exe" if env.windows else "fpcalc")
    target.parent.mkdir()
    target.write_bytes(b"")
    target.chmod(0o755)
    link = sandbox / "tools" / target.name
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("creating a symbolic link needs Developer Mode on this computer")

    status = find_tool(FPCALC, env)

    expected = target if env.windows else link
    assert os.path.normcase(os.path.realpath(str(status.path))) == os.path.normcase(
        os.path.realpath(target)
    )
    assert os.path.normcase(str(status.path)) == os.path.normcase(str(expected))


# System actions -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("manager", "action", "expected"),
    [
        ("winget", "install", ["winget", "install", "--exact", "--id", "P"]),
        ("winget", "uninstall", ["winget", "uninstall", "--exact", "--id", "P"]),
        ("apt", "install", ["sudo", "apt-get", "install", "-y", "P"]),
        ("apt", "upgrade", ["sudo", "apt-get", "install", "--only-upgrade", "-y", "P"]),
        ("dnf", "uninstall", ["sudo", "dnf", "remove", "-y", "P"]),
        ("pacman", "install", ["sudo", "pacman", "-S", "--noconfirm", "P"]),
        ("brew", "upgrade", ["brew", "upgrade", "P"]),
    ],
)
def test_package_manager_command_lines(manager: str, action: str, expected: list[str]) -> None:
    argv = package_manager_argv(manager, action, "P", root=False)

    assert argv[: len(expected)] == expected
    if manager == "winget" and action != "uninstall":
        assert "--accept-package-agreements" in argv
    assert "sudo" not in package_manager_argv(manager, action, "P", root=True)


def test_unknown_package_managers_and_actions_are_refused() -> None:
    with pytest.raises(ValueError):
        package_manager_argv("chocolatey", "install", "P", root=False)
    with pytest.raises(ValueError):
        package_manager_argv("apt", "purge", "P", root=False)


def test_text_shortcuts_round_trip(tmp_path: Path) -> None:
    spec = ShortcutSpec(
        str(tmp_path / "apps" / "mp3-cleaner.desktop"),
        "/usr/bin/python3",
        ("/root dir/launcher.py", "desktop"),
        "/home/u",
        "/x.svg",
        "Start",
    )
    write_text_shortcut(spec)

    assert read_text_shortcut(Path(spec.path)) == spec
    entry = Path(spec.path).read_text(encoding="utf-8")
    assert 'Exec=/usr/bin/python3 "/root dir/launcher.py" desktop' in entry
    assert remove_shortcut_file(Path(spec.path)) and read_text_shortcut(Path(spec.path)) is None
    plist = launch_agent(ShortcutSpec("x.plist", "/py", ("a&b",)), "label")
    assert "<string>a&amp;b</string>" in plist and "<key>RunAtLoad</key>" in plist
    assert "Name=BeatNeat" in desktop_entry(spec)


def test_macos_command_uses_literal_shell_arguments(tmp_path: Path) -> None:
    spec = ShortcutSpec(
        str(tmp_path / "MP3 Cleaner.command"),
        "/opt/Player's Python/bin/python3",
        ("/apps/Library's Setup/bin/launcher.py", "desktop", "$literal & value", ""),
    )

    write_text_shortcut(spec)

    command = Path(spec.path).read_text(encoding="utf-8").splitlines()[-1]
    assert shlex.split(command) == ["exec", spec.target, *spec.arguments]
    assert read_text_shortcut(Path(spec.path)) == spec
    plist = plistlib.loads(launch_agent(spec, "example.launcher").encode("utf-8"))
    assert plist["ProgramArguments"] == [spec.target, *spec.arguments]


def test_a_text_shortcut_snapshot_restores_its_description_too(tmp_path: Path) -> None:
    """Uninstall's rollback put back a removed ``.desktop`` file without the description kept
    beside it, so validation no longer recognised the shortcut (CI on Linux, 0.8.36)."""

    from beatneat.installer import steps

    spec = ShortcutSpec(str(tmp_path / "apps" / "mp3-cleaner.desktop"), "/usr/bin/python3")
    write_text_shortcut(spec)
    path = Path(spec.path)
    saved = steps._shortcut_snapshot(path)

    remove_shortcut_file(path)
    steps._restore_snapshot(path, saved)

    assert read_text_shortcut(path) == spec
    if os.name != "nt":
        assert path.stat().st_mode & 0o111

    absent = steps._shortcut_snapshot(tmp_path / "apps" / "other.desktop")
    write_text_shortcut(ShortcutSpec(str(tmp_path / "apps" / "other.desktop"), "/py"))
    steps._restore_snapshot(tmp_path / "apps" / "other.desktop", absent)
    assert sorted(p.name for p in (tmp_path / "apps").iterdir()) == sorted(
        [path.name, f".{path.name}.mp3-cleaner-setup.json"]
    )


def test_windows_shortcut_arguments_are_split_on_unquoted_spaces() -> None:
    assert _split_windows_arguments('"C:\\Program Files\\x\\launcher.py" desktop') == [
        "C:\\Program Files\\x\\launcher.py",
        "desktop",
    ]
    assert _split_windows_arguments("") == []


def test_sandbox_actions_stay_in_the_sandbox(
    sandbox: Path, machine: FakeMachine, tmp_path: Path
) -> None:
    env = make_environment(sandbox, machine)
    actions = SandboxSystemActions(env)

    with pytest.raises(SandboxViolation):
        actions.create_shortcut(ShortcutSpec(str(tmp_path / "outside.lnk"), "x"))
    with pytest.raises(SandboxViolation):
        actions.recycle(tmp_path / "outside")
    assert actions.add_to_path(sandbox / "bin") and not actions.add_to_path(sandbox / "bin")
    assert actions.path_contains(sandbox / "bin")
    assert actions.remove_from_path(sandbox / "bin") and not actions.remove_from_path(
        sandbox / "bin"
    )
    assert actions.ai_apps().look() == {}
    assert not actions.package_command("winget", "install", "Nothing.Here").ok
    folder = sandbox / "home" / "data"
    folder.mkdir()
    actions.recycle(folder)
    assert not folder.exists() and any((sandbox / "recycle-bin").iterdir())
    assert [record["action"] for record in actions.actions()] == [
        "path.add",
        "path.remove",
        "package.install",
        "recycle",
    ]


def test_the_sandbox_needs_a_sandbox(sandbox: Path, machine: FakeMachine) -> None:
    env = make_environment(sandbox, machine)
    env.sandbox = None
    with pytest.raises(ValueError):
        SandboxSystemActions(env)


# The environment ------------------------------------------------------------------------------


def test_the_sandbox_environment_redirects_every_folder(tmp_path: Path) -> None:
    locations = sandbox_locations(tmp_path, "win32")
    env = sandbox_environment(
        tmp_path,
        locations,
        {"PYTHONPATH": "evil", "VIRTUAL_ENV": "x", "PATH": "p", "LOCALAPPDATA": "real"},
    )

    for name in (
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "TEMP",
        "XDG_DATA_HOME",
        "HF_HOME",
    ):
        assert env[name].startswith(str(tmp_path)), name
    assert env["PYTHONPATH"] == str(tmp_path / "hooks")
    assert env["PYTHON_KEYRING_BACKEND"] == "sandbox_keyring.SandboxKeyring"
    assert env["UV_OFFLINE"] == "1" and "VIRTUAL_ENV" not in env and env["PATH"] == "p"
    assert str(locations.app_data_dir).startswith(str(tmp_path))
    assert locations.app_data_dir.name == "v0" and locations.app_data_dir.parent.name == "BeatNeat"


def test_faults_only_fire_in_a_sandbox(sandbox: Path, machine: FakeMachine) -> None:
    assert parse_faults({"BEATNEAT_SETUP_FAULTS": "a, b,,"}) == {"a", "b"}
    env = make_environment(sandbox, machine, faults=("x",))
    with pytest.raises(InjectedFault):
        env.fault("x")
    env.sandbox = None
    env.fault("x")


def test_run_command_reports_missing_programs_and_timeouts() -> None:
    assert run_command([sys.executable, "-c", "print('hi')"]).stdout.strip() == "hi"
    assert run_command(["mp3-cleaner-no-such-program"]).returncode == 127
    assert (
        run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5).returncode
        == 124
    )


def test_programs_started_in_the_sandbox_see_its_folders_no_network_and_a_fake_keyring(
    sandbox: Path, machine: FakeMachine
) -> None:
    env = make_environment(sandbox, machine)
    env.base_environ = dict(os.environ)  # as the real installer: the user's environment
    child = env.child_env({"PYTHONIOENCODING": "utf-8"})
    code = (
        "import json, socket, keyring\n"
        "import platformdirs\n"
        "keyring.set_password('mp3-cleaner', 'probe', 'sandbox-value')\n"
        "try:\n"
        "    socket.create_connection(('192.0.2.1', 9), timeout=1)\n"
        "    network = 'open'\n"
        "except OSError as exc:\n"
        "    network = str(exc)\n"
        "print(json.dumps({'data': platformdirs.user_data_dir('MP3 Cleaner', 'DanTheRealMan'),"
        " 'network': network, 'keyring': keyring.get_password('mp3-cleaner', 'probe')}))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=child,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout.strip().splitlines()[-1])
    assert data["data"].startswith(str(sandbox))
    assert "sandbox" in data["network"]
    assert data["keyring"] == "sandbox-value"
    assert "sandbox-value" in (sandbox / "keyring" / "sandbox-keyring.json").read_text(
        encoding="utf-8"
    )


# Sources --------------------------------------------------------------------------------------


def test_copy_source_tree_copies_only_installable_parts(tmp_path: Path) -> None:
    source = make_minimal_source(tmp_path / "s", "0.8.36")
    (source / ".env").write_text("SECRET=1", encoding="utf-8")
    (source / "tests").mkdir()
    (source / "tests" / "t.py").write_text("", encoding="utf-8")
    cache = source / "src" / "beatneat" / "__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"")
    (cache.parent / "_installation_stamp.json").write_text("stale stamp", encoding="utf-8")

    copy_source_tree(source, tmp_path / "t")

    copied = {
        p.relative_to(tmp_path / "t").as_posix() for p in (tmp_path / "t").rglob("*") if p.is_file()
    }
    assert "src/beatneat/__init__.py" in copied and "uv.lock" in copied
    assert not any(".env" in p or "tests/" in p or "__pycache__" in p for p in copied)
    assert "src/beatneat/_installation_stamp.json" not in copied


def _tar(path: Path, members: dict[str, bytes], *, link: str | None = None) -> Path:
    with tarfile.open(path, "w:gz") as bundle:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            bundle.addfile(info)
    return path


def _sdist(tmp_path: Path, version: str = "0.9.0") -> bytes:
    source = make_minimal_source(tmp_path / f"sdist-{version}" / f"beatneat-{version}", version)
    archive = tmp_path / f"beatneat-{version}.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(source, arcname=f"beatneat-{version}")
    return archive.read_bytes()


@pytest.mark.parametrize("member", ["../evil.txt", "/abs.txt", "C:/x.txt"])
def test_archives_with_unsafe_paths_are_refused(tmp_path: Path, member: str) -> None:
    archive = _tar(tmp_path / "a.tar.gz", {member: b"x"})
    with pytest.raises(SourceError, match="unsafe"):
        extract_archive(archive, tmp_path / "out")


def test_archives_with_links_are_refused(tmp_path: Path) -> None:
    archive = _tar(tmp_path / "a.tar.gz", {"ok.txt": b"x"}, link="link")
    with pytest.raises(SourceError, match="link"):
        extract_archive(archive, tmp_path / "out")
    zipped = tmp_path / "a.zip"
    with zipfile.ZipFile(zipped, "w") as bundle:
        info = zipfile.ZipInfo("link")
        info.external_attr = 0o120777 << 16
        bundle.writestr(info, "/etc/passwd")
    with pytest.raises(SourceError, match="link"):
        extract_archive(zipped, tmp_path / "out2")
    with pytest.raises(SourceError, match=r"use a \.zip"):
        extract_archive(
            tmp_path / "a.zip".replace("zip", "rar") if False else _plain(tmp_path), tmp_path / "o3"
        )


def _plain(tmp_path: Path) -> Path:
    path = tmp_path / "source.rar"
    path.write_bytes(b"x")
    return path


def test_prepare_local_takes_a_folder_or_an_sdist(tmp_path: Path) -> None:
    folder = make_minimal_source(tmp_path / "folder", "0.8.37")
    assert prepare_local(folder, tmp_path / "stage1").version == "0.8.37"
    archive = tmp_path / "x.tar.gz"
    archive.write_bytes(_sdist(tmp_path, "0.8.38"))
    prepared = prepare_local(archive, tmp_path / "stage2")
    assert prepared.version == "0.8.38" and prepared.description["kind"] == "archive"
    with pytest.raises(SourceError):
        prepare_local(tmp_path / "missing", tmp_path / "stage3")


def test_the_github_rules_are_update_checks_rules() -> None:
    assert sources.REPOSITORY_ID == update_check._REPOSITORY_ID == 1_498_719_732
    assert sources.RELEASE_PAGE_PREFIX == update_check.RELEASE_PAGE_PREFIX
    assert sources.DOWNLOAD_PREFIX == update_check.INSTALLER_URL_PREFIX


class _FakeFetcher(JsonFetcher):
    def __init__(self, documents: dict[str, Any], files: dict[str, bytes]) -> None:
        super().__init__(allow_loopback_http=False)
        self.documents = documents
        self.files = files

    def json(self, url: str) -> object:
        if url not in self.documents:
            raise SourceError(f"404 {url}")
        return self.documents[url]

    def archive(self, release: sources.VerifiedRelease) -> bytes:
        return self.files[release.asset_url]


def _release(version: str, data: bytes, **changes: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    tag = f"v{version}"
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    asset = f"beatneat-{version}.tar.gz"
    release = {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "immutable": True,
        "html_url": sources.RELEASE_PAGE_PREFIX + tag,
        "assets": [
            {
                "name": asset,
                "state": "uploaded",
                "digest": digest,
                "browser_download_url": f"{sources.DOWNLOAD_PREFIX}{tag}/{asset}",
            }
        ],
    }
    release.update(changes)
    attestation = {"attestations": [{"repository_id": 1_498_719_732}]}
    return release, {digest: attestation}


def _documents(releases: list[dict[str, Any]], attestations: dict[str, Any]) -> dict[str, Any]:
    documents: dict[str, Any] = {
        f"{sources.GITHUB_API}/repos/{sources.REPOSITORY}/releases?per_page=20": releases
    }
    for digest, value in attestations.items():
        documents[f"{sources.GITHUB_API}/users/DanTheRealMan/attestations/{digest}"] = value
    return documents


@pytest.mark.parametrize(
    "repository",
    ["DanTheRealMan/beatneat", "DanTheRealMan/BeatNeat", "DanTheRealMan".upper() + "/BeatNeat"],
)
def test_a_verified_github_release_is_downloaded_checked_and_extracted(
    tmp_path: Path, repository: str
) -> None:
    data = _sdist(tmp_path)
    release, attestations = _release("0.9.0", data)
    older, _ = _release("0.8.0", data)
    draft, _ = _release("1.0.0", data, draft=True)
    pre, _ = _release("0.9.5", data, prerelease=True)
    release["html_url"] = release["html_url"].replace(sources.REPOSITORY, repository)
    asset = release["assets"][0]
    url = asset["browser_download_url"].replace(sources.REPOSITORY, repository)
    asset["browser_download_url"] = url
    fetcher = _FakeFetcher(_documents([older, draft, pre, release], attestations), {url: data})

    prepared = prepare_github(fetcher, tmp_path / "stage")

    assert prepared.version == "0.9.0" and prepared.description["kind"] == "github"
    assert prepared.description["location"] == url


def test_github_archive_requires_the_exact_public_repository_id() -> None:
    release, attestations = _release("0.9.0", b"archive")
    for wrong_id in (1_311_660_984, "1498719732", 1_498_719_732.0):
        foreign = {key: {"attestations": [{"repository_id": wrong_id}]} for key in attestations}
        with pytest.raises(SourceError, match="attestation"):
            verify_github_release(_FakeFetcher(_documents([release], foreign), {}))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("https://", "http://"),
        ("github.com/", "github.com.example/"),
        ("github.com/", "GitHub.com/"),
        ("DanTheRealMan/", "AnotherOwner/"),
        ("/BeatNeat/", "/BeatNeat2/"),
        ("/releases/", "/Releases/"),
        ("/download/", "/Download/"),
        ("v0.9.0/", "V0.9.0/"),
        (".tar.gz", ".Tar.gz"),
        (".tar.gz", ".tar.gz#"),
    ],
)
def test_repository_case_exception_does_not_apply_to_archive_paths(before: str, after: str) -> None:
    release, attestations = _release("0.9.0", b"archive")
    asset = release["assets"][0]
    valid = asset["browser_download_url"].replace("/beatneat/", "/BeatNeat/")
    asset["browser_download_url"] = valid
    fetcher = _FakeFetcher(_documents([release], attestations), {})
    assert verify_github_release(fetcher).asset_url == valid
    asset["browser_download_url"] = valid.replace(before, after)
    with pytest.raises(SourceError, match="integrity"):
        verify_github_release(fetcher)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"immutable": False}, "immutable"),
        ({"html_url": "https://evil.example/release"}, "page"),
        ({"html_url": "https://github.com/DanTheRealMan/mp3-cleaner/releases/tag/v0.9.0"}, "page"),
        ({"assets": [{"name": "mp3_cleaner-0.9.0.tar.gz"}]}, "no source archive"),
        ({"assets": []}, "no source archive"),
        (
            {
                "assets": [
                    {
                        "name": "beatneat-0.9.0.tar.gz",
                        "state": "uploaded",
                        "digest": "md5:x",
                        "browser_download_url": "x",
                    }
                ]
            },
            "integrity",
        ),
    ],
)
def test_unverifiable_releases_are_refused(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    data = _sdist(tmp_path)
    release, attestations = _release("0.9.0", data, **change)
    fetcher = _FakeFetcher(_documents([release], attestations), {})

    with pytest.raises(SourceError, match=message):
        verify_github_release(fetcher)


def test_prereleases_alone_and_foreign_attestations_are_refused(tmp_path: Path) -> None:
    data = _sdist(tmp_path)
    pre, _ = _release("0.9.0", data, prerelease=True)
    with pytest.raises(SourceError, match="pre-releases are never installed"):
        verify_github_release(_FakeFetcher(_documents([pre], {}), {}))
    release, attestations = _release("0.9.0", data)
    foreign = {key: {"attestations": [{"repository_id": 1}]} for key in attestations}
    with pytest.raises(SourceError, match="attestation"):
        verify_github_release(_FakeFetcher(_documents([release], foreign), {}))


def test_a_download_that_does_not_match_its_digest_is_refused(tmp_path: Path) -> None:
    data = _sdist(tmp_path)
    release, attestations = _release("0.9.0", data)
    url = release["assets"][0]["browser_download_url"]
    fetcher = _FakeFetcher(_documents([release], attestations), {url: data + b"tampered"})

    with pytest.raises(SourceError, match="digest"):
        prepare_github(fetcher, tmp_path / "stage")


class _FakeGitHub(BaseHTTPRequestHandler):
    routes: ClassVar[dict[str, tuple[int, bytes, dict[str, str]]]] = {}
    requests: ClassVar[list[tuple[str, str, bool]]] = []

    def do_GET(self) -> None:
        self.requests.append((self.headers["Host"], self.path, "Authorization" in self.headers))
        status, body, headers = self.routes.get(self.path, (404, b"{}", {}))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return None


@pytest.fixture
def fake_github() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGitHub)
    _FakeGitHub.requests = []
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
        _FakeGitHub.routes = {}
        _FakeGitHub.requests = []


_ASSET_HOST = "release-assets.githubusercontent.com"
_SIGNED_PATH = "/github-production-release-asset/1498719732/file?example=synthetic%2Bvalue"
_SIGNED_URL = f"https://{_ASSET_HOST}{_SIGNED_PATH}"
_GITHUB_PATH = "/DanTheRealMan/BeatNeat/releases/download/v0.9.0/beatneat-0.9.0.tar.gz"
_LIST = f"/repos/{sources.REPOSITORY}/releases?per_page=20"


@pytest.fixture
def github_wire(fake_github: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> JsonFetcher:
    """Run real redirect handling over a loopback socket in place of each TLS connection."""
    port = urlsplit(fake_github).port
    assert port
    data = _sdist(tmp_path)
    release, attestations = _release("0.9.0", data)
    release["assets"][0]["browser_download_url"] = "https://github.com" + _GITHUB_PATH
    for url, value in _documents([release], attestations).items():
        _FakeGitHub.routes[url.removeprefix(sources.GITHUB_API)] = (
            200,
            json.dumps(value).encode(),
            {},
        )
    _FakeGitHub.routes[_GITHUB_PATH] = (302, b"", {"Location": _SIGNED_URL})
    _FakeGitHub.routes[_SIGNED_PATH] = (200, data, {})

    def connect(connection: HTTPSConnection) -> None:
        if connection.host != "api.github.com":
            assert isinstance(connection, provider_http._PinnedHTTPSConnection)
            assert connection._pinned_addresses == ("8.8.8.8",)
        connection.sock = socket.create_connection(("127.0.0.1", port), timeout=3)

    monkeypatch.setattr(HTTPSConnection, "connect", connect)
    monkeypatch.setattr(provider_http._PinnedHTTPSConnection, "connect", connect)
    monkeypatch.setattr(provider_http, "_resolve_addresses", lambda host: ("8.8.8.8",))
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})
    return JsonFetcher(allow_loopback_http=False, token="synthetic")


@pytest.mark.allow_loopback
@pytest.mark.parametrize("redirect", [True, False])
def test_verified_source_can_use_one_signed_download_without_forwarding_auth(
    github_wire: JsonFetcher, tmp_path: Path, redirect: bool
) -> None:
    if not redirect:
        _FakeGitHub.routes[_GITHUB_PATH] = _FakeGitHub.routes[_SIGNED_PATH]
    prepared = prepare_github(github_wire, tmp_path / "stage")
    assert prepared.version == "0.9.0"
    assert prepared.description["location"] == "https://github.com" + _GITHUB_PATH
    assert "synthetic" not in str(prepared.description)
    assert [(host, auth) for host, _, auth in _FakeGitHub.requests] == [
        ("api.github.com", True),
        ("api.github.com", True),
        ("github.com", False),
        *([(_ASSET_HOST, False)] if redirect else []),
    ]


@pytest.mark.allow_loopback
def test_verified_archive_ignores_ambient_proxies(
    github_wire: JsonFetcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = verify_github_release(github_wire)
    monkeypatch.setattr("urllib.request.getproxies", lambda: pytest.fail("ambient proxy lookup"))
    assert github_wire.archive(release) == _FakeGitHub.routes[_SIGNED_PATH][1]


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "location",
    [
        f"http://{_ASSET_HOST}/file",
        f"//{_ASSET_HOST}/file",
        f"https://{_ASSET_HOST}.example/file",
        f"https://example@{_ASSET_HOST}/file",
        f"https://{_ASSET_HOST}:443/file",
        f"https://{_ASSET_HOST}:/file",
        f"https://{_ASSET_HOST}//example",
        f"https://{_ASSET_HOST}/file#",
        f"https://{_ASSET_HOST}/file#fragment",
        f"https://{_ASSET_HOST}/file%XY",
        f"https://{_ASSET_HOST}/a/../file",
        f"https://{_ASSET_HOST}/%252e%252e/file",
        "https://[invalid/asset",
        "https://github.com" + _GITHUB_PATH,
        _GITHUB_PATH,
        _SIGNED_URL + "&bad=two words",
        _SIGNED_URL + "&bad=%",
    ],
)
def test_unapproved_archive_redirects_stop_before_the_second_request(
    github_wire: JsonFetcher, tmp_path: Path, location: str
) -> None:
    _FakeGitHub.routes[_GITHUB_PATH] = (302, b"", {"Location": location})
    with pytest.raises(SourceError) as caught:
        prepare_github(github_wire, tmp_path / "stage")
    assert "synthetic" not in "".join(traceback.format_exception(caught.value))
    assert len(_FakeGitHub.requests) == 3
    assert not (tmp_path / "stage").exists()


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    "case", ["second", "repeated", "digest", "size", "private", "error", "partial"]
)
def test_bad_signed_downloads_never_reach_staging_or_disclose_the_signed_url(
    github_wire: JsonFetcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    if case == "second":
        _FakeGitHub.routes[_SIGNED_PATH] = (307, b"", {"Location": _SIGNED_URL})
    elif case == "repeated":
        headers = {"Location": _SIGNED_URL, "location": _SIGNED_URL}
        _FakeGitHub.routes[_GITHUB_PATH] = (302, b"", headers)
    elif case == "digest":
        _FakeGitHub.routes[_SIGNED_PATH] = (200, b"changed", {})
    elif case == "size":
        monkeypatch.setattr(sources, "MAX_ARCHIVE_BYTES", 8)
    elif case == "private":
        monkeypatch.setattr(
            provider_http,
            "_resolve_addresses",
            lambda host: ("127.0.0.1",) if host == _ASSET_HOST else ("8.8.8.8",),
        )
    elif case == "partial":
        _FakeGitHub.routes[_SIGNED_PATH] = (206, _FakeGitHub.routes[_SIGNED_PATH][1], {})
    else:
        _FakeGitHub.routes[_SIGNED_PATH] = (403, b"synthetic", {})
    with pytest.raises(SourceError) as caught:
        prepare_github(github_wire, tmp_path / "stage")
    assert "synthetic" not in "".join(traceback.format_exception(caught.value))
    if case == "digest":
        assert "digest" in str(caught.value)
    assert len(_FakeGitHub.requests) == (3 if case in {"repeated", "private"} else 4)
    assert not (tmp_path / "stage").exists()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("attestation", [True, False])
def test_release_metadata_still_refuses_an_asset_redirect(
    github_wire: JsonFetcher, tmp_path: Path, attestation: bool
) -> None:
    path = (
        next(key for key in _FakeGitHub.routes if "/attestations/" in key) if attestation else _LIST
    )
    _FakeGitHub.routes[path] = (302, b"", {"Location": _SIGNED_URL})
    with pytest.raises(OSError):
        prepare_github(github_wire, tmp_path / "stage")
    assert _FakeGitHub.requests == [
        ("api.github.com", _LIST, True),
        *([("api.github.com", path, True)] if attestation else []),
    ]


@pytest.mark.allow_loopback
def test_the_fetcher_refuses_plain_http_and_redirects(fake_github: str) -> None:
    with pytest.raises(SourceError, match="https"):
        JsonFetcher(allow_loopback_http=False).get(f"{fake_github}/x", 10)
    with pytest.raises(SourceError, match="https"):
        JsonFetcher(allow_loopback_http=True).get("http://example.com/x", 10)
    _FakeGitHub.routes = {
        "/moved": (302, b"", {"Location": "https://example.com/"}),
        "/big": (200, b"x" * 50, {}),
    }
    fetcher = JsonFetcher(allow_loopback_http=True)
    with pytest.raises(OSError):
        fetcher.get(f"{fake_github}/moved", 1000)
    with pytest.raises(SourceError, match="more than"):
        fetcher.get(f"{fake_github}/big", 10)


@pytest.mark.allow_loopback
def test_update_from_a_local_fake_github(
    sandbox: Path, machine: FakeMachine, fake_github: str, tmp_path: Path
) -> None:
    env = make_environment(sandbox, machine)
    session = make_session(env)
    options = InstallOptions(tools={"fpcalc": ToolChoice("skip"), "ffmpeg": ToolChoice("skip")})
    assert (
        run_install(session, options, source=make_minimal_source(sandbox / "s", "0.8.36"))
        == EXIT_OK
    )
    data = _sdist(tmp_path, "0.9.0")
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    release = {
        "tag_name": "v0.9.0",
        "draft": False,
        "prerelease": False,
        "immutable": True,
        "html_url": f"{fake_github}/release/v0.9.0",
        "assets": [
            {
                "name": "beatneat-0.9.0.tar.gz",
                "state": "uploaded",
                "digest": digest,
                "browser_download_url": f"{fake_github}/download/v0.9.0/beatneat-0.9.0.tar.gz",
            }
        ],
    }
    _FakeGitHub.routes = {
        f"/repos/{sources.REPOSITORY}/releases?per_page=20": (
            200,
            json.dumps([release]).encode(),
            {},
        ),
        f"/users/DanTheRealMan/attestations/{digest}": (
            200,
            json.dumps({"attestations": [{"repository_id": sources.REPOSITORY_ID}]}).encode(),
            {},
        ),
        "/download/v0.9.0/beatneat-0.9.0.tar.gz": (200, data, {}),
    }
    update = make_session(env)

    code = run_update(update, source_spec="github", github_api=fake_github)

    assert code == EXIT_OK, update.console.out.getvalue()
    manifest = update.layout.read_manifest()
    assert manifest is not None and manifest.active is not None
    assert manifest.versions[manifest.active].source["kind"] == "github"


def test_a_real_github_api_override_is_refused_outside_a_sandbox(
    sandbox: Path, machine: FakeMachine, fake_github: str
) -> None:
    from beatneat.installer.flows import prepare_update_source

    session = make_session(make_environment(sandbox, machine))
    session.env.sandbox = None
    with pytest.raises(SourceError, match="sandbox"):
        prepare_update_source(session, "github", github_api=fake_github)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_git_ref_of_a_local_repository(
    sandbox: Path, machine: FakeMachine, tmp_path: Path
) -> None:
    from beatneat.installer.sources import prepare_git

    repository = make_minimal_source(tmp_path / "repo", "0.9.1")
    git = shutil.which("git")
    assert git is not None
    environment = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
    }
    for argv in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "v"],
        ["tag", "v0.9.1"],
    ):
        subprocess.run(
            [git, *argv], cwd=repository, env=environment, check=True, capture_output=True
        )
    env = make_environment(sandbox, machine)
    env.runner = run_command

    prepared = prepare_git(f"{repository}#v0.9.1", env, tmp_path / "stage")

    assert prepared.version == "0.9.1"
    expected = subprocess.run(
        [git, "rev-parse", "HEAD"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    assert prepared.description["commit"] == expected.stdout.strip()
    with pytest.raises(SourceError):
        prepare_git(f"{repository}#--upload-pack=evil", env, tmp_path / "stage2")
    with pytest.raises(SourceError):
        prepare_git(str(repository), env, tmp_path / "stage3")
