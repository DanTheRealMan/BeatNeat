"""Settings > Plex and media servers > Other media servers: the Kodi rows, and Tools > Kodi
library (0.8.63)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QWidget,
)
from tests.ui.settings_layout_check import assert_placed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import kodi_settings
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, KodiLibraryTool
from beatneat.ui.kodi_settings import line_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.tool_catalog import TOOLS_BY_KEY, resolve_tool

FIELDS = (
    "media_server_kodi",
    "kodi_update_mode",
    "kodi_scan_old_folders",
    "kodi_carry_history",
    "kodi_rating_field",
    "kodi_clean",
    "kodi_refresh_covers",
)


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_the_kodi_rows_start_empty_named_and_placed(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    devices = window.findChild(QWidget, "kodiMediaServerDevices")
    address = window.findChild(QLineEdit, "kodiMediaServerUrl")
    user = window.findChild(QLineEdit, "kodiMediaServerUsername")
    assert devices is not None and address is not None and user is not None
    assert address.placeholderText() == "http://<device>:8080"
    assert user.placeholderText() == "Web-server user"
    # No device yet: the connection controls wait for Add device.
    assert not address.isEnabled()
    for name in (
        "kodiAddDevice",
        "kodiRemoveDevice",
        "kodiMediaServerCredentialStatusTestButton",
        "kodiMediaServerCheck",
        "kodiSavedCoverCheck",
        "kodiMediaServerSendWaiting",
        "kodiMediaServerStoreCredential",
        "kodiMediaServerRemoveCredential",
        "kodiMediaServerFolders",
    ):
        button = window.findChild(QPushButton, name)
        assert button is not None and button.accessibleName(), name
        assert button.minimumHeight() >= 24, name
    test = window.findChild(QPushButton, "kodiMediaServerCredentialStatusTestButton")
    assert test is not None and not test.isEnabled()  # once a password is stored
    for field in FIELDS:
        assert field in SETTING_DETAILS
        control = window.findChild(QWidget, SETTINGS_BY_FIELD[field].control)
        assert control is not None and control.accessibleName(), field
    defaults = {
        "kodiUpdateModeComboBox": "on_request",
        "kodiRatingFieldComboBox": "userrating",
        "kodiCleanComboBox": "on_request",
        "kodiCarryHistoryComboBox": "carry",
        "kodiRefreshCoversComboBox": True,
        "kodiScanOldFoldersComboBox": True,
    }
    for name, value in defaults.items():
        combo = window.findChild(QComboBox, name)
        assert combo is not None and combo.currentData() == value, name
    assert_placed(window, *FIELDS)


def test_two_kodi_devices_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    devices = group.kodi_devices
    devices.add_button.click()
    devices.name.setText("Living room")
    window.findChild(QCheckBox, "kodiMediaServerEnabled").setChecked(True)
    window.findChild(QLineEdit, "kodiMediaServerUrl").setText("http://192.168.1.30:8080")
    window.findChild(QLineEdit, "kodiMediaServerUsername").setText("mp3cleaner")
    devices.connection.add_mapping(r"M:\Music", "smb://nas/Music")
    devices.add_button.click()
    devices.name.setText("Bedroom")
    window.findChild(QLineEdit, "kodiMediaServerUrl").setText("http://192.168.1.31:8080")
    mode = window.findChild(QComboBox, "kodiUpdateModeComboBox")
    mode.setCurrentIndex(mode.findData("with_apply"))
    rating = window.findChild(QComboBox, "kodiRatingFieldComboBox")
    rating.setCurrentIndex(rating.findData("rating"))
    window.save_settings()
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    settings = reloaded.settings_form.settings_from_controls()
    assert [device.name for device in settings.media_server_kodi] == ["Living room", "Bedroom"]
    first = settings.media_server_kodi[0]
    assert first.enabled and first.username == "mp3cleaner"
    assert [mapping.server_root for mapping in first.mappings] == ["smb://nas/Music"]
    assert settings.media_server_kodi[1].url == "http://192.168.1.31:8080"
    assert settings.kodi_update_mode == "with_apply" and settings.kodi_rating_field == "rating"
    # Choosing the first device again shows its own values.
    reloaded_devices = reloaded.settings_controls.media_server_settings.kodi_devices
    reloaded_devices.selector.setCurrentIndex(0)
    assert reloaded_devices.name.text() == "Living room"
    assert reloaded.findChild(QLineEdit, "kodiMediaServerUrl").text() == "http://192.168.1.30:8080"


def test_each_kodi_device_keeps_its_own_playlist_folder(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64: Kodi: Playlist folder belongs to the chosen device, like its Folders."""

    window = _window(qtbot, tmp_path)
    devices = window.settings_controls.media_server_settings.kodi_devices
    folder = window.findChild(QLineEdit, "kodiPlaylistFolderEdit")
    browse = window.findChild(QPushButton, "kodiPlaylistFolderBrowse")
    assert folder is not None and browse is not None
    assert folder.accessibleName() == "Kodi: Playlist folder"
    assert "Blank: Kodi's playlist files are only reported." in folder.toolTip()
    assert folder.minimumHeight() >= 24 and browse.minimumHeight() >= 24
    assert browse.accessibleName() and not folder.isEnabled()
    living_room = tmp_path / "Living room playlists"
    bedroom = tmp_path / "Bedroom playlists"
    devices.add_button.click()
    devices.name.setText("Living room")
    folder.setText(str(living_room))
    devices.connection.add_mapping(r"M:\Music", "smb://nas/Music")
    devices.add_button.click()
    devices.name.setText("Bedroom")
    assert folder.text() == ""
    monkeypatch.setattr(
        kodi_settings.QFileDialog, "getExistingDirectory", lambda *_args, **_kwargs: str(bedroom)
    )
    browse.click()
    assert folder.text() == str(bedroom)
    window.save_settings()
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    settings = reloaded.settings_form.settings_from_controls()
    assert [device.playlist_folder for device in settings.media_server_kodi] == [
        str(living_room),
        str(bedroom),
    ]
    reloaded_devices = reloaded.settings_controls.media_server_settings.kodi_devices
    reloaded_devices.selector.setCurrentIndex(0)
    shown = reloaded.findChild(QLineEdit, "kodiPlaylistFolderEdit")
    assert shown is not None and shown.text() == str(living_room)


def test_removing_a_device_asks_first(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    devices = window.settings_controls.media_server_settings.kodi_devices
    devices.add_button.click()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    devices.remove_button.click()
    assert len(devices.value()) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    devices.remove_button.click()
    assert devices.value() == []


def test_the_test_result_offers_trust_for_kodi(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    now = datetime.now(UTC)
    result = {
        "status": "certificate_untrusted",
        "address": "https://192.168.1.30:8443",
        "message": "Kodi uses a certificate no authority vouches for.",
        "certificate": {
            "sha256": "ef" * 32,
            "fingerprint": ":".join(["EF"] * 32),
            "subject": "CN=kodi",
            "names": ["192.168.1.30"],
            "not_before": (now - timedelta(days=1)).isoformat(),
            "not_after": (now + timedelta(days=30)).isoformat(),
            "host_name_matches": True,
            "can_trust": True,
        },
    }

    def accept(dialog: QDialog) -> int:
        trust = dialog.findChild(QPushButton, "kodiTrustCertificateButton")
        assert trust is not None
        trust.click()
        return 1

    monkeypatch.setattr(kodi_settings._TestDialog, "exec", accept)
    group.kodi._finished("test", result)
    trusted = [item for item in group.jriver.certificates._values if item.server == "kodi"]
    assert len(trusted) == 1 and trusted[0].sha256 == "ef" * 32


def test_kodi_preview_lines_read_as_plain_words() -> None:
    assert line_text({"action": "scan", "file": r"M:\Music\B", "role": "new"}) == (
        r"M:\Music\B",
        "Folder",
        "",
        "Scan again",
    )
    _file, what, now, new = line_text(
        {
            "action": "carry",
            "file": "f",
            "now": None,
            "new": {"rating": 7, "plays": 37, "last_played": "2026-10-01 20:15:00"},
        }
    )
    assert what == "Rating, plays and last played"
    assert now == "New song, not scanned yet"
    assert new == "rating 7 (4 stars), 37 plays, last played 2026-10-01 20:15:00"
    shared = line_text(
        {"action": "report", "file": "f", "reason": "shared", "through": "Living room"}
    )
    assert shared[3] == "Sent through Living room, which shares this library."
    assert line_text({"action": "cover", "file": "f", "textures": [{}, {}]})[2] == "2 cached"
    words = " ".join(
        " ".join(line_text({"action": "report", "reason": key}))
        for key in ("unmapped", "removed", "old_song_stays", "no_history", "carry_off")
    )
    assert "kodi_" not in words and "userrating" not in words


class _Service:
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.runs: list[tuple[str, dict[str, Any]]] = []

    def check_kodi_album_covers(self, device: str, *, progress, is_cancelled) -> dict[str, Any]:
        return self.invoke("media_servers.kodi.album_covers.check", {"device": device})

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        return self.result

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        self.runs.append((operation, arguments))
        return {"run_id": "1" * 32}


def test_settings_checks_local_album_pictures_without_a_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    group = window.settings_controls.media_server_settings
    controls = group.kodi
    assert not controls.cover_check.isEnabled()
    group.kodi_devices.add_button.click()
    group.kodi_devices.name.setText("Den")
    assert controls.cover_check.isEnabled()
    service = _Service(
        {
            "items": [
                {"state": "new"},
                {"state": "unchanged"},
                {"state": "held", "reason": "Only JPEG album covers can be saved here."},
            ]
        }
    )
    monkeypatch.setattr(controls, "_ready", lambda: service)
    controls.cover_check.click()
    qtbot.waitUntil(lambda: "Kodi > Album covers" in controls.status.text())
    assert "JPEG" in controls.status.text()
    assert service.calls == [("media_servers.kodi.album_covers.check", {"device": "Den"})]
    assert not service.runs


def test_the_kodi_library_tool_previews_the_clean_and_submits_a_run() -> None:
    assert resolve_tool("kodi_library") == ("media_servers", {"task": "kodi_clean"})
    assert TOOLS_BY_KEY["media_servers"].opens == "run"
    tool = KodiLibraryTool()
    service = _Service(
        {
            "status": "ready",
            "device": "",
            "confirmation_id": "c" * 32,
            "count": 1,
            "lines": [
                {
                    "action": "remove",
                    "songid": 7,
                    "file": r"M:\Music\B\gone.mp3",
                    "history": {"rating": 6, "plays": 9, "last_played": ""},
                }
            ],
            "headline": "Kodi: Clean would remove 1 song whose files are gone.",
            "message": "Kodi: Clean would remove 1 song whose files are gone.",
        }
    )
    query = {"device": "Den"}
    audit = tool.audit(service, lambda *_args: None, lambda: False, query=query)
    assert service.calls == [("media_servers.kodi.clean.preview", {**query, "every_song": True})]
    (row,) = audit.rows
    assert row.starts_unchecked  # Clean has no Undo: nothing is ticked for the person
    # The end of the folder: it tells the rows apart. The pane has the whole path.
    assert row.cells == ("gone.mp3", r"Music\B", "9 plays · 3 stars")
    assert tool.why(row).path == r"M:\Music\B\gone.mp3"
    preview = tool.preview(service, audit.rows, query=query)
    assert preview.count == 1 and preview.spec is not None
    assert "can't put removed songs back" in preview.spec.reversibility
    applied = tool.apply(service, preview, lambda *_args: None)
    assert service.runs == [("media_servers.kodi.clean", {"confirmation_id": "c" * 32})]
    assert "Activity shows its progress" in applied.message


def test_a_refused_clean_says_why() -> None:
    tool = KodiLibraryTool()
    service = _Service(
        {
            "status": "refused",
            "reasons": ["Kodi can't reach smb://nas/Music."],
            "message": "Clean is refused: Kodi can't reach smb://nas/Music.",
        }
    )
    audit = tool.audit(service, lambda *_args: None, lambda: False, query={"device": "Den"})
    assert audit.rows == () and audit.headline == "Clean is refused"
    assert audit.read_note == "Kodi can't reach smb://nas/Music."


def _clean_service() -> _Service:
    return _Service(
        {
            "status": "ready",
            "device": "Den",
            "confirmation_id": "c" * 32,
            "count": 2,
            "more": 0,
            "lines": [
                {"songid": i, "file": f"gone-{i}.mp3", "history": {"rating": 6, "plays": i}}
                for i in (7, 8)
            ],
        }
    )


def test_clean_requires_consent_for_the_full_device_count(qtbot: Any) -> None:
    from beatneat.ui.tool_run import ToolRunPage

    service = _clean_service()
    specs: list[Any] = []

    def confirm(_parent: Any, spec: Any) -> bool:
        specs.append(spec)
        return len(specs) == 2

    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(KodiLibraryTool(("Den",)), last_audit=None)
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    assert not page.checked_rows() and not page.apply_button.isEnabled()
    page.set_checked(["7", "8"])
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    assert service.runs == [] and len(specs) == 1
    spec = specs[0]
    assert spec.kind == "remove" and spec.scope == "Den"
    assert "2 songs" in spec.title
    assert "ratings and plays" in spec.summary and "no Undo" in spec.reversibility
    assert spec.no_undo and spec.required_acknowledgement
    assert [item.track for item in spec.rows] == ["gone-7.mp3", "gone-8.mp3"]
    assert "7 plays" in spec.rows[0].before
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    assert len(specs) == 2 and specs[1] == spec
    assert service.runs == [("media_servers.kodi.clean", {"confirmation_id": "c" * 32})]


def test_clean_cannot_run_for_a_subset_or_an_older_check() -> None:
    service = _clean_service()
    tool = KodiLibraryTool()
    query = {"device": "Den"}
    rows = tool.audit(service, lambda *_a: None, lambda: False, query=query).rows
    fresh = tool.audit(service, lambda *_a: None, lambda: False, query=query).rows
    for subset in (
        rows[:1],
        rows[:1] * 2,
        (),
        (*rows, rows[0]),
        (rows[1], replace(rows[0], key="9")),
        (rows[1], replace(rows[0], selectable=False)),
        (rows[1], fresh[0]),
    ):
        assert not tool.preview(service, subset).count
    service.result["count"] = 3  # an answer that contradicts itself is no check
    with pytest.raises(ValueError, match="Check again"):
        tool.audit(service, lambda *_a: None, lambda: False, query=query)
    assert not service.runs


def test_refreshing_cached_kodi_covers_asks_first(qtbot: Any) -> None:
    from beatneat.ui.tool_run import ToolRunPage

    service = _Service(
        {
            "confirmation_id": "a" * 32,
            "lines": [{"device": "Den", "n": 1, "file": "cover.jpg", "textures": [1]}],
        }
    )
    asked: list[Any] = []
    page = ToolRunPage(lambda: service, confirm=lambda _, spec: not asked.append(spec))
    qtbot.addWidget(page)
    page.open_tool(KodiCachedPicturesTool(), last_audit=None)
    page.set_filter_values({"folder": "M:/Music/Clouds"})
    for button in (page.audit_button, page.apply_button):
        assert button.isEnabled()
        button.click()
        qtbot.waitUntil(lambda: not page.busy)
        if button is page.audit_button:  # a refresh has no Undo: the person ticks it
            assert not page.checked_rows()
            page.set_checked([row.key for row in page.rows])
    (spec,) = asked
    assert spec.no_undo and [row.track for row in spec.rows] == ["cover.jpg \u00b7 Den"]
    assert service.runs == [("media_servers.kodi.covers.refresh", {"confirmation_id": "a" * 32})]
