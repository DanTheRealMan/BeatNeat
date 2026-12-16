"""0.7.96 part B: short clips' fingerprints: containment matching of a clip under 30 s
inside a longer copy, and clips under 3 s too short to fingerprint (domain/chromaprint.py,
application/library_copies.py, application/fingerprint_service.py)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from beatneat.application import library_copies
from beatneat.application.fingerprint_service import (
    TOO_SHORT_REASON,
    FingerprintService,
    has_unavailable_fingerprint_anchor,
    is_too_short_to_fingerprint,
)
from beatneat.audio.fingerprint import (
    FingerprintAvailability,
    FingerprintDecodeError,
    FingerprintGenerationError,
    FingerprintResult,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import (
    MIN_OVERLAP_ITEMS,
    compress_fingerprint,
    contained_bit_error_rate,
    fingerprint_bit_error_rate,
)
from beatneat.domain.pipeline import FingerprintState


def _items(count: int, seed: int) -> list[int]:
    rng = random.Random(seed)
    return [rng.getrandbits(32) for _ in range(count)]


def _flip(items: list[int], share: float, seed: int) -> list[int]:
    rng = random.Random(seed)
    flipped = []
    for item in items:
        for bit in range(32):
            if rng.random() < share:
                item ^= 1 << bit
        flipped.append(item)
    return flipped


def test_a_short_clip_is_found_inside_a_longer_copy() -> None:
    album_track = _items(322, 1)  # about 39.8 s
    clip = _flip(album_track[:160], 0.03, 2)  # the first 19.8 s, another encoding
    assert fingerprint_bit_error_rate(clip, album_track) is None  # under 30 s: no comparison
    found = contained_bit_error_rate(clip, album_track)
    assert found is not None and found.containment
    assert found.offset_items == 0 and found.matches()
    assert found.min_overlap == 128  # 80 % of 160
    trimmed = album_track[40:200]  # a clip from the middle
    middle = contained_bit_error_rate(trimmed, album_track)
    assert middle is not None and middle.offset_items == 40 and middle.bit_error_rate == 0.0
    swapped = contained_bit_error_rate(album_track, trimmed)
    assert swapped is not None and swapped.offset_items == -40
    other = contained_bit_error_rate(_items(160, 9), album_track)
    assert other is not None and not other.matches()


def test_too_short_or_uniform_clips_are_not_compared() -> None:
    assert contained_bit_error_rate(_items(20, 3), _items(300, 4)) is None
    assert contained_bit_error_rate([7] * 100, [7] * 400) is None


def test_library_copies_compare_short_clips_only_with_containment() -> None:
    library_copies.clear_comparison_cache()
    album_track = _items(322, 5)
    clip = album_track[:160]
    stored_clip = compress_fingerprint(clip)
    stored_track = compress_fingerprint(album_track)
    assert library_copies.fingerprint_comparison(stored_clip, stored_track) is None
    contained = library_copies.fingerprint_comparison(stored_clip, stored_track, containment=True)
    assert contained is not None and contained.matches()
    assert library_copies.fingerprints_match(stored_clip, stored_track, containment=True)
    assert len(album_track) >= MIN_OVERLAP_ITEMS


class _Adapter:
    """fpcalc on a short clip: "ERROR: Empty fingerprint" (a decode error, exit 1), another
    failure, or a fingerprint it could make after all."""

    def __init__(self, outcome: str) -> None:
        self.outcome = outcome
        self.calls: list[Path] = []

    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        self.calls.append(path)
        if self.outcome == "empty":
            raise FingerprintDecodeError("ERROR: Empty fingerprint")
        if self.outcome == "failed":
            raise FingerprintGenerationError("Chromaprint response has no fingerprint.")
        return FingerprintResult("AQAAEUmUaEkSRZEGAA", 0.5)


@pytest.mark.parametrize("outcome", ["empty", "failed", "made"])
def test_a_clip_under_three_seconds_is_too_short_not_failed(tmp_path: Path, outcome: str) -> None:
    assert is_too_short_to_fingerprint(0.5) and not is_too_short_to_fingerprint(3.0)
    assert not is_too_short_to_fingerprint(None)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    chirp = tmp_path / "30.mp3"
    chirp.write_bytes(b"synthetic")
    stat = chirp.stat()
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=chirp, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
        )
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    with session_factory.begin() as session:
        session.execute(
            update(InventoryRecordModel).values(duration_seconds=0.5, metadata_state="read")
        )
    adapter = _Adapter(outcome)
    record = FingerprintService(session_factory, adapter).fingerprint_file(chirp)
    assert adapter.calls == [chirp]
    if outcome == "made":
        # A fingerprint Chromaprint could make is kept.
        assert record.fingerprint_state is FingerprintState.READY
        return
    assert record.fingerprint_state is FingerprintState.TOO_SHORT
    assert has_unavailable_fingerprint_anchor(record)
    assert record.unresolved_reason == TOO_SHORT_REASON
