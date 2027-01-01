"""The list and the question follow the person's choices in Sync to Plex."""

import threading
from typing import Any

from tests.ui import test_v099d_plex_sync as desk
from tests.ui.test_v099d_plex_sync import opened as opened
from tests.unit.automation.plex_library import Song, opened_library

from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_parts import _slim
from beatneat.ui.plex_sync_rows import left_of_comparison, read_back, sync_review
from beatneat.ui.tool_steps import PAGE_REVIEW


def test_result_keeps_the_question_count_with_one_unconfirmed_song(opened, monkeypatch):
    page, plex = opened.page, opened.plex
    plex.verify = True
    execute = plex.execute_plex_sync

    def send(paths, **options):
        result = execute(paths, **options)
        result["metadata_update_count"] = 8
        result["verification"]["items"][0]["full_comparison_differences"] = {"date": ["a", "b"]}
        return result

    monkeypatch.setattr(plex, "execute_plex_sync", send)
    desk._untick(page, 2)
    page.apply_button.click()
    opened.ended()
    page.outcome.log_button.click()
    assert opened.specs[0].title == "Update Plex for 2 tracks"
    said = page.outcome.message_label.text()
    assert "Plex confirmed the chosen changes for 1 of 2 tracks." in said
    assert "1 track was not sent." in said and "would change" not in said
    assert page.steps.fact(PAGE_REVIEW) == "2 of 3 tracks chosen"
    assert "8 updates" not in page.log.toPlainText()


def test_new_comparison_forgets_the_search_even_after_the_timer_fired(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN, desk._CINDER)))
    page.search.setText("Lantern")
    qtbot.waitUntil(lambda: page.table.rows.searching)
    page.begin("preview")
    page.show_comparison(sync_review(desk._result(desk._CINDER)))
    assert not page.search.text()
    assert not page.table.rows.searching
    assert [row[0] for row in desk._shown(page)] == ["Cinder"]


def test_only_chosen_songs_count_even_when_plex_reads_others(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN, desk._CINDER, desk._WHARF))
    page.show_comparison(review)
    assert page.bar.selection_label.text() == "2 of 2 tracks chosen"
    assert page.apply_button.text() == "Update Plex for 2 tracks…"
    assert page.summary.headline_label.text() == "2 tracks would change in Plex"
    question = sync_confirmation(review)
    assert question.title == "Update Plex for 2 tracks"
    assert "3 changes" not in question.summary
    page.begin("execute")
    assert page.summary.headline_label.text() == question.title
    page._log("Enriching Artists · Requested Plex Artist enrichment · 157 · 5/7 · ETA 2s")
    assert "157" not in page.log.toPlainText()
    page.show_result(
        "Read back",
        verified=True,
        result={
            "track_count": 3,
            "verification": {"items": [desk._item("Lantern Song"), desk._item("Wharf")]},
        },
    )
    assert {row.title for row in page.review.rows} == {"Cinder", "Lantern Song"}
    assert next(row for row in page.review.rows if row.title == "Cinder").kind == "needs"


def test_changes_and_new_tracks_start_ticked(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    page.show_comparison(sync_review(desk._result(desk._LANTERN, desk._PIER)))
    assert page.table.rows.chosen == {0, 1}
    assert not page.table.rows.off
    assert page.apply_button.isEnabled()


def test_a_necessary_folder_scan_names_unticked_fields_on_a_chosen_track(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN, desk._PIER))
    page.show_comparison(review)
    rows = page.table.rows
    rows.tick(next(row for row in review.sent if row.chip == "date"), False)
    assert rows.chosen == {0, 1}
    partial = review.excluding(rows.omissions())
    spec = sync_confirmation(partial)
    assert any("Lantern Song" in line and "Date" in line for line in spec.problems)


def test_discovery_does_not_warn_about_an_unrelated_folder() -> None:
    elsewhere = str(desk._FOLDER.parent / "Elsewhere" / "Pier.mp3")
    review = sync_review(desk._result(desk._LANTERN, {**desk._PIER, "source_path": elsewhere}))
    partial = review.excluding({desk._path("Lantern Song"): frozenset({"date"})})
    assert not any("Lantern Song" in line for line in sync_confirmation(partial).problems)


def test_unticked_neighbor_is_read_only_when_plex_must_scan_its_folder(qtbot: Any) -> None:
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN, desk._PIER))
    page.show_comparison(review)
    page.table.rows.tick_all(False)
    page.table.rows.tick(review.sent[-1], True)
    asked = review.excluding(page.table.rows.omissions())
    assert asked.scan_neighbors({1}) == {0}
    assert set(asked.left_fields()[desk._path("Lantern Song")]) == {
        "title",
        "date",
        "artist",
        "album_artist",
        "album",
        "artwork",
        "album_merge",
    }
    assert [row.title for row in asked.sent] == ["Pier"]


def test_scanning_a_neighbor_does_not_clear_its_unticked_date(qtbot, tmp_path, monkeypatch):
    songs = (Song("North", "First", plex=None), Song("North", "Second", plex={"date": "2003"}))
    with opened_library(tmp_path, monkeypatch, songs) as library:
        preview = library.service.preview_plex_sync(library.paths)
        review = sync_review(preview)
        page, _ = desk._page(qtbot, tracks=2)
        page.show_comparison(review)
        rows = page.table.rows
        rows.tick(next(row for row in review.sent if row.chip == "date"), False)
        plan = review.excluding(rows.omissions())
        assert len(rows.chosen) == 1 and plan.scan_neighbors(rows.chosen)
        assert any("Second" in line for line in sync_confirmation(plan).problems)
        page.begin("execute")
        result = library.service.execute_plex_sync(
            library.paths,
            confirmation_id=preview["preview_id"],
            merges_confirmed=True,
            leave_out=plan.left_fields(),
        )
        assert library.changes() == {"Second": {"date"}}
        assert left_of_comparison(result, review, rows.chosen)[1]
        assert str(library.path("Second")) not in read_back(result, review).matched
        page.show_result("Finished", verified=True, ending="done", result=result)
        assert page.summary.headline_label.text() != msg.PLEX_SYNC_DONE_CLEAR()
        assert page.outcome.tone == "neutral"
        [skipped] = [row for row in page.review.rows if row.title == "Second"]
        assert skipped.kind == "needs" and skipped.label == "Date" and "Skipped" in skipped.after


def test_a_verified_title_in_a_part_keeps_the_skipped_date_visible(qtbot):
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN))
    page.show_comparison(review)
    page.table.rows.tick(next(row for row in review.sent if row.chip == "date"), False)
    page.begin("execute")
    item = desk._item("Lantern Song", full_comparison_differences={"date": ["1994", "1998"]})
    receipt = {"path": item["source_path"], "field": "title", "state": "verified"}
    result = _slim({"verification": {"items": [item]}, "sync_rows": [receipt]})
    page.show_result("Finished", verified=True, ending="done", result=result)
    assert [(row.label, row.kind) for row in page.review.rows] == [
        ("Title", "sent"),
        ("Date", "needs"),
    ]
    assert "Skipped" in page.review.rows[-1].after
    assert item["source_path"] not in read_back(result, review).matched


def test_an_unticked_song_outside_the_scan_is_listed_as_skipped(qtbot):
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN, desk._CINDER))
    page.show_comparison(review)
    page.table.rows.tick(next(row for row in review.sent if row.chip == "artwork"), False)
    page.begin("execute")
    result = {"verification": {"items": [desk._item("Lantern Song")]}}
    page.show_result("Finished", verified=True, ending="done", result=result)
    [skipped] = [row for row in page.review.rows if row.title == "Cinder"]
    assert skipped.kind == "needs" and "Skipped" in skipped.after


def test_activity_and_page_advance_together(opened: Any, qtbot: Any, monkeypatch: Any) -> None:
    page, window = opened.page, opened.window
    finish = threading.Event()
    original = opened.plex.execute_plex_sync

    def send(*args: Any, progress: Any, **options: Any) -> Any:
        progress(1, 3, "Updating")
        progress(2, 3, "Updating")
        finish.wait(10)
        return original(*args, **options)

    monkeypatch.setattr(opened.plex, "execute_plex_sync", send)
    page.apply_button.click()
    try:
        qtbot.waitUntil(lambda: page.phase == "execute" and page._progress_count == (2, 3))
        assert "67%" in page.run_line.progress_label.text()
        line = window.job_surface_controller.strip_jobs.text()
        assert "2 of 3 tracks" in line and "67%" in line
        assert "Writing a tool" not in line
    finally:
        finish.set()
        opened.ended()


def test_sync_preset_limits_first_ticks_and_never_merges(qtbot):
    page, _ = desk._page(qtbot)
    review = sync_review(desk._result(desk._LANTERN, desk._CINDER))
    for choice in ("covers", "tags", "custom"):
        page.compare_preset.setCurrentIndex(page.compare_preset.findData(choice))
        page.show_comparison(review)
        for row in review.sent:
            assert page.table.rows.ticked(row) == (
                row.kind != "split"
                and choice != "custom"
                and (row.chip == "artwork") == (choice == "covers")
            )
        assert page.exclusions.text()


def test_excluded_date_drift_needs_fresh_evidence():
    from beatneat.ui.plex_sync_form import excluded_drift

    before = sync_review(desk._result(desk._LANTERN))
    path = before.tracks[0].path
    off = {(0, "date")}
    assert not excluded_drift(before, off, {})
    result = {
        "verification": {
            "items": [
                {
                    "source_path": path,
                    "status": "different",
                    "full_comparison_differences": {"date": ["2001", "2004"]},
                }
            ]
        }
    }
    assert "2004" in excluded_drift(before, off, result)[0]
    assert not excluded_drift(before, set(), result)


def test_settings_return_rechecks_same_tracks_without_reselecting_exclusions(qtbot):
    page, controller = desk._page(qtbot, tracks=2)
    page.show_comparison(sync_review(desk._result(desk._LANTERN, desk._CINDER)))
    row = next(r for r in page.review.sent if r.kind != "split")
    path = page.review.tracks[row.tracks[0]].path
    page.table.rows.tick(row, False)
    page.settings_changed("both")
    assert page.review is None and not page.apply_button.isEnabled()
    page.rebuild_if_needed()
    page.rebuild_if_needed()
    assert controller.compared == [(False, (), 2, False)]
    page.show_comparison(sync_review(desk._result(desk._CINDER, desk._LANTERN)))
    assert (path, row.chip) in {(page.review.tracks[n].path, key) for n, key in page.table.rows.off}
    assert not controller.applied


def test_parts_keep_verified_changes_to_excluded_dates_and_covers():
    from beatneat.ui.plex_sync_form import excluded_drift

    first = desk._item("Song", {"date": ["2001", "1995"], "artwork": ["present", "missing"]})
    before = sync_review(desk._result(first))._slim()
    off = {(0, "date"), (0, "artwork")}
    item = desk._item(
        "Song",
        full_comparison_differences={
            "date": ["2001", "2004"],
            "artwork": ["present", "present · different Plex image"],
        },
    )
    result = _slim({"verification": {"items": [item]}})
    changes = excluded_drift(before, off, result)
    assert len(changes) == 2 and "2004" in " ".join(changes)
    assert not excluded_drift(before, set(), result)
    matched = desk._item("Song", expected={"date": "2001"}, full_comparison_differences={})
    result = _slim({"verification": {"items": [matched]}}, {matched["source_path"]: ["date"]})
    assert "2001" in excluded_drift(before, off, result)[0]


def test_incomplete_or_conflicting_readback_cannot_prove_drift():
    from beatneat.ui.plex_sync_form import excluded_drift

    first = desk._item("Song", {"artwork": ["present", "missing"]})
    before = sync_review(desk._result(first))
    item = desk._item(
        "Song",
        full_comparison_differences={"artwork": ["present", "present · different Plex image"]},
    )
    for items in (
        [{**item, "not_compared": {"artwork": "no_answer"}}],
        [{**item, "full_comparison_status": "unknown"}],
        [item, {**item, "full_comparison_differences": {"artwork": ["present", "missing"]}}],
    ):
        assert excluded_drift(before, {(0, "artwork")}, {"verification": {"items": items}}) == []
