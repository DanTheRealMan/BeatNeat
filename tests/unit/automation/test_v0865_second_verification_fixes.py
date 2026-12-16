"""0.8.65 second verification (bus 0173): the fixes beyond the reviewer's three probes.

* An Apply's Undo stopped right after its cover's own Undo can be finished: the batch's too.
* The Undo's refusal names up to three changed files and how many more, says nothing was undone,
  and what to do next, also when another program made the change (single and batch).
* Keep this cover at the click is withdrawn only with a committed Apply: a failed Apply leaves
  the cover as it was, and once the Apply has committed the cover is never owed, even before the
  withdrawal is carried out.
* The start-up catch-up leaves a file changed since its confirmed Apply to Write them now.

The fixtures are the part's own (``test_v0865_saved_cover_server_writes``). Invented names only.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3
from PIL import Image
from tests.unit.automation.test_v0861_repair_on_apply import _second_track
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _apply_with_a_failed_cover,
    _approve_with_cover,
    _cover,
    _waits,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
)
from beatneat.application.saved_cover_marks import withdrawals
from beatneat.application.saved_cover_writes import (
    NOT_AS_APPLIED,
    catch_up_saved_covers,
    owed_saved_covers,
)
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository


def _bulk_apply_with_its_cover(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> tuple[dict[str, Any], dict[Path, bytes]]:
    """Bulk Apply of two tracks; the one saved cover its confirmation listed is embedded."""

    _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    service.approve(second, candidate)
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
    return applied, before


# -- the Undo, stopped right after the cover's own Undo: the batch ----------------------------


def test_a_batch_undo_stopped_right_after_its_covers_own_undo_can_be_finished(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    applied, before = _bulk_apply_with_its_cover(service, seeded)
    original = ReviewerDecisionRepository.record_approved_cover

    def stopped(*_arguments: Any, **_keywords: Any) -> Any:
        raise RuntimeError("the process stopped here")

    monkeypatch.setattr(ReviewerDecisionRepository, "record_approved_cover", stopped)
    with pytest.raises(RuntimeError):
        service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})
    monkeypatch.setattr(ReviewerDecisionRepository, "record_approved_cover", original)

    undone = service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})

    assert len(undone["saved_covers_undone"]) == 1
    for path, data in before.items():
        assert path.read_bytes() == data, path.name
    with service.session_factory() as session:
        assert owed_saved_covers(session) == []


# -- the refusal's words ---------------------------------------------------------------------


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
def test_the_undo_refusal_names_three_files_and_how_many_more(batch: bool) -> None:
    names = ["One.mp3", "Two.mp3", "Three.mp3", "Four.mp3", "Five.mp3"]

    words = service_module._saved_cover_undo_refusal(names, batch=batch)

    assert words.startswith("Nothing was undone.")
    assert "One.mp3, Two.mp3, Three.mp3 and 2 more" in words
    assert "Four.mp3" not in words and "Five.mp3" not in words
    assert "another program" in words and "scan it and review it again" in words
    assert "Activity" in words
    if batch:
        assert "undo the batch's other files one by one from Activity" in words
        assert "all of its files or none" in words


def test_the_single_undo_refusal_says_what_to_do(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    _approve_with_cover(service, seeded)
    result = _execute(service, seeded)
    target = Path(result["target_path"])
    target.write_bytes(target.read_bytes() + b"\x00")  # another program changed the file

    with pytest.raises(ValueError) as refused:
        service.invoke("review.undo", {"operation_id": result["operation_id"]})

    words = str(refused.value)
    assert words.startswith("Nothing was undone.") and target.name in words
    assert "Look at that file first" in words and "another program" in words


def test_the_batch_undo_refusal_names_the_file_and_says_what_to_do(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
) -> None:
    applied, _before = _bulk_apply_with_its_cover(service, seeded)
    target = seeded.source_path
    for entry in applied["saved_covers"]["embedded"]:
        target = Path(entry["path"])
    target.write_bytes(target.read_bytes() + b"\x00")  # another program changed the file
    changed = target.read_bytes()

    with pytest.raises(ValueError) as refused:
        service.invoke("review.bulk_undo", {"operation_id": applied["operation_id"]})

    words = str(refused.value)
    assert words.startswith("Nothing was undone.") and target.name in words
    assert "one by one from Activity" in words and "another program" in words
    assert target.read_bytes() == changed


# -- Keep this cover with the Apply ----------------------------------------------------------


def test_a_failed_apply_leaves_a_cover_keep_this_cover_was_ticked_for_as_it_was(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before, the withdrawal was recorded before the tags and stayed when the Apply failed."""

    decision_id = _approve_with_cover(service, seeded)

    def failing(self: Any, **_arguments: Any) -> Any:
        raise MetadataMutationError("an invented failure before the backup")

    monkeypatch.setattr(MetadataMutationExecutor, "apply", failing)
    with pytest.raises(MetadataMutationError):
        _execute(service, seeded, withdraw_saved_cover_decisions=[decision_id])
    monkeypatch.undo()

    assert _waits(service, decision_id)  # still saved with its approval
    with service.session_factory() as session:
        assert withdrawals(session) == {}
    written = _execute(service, seeded)  # the next Apply still offers and writes it
    assert _cover(Path(written["target_path"])) == _PNG


def test_once_its_apply_committed_a_withdrawn_cover_is_never_owed_before_it_is_carried_out(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Apply committed and the process stopped before the withdrawal was carried out: the
    cover is not owed (no catch-up, no Write them now), and the next settle carries it out."""

    decision_id = _approve_with_cover(service, seeded)
    settle = AutomationService._settle_saved_cover_withdrawals
    monkeypatch.setattr(AutomationService, "_settle_saved_cover_withdrawals", lambda *_a: None)

    result = _execute(service, seeded, withdraw_saved_cover_decisions=[decision_id])

    assert _cover(Path(result["target_path"])) == _ORIGINAL
    with service.session_factory() as session:
        assert ReviewerDecisionRepository(session).get(decision_id).status == "active"
        assert owed_saved_covers(session) == []
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0
    monkeypatch.setattr(AutomationService, "_settle_saved_cover_withdrawals", settle)
    service._settle_saved_cover_withdrawals([decision_id])
    with service.session_factory() as session:
        assert ReviewerDecisionRepository(session).get(decision_id).status == "revoked"
        assert withdrawals(session) == {}


# -- the catch-up and a changed file ---------------------------------------------------------


def test_a_file_changed_since_its_confirmed_apply_is_left_to_write_them_now(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changed and scanned since: the catch-up leaves it, says why, and gives up its seal (no
    later catch-up tries it again); the cover waits for a person's Write them now."""

    decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    other = io.BytesIO()
    Image.new("RGB", (2, 2), (30, 200, 30)).save(other, format="PNG")
    tags = ID3(target)
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=other.getvalue()))
    tags.save(target)
    service.scan(selected_files=[target])

    caught = service.invoke("review.saved_covers.catch_up", {})

    assert _cover(target) == other.getvalue()
    assert caught["failed"][0]["reason"] == NOT_AS_APPLIED
    with service.session_factory() as session:
        assert catch_up_saved_covers(session) == []
    assert _waits(service, decision_id)
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 1


# -- the media servers after a cover the server writes later (bus 0174, A) --------------------


class _Refreshes:
    """Stands in for the media server follow-ups: records what it is asked to refresh."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []

    def enabled(self) -> bool:
        return True

    def refresh_receipts(
        self, ids: Any, *, automatic: bool, queue_only: bool = False
    ) -> dict[str, Any]:
        self.asked.append(tuple(ids))
        return {"status": "queued", "servers": {}}


@pytest.mark.parametrize("route", ["catch-up", "write-them-now"])
def test_a_cover_the_server_writes_later_asks_the_media_servers_to_refresh_it(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    """The cover write is followed by the other media servers' refresh too (as every other
    write of the server is), not only by the Plex step."""

    _decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    refreshes = _Refreshes()
    monkeypatch.setattr(service, "media_server_operations", refreshes)

    if route == "catch-up":
        result = service.invoke("review.saved_covers.catch_up", {})
    else:
        preview = service.invoke("review.saved_covers.preview", {})
        result = service.invoke(
            "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
        )

    assert _cover(target) == _PNG
    written = result["embedded"][0]["operation_id"]
    assert any(written in asked for asked in refreshes.asked), refreshes.asked
