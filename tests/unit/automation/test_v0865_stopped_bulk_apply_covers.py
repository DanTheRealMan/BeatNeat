"""0.8.65: a Bulk Apply that stops at a later file says what becomes of the covers it listed.

The files already written stay written, but the server writes no cover after a stop. The message
names the written files whose covers wait, and says that Write them now in Activity writes them.
Invented names only; the fixtures are the part's own.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _approve_with_cover,
    _cover,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.apply_failure_text import covers_waiting_sentence
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.automation.service import AutomationService


def _stopped_at_the_second_file(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> BulkMetadataMutationError:
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    selections = [
        {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
        {"path": str(second), "candidate_id": candidate},
    ]
    preview = service.invoke("review.apply.bulk_preview", {"selections": selections})
    arguments: dict[str, Any] = {
        "selections": selections,
        "confirmation_id": preview["confirmation_id"],
    }
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            arguments[key] = preview[key]
    calls: list[int] = []
    original = MetadataMutationExecutor.apply

    def failing_second(self: Any, *args: Any, **keywords: Any) -> Any:
        calls.append(1)
        if len(calls) >= 2:
            raise RuntimeError("an invented failure of the second file's tag write")
        return original(self, *args, **keywords)

    with monkeypatch.context() as simulation:
        simulation.setattr(MetadataMutationExecutor, "apply", failing_second)
        with pytest.raises(BulkMetadataMutationError) as stopped:
            service.invoke("review.apply.bulk_execute", arguments)
    return stopped.value


def test_the_stop_says_the_written_files_cover_waits_and_what_writes_it(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _approve_with_cover(service, seeded)

    error = _stopped_at_the_second_file(service, seeded, monkeypatch)

    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)
    assert _cover(owed.path) == _ORIGINAL
    assert error.stopped is not None and len(error.stopped.kept) == 1
    message = str(error)
    assert "The file already written stays written." in message
    assert message.endswith(
        f"The cover for {owed.path.name} is not written yet. It waits, and Write them now in "
        "Activity writes it."
    )
    offered = service.invoke("review.saved_covers.preview", {})
    service.invoke("review.saved_covers.execute", {"confirmation_id": offered["confirmation_id"]})
    assert _cover(owed.path) == _PNG  # as the message says


def test_the_stop_says_nothing_about_covers_when_none_was_listed(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service.approve(seeded.source_path, seeded.candidate_id)

    error = _stopped_at_the_second_file(service, seeded, monkeypatch)

    assert "stays written" in str(error) and "cover" not in str(error).casefold()


def test_several_waiting_covers_name_three_files_and_how_many_more() -> None:
    assert covers_waiting_sentence([f"Song {number}.mp3" for number in range(1, 6)]) == (
        "The covers for Song 1.mp3, Song 2.mp3, Song 3.mp3 and 2 more are not written yet. They "
        "wait, and Write them now in Activity writes them."
    )
