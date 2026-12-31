"""Text and counts follow the selection made on the tool page."""

from pathlib import Path

import pytest
from tests.ui import test_v099i_genres as genres
from tests.ui import test_v099k_cover_facts as covers
from tests.ui import test_v099l_musicbrainz_check as matches

from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_SCOPE

SONGS = (Path("Music/One.mp3"), Path("Music/Two.mp3"))


@pytest.mark.parametrize("tool", ["genres", "covers", "matches"])
def test_scope_follows_the_card_in_both_directions(tool, qtbot, monkeypatch):
    if tool == "genres":
        page = genres.make(qtbot, genres.Service())
    elif tool == "covers":
        page = covers._page(qtbot, monkeypatch)
        page._on_coverage("coverage", covers._coverage(147, 147))
    else:
        status = {**matches._LIBRARY, "match_age": "every_match"}
        page = matches._page(
            qtbot, matches._job(matches.FakeService()), matches._Call(status), matches._Call({})
        )
        page.show()
    page.open_selection(SONGS)
    page.songs.cards["all"].button.click()
    assert page.steps.fact(PAGE_SCOPE) in {
        "The whole library",
        "Tracks without cover facts",
        "Every match",
    }
    page.songs.cards["selected"].button.click()
    assert page.steps.fact(PAGE_SCOPE) == "Selected in Library (2)"
    note = page.summary.note_label.text()
    assert "every track" not in note and "456" not in note and "1,234" not in note
    if tool == "matches":
        assert "musicbrainz.org" in note
    if tool == "covers":
        assert not page.card.isVisible()


def test_selected_match_result_uses_the_job_counts(qtbot):
    status = {
        **matches._FOUND,
        "library": {**matches._LIBRARY["library"], "unavailable_due_count": 7},
        "counts": {"matched_count": 2, "checked_count": 2, "outcomes": {"unchanged": 2}},
        "waiting_count": 0,
    }
    job = matches._job(matches.FakeService())
    page = matches._page(qtbot, job, matches._Call(status), matches._Call({}))
    page.show()
    page.open_selection(SONGS)
    job.run.update(run_id=matches._RUN, arguments={"scope": {"paths": list(map(str, SONGS))}})
    page.songs.cards["all"].button.click()
    page.songs.cards["selected"].button.click()
    assert page.card.isVisible()
    assert "Checked 2 of 2" in page.card.note_label.text()
    assert page.steps.fact(PAGE_CHECK) == "2 tracks"


def test_selected_cover_read_keeps_library_gaps_out_of_the_result(qtbot, monkeypatch):
    page = covers._page(qtbot, monkeypatch)
    coverage = {**covers._coverage(147, 147), "gone": 4}
    page._on_coverage("coverage", coverage)
    page.open_selection(SONGS)
    calls = []
    monkeypatch.setattr(page._job, "start_or_continue", lambda _, args: calls.append(args))
    page.start_button.click()
    assert calls == [{"paths": list(map(str, SONGS)), "reread": True}]
    result = {"selected": 2, "stored": 2, "by_outcome": {"picture": 2}, "coverage": coverage}
    page._run_ended({"status": "completed", "result": result})
    assert "4 files" not in page.outcome.message_label.text()
    assert page.steps.fact(PAGE_CHECK) == "2 read"
    page.songs.cards["all"].button.click()
    assert page.card.isVisible()
