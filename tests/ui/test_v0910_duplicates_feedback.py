"""Coverage, playback decisions and comparison feedback."""

from pathlib import Path

import pytest
from tests.ui.test_v08xl_duplicates_refresh import KEPT, _group
from tests.ui.test_v08xl_duplicates_refresh import window as window

from beatneat.ui.main_window import MainWindow


def test_unknown_plays_and_mixed_formats_call_for_listening() -> None:
    from beatneat.ui.duplicates_presenter import group_view, plex_words

    item = _group()
    item["members"][0].update(format="flac", lossless=True)
    view = group_view(item, format_duration=str)
    assert "Check by ear" in view.note
    assert "Check by ear" in view.why.kept[0].badge and "Best" not in view.copies[0].tag
    assert "not read" in plex_words(KEPT, kept=True, user_data=[{}], plex_status="read").lower()


def test_button_names_missing_fingerprints(window: MainWindow) -> None:
    from tests.ui.look_alikes_pages import open_look_alikes

    from beatneat.application.duplicate_service import LookAlikeCoverage

    page = open_look_alikes(window)
    page.show_coverage(page.scope_key(), LookAlikeCoverage(12, {"waiting": 5}, 4))
    assert "5" in page.fingerprint_missing.text() and not page.fingerprint_missing.isHidden()
    assert "4 files" not in page.coverage.text()


def test_saved_plex_values_are_read_only_for_the_exact_file() -> None:
    from beatneat.db.plex_facts import PlexFact, PlexFactIdentity
    from beatneat.ui.look_alikes_cards import saved_plex_words

    fact = PlexFact(PlexFactIdentity(1, "song", 100, 20), "test", None, 9, 2)
    assert "4.5" in saved_plex_words(fact) and "2 plays" in saved_plex_words(fact)
    assert "not read" in saved_plex_words(None).lower()


def test_kept_group_never_shows_ticked_removal_cards() -> None:
    from beatneat.ui.duplicates_presenter import group_view

    item = _group()
    item["removable"] = False
    item["not_removable"] = ["kept_copy_damaged"]
    view = group_view(item, format_duration=str)
    assert all(copy.keep and not copy.removable for copy in view.copies)


def test_check_reports_measured_progress(window: MainWindow) -> None:
    from datetime import UTC, datetime

    from beatneat.application.look_alikes import LookAlikeCheck
    from beatneat.ui.look_alikes_controller import _CheckRun

    controller = window.look_alikes_controller
    check = LookAlikeCheck(controller._service(), window._user_settings)
    check.ids = (1, 2)
    check.so_far = (1, ())
    controller._check_run = _CheckRun(check, 0, datetime.now(UTC))
    assert "50" in controller._run_state().line
    controller._check_run = None


def test_missing_fingerprints_only_offer_waiting_tracks_in_scope(
    window: MainWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.ui.look_alikes_pages import open_look_alikes, seed_look_alikes

    from beatneat.application.duplicate_service import LookAlikeScope
    from beatneat.db.repositories import InventoryRepository

    factory = window._session_factory
    ready = tmp_path / "Ready.mp3"
    seed_look_alikes(factory, [[ready]])
    waiting = (tmp_path / "Forest.mp3", tmp_path / "Field.mp3")
    with factory.begin() as session:
        records = InventoryRepository(session)
        for path in waiting:
            path.write_bytes(b"test")
            records.upsert_discovered_file(
                path=path, size_bytes=4, modified_time_ns=path.stat().st_mtime_ns, status="ok"
            )
    service = window.look_alikes_controller._service()
    assert service.waiting_fingerprints(LookAlikeScope(paths=(ready, waiting[1]))) == (waiting[1],)
    page = open_look_alikes(window)
    captured = []
    monkeypatch.setattr(
        window.fingerprint_controller,
        "start_fingerprinting_paths",
        lambda paths, **kwargs: captured.append(paths),
    )
    page.fingerprint_missing.click()
    assert captured == [waiting]
