"""Install details and maintenance actions keep installer-only state scoped."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from tests.installer_fixtures import make_session

from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.flows import run_shortcuts
from beatneat.installer.install_details import guided_install_details
from beatneat.installer.layout import Manifest, Pointer, VersionRecord
from beatneat.installer.options import InstallOptions, options_from_answers


def _existing(make_env: Callable[[], InstallerEnvironment]):
    session = make_session(make_env())
    layout = session.layout
    identifier = "0.8.57-synthetic"
    source = layout.version_dir(identifier) / "src" / "beatneat"
    source.mkdir(parents=True)
    layout.marker.write_text("synthetic installation", encoding="utf-8")
    layout.journal_dir.mkdir()
    layout.write_pointer(Pointer(identifier))
    layout.write_manifest(
        Manifest(
            root=str(layout.root),
            python="synthetic",
            active=identifier,
            versions={identifier: VersionRecord(identifier, "0.8.57", "2026-11-26")},
            options=InstallOptions(
                start_menu_shortcut=False,
                desktop_shortcut=False,
                add_to_path=False,
                program_route="package-manager-only",
            ).to_json(),
        )
    )
    return session, source


def test_app_install_details_read_only_from_the_own_guided_install(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    session, package = _existing(make_env)
    contents = session.layout.manifest_path.read_bytes()
    assert guided_install_details(package) == "Programs route: Package manager only"
    assert guided_install_details(sandbox / "checkout" / "src" / "beatneat") is None
    assert session.layout.manifest_path.read_bytes() == contents


def test_manage_shortcuts_changes_only_the_confirmed_setup_preferences(
    sandbox: Path, make_env: Callable[[], InstallerEnvironment]
) -> None:
    session, _ = _existing(make_env)
    answers = sandbox / "selection.json"
    answers.write_text('{"desktop_shortcut": true}', encoding="utf-8")
    assert run_shortcuts(session, answers=answers) == 0
    manifest = session.layout.read_manifest()
    assert manifest is not None and manifest.options["desktop_shortcut"] is True
    assert options_from_answers(manifest.options).program_route == "package-manager-only"
    assert len(manifest.shortcuts) == 1
    assert Path(manifest.shortcuts[0]["path"]).is_file()
    assert not session.env.locations.database_path.exists()
