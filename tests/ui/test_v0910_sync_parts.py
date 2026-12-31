"""0.9.10: Sync to Plex compares and sends a library of any size, part after part. (It refused
more than 100,000 tracks.)"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from tests.ui import test_v099d_plex_sync as desk

from beatneat.db.sync_tracks import ListedTracks
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_parts import Sending, compare_parts, send_parts
from beatneat.ui.plex_sync_rows import (
    ALL,
    ARTIST_ITEM,
    MATCHES,
    UNREAD,
    Left,
    cancelled_review,
    cancelled_text,
    not_compared_yet,
    sync_review,
)

opened = desk.opened
_ALBUMS = ("Amber", "Birch", "Cedar")
_NAMES = [f"{album} {at}" for album in _ALBUMS for at in (1, 2)]


def _songs() -> ListedTracks:
    return ListedTracks.of(
        (desk._path(name), name, name[:-2], "Paper Moons", None) for name in _NAMES
    )


@pytest.fixture
def parted(opened: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The page with six tracks of three artists, and parts of two tracks."""

    for module in ("plex_sync_form", "plex_sync_controller"):
        monkeypatch.setattr(f"beatneat.ui.{module}.PART", 2)
    opened.page.songs = not_compared_yet(_songs())
    opened.plex.previews.clear()
    opened.plex.verify = True
    return opened


def _compare(parted: Any) -> None:
    parted.page.compare()
    parted.ended()
    parted.page.table.rows.tick_all(True)


def test_parts_say_what_one_comparison_of_all_tracks_says() -> None:
    items = [
        desk._item(name, {"title": (name, "Old")} if at % 3 else None, artwork_rating_key=name[:-2])
        for at, name in enumerate(_NAMES)
    ]
    items[4] = desk._item(_NAMES[4], {"artwork": ("present", "missing")}, artwork_rating_key="C")
    items[5] = desk._item(_NAMES[5], {"artwork": ("present", "missing")}, artwork_rating_key="C")
    by_path = {item["source_path"]: item for item in items}

    def result(paths: list[str]) -> dict[str, Any]:
        merge = {
            "album": "Birch",
            "plex_album_count": 2,
            "paths": [desk._path("Birch 1"), desk._path("Birch 2")],
        }
        artist = [path for path in paths if path.endswith("1.mp3")]
        return desk._result(
            *(by_path[path] for path in paths),
            album_split_merges=[merge] if merge["paths"][0] in paths else [],
            plex_artist_changes=[
                {"paths": artist, "plex_artist": "Old", "expected_album_artist": "New"}
            ],
        )

    whole = sync_review(result([desk._path(name) for name in _NAMES])).about(_songs())
    shown: list[int] = []
    parts, failure = compare_parts(
        not_compared_yet(_songs()),
        lambda paths, _progress: result([str(path) for path in paths]),
        lambda *_step: None,
        stopped=lambda: False,
        show=lambda review: shown.append(review.compared),
        size=2,
    )
    assert failure is None and shown == [2, 4, 6] and not parts.waiting

    def told(review: Any) -> Any:
        def named(tracks: Any) -> list[str]:
            return sorted(review.tracks[track].path for track in tracks)

        rows = sorted(
            (row.kind, row.title, row.label, row.after, *named(row.tracks)) for row in review.rows
        )
        linked = sorted(named(held) for held in set(review.linked.values()))
        return rows, linked, named(review.changing), named(review.apart), list(review.matching)

    assert told(parts) == told(whole)
    assert {chip: parts.count(chip) for chip in parts.chips} == {
        chip: whole.count(chip) for chip in whole.chips
    }
    assert parts.count(ARTIST_ITEM) == 1, "an artist of several parts is named once"


def test_a_long_list_is_compared_and_sent_in_parts_after_one_question(parted: Any) -> None:
    parted.plex.same = {"Birch 2"}
    page = parted.page
    _compare(parted)
    assert parted.plex.previews == [_NAMES[:2], _NAMES[2:4], _NAMES[4:]]
    assert page.review.compared == 6 and not page.review.waiting
    assert [page.review.count(chip) for chip in (ALL, MATCHES, UNREAD)] == [5, 1, 0]
    assert len(page.table.rows.chosen) == 5

    page.apply_button.click()
    parted.ended()
    [spec] = parted.specs
    assert len(spec.rows) == 5 and spec.steps[0] == msg.PLEX_SYNC_STEP_AGAIN()
    assert [names for names, _confirmation in parted.plex.sent] == [
        ["Amber 1", "Amber 2"],
        ["Birch 1"],
        ["Cedar 1", "Cedar 2"],
    ]
    assert page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE(n=5))


def test_what_changed_since_the_question_is_left_out(parted: Any) -> None:
    page = parted.page
    _compare(parted)
    parted.plex.old["Birch 1"] = "Someone changed it"
    page.apply_button.click()
    parted.ended()
    assert [names for names, _confirmation in parted.plex.sent] == [
        ["Amber 1", "Amber 2"],
        ["Birch 2"],
        ["Cedar 1", "Cedar 2"],
    ]
    assert list(page._left.values()) == [Left.CHANGED]
    assert msg.PLEX_SYNC_LEFT_TRACKS(n=1) in page.outcome.message_label.text()


def test_a_stopped_comparison_keeps_its_parts_and_goes_on(
    parted: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, plex, real = parted.page, parted.plex, parted.plex.preview_plex_sync

    def second_waits(paths: list[Path], **options: Any) -> dict[str, Any]:
        plex.hold = threading.Event() if paths[0].stem == "Birch 1" else None
        return dict(real(paths, **options))

    monkeypatch.setattr(plex, "preview_plex_sync", second_waits)
    page.compare()
    qtbot.waitUntil(lambda: page.review is not None and page.review.compared == 2, timeout=20_000)
    assert page.busy and page.table.model().rowCount() == 2, "the first part is listed meanwhile"
    parted.controller.sync_job.pause()
    parted.ended()
    assert page.paused and page.review.compared == 2

    monkeypatch.setattr(plex, "preview_plex_sync", second_waits)
    page.run_line.continue_button.click()
    qtbot.waitUntil(lambda: page.busy and plex.hold is not None, timeout=20_000)
    assert plex.previews[-1] == _NAMES[2:4], "it goes on where it stopped"
    parted.controller.sync_job.cancel()
    parted.ended()
    assert not page.paused and page.review.compared == 2
    assert page.compare_button.text() == "Compare the other 4 tracks"
    assert msg.PLEX_SYNC_REST_N(n=4) in page.summary.headline_label.text()
    assert page.apply_button.isEnabled(), "what was found can be sent"

    monkeypatch.setattr(plex, "preview_plex_sync", real)
    plex.hold = None
    _compare(parted)
    assert page.review.compared == 6 and not page.review.waiting


def test_a_failure_keeps_what_was_compared_before_it(
    parted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page, real = parted.page, parted.plex.preview_plex_sync

    def breaks(paths: list[Path], **options: Any) -> dict[str, Any]:
        if paths[0].stem == "Cedar 1":
            raise RuntimeError("Plex did not answer (synthetic).")
        return dict(real(paths, **options))

    monkeypatch.setattr(parted.plex, "preview_plex_sync", breaks)
    _compare(parted)
    assert page.review.compared == 4 and page.outcome.tone == "danger"
    assert msg.PLEX_SYNC_LISTED_SO_FAR() in page.outcome.message_label.text()


@pytest.mark.parametrize("matches", [{0, 1}, {0}, {1}])
def test_stopping_between_parts_does_not_count_existing_matches_as_sends(matches):
    items = [desk._item(name, {"title": (name, "Old")}) for name in _NAMES[:3]]
    shown = replace(sync_review(desk._result(*items))._slim(), cuts=(2, 3))
    service = Mock()
    service.compare.return_value = desk._result(
        *(desk._item(_NAMES[i]) if i in matches else items[i] for i in range(2))
    )
    service.send.return_value = {}
    stop = False

    def progress(done, *_):
        nonlocal stop
        stop = done == 2

    sent = send_parts(Sending(shown, shown.changing), service, progress, stopped=lambda: stop)
    assert sent.failure is None and not sent.done
    assert service.send.call_count == int(len(matches) < 2)
    paths = [item["source_path"] for item in items]
    for _ in range(2):
        result = sent.outcome
        assert result["sent_paths"] == [paths[i] for i in range(2) if i not in matches]
        assert result["unsent_paths"] == paths[2:]
        assert set(result["matched_before_send"]) == {paths[i] for i in matches}
        text = cancelled_text(result)
        assert f"Already matched in Plex ({len(matches)})." in text
        assert (msg.PLEX_SYNC_SENT_N(n=1) in text) == (len(matches) == 1)
        review = cancelled_review(result, shown)
        assert len(review.rows) == 3
        by_path = {review.tracks[row.tracks[0]].path: row.label for row in review.rows}
        for i in matches:
            assert by_path[paths[i]] == "Already matched in Plex"


def test_match_in_an_interrupted_part_is_counted_once_after_continue():
    first, second = desk._LANTERN, desk._CINDER
    shown = replace(sync_review(desk._result(first, second))._slim(), cuts=(2,))
    service = Mock()
    service.compare.return_value = desk._result(desk._item("Lantern Song"), second)
    service.send.return_value = {"cancelled": True}
    state = Sending(shown, shown.changing)
    for _ in range(2):
        state = send_parts(state, service, lambda *_: None, stopped=lambda: False)
        assert state.outcome["unsent_paths"] == [second["source_path"]]
        assert state.outcome["matched_before_send"] == [first["source_path"]]


@pytest.mark.parametrize("ending", ["cancel", "failure", "pause"])
def test_an_update_that_ends_early_says_what_became_of_each_track(
    parted: Any, qtbot: Any, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    page, plex, real = parted.page, parted.plex, parted.plex.execute_plex_sync
    _compare(parted)
    ends, job = [True], parted.controller.sync_job
    reached = threading.Event()

    def second_ends(paths: list[Path], **options: Any) -> dict[str, Any]:
        if paths[0].stem != "Birch 1" or not ends:
            return dict(real(paths, **options))
        ends.clear()
        if ending == "failure":
            raise RuntimeError("Plex did not answer (synthetic).")
        reached.set()
        while not options["is_cancelled"]():
            pass
        named = [str(path) for path in paths]
        return {
            "cancelled": True,
            "sent_paths": [],
            "part_sent_paths": named[:1],
            "unsent_paths": named[1:],
        }

    monkeypatch.setattr(plex, "execute_plex_sync", second_ends)
    page.apply_button.click()
    if ending != "failure":
        qtbot.waitUntil(reached.is_set, timeout=20_000)
        (job.pause if ending == "pause" else job.cancel)()
    parted.ended()
    if ending == "pause":
        assert page.paused
        assert page.review.ended and len(page.review.rows) == 6
        page.run_line.continue_button.click()
        parted.ended()
        assert [names[0] for names, _confirmation in plex.sent] == [
            "Amber 1",
            "Birch 1",
            "Cedar 1",
        ]
        assert len(parted.specs) == 1, "it was confirmed once"
        assert page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE(n=6))
        return
    said = page.outcome.message_label.text()
    assert msg.PLEX_SYNC_SENT_N(n=2) in said and len(page.review.rows) == 6
    if ending == "failure":
        assert said.startswith(msg.PLEX_SYNC_UPDATE_STOPPED())
        assert msg.PLEX_SYNC_PART_N(n=2) in said and msg.PLEX_SYNC_UNSENT_N(n=2) in said
        assert page.summary.headline_label.text() == msg.PLEX_SYNC_UPDATE_STOPPED()
    else:
        assert msg.PLEX_SYNC_PART_N(n=1) in said and msg.PLEX_SYNC_UNSENT_N(n=3) in said


def test_an_interrupted_request_does_not_include_an_already_matching_track():
    first, second = desk._LANTERN, desk._CINDER
    shown = replace(sync_review(desk._result(first, second))._slim(), cuts=(2,))
    service = Mock()
    service.compare.return_value = desk._result(desk._item("Lantern Song"), second)
    service.send.side_effect = RuntimeError("lost answer")
    service.reached.return_value = True
    state = send_parts(
        Sending(shown, shown.changing), service, lambda *_: None, stopped=lambda: False
    )
    assert state.outcome["matched_before_send"] == [first["source_path"]]
    assert state.outcome["part_sent_paths"] == [second["source_path"]]
