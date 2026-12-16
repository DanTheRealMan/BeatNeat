"""0.8.14: the cover facts at production size, from a synthetic fact set.

The measured production-size library has no cover facts yet, so this builds a library of its shape:
147,907 Library tracks in 22,269 albums (10,202 of one track, 6,437 of 2-9, 3,729 of 10-19, 1,875
of 20-99 and 26 of 100 or more, the largest 545), 42,753 unavailable rows beside them, inventory
rows carrying production's 3 KB fingerprint text (a full scan reads about 3.5 KB per track), and
facts for every Library track: 97.7 % with a picture, most albums one picture, about 5 % mixed,
a re-encoded copy on some tracks. It times what the Albums view calls at each refresh:

* ``summarize_album_covers`` for all 22,269 albums in one call (the contract asks for about 1 s
  warm; measured on Windows: see the bound's comment);
* ``cover_facts_coverage`` (one aggregate over the Library scope);
* the read's selection (``select_targets``: the Library joined to the current facts).

Writes go straight to SQLite; nothing reads or writes a media file.
"""

from __future__ import annotations

import hashlib
import random
import time
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from beatneat.application.cover_facts import cover_facts_coverage, summarize_album_covers
from beatneat.automation.cover_facts_runs import select_targets
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import normalize_path
from beatneat.domain.cover_facts import FACTS_VERSION

pytestmark = pytest.mark.performance

TRACKS = 147_907
UNAVAILABLE = 42_753
ALBUM_SHAPE = ((10_202, 1, 1), (6_437, 2, 9), (3_729, 10, 19), (1_875, 20, 99), (26, 100, 545))
FINGERPRINT_TEXT = 3_000
# Warm timings on the development PC (Windows, NVMe): summarize about 0.36 s (it reads the
# facts alone: every stored row is current), coverage 0.6 s and selection 1.5 s (both scan the
# inventory's wide rows for the Library scope). The bounds leave room for a loaded CI runner.
SUMMARY_BOUND_SECONDS = 4.0
COVERAGE_BOUND_SECONDS = 3.0
SELECTION_BOUND_SECONDS = 6.0
_AT = "2026-11-10 12:00:00"
_READ_AT = "2026-11-10T12:00:00.000000+00:00"


def album_sizes(generator: random.Random) -> list[int]:
    """Album sizes of production's shape, summing to exactly ``TRACKS``."""

    sizes: list[int] = []
    for count, low, high in ALBUM_SHAPE:
        for _ in range(count):
            # Skewed towards the band's low end, as real albums are.
            sizes.append(low + int((high - low) * generator.random() ** 2.2))
    sizes[-1] = 545
    # Even out the total within the 20-99 band.
    band_start = sum(count for count, _low, _high in ALBUM_SHAPE[:3])
    difference = TRACKS - sum(sizes)
    step_index = 0
    while difference:
        index = band_start + step_index % ALBUM_SHAPE[3][0]
        step = 1 if difference > 0 else -1
        if ALBUM_SHAPE[3][1] <= sizes[index] + step <= ALBUM_SHAPE[3][2]:
            sizes[index] += step
            difference -= step
        step_index += 1
    return sizes


def _sha(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def build(engine: Engine, root: Path) -> dict[str, list[int]]:
    """The library and its facts; returns the albums as the Albums view keys them."""

    generator = random.Random(2026_11_10)
    sizes = album_sizes(generator)
    assert len(sizes) == 22_269 and sum(sizes) == TRACKS
    filler = "A" * FINGERPRINT_TEXT
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                "VALUES (:path, :key, 1, 1)"
            ),
            {"path": str(root), "key": normalize_path(root)},
        )
    albums: dict[str, list[int]] = {}
    inventory: list[dict[str, object]] = []
    facts: list[dict[str, object]] = []
    record_id = 0
    for album_index, size in enumerate(sizes):
        key = f"artist {album_index % 9_000:04d}\x1falbum {album_index:05d}"
        ids = albums.setdefault(key, [])
        mixed = album_index % 20 == 7
        side = generator.choice((300, 500, 600, 1000, 1200, 1400, 1500, 3000))
        for position in range(size):
            record_id += 1
            ids.append(record_id)
            path = root / f"Artist {album_index % 9_000:04d}" / f"Album {album_index:05d}"
            path = path / f"{position:03d}.mp3"
            inventory.append(
                {
                    "id": record_id,
                    "path": str(path),
                    "key": normalize_path(path),
                    "filename": path.name,
                    "fingerprint": filler,
                    "album": f"Album {album_index:05d}",
                    "artist": f"Artist {album_index % 9_000:04d}",
                }
            )
            roll = generator.random()
            if roll < 0.023:
                facts.append(_fact(record_id, "no_picture"))
                continue
            picture = 1 if mixed and position % 3 == 2 else 0
            reencoded = roll > 0.98
            seed = f"{album_index}:{picture}:{int(reencoded)}"
            facts.append(
                _fact(
                    record_id,
                    "picture",
                    sha=_sha(seed),
                    fingerprint=f"{(album_index * 7_919 + picture * 104_729) & 0xFFFF_FFFF:016x}",
                    side=side // 2 if reencoded else side,
                )
            )
    for index in range(UNAVAILABLE):
        record_id += 1
        path = root / "Gone" / f"{index:06d}.mp3"
        inventory.append(
            {
                "id": record_id,
                "path": str(path),
                "key": normalize_path(path),
                "filename": path.name,
                "fingerprint": filler,
                "album": "Gone",
                "artist": "Gone",
                "status": "unavailable",
            }
        )
    with engine.begin() as connection:
        for start in range(0, len(inventory), 20_000):
            connection.execute(
                text(
                    "INSERT INTO inventory_records (id, path, normalized_path, filename, "
                    "size_bytes, modified_time_ns, status, discovered_at, fingerprint, album, "
                    "artist, artwork_count) VALUES (:id, :path, :key, :filename, 4000000, 7, "
                    ":status, :at, :fingerprint, :album, :artist, 1)"
                ),
                [{"status": "ok", "at": _AT, **row} for row in inventory[start : start + 20_000]],
            )
        for start in range(0, len(facts), 20_000):
            connection.execute(
                text(
                    "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
                    "facts_version, status, width, height, byte_count, mime_type, sha256, "
                    "fingerprint, source, read_at) VALUES (:id, 4000000, 7, :version, :status, "
                    ":side, :side, :bytes, :mime, :sha, :fingerprint, 'read', :at)"
                ),
                facts[start : start + 20_000],
            )
    return albums


def _fact(
    record_id: int,
    status: str,
    *,
    sha: str | None = None,
    fingerprint: str | None = None,
    side: int | None = None,
) -> dict[str, object]:
    picture = status == "picture"
    return {
        "id": record_id,
        "version": FACTS_VERSION,
        "status": status,
        "side": side if picture else None,
        "bytes": (side or 0) * 300 if picture else None,
        "mime": "image/jpeg" if picture else None,
        "sha": sha,
        "fingerprint": fingerprint,
        "at": _READ_AT,
    }


def _timed(call: object) -> tuple[object, float]:
    started = time.perf_counter()
    result = call()  # type: ignore[operator]
    return result, time.perf_counter() - started


def test_production_size_summary_coverage_and_selection(tmp_path: Path) -> None:
    root = tmp_path / "Music"
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        albums = build(engine, root)
        factory = create_session_factory(engine)
        _timed(lambda: summarize_album_covers(factory, albums))  # cold: fills the page cache
        summaries, summary_seconds = _timed(lambda: summarize_album_covers(factory, albums))
        coverage, coverage_seconds = _timed(lambda: cover_facts_coverage(factory))
        selection, selection_seconds = _timed(lambda: select_targets(factory))
        print(
            f"summarize {summary_seconds:.3f} s, coverage {coverage_seconds:.3f} s, "
            f"selection {selection_seconds:.3f} s"
        )
        assert len(summaries) == 22_269  # type: ignore[arg-type]
        mixed = sum(1 for item in summaries.values() if item.mixed)  # type: ignore[attr-defined]
        assert 0 < mixed < 22_269 // 10
        assert coverage.tracks_in_scope == TRACKS  # type: ignore[attr-defined]
        assert coverage.tracks_with_facts == TRACKS  # type: ignore[attr-defined]
        assert selection.targets == []  # type: ignore[attr-defined]
        assert summary_seconds < SUMMARY_BOUND_SECONDS
        assert coverage_seconds < COVERAGE_BOUND_SECONDS
        assert selection_seconds < SELECTION_BOUND_SECONDS
    finally:
        engine.dispose()
