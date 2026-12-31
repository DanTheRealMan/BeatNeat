"""0.8.65: the Apply Changes window, summary first.

The title and its "Changes files" chip on one line with no empty band above them; the write
band with how many files change and how long writing should take (from the pace of past
applies, or nothing); problems first; the two ranked charts; Most changes with its Albums and
Artists toggle; Needs care; "Show every change" with the list in pages of 50, its search and
its kind filters; one file shows its changes directly; the footer's Ctrl+Enter, Cancel and the
one amber button. 1, 48 and 2,000 files on a 1366 x 768 screen. All names are invented.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.ui import write_confirmation
from beatneat.ui.apply_summary import (
    PACE_MINIMUM,
    build_summary,
    duration_words,
    estimate_text,
    pace_from_events,
    write_pace_seconds,
)
from beatneat.ui.apply_summary_view import CHART_FOLD_FILES, PAGE_SIZE
from beatneat.ui.write_confirmation import (
    SAMPLE_CONFIRMATION,
    ChangeRow,
    CoverChoice,
    CoverPicture,
    CoverSection,
    StructuredWriteDialog,
    WriteConfirmationSpec,
    change_count_title,
    spec_from_legacy,
)
from beatneat.ui.write_dialog import WriteDialogSpec

SCREEN = QRect(0, 0, 1366, 728)  # 1366 x 768 less the taskbar
_ALBUMS = tuple(
    (f"Album {chr(65 + index % 26)}{index // 26 or ''}", f"Artist {index % 37}")
    for index in range(190)
)
_LONG_AFTER = "D:\\Music\\Compilations\\An Invented Compilation With A Long Name (Deluxe)\\04.mp3"


def _spec(
    files: int, *, problems: tuple[str, ...] = (), kind: str = "write"
) -> WriteConfirmationSpec:
    rows: list[ChangeRow] = []
    albums = _ALBUMS[: max(1, min(len(_ALBUMS), files // 10 or 1))]
    for index in range(files):
        album, artist = albums[index % len(albums)]
        group = {
            "file": f"D:\\Music\\{artist}\\{album}\\{index:04d}.mp3",
            "album": album,
            "artist": artist,
        }
        track = f"{album} · Song {index}"
        rows.append(ChangeRow(track, "Album artist", None, artist, kind="tags", **group))
        rows.append(ChangeRow(track, "Genre", "Other", "Indie Pop", kind="genres", **group))
        if index % 3 == 0:
            rows.append(
                ChangeRow(
                    track,
                    "File name",
                    f"song{index}.mp3",
                    f"{index:02d} - Song.mp3",
                    kind="names",
                    **group,
                )
            )
        if index % 6 == 0:
            rows.append(
                ChangeRow(
                    track, "Location", "D:\\Music\\Downloads", _LONG_AFTER, kind="names", **group
                )
            )
            rows.append(
                ChangeRow(
                    track,
                    f"Playlist Road trip.m3u8, line {index}",
                    "a.mp3",
                    "b.mp3",
                    kind="playlists",
                    **group,
                )
            )
        if index % 8 == 0:
            rows.append(
                ChangeRow(track, "Cover", "Current cover", "Selected cover", kind="covers", **group)
            )
    title = change_count_title(files)
    return WriteConfirmationSpec(
        title=title,
        summary=(
            f"Tags change in {files:,} files. Each file is backed up and verified first, and "
            "Activity can undo the whole batch."
        ),
        rows=tuple(rows),
        steps=("Check each file.", "Back up each file.", "Write and verify."),
        problems=problems,
        unchanged=("the audio", "settings"),
        confirm_label=title,
        kind=kind,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(write_confirmation, "screen_geometry", lambda _dialog, _parent: SCREEN)


def _open(qtbot: Any, spec: WriteConfirmationSpec) -> StructuredWriteDialog:
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    # 0.9.9: a confirmation without rows has nothing to count.
    if dialog.panel.mode != "covers" and spec.rows:
        qtbot.waitUntil(lambda: dialog.panel.summary is not None, timeout=10_000)
    QApplication.processEvents()
    return dialog


def _top_in(widget: QWidget, dialog: QWidget) -> int:
    return widget.mapTo(dialog, widget.rect().topLeft()).y()


def test_a_confirmation_uses_the_available_width_before_wrapping_its_title(qtbot: Any) -> None:
    dialog = _open(qtbot, replace(_spec(1), title="Apply 1 approved change"))
    title = dialog.panel.title_label
    assert title.width() >= title.fontMetrics().horizontalAdvance(title.text())
    assert title.geometry().right() < dialog.panel.chip.geometry().left()
    dialog.resize(680, 710)
    QApplication.processEvents()
    assert title.wordWrap()
    assert title.geometry().right() < dialog.panel.chip.geometry().left()


@pytest.mark.parametrize("files", [1, 48, 2000])
def test_the_three_sizes_fit_a_1366_by_768_screen(qtbot: Any, files: int) -> None:
    started = time.perf_counter()
    dialog = StructuredWriteDialog(_spec(files))
    opened = time.perf_counter() - started
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    panel = dialog.panel
    if files == 2000:
        # The summary is counted off the window's thread: the window opened before it.
        assert panel._runner is not None
    qtbot.waitUntil(lambda: panel.summary is not None, timeout=10_000)
    QApplication.processEvents()
    assert opened < 2.0, opened
    # The design's width, within the screen; the height the content needs, within 85 %.
    assert dialog.width() == write_confirmation.DIALOG_WIDTH
    assert dialog.height() <= int(SCREEN.height() * 0.85)
    # No empty band above the title; the chip on the title's line.
    title_top = _top_in(panel.title_label, dialog)
    assert title_top <= 24, title_top
    title_middle = title_top + panel.title_label.height() // 2
    chip_middle = _top_in(panel.chip, dialog) + panel.chip.height() // 2
    assert abs(title_middle - chip_middle) <= 4
    assert panel.chip.text() == "Changes files"
    assert panel.chip.property("confirmKind") == "write"
    summary = panel.summary
    assert summary is not None and summary.files == files
    if files == 1:
        # One file: the charts step aside and the changes show directly.
        assert panel.mode == "single" and panel.summary_view is None
        assert panel.change_list is not None and panel.change_list.isVisible()
        assert panel.table.rowCount() == len(_spec(1).rows)
        assert panel.figures[0][0].text() == f"{summary.changes}"
    else:
        assert panel.mode == "summary" and panel.summary_view is not None
        view = panel.summary_view
        assert view.charts.isVisible() and view.groups.isVisible()
        assert panel.change_list is not None and panel.change_list.isHidden()
        assert [value.text() for value, _caption in panel.figures] == [
            f"{files:,}",
            f"{len(_spec(files).rows):,}",
        ]
        assert panel.show_all_button is not None
        panel.show_all_button.click()
        QApplication.processEvents()
        assert panel.change_list.isVisible()
        assert panel.table.rowCount() == PAGE_SIZE
        # A large batch folds its charts while the list is open.
        assert view.charts.isHidden() is (files >= CHART_FOLD_FILES)
        assert view.groups.isVisible()
    # No value is cut off at the side: the columns fit the table, long values wrap.
    table = panel.table
    QApplication.processEvents()
    assert table.horizontalScrollBar().maximum() == 0
    assert table.horizontalHeader().length() <= table.viewport().width() + 2
    dialog.reject()


def test_the_charts_and_most_changes(qtbot: Any) -> None:
    dialog = _open(qtbot, _spec(48))
    view = dialog.panel.summary_view
    assert view is not None
    kinds = dict((name, count) for name, count, _colour in view.kind_bars.rows())
    assert kinds == {"Tags": 48, "Genres": 48, "Names and folders": 16, "Covers": 6, "Removals": 0}
    assert view.kind_card.note.text() == "Files affected, of 48"
    fields = [name for name, _count, _colour in view.field_bars.rows()]
    assert fields[:2] == ["Album artist", "Genre"]
    assert "Playlist entries" in fields
    # Chart colours: indigo, pink and lime, never amber.
    tokens = write_confirmation_tokens(view)
    colours = {
        colour.name().upper()
        for bars in (view.kind_bars, view.field_bars, view.group_bars)
        for _name, _count, colour in bars.rows()
    }
    assert colours <= {
        tokens["chart_1"].upper(),
        tokens["chart_2"].upper(),
        tokens["chart_3"].upper(),
    }
    assert tokens["write_text"].upper() not in colours
    # Most changes: albums first, artists one click away.
    albums = [name for name, _count, _colour in view.group_bars.rows()]
    assert all(" · " in name and name.endswith("files") for name in albums)
    view.artists_button.click()
    artists = [name for name, _count, _colour in view.group_bars.rows()]
    assert all(name.startswith("Artist ") for name in artists)
    # Needs care: the playlists that follow a move and the covers replaced.
    care = view.care.texts()
    assert care[0] == "8 moved files are in 1 playlist"
    assert "6 covers are replaced" in care
    dialog.reject()


def test_the_list_pages_searches_filters_and_sorts(qtbot: Any) -> None:
    spec = _spec(48)
    dialog = _open(qtbot, spec)
    panel = dialog.panel
    assert panel.show_all_button is not None and panel.change_list is not None
    panel.show_all_button.click()
    changes = panel.change_list
    assert len(changes.shown) == len(spec.rows) > PAGE_SIZE
    first = changes.page_rows()
    assert changes.pages is not None
    changes.pages.page_requested.emit(1)
    assert changes.page == 1 and changes.page_rows() != first
    assert panel.table.rowCount() == min(PAGE_SIZE, len(spec.rows) - PAGE_SIZE)
    # The search matches a track, a field or a value.
    changes.search.setText("song 12")
    qtbot.waitUntil(lambda: all("song 12" in row.search for row in changes.shown))
    assert changes.shown and changes.page == 0
    changes.search.clear()
    qtbot.waitUntil(lambda: len(changes.shown) == len(spec.rows))
    # The kind filters carry their counts.
    covers = changes.filter_buttons["Covers"]
    assert covers.text() == "Covers 6"
    covers.click()
    assert {row.kind for row in changes.shown} == {"covers"} and len(changes.shown) == 6
    changes.filter_buttons[""].click()
    # A column sorts every change, not only the page.
    field = [
        panel.table.horizontalHeaderItem(column).text()
        for column in range(panel.table.columnCount())
    ].index("Field")
    panel.table.horizontalHeader().sectionClicked.emit(field)
    names = [row.field for row in changes.shown]
    assert names == sorted(names, key=str.casefold)
    dialog.reject()


def test_the_estimate_uses_the_recorded_pace_and_never_guesses(qtbot: Any, tmp_path: Path) -> None:
    dialog = _open(qtbot, _spec(48))
    panel = dialog.panel
    assert panel.estimate_box.isHidden()  # no history: nothing is said
    panel.set_write_pace(2.5)
    assert not panel.estimate_box.isHidden()
    assert panel.estimate_caption.text() == "Writing should take"
    assert panel.estimate_label.text() == "about 2 min"
    panel.set_write_pace(None)
    assert panel.estimate_box.isHidden()
    dialog.reject()
    single = _open(qtbot, _spec(1))
    single.panel.set_write_pace(3.0)
    assert [label.text() for label in single.panel.figures[1]] == ["a few seconds", "to write"]
    single.reject()
    assert duration_words(4800) == "about 1 h 20 min"
    assert estimate_text(2000, None) == ""
    # The pace: the median time from intent to committed write of clean file Applies.
    start = datetime(2026, 12, 1, tzinfo=UTC)
    events = []
    for index in range(PACE_MINIMUM):
        events.append((f"op-{index}", "INTENT_RECORDED", start))
        events.append((f"op-{index}", "COMMITTED", start + timedelta(seconds=2 + index)))
    assert pace_from_events(events) == 4.0
    troubled = [*events, ("op-0", "RECOVERY_REQUIRED", start)]
    assert pace_from_events(troubled) is None  # one fewer clean sample than needed
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    assert write_pace_seconds(factory) is None  # no applies yet: no estimate


def test_problems_come_first(qtbot: Any) -> None:
    dialog = _open(qtbot, _spec(48, problems=("2 left out because they changed on disk.",)))
    panel = dialog.panel
    assert panel.problems_label.isVisible()
    assert (
        _top_in(panel.title_label, dialog)
        < _top_in(panel.problems_label, dialog)
        < _top_in(panel.band, dialog)
        < _top_in(panel.summary_view, dialog)  # type: ignore[arg-type]
    )
    dialog.reject()


def test_the_footer_and_the_keyboard(qtbot: Any) -> None:
    dialog = _open(qtbot, _spec(48))
    panel = dialog.panel
    assert panel.confirm_button.text() == "Apply 48 changes"
    assert panel.confirm_button.property("kind") == "write"
    assert panel.cancel_button.text() == "Cancel"
    assert panel.key_hint.isVisible()
    # Tab reaches Show every change, How this is done, Cancel and Apply in that order.
    chain: list[QWidget] = []
    widget = panel.show_all_button
    for _step in range(200):
        if widget is None:
            break
        if (
            widget
            in (
                panel.show_all_button,
                panel.steps_toggle,
                panel.cancel_button,
                panel.confirm_button,
            )
            and widget not in chain
        ):
            chain.append(widget)
        widget = widget.nextInFocusChain()
    assert chain == [
        panel.show_all_button,
        panel.steps_toggle,
        panel.cancel_button,
        panel.confirm_button,
    ]
    # Enter never confirms; Esc cancels; Ctrl+Enter confirms.
    qtbot.keyClick(panel.confirm_button, Qt.Key.Key_Return)
    assert dialog.isVisible()
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == StructuredWriteDialog.DialogCode.Rejected
    again = _open(qtbot, _spec(48))
    again._confirm_from_keyboard()
    assert again.result() == StructuredWriteDialog.DialogCode.Accepted


def _shapes() -> dict[str, WriteConfirmationSpec]:
    cover = CoverSection(
        "Album A",
        CoverPicture(None, "600 px · from the folder"),
        (CoverChoice("k1", "Song 1", "No cover now"), CoverChoice("k2", "Song 2", "Small cover")),
    )
    return {
        "tour example": SAMPLE_CONFIRMATION,
        "legacy spec": spec_from_legacy(
            WriteDialogSpec(
                title="Rename 2 files",
                operation="Rename two files.",
                scope="D:\\Music",
                changes=("File name: a.mp3 → A.mp3", "A plain line of a tool"),
                sequence=("Rename.",),
                unchanged=("tags",),
                reversibility="Undo renames them back.",
                confirm_label="Rename 2 files",
            )
        ),
        "covers": WriteConfirmationSpec(
            title="Write 2 covers",
            summary="Embed the album's cover.",
            rows=(),
            steps=("Back up.", "Write."),
            cover_sections=(cover,),
            count_label=lambda count: f"Write {count} covers",
        ),
        "removal": WriteConfirmationSpec(
            title="Remove 2 files",
            summary="Move 2 files to the Recycle Bin.",
            rows=(
                ChangeRow("Song 1", "Location", "D:\\Music\\a.mp3", "Recycle Bin", file="a"),
                ChangeRow("Song 2", "Location", "D:\\Music\\b.mp3", "Recycle Bin", file="b"),
            ),
            steps=("Move to the Recycle Bin.",),
            kind="remove",
            eyebrow="Removes files",
        ),
        "no file": WriteConfirmationSpec(
            title="Save the model",
            summary="A stored value changes.",
            rows=(),
            steps=("Save.",),
            kind="change",
            eyebrow="Changes a setting",
        ),
        "acknowledgement": WriteConfirmationSpec(
            title="Apply 1 change",
            summary="Tags change.",
            rows=(ChangeRow("Song 1", "Title", "a", "b"),),
            steps=("Write.",),
            problems=("2 local playlists can't be updated.",),
            details_problem="2 local playlists can't be updated.",
            extra_details="Road trip.m3u8\nWinter.m3u8",
            required_acknowledgement="Leave these playlists unchanged",
        ),
    }


@pytest.mark.parametrize("shape", list(_shapes()))
def test_every_shape_a_caller_passes_still_opens(qtbot: Any, shape: str) -> None:
    spec = _shapes()[shape]
    dialog = _open(qtbot, spec)
    panel = dialog.panel
    assert panel.title_label.text() == spec.title
    assert panel.chip.text() == spec.eyebrow
    if shape == "covers":
        assert panel.mode == "covers" and panel.cover_review is not None
        assert panel.confirm_button.text() == "Write 2 covers"
    elif shape == "removal":
        assert panel.mode == "summary"
        assert panel.summary is not None
        assert panel.summary.care[0].title == "2 files go to the Recycle Bin"
        assert panel.confirm_button.property("kind") == "remove"
    elif shape == "acknowledgement":
        assert not panel.confirm_button.isEnabled()
        assert panel.blocked_reason_label.text().startswith("Tick")
        assert panel.acknowledgement_box is not None
        panel.acknowledgement_box.setChecked(True)
        assert panel.confirm_button.isEnabled()
    elif shape == "legacy spec":
        # A line of prose: the plain list, as before.
        assert panel.mode == "list"
        assert panel.table.rowCount() == 2
    elif shape == "no file":
        assert panel.chip.property("confirmKind") == "change"
        assert panel.estimate_box.isHidden()
        assert panel.summary is None and panel.table.isHidden()
        assert panel.confirm_button.isEnabled()
    # The plain text the test adapters and assistive technology read is unchanged.
    assert panel.accessibleDescription() == spec.plain_text()
    dialog.reject()


@pytest.mark.parametrize("files", [500, 5000])
def test_a_long_list_without_charts_opens_tall_enough_to_be_read(qtbot: Any, files: int) -> None:
    """0.9.9: rows that name no file are listed. Over 400 of them are counted after the window
    opened, and it kept the height it had without them."""

    spec = _spec(files)
    plain = tuple(
        ChangeRow(f"Song {index}.mp3", "Genre", "Other", "Folk") for index in range(files)
    )
    dialog = _open(qtbot, replace(spec, rows=plain, problems=("3 tracks changed.",)))
    wanted = min(int(SCREEN.height() * 0.85), dialog.panel.height_for_width(dialog.width()))
    qtbot.waitUntil(lambda: dialog.height() >= wanted, timeout=5_000)
    assert dialog.panel.mode == "list" and dialog.panel.table.rowCount() == PAGE_SIZE
    assert dialog.panel.body_scroll.viewport().height() > 300
    # It grows around its middle, never above the screen.
    assert dialog.y() >= SCREEN.top()


def test_a_large_summary_counts_in_one_pass() -> None:
    spec = _spec(2000)
    started = time.perf_counter()
    summary = build_summary(spec)
    elapsed = time.perf_counter() - started
    assert summary.files == 2000 and summary.changes == len(spec.rows)
    assert elapsed < 1.0, elapsed


def write_confirmation_tokens(widget: QWidget) -> dict[str, str]:
    from beatneat.ui.genres_time_style import tokens_of

    return tokens_of(widget)


def test_first_covers_are_added_and_only_existing_ones_replaced() -> None:
    from dataclasses import replace

    spec = _spec(48)
    rows = list(spec.rows)
    at = next(i for i, row in enumerate(rows) if row.kind == "covers")
    rows[at] = replace(rows[at], before=None)
    summary = build_summary(replace(spec, rows=tuple(rows)))
    care = " ".join(str(line) for line in summary.care if line.kind == "covers")
    assert "1 cover is added" in care and "5 covers are replaced" in care
