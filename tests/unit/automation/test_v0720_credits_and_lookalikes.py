"""v0.7.20 Full Auto from a proposal review: featured credits and look-alike punctuation.

The review covered a sample of 1,000 Full Auto proposals, made with the featured-artist
setting "primary_only". Everything runs on the synthetic UAT seed and never touches a provider.
"""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.automation.service import (
    AutomationService,
    _full_auto_artist_change_is_safe,
    _is_featured_reduction,
    _review_item_has_metadata_changes,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)

_DOT = "\N{ONE DOT LEADER}"
_RATIO = "\N{RATIO}"
_CANONICAL = (
    "Deep Research used canonical recording data and original-release chronology "
    "(original-album verification v18; precision-guards policy v1). "
    "Human review remains required."
)


# ---- 1: the artist gate follows the featured-artist setting ----------------------------------


@pytest.mark.parametrize(
    ("current", "proposed", "filename"),
    [
        ("Toby Keith Feat. Willie Nelson", "Toby Keith", "05 Beer for My Horses.mp3"),
        (f"Sean Paul Feat{_DOT} Sasha", "Sean Paul", "07 I Am Still in Love.mp3"),
        (
            f"Montell Jordan Feat{_DOT} Master P{_DOT} & Silkk \N{APOSTROPHE}The Shocker"
            "\N{APOSTROPHE} Fiend",
            "Montell Jordan",
            "03 Let Us Ride.mp3",
        ),
        # The tag credits the guest; the filename carries the featured credit.
        ("Rikrok", "Shaggy", "Shaggy Feat Rikrok - It Was Not Me.mp3"),
    ],
)
def test_primary_only_drops_a_featured_guest_without_recrediting(
    current: str, proposed: str, filename: str
) -> None:
    path = Path("M:/Music/Compilation") / filename
    assert _full_auto_artist_change_is_safe(
        current, proposed, path, featured_artist_policy="primary_only"
    )
    # Including featured artists keeps the pre-0.7.20 verdict: the credit changes.
    assert not _full_auto_artist_change_is_safe(
        current, proposed, path, featured_artist_policy="include_featured"
    )


@pytest.mark.parametrize(
    ("current", "proposed", "filename"),
    [
        ("Dr. Hook & The Medicine Show", "Dr. Hook", "05 Sylvias Mother.mp3"),
        ("Bobby", "Bobby Valentino", "02 Slow Down.mp3"),
        # The guest is not the primary act.
        ("Toby Keith Feat. Willie Nelson", "Willie Nelson", "05 Beer for My Horses.mp3"),
        ("Tito Puente", "Rikrok", "Shaggy Feat Rikrok - It Was Not Me.mp3"),
    ],
)
def test_primary_only_still_refuses_another_act(current: str, proposed: str, filename: str) -> None:
    path = Path("M:/Music/Compilation") / filename
    assert not _full_auto_artist_change_is_safe(
        current, proposed, path, featured_artist_policy="primary_only"
    )


def test_a_lookalike_dot_featured_credit_is_a_featured_reduction() -> None:
    assert _is_featured_reduction(f"Sean Paul Feat{_DOT} Sasha", "Sean Paul")
    assert not _is_featured_reduction("Dr. Hook & The Medicine Show", "Dr. Hook")


def _gate_service(monkeypatch: pytest.MonkeyPatch, counts: dict[str, int]) -> Any:
    monkeypatch.setattr(
        automation_module,
        "InventoryRepository",
        lambda _session: SimpleNamespace(
            count_artist_spellings=lambda *names: {n: counts.get(n, 0) for n in names}
        ),
    )
    service = SimpleNamespace(session_factory=lambda: nullcontext(object()))
    service._full_auto_credit_splits_library = lambda current, proposed: (
        AutomationService._full_auto_credit_splits_library(service, current, proposed)  # type: ignore[arg-type]
    )
    # 0.7.46: no recorded canonical spelling (the artist-name authority) in these cases.
    service._artist_identity_has_canonical = lambda _current, _proposed: False
    return service


@pytest.mark.parametrize(
    ("current", "proposed", "policy", "safe"),
    [
        # Most library files still carry the featured credit: the setting decides, not Plex.
        (f"Sean Paul Feat{_DOT} Sasha", "Sean Paul", "primary_only", True),
        (f"Sean Paul Feat{_DOT} Sasha", "Sean Paul", "include_featured", False),
        # A "with" credit is an accompaniment the library keeps (0.7.9) on every route.
        ("Toby Keith with Willie Nelson", "Toby Keith", "primary_only", False),
        ("Blink 182", "blink-182", "primary_only", False),
    ],
)
def test_one_artist_gate_for_every_automatic_route(
    monkeypatch: pytest.MonkeyPatch, current: str, proposed: str, policy: str, safe: bool
) -> None:
    service = _gate_service(monkeypatch, {current: 6, proposed: 1})
    path = Path("M:/Music/Compilation/05 Some Title.mp3")
    assert (
        AutomationService._full_auto_artist_is_safe(
            service,  # type: ignore[arg-type]
            current,
            proposed,
            path,
            featured_artist_policy=policy,  # type: ignore[arg-type]
        )
        is safe
    )


def _seed(tmp_path: Path, name: str, *, policy: str, **changes: object) -> tuple[Any, Any]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    settings = service._settings().model_copy(
        update={
            "full_auto_moderate_evidence": "apply_confident_fields",
            "featured_artist_policy": policy,
        }
    )
    service._settings = lambda: settings  # type: ignore[method-assign]
    with service.session_factory.begin() as session:
        inventory = session.scalar(select(InventoryRecordModel))
        candidate = session.scalar(select(IdentificationCandidateModel))
        assert inventory is not None and candidate is not None
        inventory.album = "Synthetic Source Album"
        inventory.date = "2003"
        candidate.provider = "musicbrainz-deep-research"
        candidate.provider_recording_id = "recording-id"
        candidate.provider_release_id = "release-id"
        candidate.release_group_id = "release-group-id"
        candidate.title = inventory.title
        candidate.album = "Canonical Original Album"
        candidate.release_date = "1977-10-01"
        candidate.original_release_date = "1977-10-01"
        candidate.edition = "US \N{MIDDLE DOT} Official"
        candidate.recording_confidence_score = 0.98
        candidate.release_confidence_score = 0.49
        candidate.confidence_score = 0.98
        candidate.composer = None
        candidate.query_summary = _CANONICAL
        candidate.status = "proposed"
        inventory.review_state = "required"
        inventory.current_identification_run_id = candidate.identification_run_id
        for key, value in changes.items():
            target, field = key.split("__")
            setattr(inventory if target == "inventory" else candidate, field, value)
        session.add(
            CandidateEvidenceModel(
                candidate_id=candidate.id,
                source="MusicBrainz",
                kind="release_chronology",
                supports=True,
                weight=0.9,
                summary="MusicBrainz release-group chronology names the original album.",
                source_url=None,
                retrieved_at=datetime(2026, 9, 29, tzinfo=UTC),
            )
        )
    return seeded, service


@pytest.mark.parametrize(
    ("policy", "artist_locked"), [("primary_only", False), ("include_featured", True)]
)
def test_a_strong_row_writes_the_primary_artist_under_primary_only(
    tmp_path: Path, policy: str, artist_locked: bool
) -> None:
    """Example: "Toby Keith Feat. Willie Nelson" -> "Toby Keith" was judged a re-credit, so the
    album route wrote with the artist locked and the strong row lost its tier."""

    seeded, service = _seed(
        tmp_path,
        f"feat-{policy}",
        policy=policy,
        inventory__artist="Toby Keith Feat. Willie Nelson",
        candidate__artist="Toby Keith",
    )
    try:
        item, release_preserved = service._full_auto_review_selection(seeded.source_path)
        locked = [] if item is None else service._full_auto_locked_fields(item)
    finally:
        service.close()

    assert item is not None and release_preserved is False
    assert item.proposed_album == "Canonical Original Album"
    assert ("artist" in locked) is artist_locked
    if not artist_locked:
        assert item.proposed_artist == "Toby Keith"


# ---- 2a: a look-alike-only difference is a write ---------------------------------------------


def _queue_item(**values: object) -> Any:
    fields = {
        "title": "Song",
        "artist": "Artist",
        "album_artist": "Artist",
        "album": "Album",
        "date": "1965",
        "genre": None,
        "composer": None,
        "producer": None,
        "publisher": None,
    }
    item: dict[str, object] = {}
    for name, value in fields.items():
        item[f"current_{name}"] = values.get(f"current_{name}", value)
        item[f"proposed_{name}"] = values.get(f"proposed_{name}", value)
    return SimpleNamespace(**item)


def test_a_lookalike_only_difference_counts_as_a_metadata_change() -> None:
    item = _queue_item(
        current_artist=f"Sammy Davis Jr{_DOT}",
        current_album_artist=f"Sammy Davis Jr{_DOT}",
        proposed_artist="Sammy Davis Jr.",
    )
    assert _review_item_has_metadata_changes(item)
    assert _review_item_has_metadata_changes(
        _queue_item(current_album=f"Hits{_RATIO} 1965", proposed_album="Hits: 1965")
    )
    # The same look-alike on both sides (a kept value) is no change by itself.
    kept = _queue_item(
        current_artist=f"Sammy Davis Jr{_DOT}",
        current_album_artist=f"Sammy Davis Jr{_DOT}",
        proposed_artist=f"Sammy Davis Jr{_DOT}",
    )
    assert not _review_item_has_metadata_changes(kept)


# ---- 2b: a written file keeps no look-alike; an unwritten file is untouched ------------------


def _retag(service: AutomationService, path: Path, **frames: str) -> None:
    """Give the seed file look-alike tags and record them as the scanned inventory."""

    tags = ID3(path)
    for frame, text in (
        (TIT2, frames.get("title")),
        (TPE1, frames.get("artist")),
        (TPE2, frames.get("album_artist")),
        (TALB, frames.get("album")),
    ):
        if text is not None:
            tags.setall(frame.__name__, [frame(encoding=3, text=[text])])
    tags.save(path)
    stat = path.stat()
    with service.session_factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        record.size_bytes = stat.st_size
        record.modified_time_ns = stat.st_mtime_ns
        for name, value in frames.items():
            setattr(record, name, value)


_LOOKALIKE_TAGS = {
    "artist": f"Sammy Davis Jr{_DOT}",
    "album_artist": f"Sammy Davis Jr{_DOT}",
    "album": f"Sounds Of The Sixties{_RATIO} 1965",
}
# Real typographic characters are not look-alikes and are written exactly.
_TYPOGRAPHIC_TITLE = "Don\N{RIGHT SINGLE QUOTATION MARK}t Stop\N{HORIZONTAL ELLIPSIS}"


@pytest.mark.parametrize("apply_locks", [False, True])
def test_review_apply_preserves_lookalikes_in_the_fields_the_owner_keeps(
    tmp_path: Path, apply_locks: bool
) -> None:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-lookalike-apply-{apply_locks}")
    service = AutomationService.open(seeded.app_paths)
    locks = {"lock_title": True, "lock_artist": True, "lock_album": True}
    try:
        _retag(service, seeded.source_path, title=_TYPOGRAPHIC_TITLE, **_LOOKALIKE_TAGS)
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        candidate_id = item.top_candidate_id
        service.approve(seeded.source_path, candidate_id, **locks)
        approved = service._review_queue_item(seeded.source_path)
        assert approved is not None
        assert approved.proposed_artist == _LOOKALIKE_TAGS["artist"]
        assert approved.proposed_album == _LOOKALIKE_TAGS["album"]
        assert approved.proposed_title == _TYPOGRAPHIC_TITLE
        # Apply uses the decision's exact values even when the live controls are absent.
        apply_options: dict[str, Any] = locks if apply_locks else {}
        preview = service.preview_review_apply(seeded.source_path, candidate_id, **apply_options)
        assert preview["lookalike_punctuation_repaired"] == 0
        result = service.execute_review_apply(
            seeded.source_path,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            synchronize_plex=False,
            **apply_options,
        )
    finally:
        service.close()

    assert result["lookalike_punctuation_repaired"] == 0
    written = inspect_media(Path(str(result["target_path"]))).metadata
    assert written.title == _TYPOGRAPHIC_TITLE
    assert written.artists == (_LOOKALIKE_TAGS["artist"],)
    assert written.album_artist == _LOOKALIKE_TAGS["album_artist"]
    assert written.album == _LOOKALIKE_TAGS["album"]


class _NoArtwork:
    def discover(self, release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def _full_auto(
    service: AutomationService,
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backup_directory: Path,
) -> dict[str, Any]:
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    preview = service.preview_full_auto([path])
    return service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))


def test_full_auto_writes_a_lookalike_only_correction_and_counts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Example: the catalog's "Sammy Davis Jr." was dropped as "no change" and the file kept
    "Sammy Davis Jr<U+2024>"."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lookalike-full-auto")
    service = AutomationService.open(seeded.app_paths)
    try:
        _retag(service, seeded.source_path, **_LOOKALIKE_TAGS)
        approval = service.approve_values(
            seeded.source_path,
            artist="Sammy Davis Jr.",
            evidence_note="The catalog spells the credit with a period.",
        )
        # The omitted album is kept, and recorded with real punctuation.
        assert approval["values"]["album"] == "Sounds Of The Sixties: 1965"
        result = _full_auto(service, seeded.source_path, monkeypatch, seeded.backup_directory)
    finally:
        service.close()

    item = result["items"][0]
    assert item["outcome"] == "applied", item
    assert item["metadata_operation_id"]
    # The artist, the album artist that follows it, and the kept album.
    assert item["lookalike_punctuation_repaired"] == 3
    assert result["lookalike_punctuation_repaired"] == 3
    written = inspect_media(Path(item.get("target_path") or seeded.source_path)).metadata
    assert written.artists == ("Sammy Davis Jr.",)
    assert written.album_artist == "Sammy Davis Jr."
    assert written.album == "Sounds Of The Sixties: 1965"


def test_full_auto_never_touches_a_file_it_does_not_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-lookalike-untouched")
    service = AutomationService.open(seeded.app_paths)
    try:
        _retag(service, seeded.source_path, **_LOOKALIKE_TAGS)
        item = service._review_queue_item(seeded.source_path)
        assert item is not None
        # Keep Current for every field and the filename: nothing to write.
        service.approve(
            seeded.source_path,
            item.top_candidate_id,
            lock_filename=True,
            lock_title=True,
            lock_artist=True,
            lock_album=True,
            lock_date=True,
            lock_genre=True,
            lock_composer=True,
            lock_producer=True,
            lock_publisher=True,
        )
        approved = service._review_queue_item(seeded.source_path)
        assert approved is not None
        # An approval that changes nothing records the file's own spelling.
        assert approved.proposed_artist == f"Sammy Davis Jr{_DOT}"
        assert approved.proposed_album == f"Sounds Of The Sixties{_RATIO} 1965"
        before = hashlib.sha256(seeded.source_path.read_bytes()).hexdigest()
        result = _full_auto(service, seeded.source_path, monkeypatch, seeded.backup_directory)
    finally:
        service.close()

    item_result = result["items"][0]
    assert str(item_result["outcome"]).startswith("no_changes"), item_result
    assert item_result["metadata_operation_id"] is None
    assert result["lookalike_punctuation_repaired"] == 0
    assert hashlib.sha256(seeded.source_path.read_bytes()).hexdigest() == before
    assert inspect_media(seeded.source_path).metadata.artists == (f"Sammy Davis Jr{_DOT}",)
