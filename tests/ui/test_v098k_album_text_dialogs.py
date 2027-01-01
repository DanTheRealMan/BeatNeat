"""0.9.8 (part K): Paste a track list and Copy album details in Library.

The dialogs read and pair the list without a service call, preview exactly what they show,
confirm every old and new value once and write on the service that made the preview. The
Library's Tags and names group and the right-click menu open them. Synthetic names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.ui.test_t1090_library import library as library
from tests.ui.test_v08xr_track_menus import _open

from beatneat.domain.track_list import TrackListSong
from beatneat.ui import review_messages as words
from beatneat.ui.album_text_dialogs import (
    AlbumDetailsDialog,
    DetailsSong,
    TrackListDialog,
    partly_written,
    tag_rows,
)
from beatneat.ui.track_context_menu import menu_action

FOLDER = "/music/Pier Tapes"


class _Service:
    def __init__(self, *responses: dict[str, Any]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._responses = list(responses)

    def derived_writes_allowed(self) -> bool:
        return True

    def invoke(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, args))
        return self._responses.pop(0)


def _songs() -> list[TrackListSong]:
    return [
        TrackListSong(1, f"{FOLDER}/gd01t01.mp3", duration_seconds=181.0),
        TrackListSong(2, f"{FOLDER}/gd01t02.mp3", duration_seconds=300.0),
        TrackListSong(3, f"{FOLDER}/gd01t03.mp3"),
    ]


def test_the_list_is_paired_as_typed_and_previewed_as_shown(qtbot) -> None:
    preview = {
        "status": "ready",
        "confirmation_id": "c" * 64,
        "items": [
            {
                "inventory_id": 1,
                "path": f"{FOLDER}/gd01t01.mp3",
                "changes": [{"field": "title", "before": ["Unknown"], "after": ["Harbor"]}],
            }
        ],
        "refusals": [],
    }
    service = _Service(preview, {"status": "written", "written": 1, "operation_id": "a" * 32})
    specs = []

    def confirm(_dialog, spec):
        specs.append(spec)
        return True

    dialog = TrackListDialog(_songs(), lambda: service, confirm=confirm)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.preview_button.isEnabled()
    dialog.text.setPlainText("1. Early Light 3:00\n2. Night Drive 4:00\n3. Harbor")
    dialog._read_text()
    assert [combo.currentData() for combo in dialog.lines] == [1, 2, 3]
    assert dialog.table.item(0, 2).text() == words.PASTE_LIST_BY_FILE()
    assert dialog.table.item(0, 3).text() == words.PASTE_LIST_LENGTHS(file="3:01", listed="3:00")
    assert dialog.table.item(1, 3).text() == words.PASTE_LIST_DIFFERS(file="5:00", listed="4:00")
    assert dialog.counts.text() == words.PASTE_LIST_COUNTS(lines=3, paired=3, songs=3)

    # The person moves the first song to the third line; the third song takes the line left.
    dialog.lines[0].setCurrentIndex(3)
    assert [combo.currentData() for combo in dialog.lines] == [3, 2, 1]
    assert dialog.table.item(2, 2).text() == words.PASTE_LIST_BY_ORDER()
    dialog.lines[2].setCurrentIndex(0)
    assert [combo.currentData() for combo in dialog.lines] == [3, 2, None]
    dialog.album_edits["album"].setText(" Live at the Pier ")
    dialog.fields["artist"].setChecked(False)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: len(service.calls) == 2)
    operation, request = service.calls[0]
    assert operation == "library.tags.track_list.preview"
    assert request["matches"] == [
        {"inventory_id": 1, "line": 3},
        {"inventory_id": 2, "line": 2},
        {"inventory_id": 3, "line": None},
    ]
    assert request["fields"] == ["title", "track_number", "track_total", "disc_number"]
    assert request["album_fields"] == {"album": "Live at the Pier"}
    assert request["entries"][0] == {"title": "Early Light", "number": 1, "length_seconds": 180}
    (spec,) = specs
    assert spec.title == words.PASTE_LIST_CONFIRM(n=1)
    assert (spec.rows[0].before, spec.rows[0].after) == ("Unknown", "Harbor")
    assert service.calls[1] == ("library.tags.apply", {"confirmation_id": "c" * 64})
    qtbot.waitUntil(lambda: dialog.status.text() == words.PASTE_LIST_WRITTEN())


def test_a_refused_or_unchanged_preview_writes_nothing(qtbot) -> None:
    refused = {
        "status": "refused",
        "items": [],
        "refusals": [{"path": f"{FOLDER}/gd01t01.mp3", "reason": "Title is kept."}],
    }
    service = _Service(refused, {"status": "no_changes", "items": [], "refusals": []})
    specs = []
    dialog = TrackListDialog(_songs()[:1], lambda: service, confirm=lambda _d, s: specs.append(s))
    qtbot.addWidget(dialog)
    dialog.text.setPlainText("Harbor")
    dialog._read_text()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.status.text() == "gd01t01.mp3: Title is kept.")
    qtbot.waitUntil(dialog.preview_button.isEnabled)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.status.text() == words.PASTE_LIST_NOTHING())
    assert (
        specs == []
        and [call[0] for call in service.calls] == ["library.tags.track_list.preview"] * 2
    )


def _details() -> list[DetailsSong]:
    return [
        DetailsSong(1, f"{FOLDER}/gd01t01.mp3", title="Unknown"),
        DetailsSong(
            7,
            "/music/Harbor Lights/01 Opening.mp3",
            title="Opening",
            values={"album": "Harbor Lights", "genre": "Live Performance"},
            has_cover=True,
        ),
        DetailsSong(2, f"{FOLDER}/gd01t02.mp3", title="Unknown"),
    ]


def test_copy_details_wraps_full_values_and_clears_them_on_source_change(qtbot) -> None:
    from dataclasses import replace

    songs = _details()
    title = "Long album title " * 10 + "<edition>"
    songs[1] = replace(songs[1], values={"album": title})
    dialog = AlbumDetailsDialog(songs, lambda: None)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.minimumSizeHint().width() <= 640
    label = dialog.values["album"]
    assert label.text() == title and label.wordWrap() and label.indent() > 0
    assert dialog.fields["album"].accessibleDescription() == title
    dialog.source.setCurrentIndex(0)
    assert label.isHidden() and not label.text()


def test_copy_album_details_shows_the_values_and_both_undos(qtbot) -> None:
    preview = {
        "status": "ready",
        "confirmation_id": "d" * 64,
        "items": [
            {
                "inventory_id": 2,
                "path": f"{FOLDER}/gd01t02.mp3",
                "changes": [{"field": "album", "before": [], "after": ["Harbor Lights"]}],
            }
        ],
        "refusals": [],
        "skipped_fields": [{"field": "publisher", "reason": "empty"}],
        "cover": {
            "items": [
                {
                    "inventory_id": 2,
                    "path": f"{FOLDER}/gd01t02.mp3",
                    "before": {"width": 300, "height": 300},
                    "after": {"width": 400, "height": 400},
                }
            ],
            "refusals": [],
        },
    }
    written = {
        "status": "partly_written",
        "tags": {"written": 1},
        "cover": {"written": 0, "planned": 1, "reason": "The file is open elsewhere."},
    }
    service = _Service(preview, written)
    specs = []

    def confirm(_dialog, spec):
        specs.append(spec)
        return True

    dialog = AlbumDetailsDialog(_details(), lambda: service, confirm=confirm)
    qtbot.addWidget(dialog)
    assert dialog.source.currentIndex() == 1
    assert dialog.fields["album"].text() == words.FIELD_ALBUM()
    assert dialog.values["album"].text() == "Harbor Lights"
    assert not dialog.fields["disc_number"].isChecked()
    assert dialog.targets.text() == words.COPY_DETAILS_TARGETS(n=2)
    for field in ("date", "disc_total", "track_total", "album_artist"):
        dialog.fields[field].setChecked(False)
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: len(service.calls) == 2)
    assert service.calls[0] == (
        "library.tags.album_details.preview",
        {
            "source": {"inventory_id": 7, "path": "/music/Harbor Lights/01 Opening.mp3"},
            "tracks": [
                {"inventory_id": 1, "path": f"{FOLDER}/gd01t01.mp3"},
                {"inventory_id": 2, "path": f"{FOLDER}/gd01t02.mp3"},
            ],
            "fields": ["album", "genre", "publisher", "cover"],
        },
    )
    (spec,) = specs
    assert spec.title == words.COPY_DETAILS_CONFIRM(n=1)
    cover = spec.rows[-1]
    assert cover.field == words.COPY_DETAILS_COVER()
    assert cover.before == words.FOLDER_ART_SIZE(width=300, height=300)
    assert cover.after == words.FOLDER_ART_SIZE(width=400, height=400)
    assert words.COPY_DETAILS_SKIPPED(fields=words.COPY_DETAILS_LABEL()) in spec.summary
    assert service.calls[1] == ("library.tags.album_details.execute", {"confirmation_id": "d" * 64})
    qtbot.waitUntil(
        lambda: (
            dialog.status.text()
            == words.COPY_DETAILS_PARTLY(
                tags=1, covers=0, planned=1, reason="The file is open elsewhere."
            )
        )
    )


def test_library_offers_both_beside_fill_release_details(library, monkeypatch) -> None:
    monkeypatch.setattr(library.writer_lease_controller, "probe_tool_server", lambda: None)
    page = library.library_workspace
    group = page.selection_actions
    assert page.track_list_button.text() == words.LIBRARY_PASTE_LIST()
    assert page.album_details_button.text() == words.LIBRARY_COPY_DETAILS()
    assert group is not None
    library.library_actions_controller.update_library_actions()
    assert page.track_list_button.isEnabled()
    assert not page.album_details_button.isEnabled()  # one song selected: nothing to copy to
    menu, _spec = _open(library, "library")
    try:
        assert menu_action(menu, "paste_track_list") is not None
        assert menu_action(menu, "copy_album_details") is not None
    finally:
        menu.close()
    opened: list[str] = []
    monkeypatch.setattr(TrackListDialog, "exec", lambda dialog: opened.append(dialog.objectName()))
    library._user_settings = library._user_settings.model_copy(update={"tag_editor_enabled": True})
    page.track_list_button.click()
    assert opened == ["trackListDialog"]


def test_disc_folders_show_the_folder_and_the_line_shows_disc_and_artist(qtbot) -> None:
    songs = [
        TrackListSong(1, "/music/Pier Tapes/CD1/01.mp3"),
        TrackListSong(2, "/music/Pier Tapes/CD2/01.mp3"),
    ]
    dialog = TrackListDialog(songs, lambda: _Service())
    qtbot.addWidget(dialog)
    shown = [str(Path("CD1") / "01.mp3"), str(Path("CD2") / "01.mp3")]
    assert [dialog.table.item(row, 0).text() for row in range(2)] == shown
    dialog.text.setPlainText("1-01 River Band - Alpha\n2-01 Juniper Vale - Gamma")
    dialog._read_text()
    assert [combo.currentData() for combo in dialog.lines] == [1, 2]
    assert dialog.lines[1].currentText() == "2-01. Juniper Vale \u2013 Gamma"
    rows = tag_rows(
        {
            "items": [
                {
                    "path": song.path,
                    "changes": [{"field": "title", "before": [], "after": ["Alpha"]}],
                }
                for song in songs
            ]
        }
    )
    assert [row.track for row in rows] == shown


def test_preview_reads_an_edit_first_and_the_newest_choice_of_a_line_wins(qtbot) -> None:
    service = _Service({"status": "no_changes", "items": [], "refusals": []})
    dialog = TrackListDialog(_songs(), lambda: service)
    qtbot.addWidget(dialog)
    dialog.text.setPlainText("1. Early Light\n2. Night Drive\n3. Harbor")
    dialog._read_text()
    dialog.lines[0].setCurrentIndex(3)  # first song: line 3
    dialog.lines[1].setCurrentIndex(3)  # second song takes line 3 too: the newest choice wins
    assert dialog.lines[1].currentData() == 3 and dialog.lines[0].currentData() != 3
    # An edit the parse timer has not read yet is read before the preview.
    dialog.text.setPlainText("1. Early Light\n2. Night Drive\n3. Harbor Lights")
    assert dialog._timer.isActive()
    dialog.preview_button.click()
    qtbot.waitUntil(lambda: len(service.calls) == 1)
    assert service.calls[0][1]["entries"][2]["title"] == "Harbor Lights"


def test_a_partly_written_copy_says_what_was_written() -> None:
    cover = {"written": 1, "planned": 2, "reason": "Locked."}
    assert partly_written({"tags": {"written": 2}, "cover": cover}) == words.COPY_DETAILS_PARTLY(
        tags=2, covers=1, planned=2, reason="Locked."
    )
    assert partly_written({"tags": None, "cover": cover}) == words.COPY_DETAILS_COVER_PARTLY(
        covers=1, planned=2, reason="Locked."
    )


def test_a_later_disc_left_without_a_line_says_why(qtbot) -> None:
    songs = [
        TrackListSong(41, "/music/Pier Tapes/CD2/01.mp3", track_number=1),
        TrackListSong(42, "/music/Pier Tapes/CD2/02.mp3", track_number=2),
    ]
    dialog = TrackListDialog(songs, lambda: _Service())
    qtbot.addWidget(dialog)
    dialog.text.setPlainText("1. Alpha\n2. Beta\n3. Gamma\n4. Delta")
    dialog._read_text()
    assert [combo.currentData() for combo in dialog.lines] == [None, None]
    reason = dialog.table.item(0, 2)
    assert reason.text() == words.PASTE_LIST_NOT_BY_DISC()
    assert reason.toolTip() == words.PASTE_LIST_NOT_BY_DISC_TIP(disc=2)
    # Choosing the line replaces the reason with the choice.
    dialog.lines[0].setCurrentIndex(3)
    assert dialog.table.item(0, 2).text() == words.PASTE_LIST_BY_CHOICE()
    assert dialog.table.item(0, 2).toolTip() == ""
