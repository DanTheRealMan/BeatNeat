"""0.8.65 review: every Apply embeds the cover its approval saved, the server's too.

The desktop's side is in ``tests/ui/test_v0865_saved_cover_review_fixes.py``. Here the server
applies the approved tags (as it does for the desktop through the server, Review in a browser,
the automation apply operations and an agent's Bulk Apply). It writes the saved cover after the
tags with the same steps (``application/saved_cover_writes``), and leaves a cover it cannot write
owed: ``review.saved_covers.preview`` and ``.execute`` (Activity's Write them now) and the
server's start-up write it later. Invented names only.
"""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation.test_v0861_repair_on_apply import _second_track

from beatneat import cli
from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkMutationExecutor
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_cover_writes import (
    CHANGED,
    REPLACED,
    owed_saved_covers,
    write_saved_covers,
)
from beatneat.application.saved_covers import (
    chosen_cover_document,
    keep_picture,
    save_approved_cover,
    saved_cover_for,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import (
    APPROVED_WITH_KEY,
    EMBEDDED_BY_KEY,
    ReviewerDecisionRepository,
)
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
# The seeded file's own cover, which stays until a saved cover is written.
_ORIGINAL = b"\x89PNG\r\n\x1a\nsynthetic-original-artwork"
_IMAGE = CoverArtImage(
    image_id=41,
    image_url="https://coverartarchive.org/release/invented/front",
    thumbnail_urls=(),
    types=("Front",),
    front=True,
    back=False,
    approved=True,
    comment=None,
)
_PICTURE = ArtworkImageBytes(
    url=_IMAGE.image_url,
    content_type="image/png",
    data=_PNG,
    width=1,
    height=1,
    final_url=_IMAGE.image_url,
)


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0865-server-covers")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    opened.update_settings({"backup_directory": str(seeded.backup_directory)})
    try:
        yield opened
    finally:
        opened.close()


def _approve_with_cover(service: AutomationService, seeded: Any) -> str:
    """Approve the seeded proposal and save the invented cover with it, as Review does."""

    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _PICTURE)
    service.approve(seeded.source_path, seeded.candidate_id)
    with service.session_factory.begin() as session:
        return save_approved_cover(
            session,
            path=seeded.source_path,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=_PICTURE,
        )


def _apply(service: AutomationService, seeded: Any) -> dict[str, Any]:
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    return service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def _cover(path: Path) -> bytes | None:
    pictures = ID3(path).getall("APIC")
    return pictures[0].data if pictures else None


def _waits(service: AutomationService, decision_id: str) -> bool:
    with service.session_factory() as session:
        decision = ReviewerDecisionRepository(session).get(decision_id)
    return decision.status == "active" and APPROVED_WITH_KEY in decision.document


def _embedded_by(service: AutomationService, decision_id: str) -> str | None:
    """The write that settled the saved cover (its decision is superseded by the track's cover
    naming that write), if one did."""

    with service.session_factory() as session:
        repository = ReviewerDecisionRepository(session)
        decision = repository.get(decision_id)
        cover = repository.track(decision.inventory_record_id).cover
    if decision.status != "superseded" or cover is None:
        return None
    return cover.document.get(EMBEDDED_BY_KEY, {}).get("operation_id")


def _apply_without_embedding(service: AutomationService, seeded: Any) -> tuple[str, Path]:
    """Apply the tags with embedding off: the saved cover is left owed."""

    decision_id = _approve_with_cover(service, seeded)
    service.update_settings({"embed_artwork": False})
    result = _apply(service, seeded)
    assert result["saved_covers"]["status"] == "embedding_off"
    assert result["saved_covers"]["waiting_count"] == 1
    service.update_settings({"embed_artwork": True})
    target = Path(result["target_path"])
    assert _cover(target) == _ORIGINAL
    assert _waits(service, decision_id)
    return decision_id, target


def test_the_servers_apply_embeds_the_cover_its_approval_saved(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)

    result = _apply(service, seeded)

    covers = result["saved_covers"]
    assert (covers["status"], covers["embedded_count"], covers["failed_count"]) == (
        "written",
        1,
        0,
    )
    assert _cover(Path(result["target_path"])) == _PNG
    assert _embedded_by(service, decision_id) == covers["embedded"][0]["operation_id"]


def test_write_them_now_writes_the_owed_cover_the_preview_offered(
    service: AutomationService, seeded: Any
) -> None:
    decision_id, target = _apply_without_embedding(service, seeded)

    preview = service.invoke("review.saved_covers.preview", {})
    assert (preview["owed_count"], preview["offered"]) == (1, True)
    assert preview["covers"][0]["path"] == str(target)
    assert preview["covers"][0]["selection_reason"] == "manual"
    assert preview["covers"][0]["release_id"] == preview["covers"][0]["candidate_id"]
    assert preview["covers"][0]["problem"] is None
    with pytest.raises(ValueError, match="changed since the preview"):
        service.invoke("review.saved_covers.execute", {"confirmation_id": "0" * 64})
    assert _cover(target) == _ORIGINAL

    result = service.invoke(
        "review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]}
    )

    assert (result["embedded_count"], result["failed_count"]) == (1, 0)
    assert _cover(target) == _PNG
    assert _embedded_by(service, decision_id) == result["embedded"][0]["operation_id"]
    assert service.invoke("review.saved_covers.preview", {})["owed_count"] == 0


def test_a_file_changed_since_its_apply_is_refused_and_its_cover_stays_saved(
    service: AutomationService, seeded: Any
) -> None:
    decision_id, target = _apply_without_embedding(service, seeded)
    stat = target.stat()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))

    preview = service.invoke("review.saved_covers.preview", {})
    assert (preview["owed_count"], preview["offered"]) == (1, False)
    assert preview["covers"][0]["problem"] == CHANGED
    assert preview["reason"] == CHANGED

    # Write them now (the file's own covers; the start-up catch-up takes sealed ones only).
    result = service.embed_saved_covers([target])

    assert (result["embedded_count"], result["failed"]) == (
        0,
        [{"path": str(target), "reason": CHANGED}],
    )
    assert _cover(target) == _ORIGINAL
    assert _waits(service, decision_id)


def _apply_with_a_failed_cover(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, Path]:
    """Apply the tags with the saved cover listed and confirmed; its write then fails once (as
    a held or failed write would leave it): the cover is owed and sealed."""

    decision_id = _approve_with_cover(service, seeded)
    original = ArtworkMutationExecutor.apply

    def failing(self: Any, **_arguments: Any) -> Any:
        raise ArtworkMutationError("an invented failure before the backup")

    monkeypatch.setattr(ArtworkMutationExecutor, "apply", failing)
    try:
        result = _apply(service, seeded)
    finally:
        monkeypatch.setattr(ArtworkMutationExecutor, "apply", original)
    assert result["saved_covers"]["failed_count"] == 1
    target = Path(result["target_path"])
    assert _cover(target) == _ORIGINAL and _waits(service, decision_id)
    with service.session_factory() as session:
        (owed,) = owed_saved_covers(session)
    assert owed.sealed and owed.apply_operation_id == result["operation_id"]
    return decision_id, target


def test_the_catch_up_after_recovery_writes_a_cover_its_apply_confirmed_that_failed(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.65 verification: recovery itself writes no cover (writes are refused until it
    ends); the catch-up, a run of its own, writes the cover the Apply's confirmation listed."""

    decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)

    report = cli._run_startup_recovery(service, "test server")
    assert "saved_covers" not in report and _cover(target) == _ORIGINAL

    caught = service.invoke("review.saved_covers.catch_up", {})

    assert caught["embedded_count"] == 1 and _cover(target) == _PNG
    assert _embedded_by(service, decision_id) == caught["embedded"][0]["operation_id"]
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"


def test_the_catch_up_never_writes_a_cover_no_confirmation_listed(
    service: AutomationService, seeded: Any
) -> None:
    """Applied with embedding off, the preview listed no cover: the catch-up leaves it for a
    person's Write them now (which writes it)."""

    decision_id, target = _apply_without_embedding(service, seeded)

    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    assert _cover(target) == _ORIGINAL and _waits(service, decision_id)
    preview = service.invoke("review.saved_covers.preview", {})
    service.invoke("review.saved_covers.execute", {"confirmation_id": preview["confirmation_id"]})
    assert _cover(target) == _PNG


def test_the_writer_starts_the_catch_up_as_a_run_once_writes_are_accepted(
    service: AutomationService, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decision_id, target = _apply_with_a_failed_cover(service, seeded, monkeypatch)
    assert service.start_saved_cover_catch_up() is None  # this process doesn't write
    monkeypatch.setattr(service, "_writes_accepted_for_runs", lambda: True)

    run_id = service.start_saved_cover_catch_up()

    assert run_id is not None
    run = service.get_operation_run(run_id, items_offset=0, items_limit=0)
    for _ in range(200):
        if run["status"] not in {"queued", "running"}:
            break
        service.operation_runs.wait(run_id, 0.1)
        run = service.get_operation_run(run_id, items_offset=0, items_limit=0)
    assert run["status"] == "completed", run
    assert run["controls"] is not None
    assert _cover(target) == _PNG
    assert service.start_saved_cover_catch_up() is None  # nothing owed any more


def test_the_writers_readiness_starts_the_catch_up_after_recovery_not_inside_it() -> None:
    order: list[str] = []

    class Held:
        held = True
        other_holder = None

    readiness = WriterReadiness(
        recover=lambda: order.append("recovery") or {},
        writes_in_flight=lambda: 0,
        report=lambda _message: None,
    )
    readiness.attach(Held())
    readiness.after_recovery = lambda: order.append(
        "catch-up while recovering" if readiness.recovering else "catch-up"
    )

    readiness._lease_acquired(True)

    assert order == ["recovery", "catch-up"]


def test_a_saved_cover_replaced_after_it_was_read_is_not_written(
    service: AutomationService, seeded: Any
) -> None:
    """Only the picture that was read (and offered) is written: an approval that saved another
    cover meanwhile makes the earlier one fail with the reason, and nothing is written."""

    _decision_id, target = _apply_without_embedding(service, seeded)
    with service.session_factory() as session:
        (stale,) = owed_saved_covers(session)
    other = replace(_PICTURE, data=_PNG + b"\x00")  # another picture's bytes
    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, other)
    with service.session_factory.begin() as session:
        save_approved_cover(
            session,
            path=target,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=other,
        )
    written: list[object] = []

    outcome = write_saved_covers(
        service.session_factory,
        [stale],
        store=reviewed_cover_store_for(service.paths.data_dir),
        prepare=lambda payload, _path: EmbeddedArtwork(payload.data, payload.content_type),
        write_one=lambda *arguments: written.append(arguments) or (None, False),  # type: ignore[func-returns-value]
    )

    assert written == []
    assert [(saved.path, reason) for saved, reason in outcome.failed] == [(target, REPLACED)]
    assert _cover(target) == _ORIGINAL


# -- a desktop that doesn't hold writing ------------------------------------------------------


def _chosen_cover(service: AutomationService) -> dict[str, Any]:
    """What the read-only desktop sends: the picture kept in the shared store first."""

    keep_picture(reviewed_cover_store_for(service.paths.data_dir), _IMAGE, _PICTURE)
    return chosen_cover_document(_IMAGE, _PICTURE)


def test_an_approval_through_the_server_saves_its_chosen_cover_and_the_apply_embeds_it(
    service: AutomationService, seeded: Any
) -> None:
    approved = service.invoke(
        "review.approve",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "cover": _chosen_cover(service),
        },
    )
    assert approved["cover_saved"] is True
    with service.session_factory() as session:
        saved = saved_cover_for(session, seeded.source_path, candidate_id=seeded.candidate_id)
    assert saved is not None and saved.sha256 == hashlib.sha256(_PNG).hexdigest()

    result = _apply(service, seeded)

    assert result["saved_covers"]["embedded_count"] == 1
    assert _cover(Path(result["target_path"])) == _PNG


def test_an_approval_naming_a_picture_the_store_lacks_is_refused_and_records_nothing(
    service: AutomationService, seeded: Any
) -> None:
    cover = chosen_cover_document(_IMAGE, replace(_PICTURE, data=_PNG + b"\x01"))  # never kept

    with pytest.raises(ValueError, match="not kept on this computer"):
        service.invoke(
            "review.approve",
            {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id, "cover": cover},
        )

    with service.session_factory() as session:
        assert not IdentificationReviewRepository(session).get_approved_decision(
            seeded.source_path, seeded.candidate_id
        )
        assert saved_cover_for(session, seeded.source_path) is None


def test_a_picture_that_arrives_after_the_approval_is_saved_only_while_it_stands(
    service: AutomationService, seeded: Any
) -> None:
    arguments = {
        "path": str(seeded.source_path),
        "candidate_id": seeded.candidate_id,
        "cover": _chosen_cover(service),
    }
    # Not approved (yet): nothing is saved.
    assert service.invoke("review.saved_covers.save", arguments)["saved"] is False
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is None

    service.approve(seeded.source_path, seeded.candidate_id)
    saved = service.invoke("review.saved_covers.save", arguments)

    assert (saved["saved"], saved["applied"]) == (True, False)
    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is not None


def test_a_late_picture_for_an_applied_track_needs_the_pending_mark_and_then_waits(
    service: AutomationService, seeded: Any
) -> None:
    """0.8.65 verification: for a proposal already applied, only the picture its approval
    recorded as pending is saved, and it is owed for Write them now only (never the
    catch-up); any other picture is refused."""

    arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
    other = {**_chosen_cover(service), "image_url": "https://example.invalid/another"}
    service.invoke("review.approve", {**arguments, "pending_cover_url": _IMAGE.image_url})
    result = _apply(service, seeded)
    target = Path(result["target_path"])
    late = {"path": str(target), "candidate_id": seeded.candidate_id}

    assert service.invoke("review.saved_covers.save", {**late, "cover": other})["saved"] is False
    saved = service.invoke("review.saved_covers.save", {**late, "cover": _chosen_cover(service)})

    assert (saved["saved"], saved["applied"]) == (True, True)
    assert service.invoke("review.saved_covers.catch_up", {})["status"] == "nothing_owed"
    assert _cover(target) == _ORIGINAL
    preview = service.invoke("review.saved_covers.preview", {})
    assert preview["owed_count"] == 1 and preview["offered"] is True


def test_a_late_picture_for_an_applied_track_without_a_pending_mark_is_refused(
    service: AutomationService, seeded: Any
) -> None:
    service.approve(seeded.source_path, seeded.candidate_id)
    result = _apply(service, seeded)

    saved = service.invoke(
        "review.saved_covers.save",
        {
            "path": result["target_path"],
            "candidate_id": seeded.candidate_id,
            "cover": _chosen_cover(service),
        },
    )

    assert saved["saved"] is False and "No approval" in saved["message"]


def test_approving_again_through_the_server_keeping_the_current_cover_withdraws_it(
    service: AutomationService, seeded: Any
) -> None:
    arguments = {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id}
    service.invoke("review.approve", {**arguments, "cover": _chosen_cover(service)})

    service.invoke("review.approve", {**arguments, "keep_current_cover": True})

    with service.session_factory() as session:
        assert saved_cover_for(session, seeded.source_path) is None


# -- the previews name the saved covers, and the execute writes the ones confirmed -------------


def test_the_apply_preview_names_the_saved_cover_it_writes(
    service: AutomationService, seeded: Any
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    service.approve(second, candidate)  # no cover chosen for it

    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    bulk = service.invoke(
        "review.apply.bulk_preview",
        {
            "selections": [
                {"path": str(seeded.source_path), "candidate_id": seeded.candidate_id},
                {"path": str(second), "candidate_id": candidate},
            ]
        },
    )

    for document in (preview, bulk):
        (cover,) = document["saved_covers"]
        assert cover["selection_reason"] == "manual"
        assert cover["release_id"] == seeded.candidate_id
        assert (cover["decision_id"], cover["picture_sha256"], cover["name"]) == (
            decision_id,
            hashlib.sha256(_PNG).hexdigest(),
            seeded.source_path.name,
        )
        assert document["saved_covers_note"] is None
    service.update_settings({"embed_artwork": False})
    off = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    assert off["saved_covers"] == [] and "embedding is off" in off["saved_covers_note"]


@pytest.mark.parametrize("named", [True, False])
def test_the_apply_writes_only_the_saved_covers_its_confirmation_named(
    service: AutomationService, seeded: Any, named: bool
) -> None:
    decision_id = _approve_with_cover(service, seeded)
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

    result = service.invoke(
        "review.apply.execute",
        {
            "path": str(seeded.source_path),
            "candidate_id": seeded.candidate_id,
            "confirmation_id": preview["confirmation_id"],
            "source_removal_confirmation_id": preview["source_removal_confirmation_id"],
            "saved_cover_decisions": [decision_id] if named else [],
        },
    )

    target = Path(result["target_path"])
    if named:
        assert result["saved_covers"]["embedded_count"] == 1
        assert _cover(target) == _PNG
    else:  # saved after the preview, as far as this confirmation knows: it stays owed
        assert result["saved_covers"]["status"] == "not_confirmed"
        assert _cover(target) == _ORIGINAL
        assert _waits(service, decision_id)


def _server_takes_writing(service: AutomationService) -> dict[str, Any]:
    """The server takes the writing role: its recovery check, then the start-up catch-up as the
    run of its own it is since the merge into the review approvals part (bus 0174), no longer
    inside the check. Its result stands where the check's report carried it."""

    report = cli._run_startup_recovery(service, "test server")
    assert "saved_covers" not in report
    return {**report, "saved_covers": service.invoke("review.saved_covers.catch_up", {})}


def _confirmed_cover_after_tags(service: AutomationService, seeded: Any) -> tuple[str, Path]:
    _approve_with_cover(service, seeded)
    service.update_settings({"embed_artwork": False})
    result = _apply(service, seeded)
    target = Path(result["target_path"])
    with service.session_factory.begin() as session:
        decision_id = save_approved_cover(
            session,
            path=target,
            candidate_id=seeded.candidate_id,
            image=_IMAGE,
            payload=_PICTURE,
            apply_operation_id=str(result["operation_id"]),
        )
    service.update_settings({"embed_artwork": True})
    return decision_id, target


@pytest.mark.parametrize("replace_source", [False, True])
def test_startup_writes_a_confirmed_desktop_cover_only_to_its_exact_tag_result(
    service: AutomationService, seeded: Any, replace_source: bool
) -> None:
    decision_id, target = _confirmed_cover_after_tags(service, seeded)
    if replace_source:
        stat = target.stat()
        raw = target.read_bytes()
        target.write_bytes(raw[:-1] + bytes((raw[-1] ^ 1,)))
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    report = _server_takes_writing(service)
    assert report["saved_covers"]["embedded_count"] == (0 if replace_source else 1)
    assert _cover(target) == (_ORIGINAL if replace_source else _PNG)
    assert _waits(service, decision_id) is replace_source


@pytest.mark.parametrize("changed_since_cover", [False, True])
def test_restart_checks_the_exact_cover_receipt_before_settling(
    service: AutomationService,
    seeded: Any,
    monkeypatch: pytest.MonkeyPatch,
    changed_since_cover: bool,
) -> None:
    from beatneat.application import saved_cover_writes
    from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore

    decision_id, target = _confirmed_cover_after_tags(service, seeded)

    def lose_settlement(*_args: object, **_kwargs: object) -> bool:
        raise OSError("The synthetic process ended before settling its decision.")

    with monkeypatch.context() as simulation:
        simulation.setattr(saved_cover_writes, "settle_embedded", lose_settlement)
        written = service.embed_saved_covers()
    original_write = written["embedded"][0]["operation_id"]
    original_bytes = target.read_bytes()
    assert _cover(target) == _PNG and _waits(service, decision_id)
    if changed_since_cover:
        stat = target.stat()
        original_bytes = original_bytes[:-1] + bytes((original_bytes[-1] ^ 1,))
        target.write_bytes(original_bytes)
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    events = ArtworkTransactionEventStore(service.session_factory)
    history = events.list_recent()
    _server_takes_writing(service)
    assert _embedded_by(service, decision_id) == (None if changed_since_cover else original_write)
    assert _waits(service, decision_id) is changed_since_cover
    assert target.read_bytes() == original_bytes
    assert events.list_recent() == history
