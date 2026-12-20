"""Plugins that propose: install, update, grant, enable, disable and remove (phase 1).

Every change that gives a plugin more power is a preview naming the plugin, its version and
every permission, then a confirmation bound to it; each one is journaled. Synthetic packages and
test-time keys only.
"""

from __future__ import annotations

import os
import secrets
import stat
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text
from tests.plugin_fixtures import (
    Reviewer,
    build_package,
    expected_runtime,
    manifest_text,
    reviewed_entry,
)

from beatneat.application.plugin_service import AUTOMATION_OFF, PluginRefused, PluginService
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.plugin_repository import PluginRepository


@dataclass
class Harness:
    service: PluginService
    session_factory: SessionFactory
    reviewer: Reviewer
    author: Ed25519PrivateKey
    folder: Path
    packages: Path
    settings: dict[str, Any]

    def settings_now(self) -> UserSettings:
        return UserSettings(**self.settings)

    def journal(self) -> list[str]:
        return [entry["event"] for entry in reversed(self.service.journal()["entries"])]


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    reviewer = Reviewer()
    values: dict[str, Any] = {"plugins_allowed": "reviewed"}
    packages = tmp_path / "packages"
    packages.mkdir()
    holder: dict[str, Any] = {}

    def settings() -> UserSettings:
        return UserSettings(**holder["values"])

    holder["values"] = values
    service = PluginService(
        session_factory,
        settings=settings,
        data_dir=tmp_path / "data",
        trust=reviewer.authority(),
    )
    try:
        yield Harness(
            service,
            session_factory,
            reviewer,
            Ed25519PrivateKey.generate(),
            tmp_path / "data" / "plugins",
            packages,
            values,
        )
    finally:
        engine.dispose()


def _reviewed(
    harness: Harness, *, permissions_document: dict[str, Any] | None = None, **manifest: Any
) -> Path:
    version = manifest.get("version", "1.2.0")
    package = build_package(harness.packages, harness.author, manifest=manifest_text(**manifest))
    harness.reviewer.entries.append(
        reviewed_entry(package, version=version, permissions=permissions_document)
    )
    return package.path


def _install(harness: Harness, path: Path, grants: list[str] | None = None) -> dict[str, Any]:
    preview = harness.service.preview_install(path, grants=grants, origin="desktop")
    return harness.service.execute_install(
        path, grants=grants, confirmation_id=preview["confirmation_id"], origin="desktop"
    )


def test_an_install_previews_every_permission_then_confirms_and_journals(harness: Harness) -> None:
    path = _reviewed(harness)
    preview = harness.service.preview_install(path, origin="automation")
    assert preview["plugin"]["name"] == "Example Tag Tidy"
    assert preview["plugin"]["version"] == "1.2.0"
    assert preview["plugin"]["badge"] == "From a plugin · Example Tag Tidy 1.2.0"
    assert [line["grant"] for line in preview["permissions"]] == [
        "library_metadata:tags",
        "propose_tags:title",
        "write_reports",
    ]
    assert all(line["granted"] for line in preview["permissions"])
    assert preview["trust"]["level"] == "reviewed_list"
    assert len(preview["confirmation_id"]) == 64
    with pytest.raises(PluginRefused, match="Preview again"):
        harness.service.execute_install(path, confirmation_id="0" * 64, origin="automation")
    # A confirmation is bound to its choices: other grants need their own preview.
    with pytest.raises(PluginRefused, match="Preview again"):
        harness.service.execute_install(
            path,
            grants=["library_metadata:tags"],
            confirmation_id=preview["confirmation_id"],
            origin="automation",
        )
    receipt = harness.service.execute_install(
        path, confirmation_id=preview["confirmation_id"], origin="automation"
    )
    assert receipt["installed"] is True and receipt["media_changed"] is False
    installed = harness.folder / "installed" / "example-tag-tidy" / "1.2.0"
    assert (installed / "plugin.wasm").is_file()
    assert not os.stat(installed / "plugin.toml").st_mode & stat.S_IWRITE
    listing = harness.service.list_plugins()
    assert [item["state"] for item in listing["plugins"]] == ["enabled"]
    assert listing["runtime"] == expected_runtime()
    entry = harness.service.journal()["entries"][0]
    assert (entry["event"], entry["origin"]) == ("installed", "automation")
    assert entry["confirmation_id"] == preview["confirmation_id"]
    # Installing it again is refused; an update is the way.
    with pytest.raises(PluginRefused, match="already installed"):
        harness.service.preview_install(path, origin="desktop")


def test_a_package_the_reviewed_list_does_not_name_is_refused(harness: Harness) -> None:
    package = build_package(harness.packages, harness.author)
    with pytest.raises(PluginRefused, match="not on the reviewed list"):
        harness.service.preview_install(package.path, origin="desktop")
    unsigned = PluginService(
        harness.session_factory, settings=harness.settings_now, data_dir=harness.folder.parent
    )
    with pytest.raises(PluginRefused, match="no reviewed list yet"):
        unsigned.preview_install(package.path, origin="desktop")


def test_automation_installs_can_be_switched_off(harness: Harness) -> None:
    path = _reviewed(harness)
    harness.settings["plugin_automation_installs"] = False
    with pytest.raises(PluginRefused, match="Settings > Plugins") as refused:
        harness.service.preview_install(path, origin="automation")
    assert str(refused.value) == AUTOMATION_OFF
    receipt = _install(harness, path)
    assert receipt["installed"] is True
    # Automation may still take power away: revoke, disable and remove.
    harness.service.set_permissions(
        "example-tag-tidy", ["library_metadata:tags"], origin="automation"
    )
    with pytest.raises(PluginRefused, match="Settings > Plugins"):
        harness.service.preview_permissions(
            "example-tag-tidy", ["library_metadata:tags", "write_reports"], origin="automation"
        )
    harness.service.disable("example-tag-tidy", origin="automation")
    preview = harness.service.preview_remove("example-tag-tidy", origin="automation")
    harness.service.execute_remove(
        "example-tag-tidy", confirmation_id=preview["confirmation_id"], origin="automation"
    )
    assert harness.journal() == ["installed", "revoked", "disabled", "removed"]


def test_audio_with_network_needs_its_own_grant_with_a_warning(harness: Harness) -> None:
    permissions = (
        'library_metadata = "tags"\nread_audio = true\nnetwork = ["services.example.org"]\n'
        'propose_tags = ["date"]\n'
    )
    contributions = (
        '[[contributions]]\nkind = "source"\nkey = "catalogue"\nname = "Catalogue"\n'
        'entry = "catalogue"\nproposes = ["date"]\n'
    )
    path = _reviewed(
        harness,
        permissions=permissions,
        contributions=contributions,
        permissions_document={
            "library_metadata": "tags",
            "read_audio": True,
            "network": ["services.example.org"],
            "propose_tags": ["date"],
        },
    )
    # Audio and the network host start unticked.
    receipt = _install(harness, path)
    assert receipt["plugin"]["grants"] == ["library_metadata:tags", "propose_tags:date"]
    both = [
        "library_metadata:tags",
        "propose_tags:date",
        "read_audio",
        "network:services.example.org",
    ]
    with pytest.raises(PluginRefused, match="Send what it hears"):
        harness.service.preview_permissions("example-tag-tidy", both, origin="desktop")
    granted = [*both, "audio_with_network"]
    preview = harness.service.preview_permissions("example-tag-tidy", granted, origin="desktop")
    assert preview["needs_confirmation"] is True
    assert "services.example.org" in preview["warnings"][0]
    with pytest.raises(PluginRefused, match="confirmation"):
        harness.service.set_permissions("example-tag-tidy", granted, origin="desktop")
    harness.service.set_permissions(
        "example-tag-tidy",
        granted,
        confirmation_id=preview["confirmation_id"],
        origin="desktop",
    )
    # Revoking needs no preview, and is journaled as its own event.
    harness.service.set_permissions("example-tag-tidy", ["library_metadata:tags"], origin="desktop")
    assert harness.journal() == [
        "installed",
        "granted",
        "audio_network_granted",
        "revoked",
        "audio_network_revoked",
    ]


def test_enable_checks_trust_again_and_a_revocation_disables(harness: Harness) -> None:
    path = _reviewed(harness)
    harness.settings["plugins_allowed"] = "off"
    receipt = _install(harness, path)
    assert receipt["plugin"]["state"] == "disabled"
    with pytest.raises(PluginRefused, match="Plugins are off"):
        harness.service.enable("example-tag-tidy", origin="desktop")
    harness.settings["plugins_allowed"] = "reviewed"
    assert harness.service.enable("example-tag-tidy", origin="desktop")["enabled"] is True
    harness.service.disable("example-tag-tidy", origin="desktop")
    harness.reviewer.revoked.append(
        {"id": "example-tag-tidy", "reason": "It sent titles to an undeclared host."}
    )
    harness.reviewer.sequence = 2
    with pytest.raises(PluginRefused, match="undeclared host"):
        harness.service.enable("example-tag-tidy", origin="desktop")
    plugin = harness.service.get_plugin("example-tag-tidy")
    assert plugin["state"] == "revoked"
    assert harness.journal()[-1] == "trust_failed"


def test_enable_refuses_an_installed_file_that_changed(harness: Harness) -> None:
    path = _reviewed(harness)
    _install(harness, path)
    harness.service.disable("example-tag-tidy", origin="desktop")
    component = harness.folder / "installed" / "example-tag-tidy" / "1.2.0" / "plugin.wasm"
    component.chmod(stat.S_IWRITE | stat.S_IREAD)
    component.write_bytes(b"changed")
    with pytest.raises(PluginRefused, match="changed"):
        harness.service.enable("example-tag-tidy", origin="desktop")


def test_an_update_starts_new_permissions_unticked_and_refuses_older_versions(
    harness: Harness,
) -> None:
    _install(harness, _reviewed(harness))
    newer = _reviewed(
        harness,
        version="1.3.0",
        permissions=(
            'library_metadata = "tags"\npropose_tags = ["title", "album"]\nwrite_reports = true\n'
        ),
        contributions=(
            '[[contributions]]\nkind = "check"\nkey = "title-spacing"\n'
            'name = "Titles with doubled spaces"\nentry = "title-spacing"\n'
            'proposes = ["title", "album"]\n'
        ),
        permissions_document={
            "library_metadata": "tags",
            "propose_tags": ["title", "album"],
            "write_reports": True,
        },
    )
    preview = harness.service.preview_update("example-tag-tidy", newer, origin="desktop")
    assert preview["previous_version"] == "1.2.0"
    assert preview["permission_changes"]["requested_added"] == ["propose_tags:album"]
    assert "propose_tags:album" not in preview["grants"]
    harness.service.execute_update(
        "example-tag-tidy", newer, confirmation_id=preview["confirmation_id"], origin="desktop"
    )
    assert harness.service.get_plugin("example-tag-tidy")["version"] == "1.3.0"
    older = _reviewed(harness, version="1.1.0")
    with pytest.raises(PluginRefused, match="older version"):
        harness.service.preview_update("example-tag-tidy", older, origin="desktop")
    with pytest.raises(PluginRefused, match="already installed"):
        harness.service.preview_update("example-tag-tidy", newer, origin="desktop")


def test_removal_moves_the_package_to_recovery_and_keeps_the_history(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    preview = harness.service.preview_remove("example-tag-tidy", origin="desktop")
    assert preview["withdraw_proposals"] is True and preview["keeps_history"] is True
    receipt = harness.service.execute_remove(
        "example-tag-tidy", confirmation_id=preview["confirmation_id"], origin="desktop"
    )
    recovered = Path(receipt["recovery_folder"])
    assert recovered.is_dir() and (recovered / "plugin.wasm").is_file()
    assert recovered.parent == harness.folder / "removed" / "example-tag-tidy"
    assert not (harness.folder / "installed" / "example-tag-tidy" / "1.2.0").exists()
    assert harness.service.get_plugin("example-tag-tidy")["state"] == "removed"
    assert harness.journal() == ["installed", "removed"]
    # It can be installed again; the history stays.
    _install(harness, harness.packages / "example-tag-tidy-1.2.0.mp3cplugin")
    assert harness.journal() == ["installed", "removed", "installed"]


def test_developer_mode_installs_an_unsigned_plugin_in_place_with_its_badge(
    harness: Harness,
) -> None:
    development = harness.folder / "development" / "tag-tidy"
    development.mkdir(parents=True)
    (development / "plugin.toml").write_text(manifest_text(), encoding="utf-8")
    (development / "plugin.wasm").write_bytes(b"\x00asm synthetic")
    (development / "src").mkdir()
    (development / "src" / "tidy.py").write_text("# synthetic\n", encoding="utf-8")
    with pytest.raises(PluginRefused, match="developer mode"):
        harness.service.preview_install(development, origin="desktop")
    harness.settings["plugins_developer_mode"] = True
    preview = harness.service.preview_install(development, origin="desktop")
    assert preview["trust"]["level"] == "in_development"
    assert preview["plugin"]["badge"].endswith("In development")
    receipt = harness.service.execute_install(
        development, confirmation_id=preview["confirmation_id"], origin="desktop"
    )
    assert receipt["plugin"]["in_development"] is True
    assert receipt["destination"] == str(development)
    elsewhere = harness.packages / "outside"
    elsewhere.mkdir()
    with pytest.raises(PluginRefused, match="development folder"):
        harness.service.preview_install(elsewhere, origin="desktop")


def test_the_plugin_folder_stays_outside_the_library_and_backups(harness: Harness) -> None:
    path = _reviewed(harness)
    harness.settings["backup_directory"] = str(harness.folder.parent)
    with pytest.raises(PluginRefused, match="outside every library folder"):
        harness.service.preview_install(path, origin="desktop")


def test_the_journal_refuses_changes_from_any_sql(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    with harness.session_factory.begin() as session:
        assert PluginRepository(session).journal()[1] == 1
    for statement in ("UPDATE plugin_journal SET event = 'enabled'", "DELETE FROM plugin_journal"):
        with (
            pytest.raises(Exception, match="append-only"),
            harness.session_factory.begin() as session,
        ):
            session.execute(text(statement))


# -- the review's hardening: stored, single-use confirmations bound to the revision ------------


def test_a_confirmation_is_used_once(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    narrower = ["library_metadata:tags", "propose_tags:title"]
    harness.service.set_permissions("example-tag-tidy", narrower, origin="desktop")
    wider = [*narrower, "write_reports"]
    preview = harness.service.preview_permissions("example-tag-tidy", wider, origin="desktop")
    assert preview["needs_confirmation"] and preview["confirmation_expires_at"]
    harness.service.set_permissions(
        "example-tag-tidy", wider, confirmation_id=preview["confirmation_id"], origin="desktop"
    )
    harness.service.set_permissions("example-tag-tidy", narrower, origin="desktop")
    # The same grant set as at the preview again: its confirmation never applies twice.
    with pytest.raises(PluginRefused, match="Preview again"):
        harness.service.set_permissions(
            "example-tag-tidy", wider, confirmation_id=preview["confirmation_id"], origin="desktop"
        )
    assert harness.service.get_plugin("example-tag-tidy")["grants"] == sorted(narrower)


def test_a_revoke_ends_every_earlier_grant_confirmation(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    narrower = ["library_metadata:tags", "propose_tags:title"]
    wider = [*narrower, "write_reports"]
    harness.service.set_permissions("example-tag-tidy", narrower, origin="desktop")
    # A grant previewed, then a revoke before it is confirmed: the preview no longer holds,
    # even once the grants are back to what the preview was shown with.
    preview = harness.service.preview_permissions("example-tag-tidy", wider, origin="desktop")
    harness.service.set_permissions("example-tag-tidy", ["library_metadata:tags"], origin="desktop")
    back = harness.service.preview_permissions("example-tag-tidy", narrower, origin="desktop")
    harness.service.set_permissions(
        "example-tag-tidy", narrower, confirmation_id=back["confirmation_id"], origin="desktop"
    )
    with pytest.raises(PluginRefused, match="changed since the preview"):
        harness.service.set_permissions(
            "example-tag-tidy", wider, confirmation_id=preview["confirmation_id"], origin="desktop"
        )
    fresh = harness.service.preview_permissions("example-tag-tidy", wider, origin="desktop")
    harness.service.set_permissions(
        "example-tag-tidy", wider, confirmation_id=fresh["confirmation_id"], origin="desktop"
    )
    assert "write_reports" in harness.service.get_plugin("example-tag-tidy")["grants"]


def test_a_confirmation_expires(harness: Harness, tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    times = [datetime(2026, 11, 27, 12, 0, tzinfo=UTC)]
    service = PluginService(
        harness.session_factory,
        settings=harness.settings_now,
        data_dir=tmp_path / "data",
        trust=harness.reviewer.authority(),
        clock=lambda: times[0],
    )
    path = _reviewed(harness)
    preview = service.preview_install(path, origin="desktop")
    times[0] += timedelta(minutes=11)
    with pytest.raises(PluginRefused, match="expired"):
        service.execute_install(path, confirmation_id=preview["confirmation_id"], origin="desktop")
    # Nothing was unpacked for the refused install.
    assert not (tmp_path / "data" / "plugins" / "installed" / "example-tag-tidy").exists()
    again = service.preview_install(path, origin="desktop")
    assert service.execute_install(path, confirmation_id=again["confirmation_id"], origin="desktop")


def test_an_update_refuses_grants_changed_since_its_preview(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    newer = _reviewed(harness, version="1.3.0")
    preview = harness.service.preview_update("example-tag-tidy", newer, origin="desktop")
    harness.service.set_permissions(
        "example-tag-tidy", ["library_metadata:tags", "propose_tags:title"], origin="desktop"
    )
    with pytest.raises(PluginRefused, match="Preview again"):
        harness.service.execute_update(
            "example-tag-tidy", newer, confirmation_id=preview["confirmation_id"], origin="desktop"
        )
    assert harness.service.get_plugin("example-tag-tidy")["version"] == "1.2.0"


def test_enable_refuses_a_plugin_changed_while_it_was_checked(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(harness, _reviewed(harness))
    harness.service.disable("example-tag-tidy", origin="desktop")
    recheck = harness.service._recheck

    def recheck_then_revoke(plugin: Any) -> Any:
        checked = recheck(plugin)
        harness.service.set_permissions(
            "example-tag-tidy", ["library_metadata:tags"], origin="desktop"
        )
        return checked

    monkeypatch.setattr(harness.service, "_recheck", recheck_then_revoke)
    with pytest.raises(PluginRefused, match="changed meanwhile"):
        harness.service.enable("example-tag-tidy", origin="desktop")
    plugin = harness.service.get_plugin("example-tag-tidy")
    assert plugin["state"] == "disabled" and plugin["grants"] == ["library_metadata:tags"]


def test_a_used_confirmation_never_changes_in_the_database(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    with harness.session_factory.begin() as session:
        row = session.execute(
            text("SELECT confirmation_id, used_at FROM plugin_confirmations")
        ).one()
        assert row.used_at is not None
    with pytest.raises(Exception, match="used once"), harness.session_factory.begin() as session:
        session.execute(text("UPDATE plugin_confirmations SET used_at = NULL"))


def test_enable_checks_the_signed_file_list_it_was_installed_with(harness: Harness) -> None:
    import hashlib

    _install(harness, _reviewed(harness))
    harness.service.disable("example-tag-tidy", origin="desktop")
    folder = harness.folder / "installed" / "example-tag-tidy" / "1.2.0"
    # A file added and listed in a rewritten FILES: every listed file still matches its line.
    extra = b"# added after the install\n"
    (folder / "src" / "added.py").write_bytes(extra)
    files = folder / "FILES"
    files.chmod(stat.S_IWRITE | stat.S_IREAD)
    lines = files.read_bytes().decode().splitlines()
    lines.append(f"{hashlib.sha256(extra).hexdigest()} {len(extra)} src/added.py")
    files.write_bytes(
        ("\n".join(sorted(lines, key=lambda line: line.split(" ", 2)[2])) + "\n").encode()
    )
    with pytest.raises(PluginRefused, match="not the signed list"):
        harness.service.enable("example-tag-tidy", origin="desktop")


def test_enable_refuses_an_installed_member_that_is_not_a_regular_file(harness: Harness) -> None:
    _install(harness, _reviewed(harness))
    harness.service.disable("example-tag-tidy", origin="desktop")
    readme = harness.folder / "installed" / "example-tag-tidy" / "1.2.0" / "README.md"
    readme.chmod(stat.S_IWRITE | stat.S_IREAD)
    readme.unlink()
    readme.mkdir()
    with pytest.raises(PluginRefused, match="not a regular file"):
        harness.service.enable("example-tag-tidy", origin="desktop")


@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer profiles are Windows'")
def test_removing_a_plugin_deletes_its_own_appcontainer_profile_only(
    harness: Harness, tmp_path: Path
) -> None:
    """The plugin's profile, made as its first start makes it, goes with it; another plugin's
    stays. Test-only profiles under a namespace of their own, deleted in teardown."""

    from beatneat.application import plugin_sandbox_windows as windows
    from beatneat.application.plugin_process import ProcessRuntime

    namespace = "MP3Cleaner.Test.PluginHost." + secrets.token_hex(4)
    launcher = windows.WindowsLauncher(tmp_path / "host", profile=namespace)
    mine = windows.plugin_profile(namespace, "example-tag-tidy")
    other = windows.plugin_profile(namespace, "another-plugin")
    try:
        for name in (mine, other):
            windows.ensure_profile(name).free()
        assert windows.profile_exists(mine) and windows.profile_exists(other)
        service = PluginService(
            harness.session_factory,
            settings=harness.settings_now,
            data_dir=tmp_path / "data",
            trust=harness.reviewer.authority(),
            runtime=ProcessRuntime(launcher=launcher),
        )
        path = _reviewed(harness)
        preview = service.preview_install(path, origin="desktop")
        service.execute_install(path, confirmation_id=preview["confirmation_id"], origin="desktop")
        removal = service.preview_remove("example-tag-tidy", origin="desktop")
        receipt = service.execute_remove(
            "example-tag-tidy", confirmation_id=removal["confirmation_id"], origin="desktop"
        )
        assert receipt["sandbox_profile_removed"] is True
        assert not windows.profile_exists(mine)
        assert windows.profile_exists(other)
        entry = service.journal(plugin_id="example-tag-tidy")["entries"][0]
        assert entry["event"] == "removed"
        assert entry["details"]["sandbox_profile_removed"] is True
    finally:
        launcher.close()
        for name in (mine, other):
            if windows.profile_exists(name):
                windows.delete_profile(name)
        assert not windows.profile_exists(mine) and not windows.profile_exists(other)


def _component_starting_at(pages: int) -> bytes:
    """``big-memory.wasm`` (one memory of 160 pages) with its memory starting at ``pages``."""

    data = (
        Path(__file__).resolve().parents[2] / "plugin_components" / "big-memory.wasm"
    ).read_bytes()
    original = bytes([5, 4, 1, 0, 0xA0, 0x01])
    assert data.count(original) == 1
    return data.replace(original, bytes([5, 4, 1, 0, 0x80 | (pages & 0x7F), pages >> 7]))


def test_the_install_preview_warns_when_memory_per_plugin_is_too_little(harness: Harness) -> None:
    harness.settings["plugin_memory_limit_mb"] = 256
    package = build_package(
        harness.packages,
        harness.author,
        files={"plugin.wasm": _component_starting_at(5000)},  # 312.5 MiB to start
    )
    harness.reviewer.entries.append(reviewed_entry(package))
    preview = harness.service.preview_install(package.path, origin="desktop")
    assert preview["memory"] == {
        "setting_mb": 256,
        "memories": 1,
        "start_mb": 313,
        "fits": False,
        "warning": preview["memory"]["warning"],
    }
    assert preview["memory"]["warning"] in preview["warnings"]
    assert "needs at least 313 MB of Memory per plugin" in preview["memory"]["warning"]
    harness.settings["plugin_memory_limit_mb"] = 512
    fits = harness.service.preview_install(package.path, origin="desktop")
    assert fits["memory"]["fits"] is True and fits["memory"]["warning"] is None
    assert not any("Memory per plugin" in line for line in fits["warnings"])
