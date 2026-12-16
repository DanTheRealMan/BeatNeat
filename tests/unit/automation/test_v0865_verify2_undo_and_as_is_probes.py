"""0.8.65 second verification (head 2a41968e4): the one Undo, and Approve as is as a run.

* An Apply's Undo puts the saved cover back first, then the tags: two steps. Stopped between
  them, it must be possible to finish it.
* Approve as is of several tracks is a run with Pause, Continue and Cancel. After a Pause and a
  Continue, the run must say what it did: a track it approved is never reported as left out.

They reuse the part's own fixtures. Invented names and a seeded synthetic library only.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _approve_with_cover,
    _cover,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)

from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.application.saved_cover_writes import catch_up_saved_covers, owed_saved_covers
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_KEY,
    ReviewerDecisionRepository,
)
from beatneat.domain.identification import CandidateProposal

# -- one Undo, stopped halfway ----------------------------------------------------------------


class _Stopped(RuntimeError):
    """The process stopped here (a crash, a power cut, a lost connection to the database)."""


def _stop_once(monkeypatch: pytest.MonkeyPatch, owner: Any, name: str) -> Any:
    """Make ``owner.name`` fail as a stopped process would; returns the way to put it back."""

    original = getattr(owner, name)

    def stopped(*_arguments: Any, **_keywords: Any) -> Any:
        raise _Stopped("the process stopped here")

    monkeypatch.setattr(owner, name, stopped)
    return lambda: monkeypatch.setattr(owner, name, original)


def test_an_undo_stopped_after_the_cover_and_before_the_tags_can_be_finished(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cover is back, the tags are not. Nothing writes the cover again unattended, and the
    same Undo, asked again, restores the file byte for byte."""

    _approve_with_cover(service, seeded)
    before = seeded.source_path.read_bytes()
    applied = _execute(service, seeded)
    target = Path(applied["target_path"])
    resume = _stop_once(monkeypatch, MetadataMutationExecutor, "undo")
    with pytest.raises(_Stopped):
        service.invoke("review.undo", {"operation_id": applied["operation_id"]})
    resume()
    assert _cover(target) == _ORIGINAL  # the cover went back; the tags did not

    with service.session_factory() as session:
        assert catch_up_saved_covers(session) == []  # never the unattended catch-up's
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    assert _cover(target) == _ORIGINAL

    service.invoke("review.undo", {"operation_id": applied["operation_id"]})

    assert seeded.source_path.read_bytes() == before


def test_an_undo_stopped_right_after_the_covers_own_undo_can_be_finished(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cover's own Undo is committed; the process stops before the cover is recorded as
    waiting again. The same Undo, asked again, must finish (the cover it has to put back is
    already back), not refuse for good because "the cover changed since it was written"."""

    _approve_with_cover(service, seeded)
    before = seeded.source_path.read_bytes()
    applied = _execute(service, seeded)
    target = Path(applied["target_path"])
    resume = _stop_once(monkeypatch, ReviewerDecisionRepository, "record_approved_cover")
    with pytest.raises(_Stopped):
        service.invoke("review.undo", {"operation_id": applied["operation_id"]})
    resume()
    assert _cover(target) == _ORIGINAL  # the cover went back; the tags did not

    service.invoke("review.undo", {"operation_id": applied["operation_id"]})

    assert seeded.source_path.read_bytes() == before
    with service.session_factory() as session:
        assert owed_saved_covers(session) == []


# -- Approve as is as a run: Pause, Continue ---------------------------------------------------


def _rows_that_change_nothing(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    names: tuple[str, ...],
) -> list[dict[str, str]]:
    """The seeded track and a copy per name, each waiting in Review with a proposal that says
    what the file says (as the part's own browser test builds one)."""

    service.update_settings({"path_update_mode": "keep_current"})
    paths = [seeded.source_path]
    for name in names:
        copy = seeded.source_path.with_name(name)
        copyfile(seeded.source_path, copy)
        service.scan(selected_files=[copy])
        paths.append(copy)
    selections: list[dict[str, str]] = []
    with service.session_factory.begin() as session:
        reviews = IdentificationReviewRepository(session)
        for path in paths:
            inventory = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert inventory is not None
            if path == seeded.source_path:
                candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            else:
                proposed = reviews.replace_candidates(
                    path,
                    (
                        CandidateProposal(
                            provider="musicbrainz",
                            provider_recording_id="12345678-1234-4234-9234-1234567890ab",
                            provider_release_id=None,
                            title=str(inventory.title),
                            artist=str(inventory.artist),
                            album=inventory.album,
                            release_group_id=None,
                            release_date=None,
                            original_release_date=None,
                            edition=None,
                            source_url=None,
                            confidence_score=0.95,
                            rank=1,
                            query_summary="Synthetic candidate.",
                            retrieved_at=datetime.now(UTC),
                        ),
                    ),
                )[0]
                candidate = session.get(IdentificationCandidateModel, proposed.id)
            assert candidate is not None
            # The proposal says what the file says.
            for name in ("title", "artist", "album", "genre"):
                setattr(candidate, name, getattr(inventory, name))
            candidate.release_date = inventory.date
            candidate.original_release_date = None
            selections.append({"path": str(path), "candidate_id": str(candidate.id)})
    return selections


def _confirmed(service: AutomationService, path: str) -> bool:  # noqa: F811
    with service.session_factory() as session:
        inventory = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == path)
        )
        assert inventory is not None
        intent = ReviewerDecisionRepository(session).track(int(inventory.id)).intent
    return bool(intent is not None and intent.kind == "keep" and intent.document.get(CONFIRMED_KEY))


def _settled(service: AutomationService, run_id: str) -> dict[str, Any]:  # noqa: F811
    document: dict[str, Any] = {}
    for _ in range(400):
        document = service.get_operation_run(run_id, items_offset=0, items_limit=20)
        if document["status"] not in {"queued", "running"}:
            break
        service.operation_runs.wait(run_id, 0.1)
    return document


def test_approve_as_is_after_a_pause_and_a_continue_reports_no_approved_track_as_left_out(
    service: AutomationService,  # noqa: F811
    seeded: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three waiting tracks whose proposals change nothing. Pause is asked while the run is
    between its first and second track; it stops before the third. Continue approves the rest.
    Every track is approved once, no file changes, and no approved track is named as left out
    in any part's result (what Activity and the caller read)."""

    selections = _rows_that_change_nothing(service, seeded, ("Second As Is.mp3", "Third As Is.mp3"))
    before = {item["path"]: Path(item["path"]).read_bytes() for item in selections}
    reached, go_on = threading.Event(), threading.Event()
    hooks_of = service_module._run_hooks

    def hooks(controls: Any, kind: str) -> dict[str, Any]:
        found = hooks_of(controls, kind)
        report = found.get("progress")
        if report is not None:

            def progress(done: int, total: int, words: str) -> None:
                report(done, total, words)
                if done == 1 and not reached.is_set():
                    reached.set()  # between the first and the second track; no transaction open
                    go_on.wait(30)

            found["progress"] = progress
        return found

    monkeypatch.setattr(service_module, "_run_hooks", hooks)
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)
    runs = service.operation_runs
    submitted = threading.Thread(
        target=lambda: runs.submit(
            "review.approve_as_is", {"selections": selections}, transport="http"
        )
    )
    submitted.start()
    try:
        assert reached.wait(30)
        active = runs.list_runs(status="active", operation="review.approve_as_is", limit=1)
        run_id = str(active["runs"][0]["run_id"])
        assert runs.pause(run_id)["control"] == "pause"
    finally:
        go_on.set()
        submitted.join(60)

    paused = _settled(service, run_id)
    assert paused["status"] == "paused", paused["status"]
    approved_before = [item["path"] for item in selections if _confirmed(service, item["path"])]
    assert len(approved_before) == 2  # it stopped between tracks, before the third

    runs.resume(run_id)
    done = _settled(service, run_id)

    assert done["status"] == "completed", done["status"]
    assert all(_confirmed(service, item["path"]) for item in selections)
    for path, data in before.items():
        assert Path(path).read_bytes() == data, path  # nothing was written to a file
    results = [done.get("result") or {}] + [
        segment.get("result") or {} for segment in done.get("segments") or []
    ]
    named_left_out = {
        Path(entry["path"]).name for result in results for entry in result.get("left_out") or []
    }
    assert named_left_out == set(), (
        f"approved tracks are reported as left out after Continue: {sorted(named_left_out)}"
    )
