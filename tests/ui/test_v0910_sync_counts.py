"""0.9.10: Sync to Plex counts every track once, and a file out of reach is an answer of its own:
neither a match nor a file that is gone."""

from __future__ import annotations

from typing import Any

import pytest
from tests.ui.test_v0910_sync_songs import FOLDERS, MUSIC, WAIT_MS, _item, _Library, _page

from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_rows import Left, left_out_text, needs_review, read_back, sync_review

_PATHS = [str(MUSIC / f"{at:06d}.mp3") for at in range(3)]


def _review(*items: dict[str, Any], **more: Any) -> Any:
    return sync_review({"preview": {"comparisons": list(items)}, **more})


@pytest.mark.parametrize("cover_unread", [True, False])
def test_a_track_with_two_open_answers_is_taken_off_once(qtbot: Any, cover_unread: bool) -> None:
    """One of two tracks waits for Plex artist items, and its cover was not read back: the other
    one still matches."""

    items = [_item(path) for path in _PATHS[:2]]
    # Both tracks had a chosen title. An already matching bystander is never an update.
    before = _review(
        *(_item(path, {"title": ("Current", "Previous")}) for path in _PATHS[:2]),
        plex_artist_changes=[
            {"paths": _PATHS[:1], "plex_artist": "Old", "expected_album_artist": "New"}
        ],
    )
    gap = {"check": "artwork", "reason": "no_answer", "paths": _PATHS[:1], "count": 1}
    result = {
        "track_count": 2,
        "verification": {"items": items},
        "not_compared": [gap] if cover_unread else [],
    }
    back = read_back(result, before)
    assert (len(back.unread), len(back.artists), back.open) == (int(cover_unread), 1, 1)

    page, controller = _page(qtbot, _Library(Music=2))
    controller.free = False
    page.scope_cards.cards[FOLDERS].button.click()
    qtbot.waitUntil(lambda: page.songs is not None, timeout=WAIT_MS)
    page.show_comparison(before)
    page.table.rows.tick_all(True)
    page.begin("execute")
    page.show_result("Finished", verified=True, ending="done", result=result)
    assert page.outcome.message_label.text().startswith(msg.PLEX_SYNC_DONE_PART(confirmed=1, n=2))


def test_a_track_out_of_reach_is_no_match_and_has_its_own_count() -> None:
    shown = _review(*(_item(path, {"title": ("New", "Old")}) for path in _PATHS))
    fresh = _review(
        _item(_PATHS[0], {"title": ("New", "Old")}),
        _item(_PATHS[2]),
        not_compared=[
            {"check": "tags", "reason": "not_reached", "paths": _PATHS[1:2], "count": 1},
            {"check": "tags", "reason": "unreadable", "paths": _PATHS[2:], "count": 1},
        ],
    )
    again = shown.recheck({0, 1, 2}, fresh)
    assert not again.matched
    assert again.left[1] is Left.AWAY and again.away == {1}
    assert set(again.left) == {1, 2}

    left = {1: Left.AWAY, 2: Left.UNREAD}
    assert left_out_text(shown, left) == (
        f"{msg.PLEX_SYNC_LEFT_UNREAD(n=1)} {msg.PLEX_SYNC_LEFT_AWAY(n=1)}"
    )
    rows = needs_review({}, shown, left).rows
    assert [row.after for row in rows] == ["File out of reach", "Could not be compared again"]


def test_the_list_says_out_of_reach_not_missing() -> None:
    gap = {"check": "tags", "reason": "not_reached", "paths": _PATHS[:1], "count": 1}
    review = _review(_item(_PATHS[1]), not_compared=[gap])
    [row] = [row for row in review.rows if row.kind == "unread"]
    assert row.left_out == "File out of reach" and "could not reach this file" in row.why
    assert len(review.away) == 1 and not review.proven
