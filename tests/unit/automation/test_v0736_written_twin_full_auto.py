"""v0.7.36: a byte-identical copy follows its written twin, through research and Full Auto.

Everything runs on synthetic UAT fixtures and the real transaction services: the twin's write,
its Undo and rewrite are real ``file_apply`` / ``file_undo`` events, so the indexed lookups, the
copy's hashing and the carried research run are exercised end to end. No provider is contacted:
identification uses the seed's offline AcoustID and MusicBrainz doubles.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import beatneat.automation.service as automation_module
from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.written_twin import (
    WRITTEN_TWIN_MARKER,
    WrittenTwin,
    WrittenTwinCover,
    find_written_twin,
)
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import (
    WRITTEN_TWIN_EVIDENCE_KIND,
    WRITTEN_TWIN_PROVIDER,
)

_VERIFIED_TITLE = "Synthetic Verified Title"
_VERIFIED_ALBUM = "Synthetic Verified Album"


class _Fingerprints:
    """The seed's synthetic fingerprint for every copy of its fixture."""

    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _identification(service: AutomationService) -> IdentificationService:
    return IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    )


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    return seeded, AutomationService.open(seeded.app_paths)


def _copy(service: AutomationService, seeded: UatSeedResult, name: str) -> Path:
    """A byte-identical copy of the seed's fixture, scanned and fingerprinted."""

    copy = seeded.media_directory / name / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    return copy


def _record(service: AutomationService, path: Path) -> InventoryRecord:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _top_candidate(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=8)
    return candidates[0] if candidates else None


def _apply(service: AutomationService, path: Path, candidate_id: str) -> str:
    preview = service.preview_review_apply(path, candidate_id)
    receipt = service.execute_review_apply(
        path,
        candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )
    return str(receipt["operation_id"])


def _write_twin(service: AutomationService, seeded: UatSeedResult, **approval: Any) -> str:
    """Approve the seed's researched proposal and write it: the copies' twin."""

    service.approve(seeded.source_path, seeded.candidate_id, **approval)
    return _apply(service, seeded.source_path, seeded.candidate_id)


def _twin(service: AutomationService, path: Path) -> WrittenTwin | None:
    return find_written_twin(service.session_factory, _record(service, path))


def test_a_copy_finds_the_values_written_to_its_twin(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-match")
    try:
        copy = _copy(service, seeded, "copy")
        assert _twin(service, copy) is None  # nothing was written yet
        operation_id = _write_twin(service, seeded)

        twin = _twin(service, copy)

        assert twin is not None
        assert Path(twin.path) == seeded.source_path
        assert twin.operation_id == operation_id
        assert twin.decision_origin == "manual"
        assert twin.source_sha256 == seeded.source_sha256
        assert twin.values.title == _VERIFIED_TITLE
        assert twin.values.album == _VERIFIED_ALBUM
        assert twin.values.artist == "MP3 Cleaner UAT"
        assert twin.cover_replaced is False
        # The twin itself is no longer byte-identical to its copy: no twin of its own.
        assert _twin(service, seeded.source_path) is None
    finally:
        service.close()


def test_a_copy_with_other_bytes_has_no_twin(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-other-bytes")
    try:
        copy = _copy(service, seeded, "copy")
        with copy.open("ab") as stream:
            stream.write(b"\x00")
        service.scan(selected_files=[copy])
        _write_twin(service, seeded)

        assert _twin(service, copy) is None
    finally:
        service.close()


def test_an_undone_write_is_no_twin(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-undone")
    try:
        copy = _copy(service, seeded, "copy")
        operation_id = _write_twin(service, seeded)
        assert _twin(service, copy) is not None

        service.undo_review_apply(operation_id)

        assert _twin(service, copy) is None
    finally:
        service.close()


def test_a_write_that_kept_every_value_is_no_twin(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-kept")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(
            service,
            seeded,
            lock_title=True,
            lock_artist=True,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_composer=True,
            lock_producer=True,
            lock_publisher=True,
        )

        assert _twin(service, copy) is None
    finally:
        service.close()


def test_a_rewritten_twin_is_followed_to_its_latest_write(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-rewrite")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)
        # The write reset the twin's research; it is researched and reviewed again.
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(
            seeded.source_path
        )
        _identification(service).identify(seeded.source_path)
        rewrite = service.approve_values(
            seeded.source_path,
            album="Synthetic Original LP",
            date="1969",
            evidence_note="The reviewer corrected the twin's album.",
        )
        second = _apply(service, seeded.source_path, str(rewrite["candidate_id"]))

        twin = _twin(service, copy)

        assert twin is not None
        assert twin.operation_id == second
        assert twin.values.album == "Synthetic Original LP"
        assert twin.values.date == "1969"
        assert twin.values.title == _VERIFIED_TITLE
    finally:
        service.close()


def test_the_most_recently_written_twin_wins(tmp_path: Path) -> None:
    seeded, service = _seed(tmp_path, "twin-latest")
    try:
        other = _copy(service, seeded, "other-twin")
        copy = _copy(service, seeded, "copy")
        # The other twin was researched before any write, then written later than the seed.
        _identification(service).identify(other)
        _write_twin(service, seeded)
        later = service.approve_values(
            other, album="The Other Twin's Album", evidence_note="Reviewed later."
        )
        later_operation = _apply(service, other, str(later["candidate_id"]))

        twin = _twin(service, copy)

        assert twin is not None
        assert twin.operation_id == later_operation
        assert Path(twin.path) == other
        assert twin.values.album == "The Other Twin's Album"
    finally:
        service.close()


def test_research_carries_the_twin_without_a_provider_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-research")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)

        def no_provider(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("A written twin needs no provider request.")

        monkeypatch.setattr(uat_seed._SyntheticAcoustId, "lookup", no_provider)
        outcome = _identification(service).identify(copy)

        assert outcome.disposition == "review_required"
        assert outcome.candidate_count == 1
        assert WRITTEN_TWIN_MARKER in outcome.summary
        candidate = _top_candidate(service, copy)
        assert candidate.provider == WRITTEN_TWIN_PROVIDER
        assert (candidate.title, candidate.album) == (_VERIFIED_TITLE, _VERIFIED_ALBUM)
        dossier = service.get_dossier(candidate.id)
        evidence = [
            item for item in dossier["evidence"] if item["kind"] == WRITTEN_TWIN_EVIDENCE_KIND
        ]
        assert len(evidence) == 1
        assert str(seeded.source_path) in evidence[0]["summary"]
        queue = {item["path"]: item for item in service.list_review()["items"]}
        row = queue[str(copy)]
        assert row["provider"] == WRITTEN_TWIN_PROVIDER
        assert row["reason"].startswith(f'Byte-identical to "{seeded.source_path}"')
        assert row["proposed_title"] == _VERIFIED_TITLE

        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})
        assert lookup["written_twin_count"] == 1
        assert lookup["items"][0]["proposal_follows_twin"] is True
        assert lookup["items"][0]["written_twin"]["path"] == str(seeded.source_path)
    finally:
        service.close()


def _processing(service: AutomationService) -> LibraryProcessingService:
    return LibraryProcessingService(
        session_factory=service.session_factory,
        fingerprint=FingerprintService(service.session_factory, _Fingerprints()),
        identification_factory=lambda: _identification(service),
        deep_research_factory=lambda: _identification(service),
    )


def test_processing_researches_a_settled_copy_once_its_twin_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-processing")
    try:
        copy = _copy(service, seeded, "copy")
        _identification(service).identify(copy)
        processing = _processing(service)
        monkeypatch.setattr(processing, "_provider_retry_is_due", lambda _record: False)
        # Settled research of the copy: nothing would research it again (provider back-off).
        assert processing._needs_deep_research(_record(service, copy)) is False

        _write_twin(service, seeded)
        assert processing._written_twin_state(_record(service, copy)) == "due"
        assert processing._needs_deep_research(_record(service, copy)) is True
        result = processing.process((copy,), _NeverCancelled(), research_artwork=False)

        assert result.written_twin_carried == 1
        assert _top_candidate(service, copy).provider == WRITTEN_TWIN_PROVIDER
        assert processing._written_twin_state(_record(service, copy)) == "follows"
        assert processing._needs_deep_research(_record(service, copy)) is False
    finally:
        service.close()


class _NeverCancelled:
    @staticmethod
    def is_cancelled() -> bool:
        return False


def _enable_full_auto(
    service: AutomationService, seeded: UatSeedResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(
        service,
        "discover_artwork",
        lambda *_a, **_k: {"recommended_candidate": None, "candidates": []},
    )
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)


def _full_auto(service: AutomationService, path: Path) -> dict[str, Any]:
    preview = service.preview_full_auto([path])
    result = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    item = result["items"][0]
    assert result["failed_count"] == 0, item
    return {"result": result, "item": item}


def test_full_auto_writes_the_twins_values_to_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-full-auto")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)
        _identification(service).identify(copy)
        _enable_full_auto(service, seeded, monkeypatch)

        run = _full_auto(service, copy)
        item = run["item"]

        assert item["outcome"] == "applied", item
        assert item["approved"] is True
        assert item["provider"] == WRITTEN_TWIN_PROVIDER
        assert item["written_twin"]["path"] == str(seeded.source_path)
        assert item["written_twin"]["decision_origin"] == "manual"
        assert run["result"]["written_twin_count"] == 1
        twin_tags = inspect_mp3(seeded.source_path).metadata
        copy_tags = inspect_mp3(Path(item.get("target_path") or copy)).metadata
        for field in ("title", "artists", "album", "album_artist", "date", "genre"):
            assert getattr(copy_tags, field) == getattr(twin_tags, field), field
        assert (copy_tags.track_number, copy_tags.disc_number) == (
            twin_tags.track_number,
            twin_tags.disc_number,
        )
        decision = service.history(limit=10)["decisions"][0]
        assert decision["origin"] == "full_auto"
        assert decision["provider"] == WRITTEN_TWIN_PROVIDER
    finally:
        service.close()


def test_full_auto_holds_a_copy_whose_twin_write_was_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-stale")
    try:
        copy = _copy(service, seeded, "copy")
        operation_id = _write_twin(service, seeded)
        _identification(service).identify(copy)
        service.undo_review_apply(operation_id)
        processing = _processing(service)
        assert processing._written_twin_state(_record(service, copy)) == "stale"
        _enable_full_auto(service, seeded, monkeypatch)
        original = copy.read_bytes()

        item = _full_auto(service, copy)["item"]

        assert item["outcome"] == "manual_release_review"
        assert item["recovery_classification"] == {"reason": "written_twin_changed"}
        assert copy.read_bytes() == original
    finally:
        service.close()


def test_full_auto_holds_a_twin_approved_under_other_credit_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-policy")
    try:
        copy = _copy(service, seeded, "copy")
        # Full Auto's own approval of the twin, researched under primary_only credits.
        _write_twin(service, seeded, decision_origin="full_auto")
        _identification(service).identify(copy)
        _enable_full_auto(service, seeded, monkeypatch)
        service.update_settings({"featured_artist_policy": "include_featured"})
        original = copy.read_bytes()

        item = _full_auto(service, copy)["item"]

        assert item["outcome"] == "manual_release_review"
        assert item["recovery_classification"] == {"reason": "written_twin_policy_changed"}
        assert copy.read_bytes() == original
        # Not closed as kept or verified: the copy stays in Review with the twin's values.
        assert _top_candidate(service, copy).provider == WRITTEN_TWIN_PROVIDER
    finally:
        service.close()


def test_the_copys_manual_approval_wins_over_its_twin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-manual-approval")
    try:
        copy = _copy(service, seeded, "copy")
        _identification(service).identify(copy)
        own = service.approve_values(
            copy, album="The Copy's Own Album", evidence_note="Reviewed this file by hand."
        )
        _write_twin(service, seeded)
        processing = _processing(service)
        assert processing._written_twin_state(_record(service, copy)) is None
        assert processing._needs_deep_research(_record(service, copy)) is False
        _enable_full_auto(service, seeded, monkeypatch)

        item = _full_auto(service, copy)["item"]

        assert item["candidate_id"] == own["candidate_id"]
        assert "written_twin" not in item
        written = inspect_mp3(Path(item.get("target_path") or copy)).metadata
        assert written.album == "The Copy's Own Album"
    finally:
        service.close()


def test_the_copys_manual_keep_wins_over_its_twin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-manual-keep")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)
        _identification(service).identify(copy)
        carried = _top_candidate(service, copy)
        service.reject(copy, carried.id, reason="The copy is a different master.")
        processing = _processing(service)
        assert processing._written_twin_state(_record(service, copy)) is None
        # Explicit research still offers the twin's values, but Full Auto keeps the decision.
        _identification(service).identify(copy)
        assert processing._written_twin_state(_record(service, copy)) == "follows"
        _enable_full_auto(service, seeded, monkeypatch)
        original = copy.read_bytes()

        item = _full_auto(service, copy)["item"]

        assert item["outcome"] == "manual_release_review"
        assert item["recovery_classification"] == {"reason": "manual_decision_protected"}
        assert copy.read_bytes() == original
    finally:
        service.close()


def test_full_auto_embeds_the_twins_cover_as_its_reviewed_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-cover")
    try:
        copy = _copy(service, seeded, "copy")
        _write_twin(service, seeded)
        _identification(service).identify(copy)
        _enable_full_auto(service, seeded, monkeypatch)
        found = _twin(service, copy)
        assert found is not None
        cover_url = "https://coverartarchive.org/release/release-id/42.jpg"
        with_cover = WrittenTwin(
            **{
                **{name: getattr(found, name) for name in found.__dataclass_fields__},
                "cover_replaced": True,
                "cover": _caa_cover(cover_url),
                "cover_note": None,
            }
        )
        monkeypatch.setattr(automation_module, "find_written_twin", lambda *_a, **_k: with_cover)
        offered = {
            "image_id": 42,
            "provider_key": "coverartarchive",
            "provider_name": "Cover Art Archive",
            "image_url": cover_url,
        }
        monkeypatch.setattr(
            service,
            "discover_artwork",
            lambda *_a, **_k: {
                "recommended_candidate": {"image": {**offered, "image_id": 7}},
                "candidates": [{"image": offered}, {"image": {**offered, "image_id": 7}}],
            },
        )
        chosen: list[tuple[int, str]] = []

        def preview(_source: Path, _candidate_id: str, **kwargs: Any) -> Any:
            chosen.append((kwargs["image_id"], kwargs["provider_key"]))
            raise automation_module._ArtworkKeptByReview

        monkeypatch.setattr(service, "_preview_artwork_embed", preview)

        item = _full_auto(service, copy)["item"]

        assert chosen == [(42, "coverartarchive")]
        assert item["artwork_choice"] == "written_twin"
        assert item["written_twin"]["cover"]["image_id"] == 42
        assert item["outcome"] == "applied"
    finally:
        service.close()


def _caa_cover(url: str) -> WrittenTwinCover:
    return WrittenTwinCover(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        image_id=42,
        image_url=url,
        sha256="b" * 64,
    )


def test_the_twin_values_are_approved_exactly_on_every_route(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QObject

    from beatneat.ui.review_fields_controller import ReviewFieldsController

    seeded, service = _seed(tmp_path, "twin-exact")
    try:
        copy = _copy(service, seeded, "copy")
        # The reviewer wrote the title without its space to the twin; the file-spelling rule
        # would keep the file's spelling of a researched proposal, but a twin's value is written
        # as it was written.
        approved = service.approve_values(
            seeded.source_path,
            title="SyntheticSource",
            evidence_note="The reviewer wrote the title as the label prints it.",
        )
        _apply(service, seeded.source_path, str(approved["candidate_id"]))
        _identification(service).identify(copy)
        candidate = _top_candidate(service, copy)
        assert candidate.provider == WRITTEN_TWIN_PROVIDER
        assert candidate.title == "SyntheticSource"

        item = service._review_queue_item(copy)
        assert item is not None and item.proposed_title == "SyntheticSource"
        unchecked = SimpleNamespace(isChecked=lambda: False)
        window = QObject()
        window.review_page = SimpleNamespace(
            lock_title_field_checkbox=unchecked,
            lock_artist_field_checkbox=unchecked,
            lock_album_field_checkbox=unchecked,
            lock_album_artist_field_checkbox=unchecked,
            lock_date_field_checkbox=unchecked,
        )
        fields = ReviewFieldsController(window)  # type: ignore[arg-type]
        title, artist, album, _album_artist, _date = fields.effective_review_values(item, candidate)
        assert (title, artist, album) == ("SyntheticSource", candidate.artist, candidate.album)

        assert service.approve_all()["approved"] == 1  # the repository's default values
        assert service.history(limit=5)["decisions"][0]["proposed_title"] == "SyntheticSource"
        service.approve(copy, candidate.id)
        assert service.history(limit=5)["decisions"][0]["proposed_title"] == "SyntheticSource"
    finally:
        service.close()
