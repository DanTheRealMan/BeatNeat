"""0.7.94 part B, A9: the coarse-to-fine fingerprint alignment of the twin and hold
checks (``domain/chromaprint.aligned_bit_error_rate``, ``fingerprint_alignment_max_seconds``).

A reviewer needed offsets up to 50 s to find twins whose lead-ins differ; 0.7.92 aligned
about 10 s. Synthetic fingerprints only."""

from __future__ import annotations

import random
from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.library_copies import (
    approved_copies,
    clear_comparison_cache,
    fingerprint_comparison,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import (
    COARSE_CANDIDATES,
    COARSE_STEP_ITEMS,
    COARSE_SUBSAMPLE,
    FINE_RADIUS_ITEMS,
    MAX_ALIGNMENT_ITEMS,
    SECONDS_PER_ITEM,
    aligned_bit_error_rate,
    alignment_items,
    compress_fingerprint,
    fingerprint_bit_error_rate,
)

_NOW = datetime(2026, 11, 1, tzinfo=UTC)


def _items(seed: int, count: int) -> list[int]:
    generator = random.Random(seed)
    return [generator.getrandbits(32) for _index in range(count)]


def _noisy(items: list[int], share: float, seed: int) -> list[int]:
    """``items`` with about ``share`` of their bits flipped (another encoding of the audio)."""

    flipper = random.Random(seed)
    return [item ^ sum(1 << bit for bit in range(32) if flipper.random() < share) for item in items]


def _shifted(items: list[int], seconds: float, seed: int) -> list[int]:
    """The same audio with ``seconds`` more lead-in (random sub-fingerprints first)."""

    lead = round(seconds / SECONDS_PER_ITEM)
    return _items(seed, lead) + items


def test_a_copy_with_40_more_seconds_of_lead_in_matches() -> None:
    audio = _items(1, 1800)
    copy = _noisy(_shifted(audio, 40.0, 2), 0.04, 3)

    old = fingerprint_bit_error_rate(audio, copy)
    assert old is not None and not old.matches()  # 0.7.92's 10 s missed it
    found = aligned_bit_error_rate(audio, copy, max_seconds=60)
    assert found is not None and found.matches()
    assert found.bit_error_rate < 0.08
    assert abs(found.offset_seconds - 40.0) < 0.3
    assert found.raw_bit_error_rate is not None and found.raw_bit_error_rate > 0.4
    # The copy that starts earlier aligns the other way.
    reverse = aligned_bit_error_rate(copy, audio, max_seconds=60)
    assert reverse is not None and reverse.matches()
    assert abs(reverse.offset_seconds + 40.0) < 0.3


def test_the_window_bounds_the_search() -> None:
    audio = _items(4, 1800)
    copy = _noisy(_shifted(audio, 40.0, 5), 0.04, 6)

    narrow = aligned_bit_error_rate(audio, copy, max_seconds=30)
    assert narrow is not None and not narrow.matches()
    ten = aligned_bit_error_rate(audio, copy, max_seconds=10)
    assert ten is not None and ten == fingerprint_bit_error_rate(audio, copy).__class__(
        ten.bit_error_rate, ten.offset_items, ten.overlap_items, ten.raw_bit_error_rate, 163
    )


def test_an_unrelated_fingerprint_never_matches() -> None:
    audio = _items(7, 1800)
    other = _items(8, 1900)

    found = aligned_bit_error_rate(audio, other, max_seconds=90)
    assert found is not None
    assert not found.matches()
    assert found.bit_error_rate > 0.40  # far from even a near match (0.30)


def test_nearby_alignments_keep_the_0792_answer() -> None:
    audio = _items(9, 900)
    copy = _noisy(_shifted(audio, 5.0, 10), 0.03, 11)

    old = fingerprint_bit_error_rate(audio, copy)
    new = aligned_bit_error_rate(audio, copy, max_seconds=60)
    assert old is not None and new is not None
    assert (new.bit_error_rate, new.offset_items, new.overlap_items) == (
        old.bit_error_rate,
        old.offset_items,
        old.overlap_items,
    )
    assert new.raw_bit_error_rate == old.raw_bit_error_rate


def test_the_cpu_bound_holds() -> None:
    audio = _items(12, 4800)  # ten minutes
    copy = _noisy(_shifted(audio, 80.0, 13), 0.04, 14)

    found = aligned_bit_error_rate(audio, copy, max_seconds=90)
    assert found is not None and found.matches()
    limit = alignment_items(90)
    coarse = 2 * len(range(MAX_ALIGNMENT_ITEMS + 1, limit + 1, COARSE_STEP_ITEMS))
    fine = COARSE_CANDIDATES * (2 * FINE_RADIUS_ITEMS + 1)
    bound = (2 * MAX_ALIGNMENT_ITEMS + 1) + coarse + fine
    assert found.offsets_scored is not None and found.offsets_scored <= bound
    # A coarse offset costs an eighth of an exact one: the exact-offset cost stays well below
    # an exhaustive search of every offset of the window.
    cost = (2 * MAX_ALIGNMENT_ITEMS + 1) + coarse / COARSE_SUBSAMPLE + fine
    assert cost < (2 * limit + 1) / 2


def test_comparisons_are_cached_per_pair_and_window() -> None:
    clear_comparison_cache()
    audio = _items(15, 1200)
    copy = _noisy(_shifted(audio, 30.0, 16), 0.04, 17)
    first, second = compress_fingerprint(audio), compress_fingerprint(copy)

    wide = fingerprint_comparison(first, second, alignment_seconds=60)
    assert wide is not None and wide.matches()
    assert fingerprint_comparison(first, second, alignment_seconds=60) is wide
    narrow = fingerprint_comparison(first, second, alignment_seconds=10)
    assert narrow is not None and not narrow.matches()


def test_approved_copies_find_a_twin_with_a_longer_lead_in(tmp_path: Path) -> None:
    """The copy runs 40 s longer: the length window widens with the alignment window, and the
    fingerprint matches once aligned (0.7.94); with 10 s neither holds."""

    clear_comparison_cache()
    audio = _items(18, 1600)
    copy_items = _noisy(_shifted(audio, 40.0, 19), 0.04, 20)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        repository = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        records = []
        for name, items, seconds in (
            ("file.mp3", audio, 198.0),
            ("copy.mp3", copy_items, 238.0),
        ):
            path = tmp_path / name
            record = repository.upsert_discovered_file(
                path=path, size_bytes=4096, modified_time_ns=1, status="ok"
            )
            repository.mark_inspected(
                path=path, status="ok", error_message=None, title="Schism", artist="Tool",
                album="Lateralus", album_artist="Tool", track_number=1, track_total=13,
                disc_number=None, disc_total=None, year=None, date="2001-05-15", genre=None,
                artwork_count=1, duration_seconds=seconds, bitrate=192000, sample_rate=44100,
                channels=2,
            )  # fmt: skip
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=compress_fingerprint(items),
                duration_seconds=seconds,
                generated_at=_NOW,
            )
            records.append(record)
        session.add(
            IdentificationCandidateModel(
                id="candidate-copy",
                inventory_record_id=records[1].id,
                provider="musicbrainz-deep-research",
                title="Schism",
                artist="Tool",
                album="Lateralus",
                album_artist="Tool",
                original_release_date="2001-05-15",
                confidence_score=0.95,
                rank=1,
                status="applied",
                query_summary="Deep Research.",
                retrieved_at=_NOW,
            )
        )
        session.commit()
    fingerprint = compress_fingerprint(audio)
    wide = approved_copies(
        factory,
        inventory_id=records[0].id,
        title="Schism",
        duration_seconds=198.0,
        fingerprint=fingerprint,
        alignment_seconds=60,
    )
    assert [copy.fingerprint_matches for copy in wide] == [True]
    assert wide[0].alignment_seconds is not None and abs(abs(wide[0].alignment_seconds) - 40) < 0.3
    narrow = approved_copies(
        factory,
        inventory_id=records[0].id,
        title="Schism",
        duration_seconds=198.0,
        fingerprint=fingerprint,
        alignment_seconds=10,
    )
    assert narrow == ()
