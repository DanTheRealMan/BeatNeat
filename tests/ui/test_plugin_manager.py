"""Settings > Plugins > Installed plugins on the desktop (0.8.62, phase 5): install, update,
grant, revoke, enable, disable and remove, each off the GUI thread with its preview and
confirmation, and Remove plugin sandbox.

Synthetic packages, test-time keys and a temporary database; the plugin sandbox is a synthetic
runtime folder (the profile prefix is the tests' guarded namespace, ``tests/conftest.py``).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QMessageBox
from tests.plugin_fixtures import Reviewer, build_package, manifest_text, reviewed_entry

from beatneat.application.plugin_service import PluginService
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.plugin_repository import PluginRepository
from beatneat.domain.plugin_manifest import grants_from_document
from beatneat.ui.plugin_manager import (
    READ_ONLY,
    InstalledPluginsPanel,
    PluginPreviewDialog,
    PluginSandboxRow,
    PreviewConfirmDialog,
)

HOST = "catalogue.example.test"
PERMISSIONS = f'library_metadata = "tags"\nnetwork = ["{HOST}"]\npropose_tags = ["date"]\n'
CONTRIBUTIONS = (
    '[[contributions]]\nkind = "source"\nkey = "catalogue"\nname = "Catalogue"\n'
    'entry = "catalogue"\nproposes = ["date"]\n'
)
REVIEWED = {
    "library_metadata": "tags",
    "network": [HOST],
    "propose_tags": ["date"],
    "write_reports": False,
}


@dataclass
class Desk:
    session_factory: SessionFactory
    reviewer: Reviewer
    author: Ed25519PrivateKey
    packages: Path
    data: Path

    def service(self) -> PluginService:
        return PluginService(
            self.session_factory,
            settings=lambda: UserSettings(plugins_allowed="reviewed"),
            data_dir=self.data,
            trust=self.reviewer.authority(),
        )

    def package(self, version: str = "1.2.0") -> Path:
        built = build_package(
            self.packages,
            self.author,
            manifest=manifest_text(
                version=version, permissions=PERMISSIONS, contributions=CONTRIBUTIONS
            ),
        )
        self.reviewer.entries.append(reviewed_entry(built, version=version, permissions=REVIEWED))
        return built.path

    def plugin(self) -> Any:
        with self.session_factory() as session:
            return PluginRepository(session).get("example-tag-tidy")

    def grants(self) -> tuple[str, ...]:
        return tuple(grants_from_document(self.plugin().grants).grant_keys())


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    packages = tmp_path / "packages"
    packages.mkdir()
    try:
        yield Desk(
            create_session_factory(engine),
            Reviewer(),
            Ed25519PrivateKey.generate(),
            packages,
            tmp_path / "data",
        )
    finally:
        engine.dispose()


def _panel(qtbot: Any, desk: Desk, blocked: str = "") -> InstalledPluginsPanel:
    panel = InstalledPluginsPanel(desk.service, lambda: blocked)
    qtbot.addWidget(panel.widget)
    panel.widget.show()
    qtbot.waitUntil(lambda: not panel.busy and bool(panel.status.text()))
    return panel


def _previewed(qtbot: Any, dialog: PluginPreviewDialog) -> dict[str, Any]:
    qtbot.waitUntil(lambda: dialog.preview is not None and not dialog.busy, timeout=10_000)
    assert dialog.preview is not None
    return dialog.preview


def _confirmed(qtbot: Any, panel: InstalledPluginsPanel, dialog: Any) -> dict[str, Any]:
    dialog.confirm()
    qtbot.waitUntil(lambda: dialog.result_document is not None, timeout=10_000)
    qtbot.waitUntil(lambda: not panel.busy and bool(panel.plugins or panel.status.text()))
    return dialog.result_document


def test_install_previews_every_permission_with_the_network_unticked_then_confirms_it(
    qtbot: Any, desk: Desk
) -> None:
    panel = _panel(qtbot, desk)
    assert "No plugin is installed" in panel.status.text()
    dialog = panel.install(desk.package())
    assert isinstance(dialog, PluginPreviewDialog)
    qtbot.addWidget(dialog)
    preview = _previewed(qtbot, dialog)
    assert "Example Tag Tidy" in dialog.heading.text() and "1.2.0" in dialog.heading.text()
    assert "reviewed list" in dialog.details.text()
    network = dialog.boxes[f"network:{HOST}"]
    assert network.isChecked() is False  # network hosts start unticked
    assert dialog.boxes["propose_tags:date"].isChecked() is True
    assert f"network:{HOST}" not in preview["grants"]
    first = preview["confirmation_id"]
    # A tick previews again: the confirmation is the new preview's.
    dialog.boxes[f"network:{HOST}"].setChecked(True)
    qtbot.waitUntil(
        lambda: dialog.preview is not None and f"network:{HOST}" in dialog.preview["grants"],
        timeout=10_000,
    )
    assert dialog.preview["confirmation_id"] != first
    result = _confirmed(qtbot, panel, dialog)
    assert result["installed"] is True
    qtbot.waitUntil(lambda: len(panel.plugins) == 1)
    assert panel.table.item(0, 0).text() == "Example Tag Tidy"
    assert panel.table.item(0, 1).text() == "1.2.0"
    assert "Network" in panel.table.item(0, 3).text()
    assert f"network:{HOST}" in desk.grants()


def test_a_revoke_needs_no_confirmation_and_a_grant_needs_a_fresh_preview(
    qtbot: Any, desk: Desk
) -> None:
    panel = _panel(qtbot, desk)
    dialog = panel.install(desk.package())
    assert isinstance(dialog, PluginPreviewDialog)
    qtbot.addWidget(dialog)
    _previewed(qtbot, dialog)
    _confirmed(qtbot, panel, dialog)
    qtbot.waitUntil(lambda: len(panel.plugins) == 1)
    panel.select("example-tag-tidy")
    revoke = panel.permissions()
    assert isinstance(revoke, PluginPreviewDialog)
    qtbot.addWidget(revoke)
    _previewed(qtbot, revoke)
    assert not revoke.action.isEnabled()  # nothing changed yet
    revoke.boxes["propose_tags:date"].setChecked(False)
    qtbot.waitUntil(lambda: revoke.preview is not None and revoke.action.isEnabled())
    assert revoke.preview["needs_confirmation"] is False
    assert revoke.action.text() == "Revoke"
    assert "needs no confirmation" in revoke.status.text()
    revision = desk.plugin().revision
    _confirmed(qtbot, panel, revoke)
    assert "propose_tags:date" not in desk.grants()
    assert desk.plugin().revision > revision
    events = [entry["event"] for entry in desk.service().journal()["entries"]]
    assert "revoked" in events
    # Granting it again is a preview and its confirmation.
    qtbot.waitUntil(lambda: not panel.busy)
    panel.select("example-tag-tidy")
    grant = panel.permissions()
    assert isinstance(grant, PluginPreviewDialog)
    qtbot.addWidget(grant)
    _previewed(qtbot, grant)
    grant.boxes["propose_tags:date"].setChecked(True)
    qtbot.waitUntil(lambda: grant.preview is not None and grant.action.isEnabled())
    assert grant.preview["needs_confirmation"] is True and grant.action.text() == "Grant"
    _confirmed(qtbot, panel, grant)
    assert "propose_tags:date" in desk.grants()


def test_disable_enable_update_and_remove_from_the_desktop(qtbot: Any, desk: Desk) -> None:
    panel = _panel(qtbot, desk)
    dialog = panel.install(desk.package())
    assert isinstance(dialog, PluginPreviewDialog)
    qtbot.addWidget(dialog)
    _previewed(qtbot, dialog)
    _confirmed(qtbot, panel, dialog)
    qtbot.waitUntil(lambda: len(panel.plugins) == 1)
    panel.select("example-tag-tidy")
    assert panel.buttons["disable"].isEnabled() and not panel.buttons["enable"].isEnabled()
    panel.disable()
    qtbot.waitUntil(lambda: desk.plugin().state == "disabled" and not panel.busy)
    qtbot.waitUntil(lambda: panel.table.item(0, 2).text() == "Disabled")
    panel.select("example-tag-tidy")
    panel.enable()
    qtbot.waitUntil(lambda: desk.plugin().state == "enabled" and not panel.busy)
    # Update: the newer version's preview names both versions.
    qtbot.waitUntil(lambda: panel.table.item(0, 2).text() == "Enabled")
    panel.select("example-tag-tidy")
    update = panel.update(desk.package("1.3.0"))
    assert isinstance(update, PluginPreviewDialog)
    qtbot.addWidget(update)
    _previewed(qtbot, update)
    assert "1.3.0" in update.heading.text() and "now 1.2.0" in update.heading.text()
    _confirmed(qtbot, panel, update)
    assert desk.plugin().version == "1.3.0"
    qtbot.waitUntil(lambda: panel.table.item(0, 1).text() == "1.3.0")
    panel.select("example-tag-tidy")
    removal = panel.remove()
    assert isinstance(removal, PreviewConfirmDialog)
    qtbot.addWidget(removal)
    qtbot.waitUntil(lambda: removal.preview is not None, timeout=10_000)
    assert "nothing is deleted" in removal.text.text()
    _confirmed(qtbot, panel, removal)
    assert desk.plugin().state == "removed"
    qtbot.waitUntil(lambda: panel.table.item(0, 2).text() == "Removed")
    panel.select("example-tag-tidy")
    assert not panel.buttons["remove"].isEnabled()
    assert "package is in" in panel.status.text()


def test_a_read_only_window_changes_nothing_and_says_why(qtbot: Any, desk: Desk) -> None:
    panel = _panel(qtbot, desk, blocked=READ_ONLY)
    assert panel.install(desk.package()) is None
    assert panel.status.text() == READ_ONLY
    assert desk.plugin() is None


def _runtime(data: Path) -> Path:
    folder = data / "plugins" / "host"
    (folder / "runtime-0123456789abcdef").mkdir(parents=True)
    (folder / "runtime-0123456789abcdef" / "python.exe").write_bytes(b"synthetic")
    return folder


def test_remove_plugin_sandbox_lists_it_asks_then_says_what_it_removed(
    qtbot: Any, desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    asked: list[str] = []
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, title, text, *rest: told.append(text)
    )

    def question(parent: Any, title: str, text: str, *rest: Any) -> Any:
        asked.append(text)
        return answers.pop(0)

    monkeypatch.setattr(QMessageBox, "question", question)
    row = PluginSandboxRow(desk.service)
    qtbot.addWidget(row.actions)
    row.start()
    qtbot.waitUntil(lambda: bool(told) and not row.busy)
    assert "no plugin has started" in told[-1] and not asked
    folder = _runtime(desk.data)
    row.start()  # cancelled
    qtbot.waitUntil(lambda: bool(asked) and not row.busy)
    assert str(folder) in asked[-1] and folder.is_dir()
    row.start()  # confirmed
    qtbot.waitUntil(lambda: len(asked) == 2 and not row.busy and len(told) == 2)
    assert told[-1].startswith("Removed the runtime folder") and not folder.exists()
    blocked = PluginSandboxRow(desk.service, lambda: READ_ONLY)
    qtbot.addWidget(blocked.actions)
    blocked.start()
    assert told[-1] == READ_ONLY
