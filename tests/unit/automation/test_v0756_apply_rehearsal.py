"""v0.7.56: a single Apply and Full Auto refuse up front a write the writer would refuse.

v0.7.55 rehearsed tag writes (``rehearse_tag_writes``) only in the credits, release-identity and
artist-name planners. Here the single-file Apply preview and Full Auto's preview and per-track
plan rehearse the write too: a file whose staged copy the writer would refuse is refused before
a backup is copied, a cover embedded or a provider asked, with the writer's own reason. Synthetic
fixtures only. The refusal is made real by the 0.7.54 cause: an iTunes ID3v2.4 comment whose
empty last value an ID3v2.3 save loses unless it is stored as UTF-16 (``store_values_exactly``,
switched off here, so the tag preservation invariant refuses the write).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import COMM, ID3

import beatneat.audio.id3_writer as id3_writer_module
import beatneat.automation.service as service_module
from beatneat.application import uat_seed
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.write_readiness import (
    WriteRefusedError,
    current_values,
    identity_write_refusal,
)
from beatneat.audio.id3_reader import read_id3_metadata
from beatneat.automation.api import media_write_error_detail
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore

ITUNNORM = " 0000009A 00000078 00000165 00000129 000054CE 000054CE 0000203D 00001EBE 00002A44"


@pytest.fixture(autouse=True)
def _itunes_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The seed as iTunes tagged it: ID3v2.4, the sound-check value then two NUL bytes."""

    original = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original(path)
        tags = ID3(path)
        tags.add(cast(Any, COMM)(encoding=0, lang="eng", desc="iTunNORM", text=[ITUNNORM, ""]))
        tags.save(path, v2_version=4)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)


def _unwritable(monkeypatch: pytest.MonkeyPatch) -> None:
    """The writer as 0.7.54 had it: the empty last value is lost, the write is refused."""

    monkeypatch.setattr(id3_writer_module, "store_values_exactly", lambda *_args: ())


def _file_events(service: AutomationService) -> int:
    return len(FileTransactionEventStore(service.session_factory).list_recent(limit=50))


def test_the_apply_preview_names_the_refusal_and_execute_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-rehearsal")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        _unwritable(monkeypatch)

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)

        assert preview["writable"] is False
        refusal = preview["write_refusal"]
        assert refusal["reason"] == "not_writable_staging"
        assert refusal["predicted"] is True
        assert refusal["cause"] == "unmanaged_tag_changed"
        assert "nothing was written" in refusal["message"]
        events_before = _file_events(service)

        with pytest.raises(WriteRefusedError) as refused:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            )

        assert seeded.source_path.read_bytes() == original
        assert _file_events(service) == events_before  # no intent, no backup, no staged copy
        detail = media_write_error_detail(refused.value)
        assert detail is not None
        assert detail["error"] == "write_refused"
        assert detail["write_refusal"]["cause"] == "unmanaged_tag_changed"
        assert detail["write_refusal"]["preservation"]["reason"] == "unmanaged_tag_changed"
    finally:
        service.close()


def test_without_the_rehearsal_the_writer_still_refuses_at_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-no-rehearsal")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"rehearse_tag_writes": False})
        service.approve(seeded.source_path, seeded.candidate_id)
        _unwritable(monkeypatch)

        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["writable"] is True and preview["write_refusal"] is None

        with pytest.raises(MetadataMutationError) as failed:
            service.execute_review_apply(
                seeded.source_path,
                seeded.candidate_id,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
            )
        assert not isinstance(failed.value, WriteRefusedError)
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_a_writable_file_is_previewed_as_writable(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-apply-writable")
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        assert preview["writable"] is True and preview["write_refusal"] is None
        assert identity_write_refusal(seeded.source_path) is None
        values = current_values(read_id3_metadata(seeded.source_path))
        assert values is not None and values.composer is None
    finally:
        service.close()


def _full_auto_ready(
    service: AutomationService, monkeypatch: pytest.MonkeyPatch, backup_directory: Path
) -> None:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(backup_directory),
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


def test_full_auto_preview_refuses_a_file_no_tag_write_can_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-identity")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Once Upon a Time", evidence_note="Synthetic."
        )
        _full_auto_ready(service, monkeypatch, seeded.backup_directory)
        _unwritable(monkeypatch)
        researched: list[object] = []
        monkeypatch.setattr(
            service,
            "_full_auto_review_selection",
            lambda *_a, **_k: researched.append(_a) or (None, False),
        )

        preview = service.preview_full_auto([seeded.source_path])
        assert preview["write_refused_count"] == 1
        assert preview["write_refusals"][0]["cause"] == "unmanaged_tag_changed"
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )

        item = result["items"][0]
        assert item["outcome"] == "write_refused", item
        assert item["requires_attention"] is True
        assert item["write_refusal"]["reason"] == "not_writable_staging"
        assert "before research" in item["outcome_reason"]
        assert researched == []  # left before any decision or provider work
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()


def test_full_auto_rehearses_the_approved_write_before_the_first_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-full-auto-planned")
    original = seeded.source_path.read_bytes()
    service = AutomationService.open(seeded.app_paths)
    try:
        service.approve_values(
            seeded.source_path, album="Once Upon a Time", evidence_note="Synthetic."
        )
        _full_auto_ready(service, monkeypatch, seeded.backup_directory)
        _unwritable(monkeypatch)
        # The preview's write that keeps every value passes; the approved values do not.
        monkeypatch.setattr(service_module, "identity_write_refusal", lambda _path: None)
        embeds: list[object] = []
        monkeypatch.setattr(service, "execute_artwork_embed", lambda *a, **k: embeds.append(a))

        preview = service.preview_full_auto([seeded.source_path])
        assert preview["write_refusals"] == []
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )

        item = result["items"][0]
        assert item["outcome"] == "write_refused", item
        assert item["write_refusal"]["cause"] == "unmanaged_tag_changed"
        assert "no cover, tags or name changed" in item["outcome_reason"]
        assert not item.get("metadata_operation_id") and not item["artwork_operation_ids"]
        assert embeds == []
        assert seeded.source_path.read_bytes() == original
        assert _file_events(service) == 0

        # The same batch without the rehearsal reaches the writer, which refuses at staging.
        service.update_settings({"rehearse_tag_writes": False})
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
        assert result["items"][0]["outcome"] != "write_refused"
        assert seeded.source_path.read_bytes() == original
    finally:
        service.close()
