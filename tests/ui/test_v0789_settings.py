"""Desktop for 0.7.89: the two settings' rows (Settings > Integrations "Plex check: Various Artists
albums", Settings > Library "Duplicate copies: playlist target"), saved, reloaded, referenced
with their informationals and found by the Settings search; Library > Duplicate Albums >
Various Artists Splits… (audit, pilot preview, confirmed repair) and Library > Duplicates >
Repair Playlists… (preview listing every change, confirmed repair) over fake services.

The settings window's startup reads run in the background; every wait below is bounded and
generous so a busy machine (the full matrix beside production work) does not fail it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget

from beatneat.application.settings_profile import V0789_PROFILE_FIELDS
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool
from beatneat.ui.tool_adapters_plex import VA_PILOT_TRACKS, AlbumDuplicatesTool

_ROWS: dict[str, tuple[str, str, str, str]] = {
    "plex_various_artists_tag_authority": (
        "integrations",
        "plexVariousArtistsTagAuthorityComboBox",
        "Plex check: Various Artists albums",
        "allow_track_artist",
    ),
    "duplicate_copies_playlist_target": (
        "library",
        "duplicateCopiesPlaylistTargetComboBox",
        "Duplicate copies: playlist target",
        "lossy",
    ),
}
_WAIT_MS = 60_000


def _window(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, Any]:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window, session_factory


def _label(widget: Any) -> str | None:
    parent = widget.parentWidget()
    while parent is not None:
        layout = parent.layout()
        if isinstance(layout, QFormLayout):
            label = layout.labelForField(widget)
            return label.text() if isinstance(label, QLabel) else None
        parent = parent.parentWidget()
    return None


def test_the_settings_have_a_reference_and_details() -> None:
    assert set(_ROWS) == set(V0789_PROFILE_FIELDS)
    for field, (tab, object_name, label, _changed) in _ROWS.items():
        reference = SETTINGS_BY_FIELD[field]
        assert (reference.tab, reference.control, reference.label) == (tab, object_name, label)
        details = SETTING_DETAILS[field]
        assert details.decides and details.safety and len(details.example) >= 200
    assert SETTING_DETAILS["plex_various_artists_tag_authority"].option_values() == {
        "enforce",
        "allow_track_artist",
    }
    assert SETTING_DETAILS["duplicate_copies_playlist_target"].option_values() == {
        "lossless",
        "lossy",
        "same_class",
    }


def test_the_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window, session_factory = _window(qtbot, tmp_path)
    defaults = UserSettings()
    for field, (_tab, object_name, label, changed) in _ROWS.items():
        control = window.findChild(QComboBox, object_name)
        assert control is not None, object_name
        assert _label(control) == label and control.accessibleName()
        assert control.currentData() == getattr(defaults, field)
        recommended = [
            control.itemData(index)
            for index in range(control.count())
            if "Recommended" in control.itemText(index)
        ]
        assert recommended == [getattr(defaults, field)]
        control.setCurrentIndex(control.findData(changed))

    window.save_settings()
    with session_factory() as session:
        saved = UserSettingsRepository(session).load()
    for field, (_tab, _name, _label_text, changed) in _ROWS.items():
        assert getattr(saved, field) == changed, field
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert reloaded.settings_controls.plex_check_settings.values()[
        "plex_various_artists_tag_authority"
    ] == ("allow_track_artist")
    assert reloaded.settings_controls.duplicate_copies_settings.values()[
        "duplicate_copies_playlist_target"
    ] == ("lossy")


@pytest.mark.parametrize(
    ("query", "entry"),
    [
        (
            "split album",
            "Plex and media servers · Advanced  \N{RIGHTWARDS ARROW}  Plex check: Various "
            "Artists albums",
        ),
        (
            "retained copy",
            "Duplicates · Advanced  \N{RIGHTWARDS ARROW}  Duplicate copies: playlist target",
        ),
    ],
)
def test_the_settings_search_finds_them(qtbot: Any, tmp_path: Path, query: str, entry: str) -> None:
    window, _factory = _window(qtbot, tmp_path)
    search = window.findChild(QLineEdit, "settingsSearchEdit")
    results = window.findChild(QListWidget, "settingsSearchResults")
    assert search is not None and results is not None
    search.setText(query)
    assert entry in [results.item(index).text() for index in range(results.count())]


class _SplitService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def audit_plex_various_artists_splits(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("audit", options))
        return {
            "counts": {
                "split_tracks": 120,
                "split_albums": 90,
                "split_album_titles": 3,
                "split_folders": 7,
                "va_tagged_under_various_artists": 40,
            },
            "albums": [
                {
                    "title": "The Best Of Jukebox Rock",
                    "track_count": 30,
                    "plex_album_count": 29,
                    "plex_artist_count": 29,
                    "folder_count": 2,
                }
            ],
        }

    def preview_plex_various_artists_splits_repair(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("preview", options))
        return {
            "paths": ["M:\\Music\\a.mp3", "M:\\Music\\b.mp3"],
            "confirmation_id": "c" * 64,
            "folders": [{"album": "The Best Of Jukebox Rock", "track_count": 2, "folder": "M:\\x"}],
            "batch_count": 1,
            "pause_seconds": 30,
            "note": "The repair is the existing plex.sync.",
        }

    def execute_plex_various_artists_splits_repair(
        self, paths: list[Path], **options: Any
    ) -> dict[str, Any]:
        self.calls.append(("execute", {"paths": [str(path) for path in paths], **options}))
        return {
            "status": "completed",
            "run_id": "d" * 32,
            "counts": {"repaired": 2, "unverified": 0, "failed": 0},
        }


def test_various_artists_splits_audit_pilot_and_confirmed_repair(qtbot: Any) -> None:
    # 0.8.37 (part RD2): Duplicate albums' More menu on the five-step page: Show Various
    # Artists splits reads them; a pilot or all changes Plex after one confirmation.
    from tests.ui.tool_pages import idle, log, open_page, run_menu_action

    from beatneat.ui.action_icons import WRITE_ACTION_PROPERTY

    service = _SplitService()
    page, specs = open_page(qtbot, service, AlbumDuplicatesTool())
    pilot = next(a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_va_pilot")
    assert pilot.property(WRITE_ACTION_PROPERTY) is None

    run_menu_action(qtbot, page, "va_splits")
    idle(qtbot, page, lambda: "listed in Results" in page.message_label.text())
    assert "120 Various Artists album tracks" in page.message_label.text()
    assert "The Best Of Jukebox Rock: 30 tracks in 29 Plex albums" in log(page)

    run_menu_action(qtbot, page, "va_pilot")
    idle(qtbot, page, lambda: "under Various Artists in Plex" in page.message_label.text())
    assert [name for name, _options in service.calls] == ["audit", "preview", "execute"]
    assert service.calls[1][1]["limit"] == VA_PILOT_TRACKS
    assert service.calls[2][1]["confirmation_id"] == "c" * 64
    (spec,) = specs
    assert spec.title == "File 2 tracks under Various Artists" and spec.eyebrow == "Changes Plex"
    assert spec.kind == "change"
    # 0.8.61 (plain names): the log names the run plainly, not by its field name.
    assert "Activity journal for run " + "d" * 32 in log(page)


def test_a_cancelled_various_artists_choice_sends_nothing(qtbot: Any) -> None:
    from tests.ui.tool_pages import idle, open_page, run_menu_action

    service = _SplitService()
    page, _specs = open_page(qtbot, service, AlbumDuplicatesTool(), confirm=lambda _spec: False)
    run_menu_action(qtbot, page, "va_all")
    idle(qtbot, page, lambda: "Cancelled" in page.message_label.text())
    assert [name for name, _options in service.calls] == ["preview"]
    assert service.calls[0][1]["limit"] is None


class _PlaylistService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def preview_duplicate_removal_playlist_repair(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("preview", options))
        return {
            "confirmation_id": "e" * 64,
            "policy_label": "the best retained lossless copy (highest quality)",
            "counts": {
                "stale_entries": 2,
                "playlists": 1,
                "replace": 1,
                "remove_stale": 1,
                "target_not_in_plex": 0,
                "no_retained_copy": 0,
            },
            "items": [
                {
                    "playlist_title": "Party",
                    "position": 2,
                    "removed_path": "M:\\Music\\iPod\\Love Shack.mp3",
                    "target_path": "M:\\Music\\Main Library\\Love Shack.flac",
                    "action": "replace",
                },
                {
                    "playlist_title": "Party",
                    "position": 5,
                    "removed_path": "M:\\Music\\iPod\\Roam.mp3",
                    "target_path": "M:\\Music\\Main Library\\Roam.flac",
                    "action": "remove_stale",
                },
            ],
            "effects": "Never a second copy of an item.",
        }

    def execute_duplicate_removal_playlist_repair(self, **options: Any) -> dict[str, Any]:
        self.calls.append(("execute", options))
        return {
            "status": "completed",
            "counts": {"replaced": 1, "removed_stale": 1},
            "undo": {
                "available": True,
                "operation": "plex.playlists.duplicate_removals.repair.undo",
                "operation_id": "f" * 32,
            },
        }


def test_repair_playlists_lists_every_change_and_repairs_after_confirmation(qtbot: Any) -> None:
    # 0.8.37 (part RD2): the duplicate-copies tool's More > Repair playlists… on the page.
    from tests.ui.tool_pages import idle, log, open_page, run_menu_action

    from beatneat.ui.action_icons import WRITE_ACTION_PROPERTY

    service = _PlaylistService()
    page, specs = open_page(qtbot, service, DuplicateCopiesTool())
    action = next(
        a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_repair_playlists"
    )
    assert action.property(WRITE_ACTION_PROPERTY) is None

    run_menu_action(qtbot, page, "repair_playlists")
    idle(qtbot, page, lambda: "Pointed 1 playlist entry" in page.message_label.text())

    assert [name for name, _options in service.calls] == ["preview", "execute"]
    assert service.calls[1][1]["confirmation_id"] == "e" * 64
    (spec,) = specs
    assert spec.title == "Repair 2 playlist entries" and spec.eyebrow == "Changes Plex"
    assert spec.kind == "change"
    assert [row.track for row in spec.rows] == ["Party", "Party"]
    assert spec.rows[0].before == "Love Shack.mp3" and spec.rows[0].after == "Love Shack.flac"
    text = log(page)
    assert (
        "Party #2: M:\\Music\\iPod\\Love Shack.mp3 → M:\\Music\\Main Library\\Love Shack.flac"
        in text
    )
    assert "Party #5" in text
    assert "operation " + "f" * 32 in text
    assert "Playlist repair completed" in text


def test_a_declined_playlist_repair_changes_nothing(qtbot: Any) -> None:
    from tests.ui.tool_pages import idle, open_page, run_menu_action

    service = _PlaylistService()
    page, _specs = open_page(qtbot, service, DuplicateCopiesTool(), confirm=lambda _spec: False)
    run_menu_action(qtbot, page, "repair_playlists")
    idle(qtbot, page, lambda: "Cancelled" in page.message_label.text())
    assert [name for name, _options in service.calls] == ["preview"]
