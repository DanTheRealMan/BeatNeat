"""0.8.65, no silent refusals in Review's approvals, cover search and server Apply (bus 0168/0169).

A control either can't be clicked when its action is unavailable, or says why
it is blocked. Each test below is one site that did nothing, or said only "Wait for the active
task", or a variant of Take over writing; each now says why, in the shared words. Invented names
only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0865_review_saved_covers import _library, _select, _window
from tests.ui.test_v0865_saved_cover_server_desktop import _server

from beatneat.providers.lastfm_top_tags import LASTFM_TAGS_ATTRIBUTION_HOLD
from beatneat.ui import review_page as review_page_module
from beatneat.ui.action_availability import server_read_only_reason
from beatneat.ui.review_approvals_controller import VALUES_NOT_READY
from beatneat.ui.server_review_apply import SERVER_JOB_WAITS

_RESEARCH_READS = "Available when research finishes reading this track."
_RECORDING = "Available when the approval being recorded finishes."

READ_ONLY_SENTENCE = "This window is read-only while the automation server writes."


def _research_reads(monkeypatch: pytest.MonkeyPatch, window: Any, song: Path) -> None:
    """Research is reading ``song`` now (a stand-in thread; undone before the window closes)."""

    monkeypatch.setattr(window, "_identification_thread", object(), raising=False)
    monkeypatch.setattr(
        window, "_identification_active_paths", frozenset({song.absolute()}), raising=False
    )


def _status(window: Any) -> str:
    status = window.review_page.review_action_status
    return f"{status.text()}\n{status.toolTip()}"


# -- approvals through the server: the shared read-only sentence ------------------------------


def test_approving_several_through_the_server_says_the_shared_read_only_sentence(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one", "two"), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _server(monkeypatch, window, session_factory, tmp_path)

    blocker = window.review_approvals_controller.selected_approval_server_blocker(2)

    assert blocker == f"{READ_ONLY_SENTENCE} Take over writing to approve several together."


def test_keeping_a_current_genre_through_the_server_says_the_shared_read_only_sentence(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0,))
    page = window.review_page
    page.lock_genre_field_checkbox.setChecked(False)
    monkeypatch.setattr(page.current_genre_chips, "kept_genres", lambda: ["Invented Folk"])

    blocker = window.review_approvals_controller.selected_approval_server_blocker(1)

    assert blocker is not None and blocker.endswith(server_read_only_reason("approve it"))


def test_keeping_several_as_is_through_the_server_says_the_shared_read_only_sentence(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one", "two"), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0, 1))

    window.review_approvals_controller.keep_selected_unresolved()

    assert server_read_only_reason("keep several as is together") in _status(window)


def test_keep_as_is_through_the_server_while_an_approval_records_names_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    writer = _server(monkeypatch, window, session_factory, tmp_path)
    _select(window, (0,))
    controller = window.review_approvals_controller
    monkeypatch.setattr(controller, "busy", lambda: True)

    controller.keep_selected_unresolved()  # before, nothing happened and nothing was said

    assert _RECORDING in _status(window)
    assert writer.calls == []


# -- edited values ------------------------------------------------------------------------------


def test_edit_values_while_an_approval_records_names_it(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    controller = window.review_approvals_controller
    monkeypatch.setattr(controller, "busy", lambda: True)

    controller.approve_selected_values()

    assert window.review_page.review_action_status.text() == _RECORDING
    assert window.review_page.review_inline_values.target is None


def test_approving_edited_values_without_a_note_says_what_is_missing(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    controller = window.review_approvals_controller
    controller.approve_selected_values()
    editor = window.review_page.review_inline_values
    assert editor.target is not None and not editor.ready()  # no note yet

    controller._approve_inline_values()

    assert window.review_page.review_action_status.text() == VALUES_NOT_READY
    assert editor.target is not None  # still open, to be completed


# -- Review > Last.fm tags ----------------------------------------------------------------------


def test_last_fm_tags_says_why_it_does_not_open(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, _songs = _library(tmp_path, ("one", "two"), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    page = window.review_page

    _select(window, (0, 1))
    page._open_review_lastfm_tags()
    assert page.review_action_status.text() == "Select one Review track to look up Last.fm tags."

    _select(window, (0,))
    monkeypatch.setattr(review_page_module, "lastfm_tags_attribution_ready", lambda: False)
    page._open_review_lastfm_tags()
    assert page.review_action_status.text() == LASTFM_TAGS_ATTRIBUTION_HOLD

    monkeypatch.setattr(review_page_module, "lastfm_tags_attribution_ready", lambda: True)
    window._user_settings = window._user_settings.model_copy(update={"genre_lastfm_tags": False})
    page._open_review_lastfm_tags()
    assert "Turn on Last.fm genre evidence in Settings" in page.review_action_status.text()


# -- the cover search and embed name the job they wait for -------------------------------------


def test_the_cover_search_names_the_job_reading_the_track(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)

    class _NoCovers:
        def __getattr__(self, _name: str) -> Any:
            raise RuntimeError("No cover provider in this test.")

    window = _window(
        qtbot,
        session_factory,
        tmp_path,
        online=True,
        artwork_service_factory=lambda _s: _NoCovers(),
    )
    _select(window, (0,))
    qtbot.waitUntil(lambda: window._cover_art_thread is None, timeout=10_000)
    _research_reads(monkeypatch, window, song)

    try:
        window.artwork_lookup_controller.lookup_selected_cover_art_metadata()
        text = window.review_page.cover_art_metadata_status.text()
    finally:
        monkeypatch.undo()  # the stand-in thread goes before the window closes

    assert text == _RESEARCH_READS


def test_embed_and_cover_choice_name_the_job_reading_the_track(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    _select(window, (0,))
    _research_reads(monkeypatch, window, song)
    controller = window.artwork_lookup_controller

    try:
        controller.update_artwork_write_actions()
        tooltip = window.review_page.embed_selected_artwork_button.toolTip()
        choice = controller._reviewer_artwork_unavailable()
    finally:
        monkeypatch.undo()  # the stand-in thread goes before the window closes

    assert tooltip == _RESEARCH_READS
    assert choice == _RESEARCH_READS


# -- the server's Apply and Undo ------------------------------------------------------------------


def test_the_server_apply_and_undo_say_why_they_do_not_start(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    session_factory, (song,) = _library(tmp_path, ("one",), same_tags=False)
    window = _window(qtbot, session_factory, tmp_path)
    changes = window.review_apply_controller._server_changes()
    status = window.review_page.review_action_status

    changes.start(())
    assert status.text().endswith("Select between one and 256 proposals to apply.")

    # This window holds writing: before, "The database writer changed".
    changes.start(((song, "invented-candidate"),))
    assert "This window holds writing now." in status.text()

    nobody: Any = None
    changes.undo("review.undo", "invented-operation", (), holder=nobody)
    assert status.text().endswith("Nothing to undo: the operation names no file.")

    monkeypatch.setattr(changes, "busy", lambda: True)
    changes.start(((song, "invented-candidate"),))
    assert status.text().endswith(SERVER_JOB_WAITS)
    status.setText("")
    changes.undo("review.undo", "invented-operation", (song,), holder=nobody)
    assert status.text().endswith(SERVER_JOB_WAITS)  # before, Undo did nothing


def test_the_shared_sentence_is_the_read_only_one() -> None:
    assert (
        server_read_only_reason("approve it")
        == f"{READ_ONLY_SENTENCE} Take over writing to approve it."
    )
