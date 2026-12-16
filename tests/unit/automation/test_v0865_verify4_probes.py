"""0.8.65 fourth verification (head 02e084302): a cover whose record was lost.

A cover write finished, but the record that it did was lost (the app stopped, or the database
was busy). From then on, at a start, in Write them now and in the Apply's Undo:

* the cover is never written a second time;
* nothing another program put into the song since is overwritten or undone;
* the cover counts as written only when the file holds exactly what that write left.

They reuse the parts' own fixtures. Invented names and a seeded synthetic library only.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TIT2
from PIL import Image
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _PNG,
    _apply_without_embedding,
    _approve_with_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application import saved_cover_writes
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.automation.service import AutomationService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _lose_the_record(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The record of a finished cover write is lost, as when the app stops right after it."""

    def lost(*_arguments: object, **_keywords: object) -> bool:
        raise OSError("The synthetic process ended before settling its decision.")

    context = monkeypatch.context()
    patch = context.__enter__()
    patch.setattr(saved_cover_writes, "settle_embedded", lost)
    return context


class _Written:
    """A song whose cover is in the file while its record says it still waits."""

    def __init__(self, service: AutomationService, seeded: Any, sealed: bool, patch: Any) -> None:  # noqa: F811
        self.service = service
        self.before = seeded.source_path.read_bytes()
        self.source = seeded.source_path
        if sealed:
            # The server's Apply listed the cover (sealed) and wrote it; the record was lost.
            self.decision_id = _approve_with_cover(service, seeded)
            context = _lose_the_record(patch)
            try:
                applied = _execute(service, seeded)
            finally:
                context.__exit__(None, None, None)
            self.target = Path(applied["target_path"])
            self.apply_operation = str(applied["operation_id"])
        else:
            # Applied with embedding off, then Write them now wrote it; the record was lost.
            self.decision_id, self.target = _apply_without_embedding(service, seeded)
            with service.session_factory() as session:
                (owed,) = owed_saved_covers(session)
            self.apply_operation = str(owed.apply_operation_id)
            preview = service.invoke("review.saved_covers.preview", {})
            context = _lose_the_record(patch)
            try:
                service.invoke(
                    "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
                )
            finally:
                context.__exit__(None, None, None)
        assert _cover(self.target) == _PNG and _waits(service, self.decision_id)
        self.events = ArtworkTransactionEventStore(service.session_factory)

    def another_program(self, change: str) -> bytes:
        """Another program changes the song; returns the file as it left it."""

        tags = ID3(self.target)
        if change == "tags":
            tags.setall("TIT2", [TIT2(encoding=3, text=["Retagged By Another Program"])])
        elif change == "cover":
            other = io.BytesIO()
            Image.new("RGB", (2, 2), (200, 30, 30)).save(other, format="PNG")
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=other.getvalue()))
        if change != "none":
            tags.save(self.target)
        return self.target.read_bytes()

    def at_a_start(self) -> None:
        self.service.invoke("review.saved_covers.catch_up", {})

    def write_them_now(self) -> None:
        offered = self.service.invoke("review.saved_covers.preview", {})
        if offered.get("confirmation_id"):
            self.service.invoke(
                "review.saved_covers.execute", {"confirmation_id": offered["confirmation_id"]}
            )


@pytest.fixture
def written(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> _Written:
    return _Written(service, seeded, bool(request.param), monkeypatch)


_BOTH = pytest.mark.parametrize(
    "written", [True, False], ids=["sealed", "not-sealed"], indirect=True
)


@_BOTH
@pytest.mark.parametrize("route", ["at_a_start", "write_them_now", "both"])
def test_a_cover_whose_record_was_lost_is_recorded_and_never_written_again(
    written: _Written, route: str
) -> None:
    """Nothing changed the song since: the cover is recorded from its write's receipt, no second
    write is journaled, and the Apply's one Undo restores the file byte for byte."""

    held = written.target.read_bytes()
    history = written.events.list_recent()

    if route in {"at_a_start", "both"}:
        written.at_a_start()
    if route in {"write_them_now", "both"}:
        written.write_them_now()

    assert written.events.list_recent() == history, "the cover was written a second time"
    assert written.target.read_bytes() == held
    written.service.invoke("review.undo", {"operation_id": written.apply_operation})
    assert written.source.read_bytes() == written.before


@_BOTH
@pytest.mark.parametrize("change", ["tags", "cover"])
@pytest.mark.parametrize("route", ["at_a_start", "write_them_now", "both"])
def test_after_another_programs_change_nothing_is_written_over_it(
    written: _Written, change: str, route: str
) -> None:
    """Another program changed the song after the cover write (the Library has not scanned it):
    no route writes into it, and no cover write is journaled."""

    changed = written.another_program(change)
    history = written.events.list_recent()

    if route in {"at_a_start", "both"}:
        written.at_a_start()
    if route in {"write_them_now", "both"}:
        written.write_them_now()

    assert written.target.read_bytes() == changed
    assert written.events.list_recent() == history


@_BOTH
def test_a_replaced_picture_no_longer_counts_as_the_written_cover(written: _Written) -> None:
    """The original picture counts as written after changes to the song's tags.
    Replacing the picture itself keeps the cover waiting at startup and in Write them now."""

    changed = written.another_program("cover")

    written.at_a_start()
    written.write_them_now()

    assert written.target.read_bytes() == changed
    assert _waits(written.service, written.decision_id), (
        "the replacement picture settled the original cover decision"
    )


@_BOTH
@pytest.mark.parametrize("change", ["tags", "cover"])
def test_the_undo_after_another_programs_change_touches_nothing(
    written: _Written, change: str
) -> None:
    """The Apply's Undo, with the cover's record lost and the song changed by another program:
    it is refused, the file stays as that program left it, and nothing is journaled as undone.
    The single-file receipt check names the changed file when it refuses Undo."""

    changed = written.another_program(change)
    history = written.events.list_recent()

    with pytest.raises(Exception):  # noqa: B017 - any refusal; the file is what counts
        written.service.invoke("review.undo", {"operation_id": written.apply_operation})

    assert written.target.read_bytes() == changed
    assert written.events.list_recent() == history


def test_the_windows_batch_undo_route_refuses_after_a_cover_and_damages_nothing(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    """The window's "Undo the last bulk apply" button undoes the batch's tags alone (known for
    0.8.65; the button is planned for 0.8.67). Once a cover was written after the batch it must
    refuse and change no file, and Activity's Undo of the batch must still restore every file
    byte for byte afterwards, as the guide says."""

    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    before = {path: path.read_bytes() for path in (seeded.source_path, second)}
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
    applied = service.invoke("review.apply.bulk_execute", arguments)
    assert applied["saved_covers"]["embedded_count"] == 1
    factory = service.session_factory
    # As ``ui/review_apply_controller.undo_last_bulk_file_changes`` runs it in a window that
    # holds writing, with the receipt the window kept from its Apply.
    executor = BulkMetadataMutationExecutor(
        event_store=BulkFileTransactionEventStore(factory),
        file_event_store=FileTransactionEventStore(factory),
        project=FileProjectionService(session_factory=factory).project,
    )
    receipt = executor.receipt_for_operation(applied["operation_id"], verify_current_files=False)
    held = {
        member.target_path: member.target_path.read_bytes() for member in receipt.member_receipts
    }

    with pytest.raises(Exception):  # noqa: B017 - any refusal; the files are what count
        executor.undo(receipt)

    for path, data in held.items():
        assert path.read_bytes() == data, path.name
    service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})
    for path, data in before.items():
        assert path.read_bytes() == data, path.name
