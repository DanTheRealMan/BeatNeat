"""0.8.65: the Apply Changes window after its review (seven findings, one test or more each).

1. A large batch can't be confirmed while its changes are still being counted.
2. A repair row is counted under a file only when its track names exactly one file.
3. The writing time takes the latest clean writes, not the latest writes.
4. Nothing walks every change on the window's thread once a batch is large.
5. The deferred scroll stops with the dialog.
6. The rows get taller when a column gets narrower.
7. Albums group by album and album artist, playlists by path, and copies that share a name
   show (and find) their path.

Plus: a caller's cover rows count under Covers and are listed. Synthetic rows only; no file is
written.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.ui.test_v0865_apply_window import SCREEN, _spec

from beatneat.ui import write_confirmation
from beatneat.ui.apply_summary_view import COUNTING_CHANGES, PAGE_SIZE
from beatneat.ui.write_confirmation import StructuredWriteDialog


@pytest.fixture(autouse=True)
def _screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(write_confirmation, "screen_geometry", lambda _dialog, _parent: SCREEN)


def _shown(qtbot: Any, dialog: StructuredWriteDialog) -> StructuredWriteDialog:
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


# -- 1. nothing confirms before the changes can be looked at -------------------------------------


def test_a_large_batch_cannot_be_confirmed_while_its_changes_are_counted(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    real = write_confirmation.build_summary

    def slow(spec: Any, **kwargs: Any) -> Any:
        release.wait(30)
        return real(spec, **kwargs)

    monkeypatch.setattr(write_confirmation, "build_summary", slow)
    try:
        dialog = _shown(qtbot, StructuredWriteDialog(_spec(2000)))
        panel = dialog.panel
        assert panel.summary is None and panel.show_all_button is not None
        assert not panel.show_all_button.isEnabled()
        assert not panel.confirm_button.isEnabled()
        assert panel.blocked_reason_label.text() == COUNTING_CHANGES
        assert panel.key_hint.isHidden()
        # Neither the button nor Ctrl+Enter confirms yet.
        panel.confirm_button.click()
        qtbot.keyClick(dialog, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        dialog._confirm_from_keyboard()
        assert dialog.isVisible()
        assert dialog.result() != StructuredWriteDialog.DialogCode.Accepted
    finally:
        release.set()
    qtbot.waitUntil(lambda: panel.summary is not None, timeout=15_000)
    # Counted: the summary and "Show every change" are there, and the button enables.
    assert panel.show_all_button.isEnabled()
    assert panel.confirm_button.isEnabled()
    assert panel.blocked_reason_label.isHidden() and not panel.key_hint.isHidden()
    dialog._confirm_from_keyboard()
    assert dialog.result() == StructuredWriteDialog.DialogCode.Accepted


def test_when_counting_fails_the_plain_list_shows_and_then_the_button_enables(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_spec: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("an invented failure")

    monkeypatch.setattr(write_confirmation, "build_summary", broken)
    dialog = _shown(qtbot, StructuredWriteDialog(_spec(2000)))
    panel = dialog.panel
    qtbot.waitUntil(lambda: panel.change_list is not None, timeout=15_000)
    QApplication.processEvents()
    assert panel.change_list is not None and panel.change_list.isVisible()
    assert panel.table.rowCount() == PAGE_SIZE and panel.change_list.pages is not None
    assert panel.summary_view is not None
    assert "could not be counted" in panel.summary_view.counting_label.text()
    assert panel.show_all_button is not None and panel.show_all_button.isHidden()
    assert panel.confirm_button.isEnabled()
    dialog.reject()


def test_a_small_batch_is_counted_in_place_and_never_waits(qtbot: Any) -> None:
    dialog = _shown(qtbot, StructuredWriteDialog(_spec(48)))
    assert dialog.panel.summary is not None
    assert dialog.panel.confirm_button.isEnabled()
    dialog.reject()


# -- 5. the deferred scroll goes with the dialog --------------------------------------------------


def test_closing_right_after_opening_the_list_leaves_nothing_running(qtbot: Any) -> None:
    import shiboken6

    dialog = StructuredWriteDialog(_spec(48))
    dialog.show()
    qtbot.waitExposed(dialog)
    panel = dialog.panel
    assert panel.show_all_button is not None and panel.show_all_button.isEnabled()
    # Open the list (its scroll waits for the next layout), then close at once.
    panel.show_all_button.click()
    dialog.reject()
    assert not panel._scroll_timer.isActive()
    # Opened again and the dialog deleted outright before the scroll could run: nothing runs
    # on the deleted panel (pytest-qt fails the test on an exception in the event loop).
    dialog.show()
    panel.show_all_button.click()
    panel.show_all_button.click()
    shiboken6.delete(dialog)
    for _turn in range(3):
        QApplication.processEvents()


# -- 6. a narrower column makes taller rows -----------------------------------------------------


def _rows_fit(table: Any) -> list[tuple[int, int, int]]:
    """The rows shorter than their wrapped text: (row, its height, the height it needs)."""

    return [
        (row, table.rowHeight(row), table.sizeHintForRow(row))
        for row in range(table.rowCount())
        if table.rowHeight(row) < table.sizeHintForRow(row)
    ]


def test_the_rows_get_taller_when_a_column_gets_narrower(qtbot: Any) -> None:
    spec = _spec(48)
    rows = tuple(
        replace(row, after=f"{row.after} / {row.after} / {row.after}")
        if row.field == "Location"
        else row
        for row in spec.rows
    )
    dialog = _shown(qtbot, StructuredWriteDialog(replace(spec, rows=rows)))
    dialog.resize(SCREEN.width() - 100, dialog.height())
    panel = dialog.panel
    assert panel.show_all_button is not None
    panel.show_all_button.click()
    QApplication.processEvents()
    table = panel.table
    assert _rows_fit(table) == []
    headers = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())]
    after = headers.index("After")
    long_row = next(
        row for row in range(table.rowCount()) if "Compilations" in table.item(row, after).text()
    )
    # The page filled at the window's width: the long After value's row is as tall as it needs.
    assert panel.change_list is not None
    panel.change_list.set_page(0)
    QApplication.processEvents()
    height_before = table.rowHeight(long_row)
    after_before = table.columnWidth(after)
    # The window gets narrower: the columns share the narrower width (no sideways scrolling),
    # After with them, and its long value wraps onto more lines: the row gets taller.
    dialog.resize(write_confirmation.DIALOG_MIN_WIDTH, dialog.height())
    qtbot.waitUntil(
        lambda: (
            table.columnWidth(after) < after_before
            and table.rowHeight(long_row) > height_before
            and not _rows_fit(table)
        ),
        timeout=5_000,
    )
    assert table.horizontalScrollBar().maximum() == 0
    rows = sum(table.rowHeight(row) for row in range(table.rowCount()))
    assert table.minimumHeight() >= rows
    dialog.reject()


# -- 2. a repair row joins a file only when its track names one file ------------------------------


_FIRST = r"D:\Music\Neon\Afterglow.mp3"
_COPY = r"D:\Music\Copies\Afterglow.mp3"
_OTHER = r"D:\Music\Neon\Other.mp3"


def _repair_spec(*, copies: bool) -> Any:
    from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

    second = _COPY if copies else _OTHER
    second_track = "Afterglow · Neon Atlas" if copies else "Other · Neon Atlas"
    rows = (
        ChangeRow(
            "Afterglow · Neon Atlas",
            "Title",
            "afterglow",
            "Afterglow",
            file=_FIRST,
            album="Neon",
            artist="Neon Atlas",
        ),
        ChangeRow(second_track, "Title", "x", "X", file=second, album="Neon", artist="Neon Atlas"),
        # A repair row of the first song's track: it names no file of its own.
        ChangeRow("Afterglow · Neon Atlas", "Frame repair", "Broken frame", "Repaired"),
    )
    return WriteConfirmationSpec(
        title="Apply 3 changes", summary="Tags change.", rows=rows, steps=("Write.",)
    )


def test_a_repair_row_of_a_label_two_copies_share_keeps_the_plain_list(qtbot: Any) -> None:
    from beatneat.ui import apply_summary

    spec = _repair_spec(copies=True)
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    # The repair can't be told apart between the two copies: no summary credits it to one.
    assert panel.mode == "list" and panel.summary_view is None
    assert panel.table.rowCount() == 3
    summary = apply_summary.build_summary(spec)
    repair = next(detail for detail in summary.details if detail.field == "Frame repair")
    assert repair.file not in {_FIRST, _COPY}
    assert apply_summary.track_files(spec.rows) == {"Afterglow · Neon Atlas": None}
    dialog.reject()


def test_a_repair_row_of_a_label_one_file_has_counts_under_that_file(qtbot: Any) -> None:
    spec = _repair_spec(copies=False)
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    assert panel.mode == "summary" and panel.summary is not None
    assert panel.summary.files == 2
    repair = next(detail for detail in panel.summary.details if detail.field == "Frame repair")
    assert repair.file == _FIRST
    dialog.reject()


# -- 7. groups are albums and playlists, not titles; copies show their path ---------------------


def _grouping_spec() -> Any:
    from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

    rows = []
    # Two different albums called "Greatest Hits", by two album artists.
    for index, (artist, folder) in enumerate((("Neon Atlas", "Neon"), ("Glass Harbour", "Glass"))):
        for song in range(2 + index):
            path = rf"D:\Music\{folder}\Greatest Hits\0{song + 1}.mp3"
            rows.append(
                ChangeRow(
                    f"Song {song + 1} · {artist}",
                    "Year",
                    "1999",
                    "2001",
                    file=path,
                    album="Greatest Hits",
                    artist=artist,
                )
            )
            # Each file's move is in "Road trip.m3u8", a different playlist per folder.
            rows.append(
                ChangeRow(
                    f"Song {song + 1} · {artist}",
                    f"Playlist Road trip.m3u8, line {song + 1}",
                    "a.mp3",
                    "b.mp3",
                    tooltip=rf"D:\Lists\{folder}\Road trip.m3u8",
                    kind="playlists",
                    file=path,
                    album="Greatest Hits",
                    artist=artist,
                )
            )
    # Two copies of one song: the same label, two files.
    for folder in ("Afterglow", "Copies"):
        rows.append(
            ChangeRow(
                "Afterglow · Neon Atlas",
                "Genre",
                "Pop",
                "Synth-pop",
                file=rf"D:\Music\{folder}\Afterglow.mp3",
                album="Afterglow",
                artist="Neon Atlas",
            )
        )
    return WriteConfirmationSpec(
        title=f"Apply {len(rows)} changes", summary="Tags change.", rows=tuple(rows), steps=("W.",)
    )


def test_albums_group_by_album_and_album_artist_and_playlists_by_path(qtbot: Any) -> None:
    from beatneat.ui.apply_summary import build_summary

    summary = build_summary(_grouping_spec())
    hits = [(item.label, item.secondary, item.files) for item in summary.albums]
    assert ("Greatest Hits", "Glass Harbour", 3) in hits
    assert ("Greatest Hits", "Neon Atlas", 2) in hits
    playlists = next(line for line in summary.care if line.kind == "playlists")
    assert playlists.title == "5 moved files are in 2 playlists"
    # Two playlists with one name: each is named by its path.
    assert r"D:\Lists\Neon\Road trip.m3u8" in playlists.detail
    assert r"D:\Lists\Glass\Road trip.m3u8" in playlists.detail
    dialog = _shown(qtbot, StructuredWriteDialog(_grouping_spec()))
    view = dialog.panel.summary_view
    assert view is not None
    names = [name for name, _count, _colour in view.group_bars.rows()]
    assert "Greatest Hits · Glass Harbour · 3 files" in names
    assert "Greatest Hits · Neon Atlas · 2 files" in names
    dialog.reject()


def test_copies_that_share_a_label_show_and_find_their_path(qtbot: Any) -> None:
    dialog = _shown(qtbot, StructuredWriteDialog(_grouping_spec()))
    panel = dialog.panel
    assert panel.summary is not None and panel.change_list is not None
    copies = [detail for detail in panel.summary.details if detail.track.startswith("Afterglow")]
    assert {getattr(detail, "place", "") for detail in copies} == {
        r"D:\Music\Afterglow\Afterglow.mp3",
        r"D:\Music\Copies\Afterglow.mp3",
    }
    # A label one file has shows no path.
    assert all(not detail.place for detail in panel.summary.details if detail.field == "Year")
    assert panel.show_all_button is not None
    panel.show_all_button.click()
    changes = panel.change_list
    # The path is searchable: one copy's folder finds that copy alone.
    changes.search.setText("copies")
    qtbot.waitUntil(lambda: len(changes.shown) == 1, timeout=5_000)
    assert changes.shown[0].file == r"D:\Music\Copies\Afterglow.mp3"
    texts = [panel.table.item(0, column).text() for column in range(panel.table.columnCount())]
    assert texts[0] == "Afterglow · Neon Atlas\n" + r"D:\Music\Copies\Afterglow.mp3"
    dialog.reject()


# -- 3. the writing time takes the latest clean writes ------------------------------------------


def _journal(path: Any) -> Any:
    """The journal's tables without the write path's guards (only the reading is tested: the
    guards ask an Apply's intent for its Review authority, which a synthetic event has not)."""

    from sqlalchemy import create_engine

    from beatneat.db.engine import create_session_factory
    from beatneat.db.models import Base

    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    return create_session_factory(engine)


def _apply(factory: Any, *, at: Any, seconds: float, trouble: str = "") -> None:
    """One file Apply in the journal: its intent, (a troubled outcome,) its committed write."""

    from datetime import timedelta
    from uuid import uuid4

    from beatneat.db.models import FileTransactionEventModel as Event

    operation = uuid4().hex
    events = [("INTENT_RECORDED", at)]
    if trouble:
        events.append((trouble, at + timedelta(seconds=seconds / 2)))
    events.append(("COMMITTED", at + timedelta(seconds=seconds)))
    with factory() as session:
        for index, (event_type, when) in enumerate(events, start=1):
            session.add(
                Event(
                    operation_id=operation,
                    event_index=index,
                    transaction_kind="file_apply",
                    event_type=event_type,
                    payload_document="{}",
                    occurred_at=when,
                )
            )
        session.commit()


def test_recent_recovered_writes_do_not_hide_the_clean_ones_before_them(tmp_path: Any) -> None:
    from datetime import UTC, datetime, timedelta

    from beatneat.ui.apply_summary import PACE_SAMPLES, write_pace_seconds

    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    factory = _journal(tmp_path / "journal.sqlite3")
    # Five clean four-second writes a month ago, then 200 recovered one-second writes.
    for index in range(5):
        _apply(factory, at=now - timedelta(days=30, minutes=index), seconds=4)
    for index in range(PACE_SAMPLES):
        _apply(
            factory,
            at=now - timedelta(hours=1, seconds=index * 5),
            seconds=1,
            trouble="RECOVERED_COMMITTED",
        )
    assert write_pace_seconds(factory, now=now) == 4.0
    # A write older than the window counts for nothing; with four clean ones left: no estimate.
    assert write_pace_seconds(factory, now=now + timedelta(days=151)) is None


def test_equal_times_take_the_latest_by_the_journal_sequence(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from beatneat.ui import apply_summary

    monkeypatch.setattr(apply_summary, "PACE_SAMPLES", 5)
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    factory = _journal(tmp_path / "journal.sqlite3")
    # Six clean writes committed at one instant, in this order: 1 s, 2 s, ... 6 s long.
    for seconds in range(1, 7):
        from datetime import timedelta

        committed = now - timedelta(minutes=5)
        _apply(factory, at=committed - timedelta(seconds=seconds), seconds=seconds)
    # The latest five by sequence are the 2-6 s writes: their median is 4 s (not 3 s).
    assert apply_summary.write_pace_seconds(factory, now=now) == 4.0


def test_the_remembered_pace_belongs_to_its_database(
    qtbot: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from PySide6.QtWidgets import QWidget

    monkeypatch.setattr(write_confirmation, "_pace_cache", {})
    now = datetime.now(UTC)
    paces = {}
    for name, seconds in (("first", 4), ("second", 10)):
        factory = _journal(tmp_path / f"{name}.sqlite3")
        for index in range(5):
            _apply(factory, at=now - timedelta(days=1, minutes=index), seconds=seconds)
        owner = QWidget()
        qtbot.addWidget(owner)
        owner._session_factory = factory  # type: ignore[attr-defined]
        dialog = StructuredWriteDialog(_spec(48), owner)
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda dialog=dialog: dialog.panel._pace is not None, timeout=10_000)
        paces[name] = dialog.panel._pace
        dialog.reject()
    # The second database's pace is its own, not the first one's remembered for a minute.
    assert paces == {"first": 4.0, "second": 10.0}


# -- 4. nothing walks every change on the window's thread ---------------------------------------


def _on_threads(monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> list[bool]:
    """Replace ``module.name`` with a wrapper that records, per call, whether it ran on the
    window's (main) thread."""

    real = getattr(module, name)
    calls: list[bool] = []

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, wrapper)
    return calls


def test_a_large_batch_is_counted_searched_filtered_and_sorted_off_the_window_thread(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import apply_summary_view

    modes = _on_threads(monkeypatch, write_confirmation, "_confirmation_mode")
    projections = _on_threads(monkeypatch, apply_summary_view, "project_changes")
    spec = _spec(2000)
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    qtbot.waitUntil(lambda: panel.summary is not None, timeout=15_000)
    # The mode was settled by the count, off the window's thread.
    assert modes == [False]
    assert panel.mode == "summary"
    assert panel.show_all_button is not None and panel.change_list is not None
    panel.show_all_button.click()
    changes = panel.change_list
    # Typing in the search: the window keeps taking keys; the answer comes from a worker.
    qtbot.keyClicks(changes.search, "song 12")
    qtbot.waitUntil(
        lambda: (
            not changes.projecting
            and len(changes.shown) < len(spec.rows)
            and all("song 12" in row.search for row in changes.shown)
        ),
        timeout=10_000,
    )
    assert changes.shown
    # A kind filter and a sort, the same way.
    changes.search.clear()
    changes.filter_buttons["Covers"].click()
    qtbot.waitUntil(
        lambda: not changes.projecting and {row.kind for row in changes.shown} == {"covers"},
        timeout=10_000,
    )
    changes.filter_buttons[""].click()
    field = [
        panel.table.horizontalHeaderItem(column).text()
        for column in range(panel.table.columnCount())
    ].index("Field")
    panel.table.horizontalHeader().sectionClicked.emit(field)
    qtbot.waitUntil(
        lambda: not changes.projecting and len(changes.shown) == len(spec.rows), timeout=10_000
    )
    names = [row.field for row in changes.shown]
    assert names == sorted(names, key=str.casefold)
    assert projections and not any(projections)
    dialog.reject()


def test_a_large_batch_describes_its_first_page_and_each_shown_page(qtbot: Any) -> None:
    spec = _spec(2000)
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    qtbot.waitUntil(lambda: panel.summary is not None, timeout=15_000)
    description = panel.accessibleDescription()
    # The summary's figures, the first page of changes and how many more: not every change.
    assert description.startswith(f"2,000 files change, {len(spec.rows):,} changes in all.")
    assert f"And {len(spec.rows) - PAGE_SIZE:,} more changes" in description
    assert write_confirmation._row_text(spec.rows[PAGE_SIZE + 5]) not in description
    assert len(description) < 20_000
    # The list's table describes the page it shows.
    assert panel.show_all_button is not None and panel.change_list is not None
    panel.show_all_button.click()
    table = panel.table.accessibleDescription()
    assert table.startswith(f"Changes 1-{PAGE_SIZE} of {len(spec.rows):,}, page 1 of ")
    assert panel.change_list.pages is not None
    panel.change_list.pages.page_requested.emit(1)
    assert panel.table.accessibleDescription().startswith(
        f"Changes {PAGE_SIZE + 1}-{2 * PAGE_SIZE} of {len(spec.rows):,}, page 2 of "
    )
    dialog.reject()


def test_a_large_batch_whose_rows_cannot_be_told_apart_settles_on_the_plain_list(
    qtbot: Any,
) -> None:
    from dataclasses import replace

    from beatneat.ui.write_confirmation import ChangeRow

    base = _spec(2000)
    # At the very end, a repair row of a label two files share (see finding 2).
    copies = (
        ChangeRow("Afterglow · Neon Atlas", "Title", "a", "A", file=_FIRST),
        ChangeRow("Afterglow · Neon Atlas", "Title", "a", "A", file=_COPY),
        ChangeRow("Afterglow · Neon Atlas", "Frame repair", "Broken", "Repaired"),
    )
    spec = replace(base, rows=(*base.rows, *copies))
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    assert panel.mode == "summary"  # from the first page, until counted
    qtbot.waitUntil(lambda: panel.summary is not None, timeout=15_000)
    QApplication.processEvents()
    assert panel.mode == "list"
    assert panel.summary_view is not None and panel.summary_view.isHidden()
    assert panel.show_all_button is not None and panel.show_all_button.isHidden()
    assert all(box.isHidden() for box in panel.figure_boxes)
    assert panel.change_list is not None and panel.change_list.isVisible()
    assert panel.confirm_button.isEnabled()
    dialog.reject()


def test_cancelling_while_counting_leaves_no_running_worker(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import thread_lifetime

    release = threading.Event()
    real = write_confirmation.build_summary

    def slow(spec: Any, **kwargs: Any) -> Any:
        release.wait(30)
        return real(spec, **kwargs)

    import shiboken6
    from PySide6.QtCore import QEvent

    monkeypatch.setattr(write_confirmation, "build_summary", slow)
    dialog = StructuredWriteDialog(_spec(2000))
    dialog.show()
    qtbot.waitExposed(dialog)
    try:
        dialog.reject()
        # Deleted while its count still runs: the worker's thread is set aside, never deleted
        # running (that would end the whole process).
        dialog.deleteLater()
        QApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete))
        assert not shiboken6.isValid(dialog)
        assert thread_lifetime.running_detached_threads() >= 1
    finally:
        release.set()
    qtbot.waitUntil(lambda: thread_lifetime.running_detached_threads() == 0, timeout=10_000)


# -- a caller's cover rows (the saved covers a Bulk Apply embeds) ----------------------------------


def test_cover_rows_a_caller_passes_are_counted_under_covers_and_listed(qtbot: Any) -> None:
    from dataclasses import replace

    from beatneat.ui.write_confirmation import ChangeRow

    base = _spec(48)
    # Three saved covers to embed: two in files that also get tags, one in a file that gets only
    # its cover. Each row names its file and is of the kind Covers.
    with_cover = {row.file for row in base.rows if row.kind == "covers"}
    tagged = sorted({row.file for row in base.rows} - with_cover)[:2]
    covers = tuple(
        ChangeRow(
            f"Cover song {index}",
            "Cover",
            "Current cover",
            "Saved cover",
            kind="covers",
            file=path,
            album="Album A",
            artist="Artist 0",
        )
        for index, path in enumerate([*tagged, r"D:\Music\Album A\99 Only a cover.mp3"])
    )
    spec = replace(base, rows=(*base.rows, *covers))
    before = sum(1 for row in base.rows if row.kind == "covers")
    dialog = _shown(qtbot, StructuredWriteDialog(spec))
    panel = dialog.panel
    summary = panel.summary
    assert summary is not None and panel.summary_view is not None
    # The file that gets only its cover is one more file that changes.
    assert summary.files == 49
    kinds = dict((name, count) for name, count, _colour in panel.summary_view.kind_bars.rows())
    assert kinds["Covers"] == before + 3
    assert f"{before + 3} covers are replaced" in [line.title for line in summary.care]
    # "Show every change" lists them, and the Covers filter finds them.
    assert panel.show_all_button is not None and panel.change_list is not None
    panel.show_all_button.click()
    changes = panel.change_list
    assert changes.filter_buttons["Covers"].text() == f"Covers {before + 3}"
    changes.filter_buttons["Covers"].click()
    listed = {row.file for row in changes.shown}
    assert {row.file for row in covers} <= listed
    assert {row.kind for row in changes.shown} == {"covers"}
    dialog.reject()
