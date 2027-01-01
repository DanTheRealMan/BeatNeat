from unittest.mock import Mock

import pytest

from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_plex_discovery_explains_missing_and_rejected_access() -> None:
    from beatneat.ui.plex_sync_controller import discovery_problem

    assert "store" in discovery_problem("missing").lower()
    assert "rejected" in discovery_problem("401").lower()


def test_restored_paths_are_bound_to_undo_even_after_selection_changes() -> None:
    from pathlib import Path

    from beatneat.ui.plex_undo import after_restore

    window = Mock()
    window._user_settings.plex_enabled = True
    window._user_settings.plex_sync_mode = "manual"
    song = Path("Garden.flac")
    note, action = after_restore(window, [(song, song)])
    assert "Garden.flac" in note and action
    action()
    window.plex_sync_controller.open_sync_page.assert_called_once_with("tracks", (song,))
    window.plex_sync_controller.queue_automatic_plex_sync.assert_not_called()
    window._user_settings.plex_sync_mode = "automatic"
    note, _ = after_restore(window, [(song, Path("Summer.flac"))])
    assert "Garden.flac" in note and "locks" in note
    window.plex_sync_controller.queue_automatic_plex_sync.assert_not_called()
    window.plex_sync_controller.queue_field_undo.assert_called_once_with(
        ((song, Path("Summer.flac")),)
    )


def test_an_automatic_update_that_is_not_set_up_promises_nothing() -> None:
    """Without a chosen Plex library nothing is sent, so the offer to compare stays."""

    from pathlib import Path

    from beatneat.config import UserSettings
    from beatneat.ui.plex_undo import after_restore, question

    window = Mock()
    window._user_settings = UserSettings(plex_enabled=True, plex_sync_mode="automatic")
    note, action = after_restore(window, [(Path("Garden.flac"), Path("Garden.flac"))])
    assert note == " Plex may still show the later values for Garden.flac." and action
    assert question(window) == (
        "Plex may still show the later values. Choose Sync to Plex after Undo to compare these "
        "files.",
    )
    window.plex_sync_controller.queue_automatic_plex_sync.assert_not_called()


def test_partial_undo_queues_only_verified_restorations() -> None:
    from pathlib import Path

    from beatneat.ui.plex_undo import restored_pairs

    pair = (Path("Rain.flac"), Path("Sun.flac"))
    result = {
        "undone": [{"source": "Rain.flac", "target": "Sun.flac"}],
        "failed": [{"source": "Mist.flac", "target": "Fog.flac"}],
    }
    assert restored_pairs(result) == (pair,)
    assert restored_pairs({"failed": result["failed"]}) == ()
    assert restored_pairs(
        {"parent_receipt": {"source_path": "Rain.flac", "target_path": "Sun.flac"}}
    ) == (pair,)


def test_a_stopped_undo_follows_with_the_files_that_it_had_put_back() -> None:
    from pathlib import Path

    from beatneat.ui.plex_undo import restored_pairs

    one, two = Path("Rain.flac"), Path("Snow.flac")
    batch = {"cancelled": True, "undone": [{"source": "Rain.flac", "target": "Sun.flac"}]}
    assert restored_pairs(batch) == ((one, Path("Sun.flac")),)
    tags = {"status": "cancelled", "cancelled": True, "restored": ["Rain.flac", "Snow.flac"]}
    assert restored_pairs(tags) == ((one, one), (two, two))
    assert restored_pairs({"status": "cancelled", "cancelled": True, "restored_count": 0}) == ()


@pytest.mark.parametrize(
    ("operation", "follows"),
    [
        ("library.tags.undo", True),
        ("library.credits.repair.undo", True),
        ("library.genres.repair.undo", True),
        # It gives Plex the old names itself.
        ("library.artist_names.unify.undo", False),
        # Plex shows none of these.
        ("library.release_ids.repair.undo", False),
    ],
)
def test_the_undo_of_tags_in_activity_follows_in_plex(
    monkeypatch: pytest.MonkeyPatch, operation: str, follows: bool
) -> None:
    """Undo of a tag edit put the old tags back and left Plex with the later ones, unsaid."""

    from pathlib import Path

    from beatneat.ui import activity_wiring

    window = Mock()
    window._user_settings.plex_enabled = True
    window._user_settings.plex_sync_mode = "manual"
    controller = Mock(_window=window)
    result = {"status": "partial", "restored": ["Rain.flac"], "refusal": "Snow.flac changed."}
    note, compare = activity_wiring.ActivityController._plex_after(controller, operation, result)
    assert bool(note) is follows and (compare is not None) is follows
    if compare is not None:
        compare()
        window.plex_sync_controller.open_sync_page.assert_called_once_with(
            "tracks", (Path("Rain.flac"),)
        )

    question = WriteConfirmationSpec("Undo", "", (), (), problems=("One file.",))
    monkeypatch.setattr(activity_wiring, "tool_undo_spec", lambda _entry: question)
    asked = activity_wiring._undo_question(window, Mock(), operation)
    assert (len(asked.problems) == 2) is follows


def test_full_auto_uses_the_same_single_undo_question() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from beatneat.ui.activity_wiring import _undo_question
    from beatneat.ui.messages_tools_plex import PLEX_UNDO_AUTO

    window = Mock()
    window._user_settings.plex_enabled = True
    window._user_settings.plex_sync_mode = "automatic"
    entry = SimpleNamespace(source="full_auto", count=1, tracks=(), at=datetime.now(UTC))
    question = _undo_question(window, entry, "review.bulk_undo")
    assert question.problems.count(PLEX_UNDO_AUTO()) == 1


def test_queuing_lock_checks_does_no_library_work_on_the_window_thread() -> None:
    from pathlib import Path
    from time import perf_counter

    from beatneat.ui.plex_sync_controller import PlexSyncController

    controller = Mock()
    controller._field_undos = []
    song = Path("Garden.flac")
    pairs = ((song, song),) * 300_000
    start = perf_counter()
    PlexSyncController.queue_field_undo(controller, pairs)
    assert perf_counter() - start < 0.25
    assert controller._field_undos[0] is pairs
    controller._automatic_timer.start.assert_called_once_with(0)
