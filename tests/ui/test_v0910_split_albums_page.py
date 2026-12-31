"""0.9.10: what the page Sync to Plex says of an album that the update took apart.

The proof and the merge itself: ``tests/unit/automation/test_v0910_own_album_splits.py``."""

from typing import Any

import pytest
from tests.ui.test_v099d_plex_sync import _LANTERN, _item, _moves, _page, _parted, _path, _result

from beatneat.ui import messages_tools_plex as msg
from beatneat.ui.plex_sync_rows import cancelled_text, sync_review

_RELEASE = {"album_artist": "Mara Quill", "album": "Paper Moons"}
_IN_PIECES = msg.PLEX_SYNC_IN_PIECES(n=1)


def _split(together: bool, dates: bool = False) -> dict[str, Any]:
    return {
        "album_splits": [
            {
                "album_rating_key": "7",
                "release": _RELEASE,
                "source_paths": [_path("Lantern Song")],
                "together": together,
                "needs_one_date": dates,
            }
        ]
    }


def _done(page: Any, more: dict[str, Any]) -> str:
    page.show_comparison(sync_review(_result(_LANTERN)))
    page.table.rows.tick_all(True)
    page.begin("execute")
    result = {
        "track_count": 1,
        "attention_count": 0,
        "failed_count": 0,
        "verification": {"items": [_item("Lantern Song")]},
        **more,
    }
    page.show_result("Verified", verified=True, ending="done", result=result)
    return str(page.outcome.message_label.text())


def test_an_album_that_is_one_again_needs_nobody(qtbot: Any) -> None:
    page, _controller = _page(qtbot)

    assert msg.PLEX_SYNC_TOGETHER(n=1) in _done(page, _split(True))
    assert page.outcome.tone == "ok" and [row.kind for row in page.review.rows] == ["sent"]


@pytest.mark.parametrize(
    ("more", "said"),
    [
        (_split(False), _IN_PIECES),
        (_split(False, dates=True), msg.PLEX_SYNC_IN_PIECES_DATES(n=1)),
        (
            {"songs_apart": [{"path": _path("Lantern Song"), "release": _RELEASE}]},
            msg.PLEX_SYNC_OWN_ALBUM(n=1),
        ),
        (
            {
                "songs_apart": [
                    {"path": _path("Lantern Song"), "release": _RELEASE, "needs_one_date": True}
                ]
            },
            msg.PLEX_SYNC_OWN_ALBUM_DATE(n=1),
        ),
    ],
)
def test_an_album_in_pieces_is_no_all_clear(qtbot: Any, more: dict[str, Any], said: str) -> None:
    page, _controller = _page(qtbot)
    # The service's own check names the same album; the page says it once.
    skipped = {"release": _RELEASE, "source_paths": [_path("Lantern Song")], "message": "Why"}

    text = _done(page, {**more, "album_consolidation_skipped_items": [skipped]})

    assert said in text and msg.PLEX_SYNC_DONE_SPLIT(n=1) not in text
    assert page.outcome.tone == "neutral"
    assert page.summary.headline_label.text() == "1 result needs you"
    [row] = [row for row in page.review.rows if row.kind == "needs"]
    assert (row.title, row.where, row.label, row.why) == (
        "Paper Moons",
        "Mara Quill",
        msg.PLEX_SYNC_STILL_SPLIT(),
        said,
    )


def test_a_pause_and_a_cancel_say_it_too(qtbot: Any) -> None:
    page, controller = _page(qtbot)
    page.show_comparison(sync_review(_result(_LANTERN)))
    page.table.rows.tick_all(True)
    page.begin("execute")
    result = {"cancelled": True, "sent_paths": [_path("Lantern Song")], **_split(False)}
    controller.owned = True

    page.show_result("Paused", ending="paused", result=result)
    assert page.outcome.message_label.text() == _IN_PIECES and not page.outcome.isHidden()

    page.show_stopped(result, cancelled_text(result))
    assert _IN_PIECES in page.outcome.message_label.text()


def test_with_two_albums_of_that_name_the_row_names_none() -> None:
    """Both are compared along with the song, so that the last comparison says the same."""

    moved = _moves("Gull", "3")
    review = sync_review(_result(_parted("Cinder", "1"), _parted("Pier", "2"), moved))

    assert {row.joins for row in review.rows} == {""} and review.joined({2}) == {0, 1}
    assert not review.recheck({2}, review).changed
    one = sync_review(_result(_parted("Cinder", "1"), moved))
    assert {row.joins for row in one.rows if row.chip == "album"} <= {
        msg.PLEX_SYNC_JOINS(album="Paper Moons")
    }
    assert review.recheck({2}, one).changed == {2}, "now it would join one: ask again"


def test_the_piece_that_a_paused_update_left_is_no_news_for_the_rest() -> None:
    """The first song is in an album of its own by now. The others are sent, but don't join it."""

    shown = sync_review(_result(_moves("Cinder", "1"), _moves("Gull", "1")))
    again = sync_review(_result(_parted("Cinder", "9"), _moves("Gull", "1")))

    begun = shown.recheck({0, 1}, again, begun=[0])
    assert 1 not in begun.changed and begun.review.unjoined == {_path("Gull")}
    foreign = shown.recheck({0, 1}, again)
    assert 1 in foreign.changed and not foreign.review.unjoined
