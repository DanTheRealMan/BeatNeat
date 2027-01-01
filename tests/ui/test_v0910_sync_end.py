"""Choices on the Sync page apply only to the changes shown in the question."""

import os
from contextlib import contextmanager
from typing import Any

import pytest
from tests.ui import test_v099d_plex_sync as desk
from tests.ui.test_v0910_sync_parts import _NAMES, _compare, parted
from tests.ui.test_v099d_plex_sync import opened

from beatneat.ui.plex_sync_rows import sync_review

__all__ = ["opened", "parted"]


def test_title_cover_and_album_are_separate(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    names = ("Dawn", "Noon", "Dusk", "Night")
    items = [desk._new_cover(name, "1") for name in names]
    items[0]["differences"]["title"] = ("Dawn", "Morning")
    review = sync_review(desk._result(*items, album_split_merges=[desk._split(*names)]))
    page.show_comparison(review)
    rows = page.table.rows
    assert [rows.ticked(row) for row in review.sent] == [True] * 5 + [False]
    assert page.apply_button.isEnabled()
    page.table.selectRow(1)
    qtbot.wait(75)
    if picture := os.getenv("SYNC_PICTURE"):
        assert page.grab().save(picture)
    rows = page.table.rows
    title, *covers, split = review.sent
    assert rows.ticked(title) and all(rows.ticked(row) for row in covers)
    assert not rows.ticked(split)
    assert page.why.why.note == "4 cover rows of Paper Moons go together."
    assert page.summary.headline_label.text() == "4 tracks would change in Plex"
    assert page.bar.selection_label.text() == "4 of 4 tracks chosen"
    rows.tick(covers[0], False)
    assert page.summary.headline_label.text() == "1 track would change in Plex"
    assert rows.ticked(title) and not any(rows.ticked(row) for row in covers)
    rows.tick(split, True)
    assert rows.ticked(split) and not any(rows.ticked(row) for row in covers)
    rows.tick(split, False)
    page.table.selectRow(5)
    assert all(name in str(page.why.why.facts) for name in names)


def test_omit_unticked_fields_even_when_their_song_is_sent(
    opened: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = opened.plex
    plex.merges = [desk._split("Cinder", "Pier")]
    preview, send = plex.preview_plex_sync, plex.execute_plex_sync
    left = {}

    def changed(paths, **options):
        result = preview(paths, **options)
        result["preview"]["comparisons"][0]["differences"]["date"] = ("1998", "1997")
        return result

    def record(paths, **options):
        left.update(options.get("leave_out", {}))
        return send(paths, **options)

    monkeypatch.setattr(plex, "preview_plex_sync", changed)
    monkeypatch.setattr(plex, "execute_plex_sync", record)
    page = opened.page
    page.compare()
    opened.ended()
    rows = page.table.rows
    # The merge starts unticked. Leave the date alone too.
    for row in page.review.sent:
        if row.chip == "date":
            rows.tick(row, False)
    page.apply_button.click()
    opened.ended()
    [spec] = opened.specs
    assert spec.title == "Update Plex for 3 tracks"
    assert [row.field for row in spec.rows] == ["Title"] * 3
    assert "undo verified fields" in spec.reversibility and not spec.problems
    assert "merges stay as they are" in spec.reversibility
    assert left[desk._path("Cinder")] == ["album_merge"]
    assert left[desk._path("Pier")] == ["album_merge"]
    assert left[desk._path(desk._NAMES[0])] == ["date"]


def test_local_parts_share_one_read_then_one_confirmation(
    parted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = []
    original = parted.plex.preview_plex_sync

    @contextmanager
    def group():
        events.append("open")
        yield
        events.append("close")

    def read(paths, **options):
        events.append((len(paths), options.get("refresh_catalog")))
        return original(paths, **options)

    monkeypatch.setattr(parted.plex, "plex_sync_comparison", group, raising=False)
    monkeypatch.setattr(parted.plex, "preview_plex_sync", read)
    _compare(parted)
    assert events == ["open", (2, True), (2, False), (2, False), "close"]
    parted.page.apply_button.click()
    parted.ended()
    assert len(parted.specs) == 1
    assert parted.plex.sent == [(_NAMES, "preview-4")]


def test_every_step_and_every_answer(qtbot: Any) -> None:
    from beatneat.ui.plex_sync_controller import counts_line

    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN, desk._CINDER)))
    page.table.rows.tick_all(True)
    page.begin("execute")
    page.progress("Settling Metadata", 9, 12)
    page._log("still_unrelated_after_unmatch")
    page._log(counts_line(9, 1, 0, 0))
    say = page.log.toPlainText()
    assert "Plex is still taking over the changes" in say
    assert "9 of 12" in page.run_line.progress_label.text()
    assert not any(code in say for code in ("_", "root scan", "fallback scan", "Metadata"))
    page.show_result(
        "Read back",
        verified=True,
        result={
            "track_count": 2,
            "attention_count": 1,
            "attention_items": [{"path": desk._path("Cinder"), "message": "Check the cover."}],
            "verification": {"items": [desk._item("Lantern Song"), desk._CINDER]},
        },
    )
    assert [(row.title, row.label) for row in page.review.rows] == [
        ("Cinder", "Needs you"),
        ("Lantern Song", "Updated"),
    ]


def test_stop_is_about_plex_only(opened: Any) -> None:
    from beatneat.ui.job_choices import answer_with

    page = opened.page
    page.table.rows.tick_all(True)
    page.begin("execute")
    with answer_with(cancel=False) as questions:
        page._cancel()
    [question] = questions
    assert question.text == "Stop now? What Plex already took over stays."
    assert "discard" not in question.detail and "Start" not in question.detail


@pytest.mark.parametrize("filtered", [False, True])
def test_open_without_a_selection_leads_to_library(
    opened: Any, monkeypatch: pytest.MonkeyPatch, filtered: bool
) -> None:
    window = opened.window
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 0)
    monkeypatch.setattr(selection, "selected_inventory_paths", lambda: ())
    monkeypatch.setattr(window.library_page, "_inventory_filtered", lambda: filtered)
    window.tools_wiring.open_plex_sync_scope()
    outcome = opened.page.outcome
    assert "selected" in outcome.message_label.text()
    assert ("filter" in outcome.message_label.text()) == filtered
    assert outcome.buttons[0].text() == "Choose tracks in Library"


def test_one_sentence_about_the_connection() -> None:
    from beatneat.ui import messages_tools_plex as words

    for line in (words.PLEX_SYNC_REFUSED(), words.PLEX_SYNC_NO_FOLDER(folder="/songs")):
        assert line.count(".") == 1 and "compar" in line
    assert words.PLEX_SYNC_UNREAD() == "Not compared yet"
    assert words.PLEX_ARTISTS_RIGHT() == "Matches"
    assert words.PLEX_ARTISTS_ABSENT_SHORT() == "Not in Plex yet"


def test_display_parts_never_issue_confirmation(tmp_path, monkeypatch):
    from tests.unit.automation.plex_library import Song, opened_library

    with opened_library(
        tmp_path, monkeypatch, [Song("Part", "East", plex={"title": "West"})]
    ) as lib:
        part = lib.service.preview_plex_sync(lib.paths, _display_only=True)
        assert part["preview"]["comparisons"]
        assert "confirmation_id" not in part and "preview_id" not in part
        assert not lib.service._plex_preview_cache


def test_all_ticked_large_folder_keeps_its_scan(parted, monkeypatch):
    from contextlib import nullcontext

    from tests.ui.test_v0910_sync_parts import _songs

    from beatneat.ui.plex_sync_form import FOLDERS
    from beatneat.ui.plex_sync_rows import not_compared_yet

    monkeypatch.setattr(parted.plex, "plex_sync_comparison", nullcontext, raising=False)
    page = parted.page
    page._count_tracks = None
    page._read_songs = lambda *_args: (_songs(), [])
    page.set_scope(3, (desk._FOLDER,))
    page.scope_cards.cards[FOLDERS].button.click()
    parted.ended()
    page.songs = not_compared_yet(_songs())
    parted.plex.same = set(_NAMES)
    monkeypatch.setattr(desk, "_NAMES", tuple(_NAMES))
    _compare(parted)
    assert page.review.folders == 1
    page.apply_button.click()
    parted.ended()
    assert parted.plex.roots == [[desk._FOLDER]]
    assert parted.specs[0].title == "Scan 1 folder in Plex"


def test_a_partial_album_move_must_be_resolved_before_sending(qtbot):
    page, _ = desk._page(qtbot)
    item = desk._item("Dawn", {"album": ("Beam", "Rays"), "album_artist": ("River", "Hill")})
    page.show_comparison(sync_review(desk._result(item)))
    page.table.rows.tick_all(True)
    page.table.rows.tick(page.review.sent[0], False)
    assert not page.apply_button.isEnabled()
    assert "Album Artist" in page.bar.why_label.text()


def test_done_does_not_clear_an_unticked_field(qtbot):
    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN)))
    page.table.rows.tick_all(True)
    page.table.rows.tick(page.review.sent[0], False)
    page.begin("execute")
    page.show_result(
        "Read back",
        verified=True,
        result={"track_count": 1, "verification": {"items": [desk._item("Lantern Song")]}},
    )
    assert page.outcome.tone == "neutral"
    assert "1 change" in page.summary.headline_label.text()


def test_large_confirmation_is_built_off_the_window_thread(parted, monkeypatch):
    import threading
    from contextlib import nullcontext

    from beatneat.ui import plex_sync_controller as sync

    monkeypatch.setattr(parted.plex, "plex_sync_comparison", nullcontext, raising=False)
    _compare(parted)
    prepare = sync.sync_confirmation
    calls = []

    def record(*args, **kwargs):
        calls.append(threading.current_thread() is threading.main_thread())
        return prepare(*args, **kwargs)

    monkeypatch.setattr(sync, "sync_confirmation", record)
    parted.page.apply_button.click()
    parted.ended()
    assert calls == [False]


def test_an_incomplete_part_cannot_become_a_match():
    from tests.ui.test_v0910_sync_parts import _songs

    from beatneat.ui.plex_sync_parts import compare_parts
    from beatneat.ui.plex_sync_rows import not_compared_yet

    songs = not_compared_yet(_songs())
    review, failure = compare_parts(
        songs,
        lambda paths, _tell: desk._result(desk._item(paths[0].stem)),
        lambda *_: None,
        stopped=lambda: False,
        show=lambda _: None,
        size=2,
    )
    assert failure and review is songs and not review.proven and not review.matching
