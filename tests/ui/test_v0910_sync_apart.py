"""What a sync of Plex names and leaves alone, and how a cancelled one ends (0.9.10).

From the hand test of Sync to Plex: every round offered another cover for the same album, ticked;
three artists that only Plex artist items can change were ticked and waited for; and after Cancel a
note said "Plex Sync verified" while the page called its last step done.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui import test_v099d_plex_sync as sync
from tests.ui.test_v099d_plex_sync import _item, _page, _path, _result, _Server

from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.plex_sync_rows import ALL, ARTIST_ITEM, OTHER_COVER, found_text, sync_review
from beatneat.ui.plex_sync_table import TICK
from beatneat.ui.tool_steps import PAGE_APPLY

opened = sync.opened  # the page in a window, compared

_CHOIR = {
    "artist_rating_key": "71",
    "plex_artist": "Salt March Quartet",
    "expected_album_artist": "Saltmarsh Choir",
    "paths": [_path("Processional"), _path("Ebb")],
}
_NAMED = {"album_artist": ("Saltmarsh Choir", "Salt March Quartet")}
_OTHER = {"files": 3, "files_with_the_cover": 2, "covers": 2, "chosen_by": "most_files"}


def _choir(**more: Any) -> dict[str, Any]:
    return _result(
        _item("Processional", dict(_NAMED)),
        _item("Ebb", {**_NAMED, "title": ("Ebb", "Eb")}),
        plex_artist_changes=[_CHOIR],
        **more,
    )


def test_an_artist_that_needs_plex_artist_items_is_named_once_and_never_sent() -> None:
    review = sync_review(_choir())

    [title, artist] = review.rows
    assert (title.label, title.left_out) == ("Title", "")
    assert (artist.title, artist.where, artist.plex_value) == (
        "Saltmarsh Choir",
        "2 tracks",
        "Salt March Quartet",
    )
    assert {key: len(rows) for key, rows in review.chips.items()} == {
        ALL: 1,
        "title": 1,
        ARTIST_ITEM: 1,
    }
    assert review.changing == {1}
    assert review.left_fields() == {
        _path("Processional"): ["album_artist"],
        _path("Ebb"): ["album_artist"],
    }


def test_plex_does_not_match_while_an_artist_waits() -> None:
    waits = _result(_item("Processional", dict(_NAMED)), plex_artist_changes=[_CHOIR])
    review = sync_review(waits)
    assert not review.changes_plex and not review.proven
    assert found_text(review) == msg.PLEX_SYNC_NOTHING_LEFT()


@pytest.mark.parametrize(
    ("chosen_by", "said"),
    [
        ("most_files", msg.PLEX_SYNC_WHY_COVER_MOST(n=2, total=3)),
        ("cover_file", msg.PLEX_SYNC_WHY_COVER_FILE()),
        ("plex", msg.PLEX_SYNC_WHY_COVER_PLEX()),
        ("first_file", msg.PLEX_SYNC_WHY_COVER_FIRST()),
    ],
)
def test_another_cover_than_the_albums_is_named_and_plex_matches(chosen_by: str, said: str) -> None:
    waltz = _item("Saucer Waltz", album_cover={**_OTHER, "chosen_by": chosen_by})
    review = sync_review(_result(waltz, _item("First Boil")))

    [row] = review.rows
    assert (row.kind, row.chip, row.why) == ("cover", OTHER_COVER, said)
    assert row.left_out and not review.changes_plex
    assert found_text(review) == msg.PLEX_SYNC_MATCHES(n=2)


def test_the_page_opens_on_what_stays_and_leads_to_the_tool_for_it(qtbot: Any) -> None:
    asked: list[tuple[str, str]] = []

    def actions(path: Path, row: Any) -> tuple[Any, ...]:
        asked.append((path.stem, row.kind))
        return ()

    page, _controller = _page(qtbot, row_actions=actions)
    waltz = _item("Saucer Waltz", album_cover=_OTHER)
    page.show_comparison(sync_review(_result(waltz)))
    assert page.chips.value() == OTHER_COVER and asked[-1] == ("Saucer Waltz", "cover")
    assert msg.PLEX_SYNC_OTHER_COVERS_N(n=1) in page.summary.note_label.text()
    tick = page.table.model().index(0, TICK)
    assert tick.data(Qt.ItemDataRole.CheckStateRole) is None

    page.show_comparison(sync_review(_choir()))
    assert msg.PLEX_SYNC_APART_N(n=1) in page.summary.note_label.text()
    page.chips.buttons[ARTIST_ITEM].click()
    assert asked[-1] == ("", "artist")


@pytest.mark.parametrize("way", ["here", "server"])
@pytest.mark.parametrize("scope", ["tracks", "folders"])
def test_the_update_says_what_it_leaves_and_names_the_artist_at_the_end(
    opened: Any, monkeypatch: pytest.MonkeyPatch, way: str, scope: str
) -> None:
    page, plex = opened.page, opened.plex
    artist = {**_CHOIR, "paths": [_path("Pier")]}
    left: list[Any] = []

    def preview(paths: list[Path], **_options: Any) -> dict[str, Any]:
        items = [
            _item(path.stem, {"title": (path.stem, "Old"), **(_NAMED if name == "Pier" else {})})
            for path in paths
            for name in (path.stem,)
        ]
        changes = [artist] if any(path.stem == "Pier" for path in paths) else []
        return _result(*items, confirmation="one", plex_artist_changes=changes)

    def execute(paths: list[Path], *, leave_out: Any = None, **_options: Any) -> dict[str, Any]:
        left.append(leave_out)
        items = [{"source_path": _path(name), "status": "synchronized"} for name in sync._NAMES]
        return {"track_count": 3, "verification": {"items": items}}

    class Server(_Server):
        def run_operation(
            self, operation: str, arguments: dict[str, Any], **_options: Any
        ) -> dict[str, Any]:
            paths = [Path(_path(name)) for name in sync._NAMES]
            if operation.endswith("preview"):
                return preview(paths)
            return execute(paths, leave_out=arguments.get("leave_out"))

    three = [Path(_path(name)) for name in sync._NAMES]
    monkeypatch.setattr(plex, "preview_plex_sync", preview)
    monkeypatch.setattr(plex, "preview_plex_folder_sync", lambda _roots, **_o: preview(three))
    monkeypatch.setattr(plex, "execute_plex_sync", execute)
    monkeypatch.setattr(plex, "execute_plex_folder_sync", execute)
    if way == "server":
        _use_server(opened, monkeypatch, Server(plex))
    roots = (sync._FOLDER,) if scope == "folders" else ()
    opened.controller.preview_tool_scope(page, scope == "folders", roots)
    opened.ended()
    page.apply_button.click()
    opened.ended()

    assert left == [{_path("Pier"): ["album_artist"]}]
    row, *songs = page.review.rows
    assert [song.label for song in songs] == ["Updated", "Updated", "Needs you"]
    assert (row.kind, row.after) == ("artist", "Needs Plex artist items")
    said = page.outcome.message_label.text()
    assert msg.PLEX_SYNC_DONE_PART(confirmed=2, n=3) in said
    assert msg.PLEX_SYNC_APART_N(n=1) in said
    assert page.outcome.tone == "neutral"
    [button] = page.why.buttons
    assert button.text() == msg.PLEX_SYNC_OPEN_ARTISTS()


def test_the_question_names_an_online_match_that_may_go(opened: Any) -> None:
    from beatneat.ui.plex_sync_confirm import sync_confirmation

    ordinary = sync_review(_result(_item("Ebb", dict(_NAMED))))
    assert msg.PLEX_SYNC_CONFIRM_MATCH() in sync_confirmation(ordinary).summary
    assert msg.PLEX_SYNC_CONFIRM_MATCH() not in sync_confirmation(opened.page.review).summary


# Cancel -------------------------------------------------------------------------------------------


def _use_server(opened: Any, monkeypatch: pytest.MonkeyPatch, server: Any) -> None:
    holder = LeaseHolder("Synthetic server", 1, "synthetic:1:token")
    monkeypatch.setattr(opened.window.writer_lease_controller, "tool_server_holder", lambda: holder)
    monkeypatch.setattr(
        opened.controller,
        "_new_sync_service",
        lambda: _SyncService(lambda: opened.plex, server_factory=lambda: server),
    )


@pytest.mark.parametrize("way", ["here", "server"])
def test_a_cancelled_update_names_what_was_sent_and_is_never_verified(
    opened: Any, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    page, offered, reached = opened.page, [], []
    monkeypatch.setattr(opened.window.shell, "offer_duplicate_plex_refresh", offered.append)
    result = {
        "status": "cancelled",
        "cancelled": True,
        "targeted_scan_count": 1,
        "metadata_update_count": 2,
        "sent_paths": [_path("Lantern Song")],
        "part_sent_paths": [_path("Cinder")],
        "unsent_paths": [_path("Pier")],
    }

    def execute(_paths: list[Path], *, is_cancelled: Any, **_options: Any) -> dict[str, Any]:
        reached.append(1)
        while not is_cancelled():
            time.sleep(0.01)
        return result

    class Server(_Server):
        def run_operation(
            self, operation: str, arguments: dict[str, Any], **options: Any
        ) -> dict[str, Any]:
            if operation.endswith("preview"):
                return super().run_operation(operation, arguments, **options)
            reached.append(1)
            while options["control"]() != "cancel":
                time.sleep(0.01)
            return {**result, "desktop_cancelled": True, "desktop_paused_run_id": None}

    monkeypatch.setattr(opened.plex, "execute_plex_sync", execute)
    if way == "server":
        _use_server(opened, monkeypatch, Server(opened.plex))
        page.compare_button.click()
        opened.ended()
    opened.controller.apply_tool_preview(page)
    sync_wait(opened, reached)
    assert opened.controller.sync_job.cancel()
    opened.ended()

    said = page.outcome.message_label.text()
    assert said == " ".join(
        (
            "Cancelled.",
            "1 track was sent to Plex.",
            "1 track was sent in part.",
            "1 track was not sent.",
            "Compare again to see what Plex took over.",
        )
    )
    assert [(row.title, row.after) for row in page.review.rows] == [
        ("Pier", "Not sent"),
        ("Cinder", "Sent in part"),
        ("Lantern Song", "Sent to Plex"),
    ]
    assert offered == [] and "verified" not in opened.window.status_label.text()
    assert page.steps.current == PAGE_APPLY and page.steps.stopped
    assert page.steps.fact(PAGE_APPLY) == "Cancelled"
    assert not page.apply_button.isEnabled() and page.compare_button.isEnabled()

    before = len(opened.plex.previews)
    page.outcome.buttons[0].click()  # Compare again
    opened.ended()
    assert len(opened.plex.previews) == before + 1 and page.review.changing == {0, 1, 2}


def sync_wait(opened: Any, reached: list[int]) -> None:
    from PySide6.QtTest import QTest

    end = time.monotonic() + 20
    while not reached and time.monotonic() < end:
        QTest.qWait(20)
    assert reached
