"""Installer archive policies, tested through the live transport with synthetic wire responses."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from email.message import Message
from io import BytesIO
from pathlib import Path
from stat import S_IFLNK
from typing import Any
from urllib.error import HTTPError
from urllib.request import OpenerDirector
from zipfile import ZipFile, ZipInfo

import pytest

from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.program_archive import fetch_program_archive, stage_program_binaries
from beatneat.installer.programs import program_archive
from beatneat.installer.transaction import StepFailed
from beatneat.providers.http import UrllibTransport


@pytest.mark.parametrize(
    ("name", "platform", "architecture"),
    [
        ("fpcalc", "win32", "AMD64"),
        ("fpcalc", "win32", "x86_64"),
        ("fpcalc", "linux", "x86_64"),
        ("fpcalc", "linux", "aarch64"),
        ("fpcalc", "linux", "arm64"),
        ("fpcalc", "darwin", "x86_64"),
        ("fpcalc", "darwin", "aarch64"),
        ("fpcalc", "darwin", "arm64"),
        ("ffmpeg", "linux", "x86_64"),
        ("ffmpeg", "linux", "aarch64"),
    ],
)
@pytest.mark.parametrize("approved", [True, False])
def test_real_transport_allows_only_the_pinned_release_download(
    sandbox: Path,
    make_env: Callable[[], InstallerEnvironment],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    platform: str,
    architecture: str,
    approved: bool,
) -> None:
    pin = program_archive(name, platform, architecture)
    assert pin is not None and pin.signed_path
    path = pin.signed_path + ("" if approved else "-different")
    signed = f"https://release-assets.githubusercontent.com{path}?fixture=synthetic"
    requests: list[str] = []
    monkeypatch.setattr(UrllibTransport, "_require_public_destination", lambda *_: ())

    def open_wire(_self: OpenerDirector, request: Any, **_kwargs: Any) -> Any:
        requests.append(request.full_url)
        headers = Message()
        if len(requests) == 1:
            headers["Location"] = signed
            raise HTTPError(request.full_url, 302, "Found", headers, BytesIO())
        raise HTTPError(request.full_url, 404, "Fixture", headers, BytesIO())

    monkeypatch.setattr(OpenerDirector, "open", open_wire)
    env = replace(make_env(), offline=False, sandbox=None)
    target = sandbox / "download"
    with pytest.raises(StepFailed):
        fetch_program_archive(pin, target, env, lambda _bytes: None)
    assert requests == ([pin.url, signed] if approved else [pin.url])
    assert not target.exists()


@pytest.mark.parametrize("entry", ["../fpcalc.exe", "duplicate", "symlink"])
def test_archive_staging_refuses_unsafe_program_entries(sandbox: Path, entry: str) -> None:
    path = sandbox / "archive.zip"
    target = sandbox / "stage"
    target.mkdir()
    with ZipFile(path, "w") as archive:
        if entry == "duplicate":
            archive.writestr("fpcalc.exe", b"first")
            with pytest.warns(UserWarning, match="Duplicate name"):
                archive.writestr("fpcalc.exe", b"second")
        elif entry == "symlink":
            link = ZipInfo("fpcalc.exe")
            link.create_system = 3
            link.external_attr = S_IFLNK << 16
            archive.writestr(link, b"../other.exe")
        else:
            archive.writestr(entry, b"synthetic")
    with pytest.raises(StepFailed):
        stage_program_binaries(path, target, ["fpcalc.exe"])
    assert not (sandbox / "fpcalc.exe").exists()
    if entry == "duplicate":
        assert (target / "fpcalc.exe").read_bytes() == b"first"
    else:
        assert not list(target.iterdir())
