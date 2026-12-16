"""Affected Review changes always show their risk in the existing confirmation."""

from contextlib import closing

import pytest
from PySide6.QtWidgets import QPushButton
from tests.ui.test_uat_workflow import _select_and_approve
from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved, _idle, _window
from tests.ui.test_v0864_kodi_notes_ui import _confirmations, _record
from tests.unit.application.test_t1099_move_warnings import connected

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.ui import filename_rename_controller, review_apply_controller
from beatneat.ui.filename_rename_controller import rename_job_conflict
from beatneat.ui.server_history import HistoryNotices


@pytest.mark.parametrize("kind", ["single", "bulk", "rename"])
def test_one_confirmation_even_when_apply_is_immediate(qtbot, tmp_path, monkeypatch, kind):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-history-prompt")
    source = seed.source_path
    settings = dict(
        path_update_mode="standardized" if kind != "single" else "keep_current",
        naming_template="{artist} - {title}.mp3",
        apply_changes_immediately=True,
        media_server_emby=connected(seed.media_directory),
        media_server_jellyfin=connected(seed.media_directory),
    )
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({**settings, "backup_directory": str(seed.backup_directory)})
        if kind == "bulk":
            first = _approved(service, seed, "One.mp3", "New One", "New Album")
            second = _approved(service, seed, "Two.mp3", "New Two", "New Album")
    shown = _confirmations(
        monkeypatch,
        filename_rename_controller if kind == "rename" else review_apply_controller,
        False,
    )
    window = _window(qtbot, seed, **settings)
    if kind == "rename":
        qtbot.waitUntil(
            lambda: window.database_writer_state == "ready" and not rename_job_conflict(window),
            timeout=30000,
        )
        window.filename_rename_controller._rename((source,), "Library")
        qtbot.waitUntil(
            lambda: (
                bool(shown) or window.status_label.text().startswith("Filename update completed")
            ),
            timeout=30000,
        )
    elif kind == "single":
        _select_and_approve(window)
        window.findChild(QPushButton, "applySelectedChangesButton").click()
        _idle(qtbot, window)
    else:
        window.review_apply_controller.start_bulk_apply((first, second), scope="selected")
        _idle(qtbot, window)
    (spec,) = shown
    text = " ".join(spec.problems)
    assert ("playlists" in text) == (kind != "single")
    assert ("Jellyfin" in text) == (kind != "single")
    assert ("favourites" in text) == (kind != "rename")
    assert "Emby" in text and "example.test" not in text
    assert source.exists()
    if kind == "bulk":
        assert "2 of these songs" in text and first.exists() and second.exists()


def test_full_auto_previews_only_servers_in_scope(qtbot, tmp_path):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-history-auto")
    window = _window(
        qtbot,
        seed,
        path_update_mode="standardized",
        media_server_jellyfin=connected(seed.media_directory),
    )
    spec = window.full_auto_controller._confirmation((seed.source_path,))
    problems = " ".join(spec.problems)
    assert "Jellyfin" in problems and "Emby" not in problems and "Review" in problems
    panel = window.library_page.full_auto_decision_panel
    summary = "1 song waits in Review to protect history in Jellyfin."
    panel.set_finished({"count": 1, "media_server_summary": summary})
    assert panel.summary_label.text().count(summary) == 1


def test_immediate_apply_remembers_only_accepted_warnings_for_this_session(
    qtbot, tmp_path, monkeypatch
):
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-history-session")
    with closing(AutomationService.open(seed.app_paths)) as service:
        paths = tuple(
            _approved(service, seed, f"Track {n}.mp3", f"Name {n}", "Album") for n in range(4)
        )
    window = _window(
        qtbot,
        seed,
        apply_changes_immediately=True,
        path_update_mode="keep_current",
        media_server_emby=connected(seed.media_directory),
    )
    controller = window.review_apply_controller
    declined = _confirmations(monkeypatch, review_apply_controller, False)
    controller.start_bulk_apply(paths[:2], scope="selected")
    _idle(qtbot, window)
    assert len(declined) == 1
    shown = _confirmations(monkeypatch, review_apply_controller, True)
    recorded = _record(window, monkeypatch)
    for pair in (paths[:2], paths[2:]):
        controller.start_bulk_apply(pair, scope="selected")
        _idle(qtbot, window)
    (spec,) = shown
    (sentence,) = [line for line in spec.problems if "Emby" in line]
    completed = [message for event, message in recorded if event == "COMPLETED"]
    assert len(completed) == 2 and sentence in completed[-1]


def test_accepting_one_risk_never_acknowledges_another_server_or_kind():
    session = HistoryNotices()

    def risks(server, playlists, plays):
        return {
            "media_server_risks": [
                {"server": server, "playlists": playlists, "play_history": plays}
            ]
        }

    session.confirmed(risks("Emby", 0, 1))
    assert not session.needs_confirmation(risks("Emby", 0, 7))
    assert session.needs_confirmation(risks("Emby", 1, 1))
    session.confirmed(risks("Emby", 1, 0))
    assert not session.needs_confirmation(risks("Emby", 1, 1))
    assert session.needs_confirmation(risks("Jellyfin", 1, 0))
    session.confirmed(risks("Jellyfin", 1, 0))
    assert session.needs_confirmation(risks("Jellyfin", 1, 1))
    assert HistoryNotices().needs_confirmation(risks("Emby", 0, 1))


def test_tag_confirmation_keeps_the_exact_web_warning():
    from beatneat.ui.tag_preview_choice import TagPreviewChoice
    from beatneat.ui.write_confirmation import WriteConfirmationSpec

    sentence = "Play counts and favourites of 2 songs can be lost in Emby."
    spec = WriteConfirmationSpec("Write tags", "2 files", (), (), problems=("A previous note",))
    result = TagPreviewChoice().confirmation({"media_server_warning": sentence}, spec)
    assert result.problems == (sentence, "A previous note")


def test_continued_server_run_reports_all_held_songs_once(tmp_path, monkeypatch):
    from tests.ui.test_v0862_round3_paused_server_jobs import _FullAutoServer

    from beatneat.application.move_warnings import summary_counts
    from beatneat.ui.server_full_auto import ServerFullAuto

    first, second = tmp_path / "First.mp3", tmp_path / "Second.mp3"
    writer = _FullAutoServer("waiting", (second,))
    replies = iter(
        [
            {"desktop_paused_run_id": "waiting", "count": 1, **summary_counts(1, ["Jellyfin"])},
            {"count": 1, **summary_counts(1, ["Emby"])},
        ]
    )
    monkeypatch.setattr(writer, "run_operation", lambda *a, **kw: next(replies))
    run = ServerFullAuto(lambda: writer)

    def execute(paths):
        return run.execute(
            paths, "fresh", progress=lambda *a: None, control=lambda: None, completed=lambda _: None
        )

    execute((first, second))
    summary = execute((second,))
    assert summary["media_server_review_count"] == 2
    assert (
        summary["media_server_summary"]
        == "2 songs wait in Review to protect history in Jellyfin and Emby."
    )
