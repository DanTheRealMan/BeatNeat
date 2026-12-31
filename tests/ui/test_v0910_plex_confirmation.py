"""A Plex update is limited to what was shown and what Plex reads back."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from tests.ui import test_v099d_plex_sync as desk
from tests.ui.test_v0910_sync_parts import _NAMES, _compare, parted
from tests.ui.test_v099d_plex_sync import opened

from beatneat.db.sync_tracks import PART, ListedTracks
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_parts import Sending, compare_parts, send_parts
from beatneat.ui.plex_sync_rows import Left, not_compared_yet, sync_review
from beatneat.ui.plex_sync_table import SyncRowsModel

__all__ = ["opened", "parted"]


def _preview(item, stamp=1):
    source = {"path": item["source_path"], "size_bytes": 100, "modified_time_ns": stamp}
    return desk._result(item, scope={"sources": [source]})


@pytest.mark.parametrize("change", ["tags", "source", "still_new", "missing", "target"])
def test_changed_after_yes_needs_a_new_yes(change):
    first = desk._PIER
    found = desk._item("Pier", {"title": ("Pier", "Hand edit")})
    if change == "target":
        first = dict(found, rating_key="1")
        found = dict(found, rating_key="2")
    shown = replace(sync_review(_preview(first))._slim(), cuts=(1,))
    if change in ("tags", "still_new"):
        if change == "still_new":
            found = first
        found = dict(found, expected={**found["expected"], "artist": "Other artist"})
    fresh = _preview(found, stamp=2 if change == "source" else 1)
    if change == "missing":
        fresh["preview"]["comparisons"] = []
    service = Mock()
    service.compare.return_value = fresh
    service.send.return_value = {}
    sent = send_parts(
        Sending(shown, shown.changing), service, lambda *_: None, stopped=lambda: False
    )
    assert sent.failure is None
    service.send.assert_not_called()
    assert sent.left == {0: Left.UNREAD if change == "missing" else Left.CHANGED}


@pytest.mark.parametrize("chosen", [0, 1])
@pytest.mark.parametrize("parent", ["other", "", None])
def test_a_cover_cannot_follow_a_track_to_an_unchecked_album(chosen, parent):
    items = [desk._new_cover("Bay", "10"), desk._new_cover("Pier", "20")]
    shown = replace(sync_review(desk._result(*items))._slim(), cuts=(2,))
    model = SyncRowsModel()
    model.set_review(shown)
    model.tick(shown.sent[1 - chosen], False)
    assert model.chosen == {chosen}
    target = items[1 - chosen]["artwork_rating_key"] if parent == "other" else parent
    moved = dict(items[chosen], artwork_rating_key=target)
    service = Mock()
    service.compare.return_value = desk._result(moved)
    service.send.return_value = {}
    path = items[chosen]["source_path"]
    for stopped in ({}, {"part_sent_paths": [path]}):
        sent = send_parts(
            Sending(shown, frozenset(model.chosen), stopped=stopped),
            service,
            lambda *_: None,
            stopped=lambda: False,
        )
        assert sent.failure is None
        service.send.assert_not_called()
        assert sent.left == {chosen: Left.CHANGED}


def test_changed_scan_neighbor_is_read_only_on_the_next_pass(opened, monkeypatch):
    plex = opened.plex
    plex.new.add("Pier")
    plex.same.add("Cinder")
    preview, send = plex.preview_plex_sync, plex.execute_plex_sync
    left = {}

    def compare(paths, **options):
        result = preview(paths, **options)
        for item in result["preview"]["comparisons"]:
            if item["expected"]["title"] == "Lantern Song":
                item["differences"]["date"] = ("1994", "1998")
        if len(plex.previews) > 6:
            raise ValueError("Repeated comparison")
        return result

    def record(paths, **options):
        left.update(options["leave_out"])
        return send(paths, **options)

    monkeypatch.setattr(plex, "preview_plex_sync", compare)
    monkeypatch.setattr(plex, "execute_plex_sync", record)
    desk._again(opened)
    page = opened.page
    page.table.rows.tick(next(row for row in page.review.sent if row.chip == "date"), False)
    plex.old["Lantern Song"] = "Another title"
    desk._update(opened)
    assert len(plex.previews) == 4
    [question] = opened.specs
    assert [row.track.split(" · ")[0] for row in question.rows] == ["Pier"]
    assert len(plex.sent) == 1
    assert {"title", "date", "album_merge"} <= set(left[desk._path("Lantern Song")])
    assert msg.PLEX_SYNC_LEFT_TRACKS(n=1) in page.outcome.message_label.text()


def test_scan_neighbor_with_a_later_title_keeps_its_own_ticks():
    names = ["Pier", *(f"Song {n}" for n in range(PART - 1)), "Lantern Song"]
    items = [
        dict(desk._PIER, expected={"title": "Pier", "artist": "River", "album": "River"}),
        *(
            desk._item(
                name,
                {"title": (name, "Old")},
                expected={"title": name, "artist": name, "album": name},
            )
            for name in names[1:-1]
        ),
        desk._LANTERN,
    ]
    by_path = {item["source_path"]: item for item in items}
    songs = ListedTracks.of((desk._path(n), n, n, n, n) for n in names)
    service = Mock()
    service.compare.side_effect = lambda paths, _: desk._result(*(by_path[str(p)] for p in paths))
    service.send.return_value = {}
    review, failure = compare_parts(
        not_compared_yet(songs), service.compare, Mock(), stopped=lambda: False, show=Mock()
    )
    assert not failure and len(review.cuts) == 2
    neighbor = desk._path("Lantern Song")
    review = review.excluding({neighbor: frozenset({"date"})})
    sent = send_parts(Sending(review, review.changing), service, Mock(), stopped=lambda: False)
    assert sent.done and not sent.failure and not sent.left
    first, last = service.send.call_args_list
    assert len(first.args[0]) == PART + 1
    assert {"title", "date", "album_merge"} <= set(first.args[2][neighbor])
    assert list(map(str, last.args[0])) == [neighbor] and last.args[2][neighbor] == ["date"]


def test_unlisted_changes_cannot_keep_the_page_comparing(opened, monkeypatch):
    plex = opened.plex
    preview = plex.preview_plex_sync

    def compare(paths, **options):
        result = preview(paths, **options)
        if len(plex.previews) > 5:
            raise ValueError("Repeated comparison")
        result["preview"]["comparisons"].append(desk._item("Extra", {"title": ("A", "B")}))
        return result

    monkeypatch.setattr(plex, "preview_plex_sync", compare)
    desk._update(opened)
    assert len(plex.previews) == 4 and not plex.sent and not opened.specs
    assert not opened.page.table.rows.chosen
    assert set(opened.page.table.rows.left.values()) == {msg.PLEX_SYNC_LIST_UNSTABLE()}


def test_unlisted_changes_do_not_blame_unchanged_songs_at_the_limit():
    shown = replace(sync_review(desk._result(desk._LANTERN, desk._PIER)), cuts=(2,))
    service = Mock()
    extra = desk._item("Extra", {"title": ("A", "B")})
    changed = desk._item("Lantern Song", {"title": ("A", "B")})
    service.compare.side_effect = [
        desk._result(changed, desk._PIER, extra),
        desk._result(desk._PIER, extra),
        desk._result(desk._PIER, extra),
    ]
    sent = send_parts(Sending(shown, shown.changing), service, Mock(), stopped=lambda: False)
    assert sent.done and not sent.failure and service.compare.call_count == 3
    assert sent.left == {0: Left.CHANGED, 1: Left.UNCONFIRMED}
    service.send.assert_not_called()


def test_no_track_key_fallback_for_an_unconfirmed_album():
    first = desk._new_cover("Bay", "")
    shown = sync_review(_preview(first))._slim()
    same = dict(first, artwork_rating_key=first["rating_key"])
    assert shown.recheck({0}, sync_review(_preview(same))).left == {0: Left.CHANGED}
    moved = dict(first, artwork_rating_key="20")
    assert shown.recheck({0}, sync_review(_preview(moved))).left == {0: Left.CHANGED}


def test_unchanged_tags_can_follow_a_new_listing():
    shown = sync_review(_preview(desk._PIER))._slim()
    found = sync_review(_preview(desk._item("Pier", {"title": ("Pier", "Hand edit")})))
    assert not shown.recheck({0}, found).left


def test_all_left_out_means_no_matches_and_no_read_back_time(qtbot):
    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN)))
    page.begin("execute")
    page.leave_out({0: Left.CHANGED})
    page.show_result("", verified=True, result={})
    text = page.outcome.message_label.text()
    assert msg.PLEX_SYNC_LEFT_TRACKS(n=1) in text
    assert msg.PLEX_SYNC_DONE(n=1) not in text
    assert "Read back from Plex at" not in text
    assert "Compare again" in text
    assert page.outcome.tone == "neutral"


def test_a_count_does_not_prove_a_match(qtbot):
    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN, desk._PIER)))
    page.begin("execute")
    match = desk._item("Lantern Song")
    result = {"track_count": 2, "verification": {"items": [match, match]}}
    page.show_result("", verified=True, result=result)
    text = page.outcome.message_label.text()
    assert msg.PLEX_SYNC_DONE_PART(confirmed=1, n=2) in text
    assert "Read back from Plex at" in text
    assert page.outcome.tone == "neutral"


def test_one_tick_never_walks_the_other_changes(qtbot):
    class Counted(tuple):
        visits = 0

        def __iter__(self):
            for row in super().__iter__():
                self.visits += 1
                yield row

    review = sync_review(desk._result(desk._LANTERN, desk._CINDER))
    rows = Counted(review.sent)
    model = SyncRowsModel()
    model.set_review(replace(review, sent=rows))
    model.tick_all(False)
    rows.visits = 0
    model.tick(rows[0], True)
    model.tick(rows[0], True)
    model.tick(rows[1], True)
    model.tick(rows[0], False)
    assert model.chosen == {0}
    model.tick(rows[1], False)
    assert not model.chosen
    assert rows.visits == 0
    model.tick_all(True)
    model.tick(rows[0], False)
    assert model.chosen == {0, 1}
    model.tick(rows[1], False)
    assert model.chosen == {1}


def test_ticks_follow_growth_and_only_visit_the_affected_album(qtbot):
    class Parts(tuple):
        visits = 0

        def __iter__(self):
            for part in super().__iter__():
                self.visits += 1
                yield part

    model = SyncRowsModel()
    model.set_review(sync_review(desk._result(desk._LANTERN)))
    model.tick_all(False)
    review = sync_review(desk._result(desk._LANTERN, desk._CINDER, desk._PIER))
    parts = Parts([(2, {0: ("a", "b"), 1: ("a", "b")}), (2, {2: ("c", "d")})])
    model.grow(replace(review, parts=parts))
    parts.visits = 0
    for index, on in [(0, True), (1, True), (2, False), (3, False), (1, False), (0, False)]:
        model.tick(review.sent[index], on)
        assert model.ticked_rows == sum(model.ticked(row) for row in review.sent)
        assert model.ticked_new == int(2 in model.chosen)
        assert model.parted == replace(review, parts=parts[:]).parted(model.chosen)
    assert parts.visits == 0


@pytest.mark.parametrize("matched", [True, False])
def test_parts_with_no_send_never_claim_a_read_back(parted, matched):
    _compare(parted)
    if matched:
        parted.plex.same.update(_NAMES)
    else:
        parted.plex.old.update(dict.fromkeys(_NAMES, "Hand edit"))
    page = parted.page
    page.apply_button.click()
    parted.ended()
    assert not parted.plex.sent
    text = page.outcome.message_label.text()
    assert "Read back from Plex at" not in text
    assert msg.PLEX_SYNC_DONE_KEPT() not in text
    if matched:
        assert msg.PLEX_SYNC_MATCHES(n=len(_NAMES)) in text
    else:
        assert msg.PLEX_SYNC_LEFT_NOTHING() in text
        assert msg.PLEX_SYNC_LEFT_TRACKS(n=len(_NAMES)) in text
        assert "Compare again" in text
