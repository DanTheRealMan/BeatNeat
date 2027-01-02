"""0.9.10: a restore killed before it took ratings and tags back from the kept copy says so.

The song and its playlists are back, and no later start goes on with the kept copy. Activity's row
and the answer of a second restore say it for as long as that is so, and only then. Synthetic
audio, a temporary database and an in-process fake Plex; nothing real is contacted.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0910_restore_undo import (
    _remove_all,
    _removed_ids,
    _restore,
    _state,
    _track_number,
    _undo,
    pair,
    tagged,
)

from beatneat.application.activity_feed import ActivityEntry, read_activity
from beatneat.application.duplicate_recycle import DuplicateRecycleService
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.unfinished_carries import CARRY_UNFINISHED_TEXT
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.duplicate_user_data_operations import DuplicateUserDataOperations
from beatneat.automation.service import AutomationService
from beatneat.messages import display_time, load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.backup_compare_tool import _stays_out
from beatneat.ui.home_activity import day_label
from beatneat.ui.library_delete_controller import LibraryDeleteController

__all__ = ["pair", "tagged"]  # fixtures shared with the Undo's own tests

ALREADY = "Already restored (a journaled restore of this removal exists)."
# Each step of a restore at which the kept copy still has something: the song is there, but its last
# journal entry is not; nothing is taken back yet; the rating is; the ratings are, the tags are not.
STEPS = {
    "before the last entry": (DuplicateRecycleService, "restore"),
    "before the ratings": (DuplicateUserDataOperations, "undo_entries"),
    "between the ratings": (PlexClient, "unscrobble_item"),
    "before the tags": (DuplicateCopyOperations, "_undo_carry"),
}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _power_cut(*_args: Any, **_kwargs: Any) -> Any:
    raise SystemExit("synthetic power cut")


def _power_cut_after(step: Any) -> Any:
    def cut(*args: Any, **kwargs: Any) -> Any:
        step(*args, **kwargs)
        _power_cut()

    return cut


def _cut_short(
    monkeypatch: pytest.MonkeyPatch, service: AutomationService, operations: list[str], step: str
) -> None:
    with monkeypatch.context() as patch:
        owner, name = STEPS[step]
        late = step == "before the last entry"
        patch.setattr(owner, name, _power_cut_after(getattr(owner, name)) if late else _power_cut)
        with pytest.raises(SystemExit):
            _restore(service, operations)
    recover_media_transactions(service.session_factory)


def _restore_row(service: AutomationService) -> ActivityEntry:
    (row,) = [
        entry
        for entry in read_activity(service.session_factory).entries
        if entry.change is not None
        and entry.change.category == "duplicate_removal"
        and entry.change.is_undo
    ]
    return row


def _again(service: AutomationService, operations: list[str]) -> dict[str, Any]:
    """The answer of a second restore of the same songs."""

    answer = service.preview_recovery_restore(operation_ids=operations, synchronize_plex=False)
    assert answer["restorable_count"] == 0 and answer["confirmation_id"] is None
    return answer


def _says_nothing(service: AutomationService, operations: list[str]) -> None:
    row = _restore_row(service)
    assert "kept copy" not in row.detail and "kept copy" not in entry_words(row)[1]
    for item in _again(service, operations)["already_restored"]:
        assert item["message"] == ALREADY and "carry_unfinished" not in item


@pytest.mark.parametrize("step", STEPS)
def test_a_restore_killed_before_the_kept_copy_gave_everything_back_says_so(
    tagged: tuple[_Library, list[Path]], monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    library, companions = tagged
    service = library.service
    operations = _removed_ids(library.remove())
    assert _track_number(library.kept) == 8

    _cut_short(monkeypatch, service, operations, step)

    assert library.removed.exists() and _track_number(library.kept) == 8
    row = _restore_row(service)
    (removal,) = row.links
    assert [removal.operation] == operations
    assert len(removal.copies) == 1 + len(companions)
    when = f"{day_label(removal.at).lower()}, {display_time(removal.at)}"
    title, detail = entry_words(row)
    assert title == "Restored 1 duplicate copy"
    assert detail == (
        f"{library.removed.stem} · one of the 3 copies removed {when} · {CARRY_UNFINISHED_TEXT}"
    )

    (answer,) = [item for item in service.activity_rows()["entries"] if item["key"] == row.key]
    assert answer["title"] == title
    assert answer["related_operations"] == [removal.operation]
    assert answer["detail"] == (
        f"{library.removed.name} · restored from the recovery folder · {CARRY_UNFINISHED_TEXT}"
    )
    (item,) = _again(service, operations)["already_restored"]
    assert item["message"] == f"{ALREADY} {CARRY_UNFINISHED_TEXT}" and item["carry_unfinished"]


def test_the_sentence_goes_once_the_kept_copy_gave_everything_back(
    tagged: tuple[_Library, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Undo of the duplicates run goes on where the restore broke off."""

    library, _companions = tagged
    service = library.service
    removed = library.remove()
    operations = _removed_ids(removed)
    _cut_short(monkeypatch, service, operations, "between the ratings")
    assert CARRY_UNFINISHED_TEXT in _restore_row(service).detail

    result = service.restore_duplicate_copies(str(removed["run_id"]))

    # Its lyrics and its picture come back with the run, the song did before.
    assert operations[0] not in {item["operation_id"] for item in result["restored"]}
    assert _track_number(library.kept) is None
    assert (_state(library)["plays"], _state(library)["rating"]) == (0, None)
    (item,) = result["already_restored"]
    assert item["message"] == "It was already restored."
    _says_nothing(service, operations)


def test_the_duplicates_runs_own_undo_says_it_too(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    removed = library.remove()
    run_id = str(removed["run_id"])
    with monkeypatch.context() as patch:
        patch.setattr(*STEPS["before the ratings"], _power_cut)
        with pytest.raises(SystemExit):
            service.restore_duplicate_copies(run_id)
    recover_media_transactions(service.session_factory)

    assert CARRY_UNFINISHED_TEXT in _restore_row(service).detail
    (item,) = service.restore_duplicate_copies(run_id, undo_metadata_carry=False)[
        "already_restored"
    ]
    assert item["message"] == f"It was already restored. {CARRY_UNFINISHED_TEXT}"
    service.restore_duplicate_copies(run_id)
    _says_nothing(service, _removed_ids(removed))


def test_it_is_said_when_plex_could_not_take_the_ratings_back(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    operations = _removed_ids(library.remove())

    def away(*_args: Any, **_kwargs: Any) -> Any:
        raise PlexIntegrationError("Plex could not be reached.")

    with monkeypatch.context() as patch:
        patch.setattr(PlexClient, "read_user_data", away)
        restored = _restore(service, operations)

    assert [item["result"] for item in restored["user_data_carry_undo"]] == ["undo_failed"]
    assert _state(library)["plays"] == 7
    assert CARRY_UNFINISHED_TEXT in _restore_row(service).detail
    (item,) = _again(service, operations)["already_restored"]
    assert item["carry_unfinished"]


def test_a_whole_restore_and_its_undo_say_nothing_of_it(
    tagged: tuple[_Library, list[Path]],
) -> None:
    library, _companions = tagged
    service = library.service
    operations = _removed_ids(library.remove())
    restored = _restore(service, operations)

    _says_nothing(service, operations)

    assert _undo(service, str(restored["restore_run_id"]))["status"] == "completed"
    assert "kept copy" not in _restore_row(service).detail


def test_a_restore_that_was_not_to_take_anything_back_says_nothing(library: _Library) -> None:
    service = library.service
    operations = _removed_ids(library.remove())
    options = {"operation_ids": operations, "undo_metadata_carry": False, "synchronize_plex": False}
    preview = service.preview_recovery_restore(**options)
    service.execute_recovery_restore(confirmation_id=str(preview["confirmation_id"]), **options)

    assert _state(library)["plays"] == 7
    _says_nothing(service, operations)


def test_a_carry_that_another_removed_copy_still_needs_is_not_unfinished(
    pair: tuple[_Library, Path],
) -> None:
    library, second = pair
    service = library.service
    service.update_settings({"recovery_restore_whole_albums": False})
    result = _remove_all(library, [library.kept, library.removed, second])
    first, last = _removed_ids(result)

    _restore(service, [first])

    assert _state(library)["plays"] == 10
    _says_nothing(service, [first])
    _restore(service, [last])
    assert _state(library)["plays"] == 0
    _says_nothing(service, [first, last])


def test_the_pages_say_it_in_the_readers_language(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    operations = _removed_ids(library.remove())
    _cut_short(monkeypatch, service, operations, "before the ratings")
    row, answer = _restore_row(service), _again(service, operations)
    assert msg.LOOK_ALIKES_CARRY_UNFINISHED.text == CARRY_UNFINISHED_TEXT

    for language in ("en", "pseudo"):
        with using_catalog(load_catalog(language)):
            sentence = msg.LOOK_ALIKES_CARRY_UNFINISHED()
            assert (sentence == CARRY_UNFINISHED_TEXT) is (language == "en")
            assert entry_words(row)[1].endswith(f" · {sentence}")
            assert _stays_out(answer, dict.fromkeys(operations, ""))[operations[0]].endswith(
                f" {sentence}"
            )
            controller = MagicMock()
            LibraryDeleteController._confirm_restore(controller, answer | {"playlists_waiting": []})
            (said,) = controller._end_restore.call_args.args
            from beatneat.ui.messages_removal import REMOVAL_ALREADY

            assert said == f"{REMOVAL_ALREADY()} · {sentence}"
