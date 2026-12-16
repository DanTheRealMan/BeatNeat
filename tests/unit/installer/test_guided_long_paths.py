"""Guided removal must work even when the held name pushes a package past MAX_PATH."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.installer_fixtures import (
    FakeMachine,
    make_environment,
    make_minimal_source,
    make_session,
)
from tests.unit.installer.test_installer_flows import _installed

from beatneat.installer import flows, steps, uninstall_data
from beatneat.installer.layout import ROOT_MARKER, Manifest
from beatneat.installer.transaction import Context

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows extended paths")
_PREFIX = "\\\\?\\"


def _package(version: Path) -> Path:
    package = (
        Path(_PREFIX + str(version))
        / ".venv/Lib/site-packages/PySide6/qml/Qt/labs/assetdownloader/objects-Debug"
        / "QmlAssetDownloaderPrivateplugin_init"
        / "QmlAssetDownloaderPrivateplugin_init.cpp.obj"
    )
    assert len(str(package)) >= 260 + len(_PREFIX)
    package.parent.mkdir(parents=True, exist_ok=True)
    package.write_bytes(b"compiled library")
    return package


@pytest.mark.parametrize("action", ["check", "uninstall", "update"])
def test_guided_cleanup_with_legacy_path_limit(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    session = _installed(sandbox, machine)
    pointer = session.layout.read_pointer()
    assert pointer is not None
    version = session.layout.version_dir(pointer.active)
    _package(version)
    untouched = sandbox / "music" / "song.mp3"
    untouched.write_bytes(b"keep this song")
    calls: list[str] = []

    def limited_scandir(path: Path):
        if path.name == "QmlAssetDownloaderPrivateplugin_init":
            calls.append(str(path))
            if not str(path).startswith(_PREFIX):
                raise FileNotFoundError("long paths disabled")
        return os.scandir(path)

    def limited_rmtree(path: Path, **kwargs: object) -> None:
        if path.name.startswith(".mp3-cleaner-removing-") or path.name == version.name:
            calls.append(str(path))
            if not str(path).startswith(_PREFIX):
                raise FileNotFoundError("long paths disabled")
        shutil.rmtree(path, **kwargs)

    if action == "check":
        monkeypatch.setattr(
            uninstall_data, "os", SimpleNamespace(path=os.path, name="nt", scandir=limited_scandir)
        )
    else:
        for module in (flows, steps):
            monkeypatch.setattr(module, "shutil", Mock(wraps=shutil, rmtree=limited_rmtree))
    if action == "update":
        for index, release in enumerate(("0.8.40", "0.8.41")):
            source = make_minimal_source(sandbox / f"v{index}", release)
            assert (
                flows.run_update(make_session(session.env), source_spec=str(source))
                == flows.EXIT_OK
            )
        assert not version.exists()
        assert len(session.layout.installed_versions()) == 2
    else:
        assert (
            flows.run_uninstall(
                make_session(session.env), remove_user_data=False, remove_tools=False
            )
            == flows.EXIT_OK
        )
        assert not session.layout.root.exists()
        assert not list(session.layout.root.parent.glob(".mp3-cleaner-removing-*"))
    assert calls
    assert untouched.read_bytes() == b"keep this song"


@pytest.mark.parametrize("substitute", [False, True])
def test_guided_uninstall_checks_the_specific_tree_it_held(
    sandbox: Path, machine: FakeMachine, monkeypatch: pytest.MonkeyPatch, substitute: bool
) -> None:
    session = _installed(sandbox, machine)
    original = steps.FolderHold.apply
    held: list[Path] = []

    def change_after_move(step: steps.FolderHold, ctx: Context, record: dict[str, object]) -> None:
        original(step, ctx, record)
        if step.params.get("program"):
            hold = Path(str(step.params["hold"]))
            if substitute:
                hold.rename(sandbox / "moved")
                hold.mkdir()
                (hold / ROOT_MARKER).touch()
            package = _package(hold / "versions" / "0.8.67-20261214T005426Z")
            if not substitute:
                package.write_bytes(b"SQLite format 3\x00".ljust(512, b"\x00"))
            held.append(package)

    monkeypatch.setattr(steps.FolderHold, "apply", change_after_move)
    result = flows.run_uninstall(
        make_session(session.env), remove_user_data=False, remove_tools=False
    )
    assert result == flows.EXIT_INCOMPLETE
    assert held[0].is_file()


def test_version_cleanup_refuses_a_junction_above_the_packages(
    sandbox: Path, machine: FakeMachine
) -> None:
    import _winapi

    session = make_session(make_environment(sandbox, machine))
    manifest = Manifest(str(session.layout.root), str(session.env.python))
    ctx = Context(session.env, session.layout, session.system, session.log, manifest)
    versions = session.layout.versions
    versions.mkdir(parents=True)
    # Long enough on its own: a short pytest folder must not shorten the path below the limit.
    real = sandbox / ("other-package-folder-20261214T005426Z" + "-long" * 8)
    package = _package(real)
    link = versions / "0.8.67-20261214T005426Z"
    _winapi.CreateJunction(str(real), str(link))
    try:
        with pytest.raises(ValueError, match="cannot verify"):
            steps.remove_tree(ctx, link / ".venv", within=versions)
        assert package.is_file()
    finally:
        link.rmdir()
