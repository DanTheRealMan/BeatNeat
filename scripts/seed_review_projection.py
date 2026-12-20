"""Seed an empty scratch folder with a synthetic Review queue.

Run `uv run python -m scripts.seed_review_projection FOLDER --tracks 60001` from a source checkout.
No source files, provider access, or production database are required.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from uuid import UUID

import sqlalchemy as sa
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.db.compressed_text import encode
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository

_NOW = datetime(2026, 1, 2, tzinfo=UTC)
# Decoded and stored byte percentiles measured from release documents. The corpus itself
# keeps only invented credits, recordings and releases, with a unique payload per recording.
_QUANTILES = (
    (0.00, 700, 230),
    (0.50, 5_502, 1_034),
    (0.75, 14_640, 2_356),
    (0.90, 35_318, 5_806),
    (0.99, 90_970, 17_781),
    (1.00, 105_799, 19_051),
)


def _sizes(track: int) -> tuple[int, int]:
    quantile = ((track * 104_729) % 1_000_003) / 1_000_003
    for left, right in pairwise(_QUANTILES):
        if quantile <= right[0]:
            weight = (quantile - left[0]) / (right[0] - left[0])
            return (
                round(left[1] + weight * (right[1] - left[1])),
                round(left[2] + weight * (right[2] - left[2])),
            )
    raise AssertionError(quantile)


def _release_document(
    track: int, artist: str, album: str, recording: str, release: str
) -> tuple[str | bytes, int]:
    decoded_target, stored_target = _sizes(track)
    number = max(1, decoded_target // 650)
    document = {
        "recording_id": recording,
        "title": f"Synthetic recording {track}",
        "artist_credit": artist,
        "artist_identities": [{"credited_name": artist}],
        "releases": [
            {
                "release_id": release if index == 0 else str(UUID(int=(track << 16) + index)),
                "artist_credit": artist,
                "artist_credit_names": [artist],
                "primary_type": "Album",
                "secondary_types": [],
                "title": album if index == 0 else f"{album}, edition {index}",
                "date": f"{1970 + index % 50}-04-14",
                "date_precision": "day",
                "country": "XW",
                "catalog_number": f"SYN-{index:04d}",
                "media": [{"format": "CD", "position": 1, "track_count": 12}],
            }
            for index in range(number)
        ],
        "annotation": "",
    }
    compact = json.dumps(document, separators=(",", ":"))
    filler = max(0, decoded_target - len(compact))
    stored_base = len(encode(compact, enabled=True))
    varied = min(filler, max(0, round((stored_target - stored_base) * 1.31)))
    noise = base64.b64encode(
        hashlib.shake_256(recording.encode("ascii")).digest((varied * 3 + 3) // 4)
    ).decode("ascii")[:varied]
    document["annotation"] = noise + " " * (filler - varied)
    raw = json.dumps(document, separators=(",", ":"))
    return encode(raw, enabled=True), len(raw)


def _library(tmp_path: Path, tracks: int) -> tuple[sa.Engine, Path]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    template = tmp_path / "template.mp3"
    _inspected_file(factory, template)
    with factory.begin() as session:
        inventory = InventoryRepository(session).get_by_path(template)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="synthetic",
            duration_seconds=180,
            generated_at=_NOW,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="test",
            scoring_policy_version="test",
            now=_NOW,
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(
            template,
            (
                replace(
                    _candidate(),
                    title="Song 0",
                    artist="Artist 0",
                    album="Album 0",
                    release_confidence_score=0.90,
                ),
            ),
            identification_run_id=run.id,
        )[0]
        work.finish_identification_run(
            run.id, status="completed", final_disposition="review", summary="Synthetic.", now=_NOW
        )
        run_id, candidate_id = str(run.id), str(candidate.id)
    series = "WITH RECURSIVE seq(n) AS (SELECT 2 UNION ALL SELECT n + 1 FROM seq WHERE n <= :rows) "

    def copied(table: str, changes: dict[str, str]) -> tuple[str, str]:
        names = [column["name"] for column in sa.inspect(engine).get_columns(table)]
        return ", ".join(names), ", ".join(changes.get(name, f"t.{name}") for name in names)

    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA defer_foreign_keys = ON")
        for table, key, value, changes in (
            (
                "inventory_records",
                "t.id",
                "1",
                {
                    "id": "seq.n",
                    "path": "replace(t.path, 'template.mp3', 'song-' || seq.n || '.mp3')",
                    "normalized_path": (
                        "replace(t.normalized_path, 'template.mp3', 'song-' || seq.n || '.mp3')"
                    ),
                    "filename": "'song-' || seq.n || '.mp3'",
                    "title": "'Old song ' || seq.n",
                    "artist": "'Artist ' || (seq.n % 2000)",
                    "album_artist": "'Artist ' || (seq.n % 2000)",
                    "album": "'Old album ' || (seq.n % 6000)",
                    "current_identification_run_id": "'run-' || seq.n",
                },
            ),
            (
                "identification_runs",
                "t.id",
                ":run",
                {"id": "'run-' || seq.n", "inventory_record_id": "seq.n"},
            ),
            (
                "identification_candidates",
                "t.id",
                ":candidate",
                {
                    "id": "'candidate-' || seq.n",
                    "inventory_record_id": "seq.n",
                    "identification_run_id": "'run-' || seq.n",
                    "title": "'Song ' || seq.n",
                    "artist": "'Artist ' || (seq.n % 2000)",
                    "album": "'Album ' || (seq.n % 6000)",
                },
            ),
        ):
            names, values = copied(table, changes)
            parameters = {"rows": tracks, "run": run_id, "candidate": candidate_id}
            used = {name: parameters[name] for name in parameters if f":{name}" in value + series}
            connection.execute(
                sa.text(
                    f"{series}INSERT INTO {table} ({names}) SELECT {values} "
                    f"FROM {table} AS t, seq WHERE {key} = {value}"
                ),
                used,
            )
        chosen = Path(
            connection.execute(
                sa.text("SELECT path FROM inventory_records WHERE id = :id"), {"id": tracks // 2}
            ).scalar_one()
        )
    return engine, chosen


def seed(folder: Path, tracks: int) -> dict[str, object]:
    folder.mkdir(parents=True, exist_ok=False)
    engine, _chosen = _library(folder, tracks - 1)
    lengths: list[tuple[int, int]] = []
    try:
        with engine.begin() as connection:
            records = connection.execute(
                sa.text(
                    "SELECT i.id, c.identification_run_id, c.artist, c.album "
                    "FROM identification_candidates c JOIN inventory_records i "
                    "ON c.inventory_record_id=i.id ORDER BY i.id"
                )
            )
            for page in records.partitions(1000):
                identifiers = []
                results = []
                for sequence, run, artist, album in page:
                    recording = str(UUID(int=1_000_000 + sequence))
                    release = str(UUID(int=2_000_000 + sequence % 6000))
                    identifiers.append((recording, release, run))
                    if sequence % 17 == 0:
                        continue
                    payload, decoded = _release_document(
                        sequence, artist, album, recording, release
                    )
                    lengths.append((len(payload), decoded))
                    results.append(
                        (
                            str(UUID(int=4_000_000 + sequence)),
                            run,
                            recording,
                            payload,
                            _NOW.replace(tzinfo=None).isoformat(sep=" "),
                        )
                    )
                connection.exec_driver_sql(
                    "UPDATE identification_candidates SET provider_recording_id=?, "
                    "provider_release_id=? WHERE identification_run_id=?",
                    identifiers,
                )
                if results:
                    connection.exec_driver_sql(
                        "INSERT INTO provider_results "
                        "(id, identification_run_id, provider, result_kind, external_id, "
                        "payload, from_cache, retrieved_at) "
                        "VALUES (?, ?, 'musicbrainz', 'recording', ?, ?, 0, ?)",
                        results,
                    )
    finally:
        engine.dispose()
    summary: dict[str, object] = {"tracks": tracks, "documents": len(lengths)}
    for index, label in enumerate(("stored", "decoded")):
        ordered = sorted(pair[index] for pair in lengths)
        summary[label] = {
            f"p{percent}": ordered[round((len(ordered) - 1) * percent / 100)]
            for percent in (50, 75, 90, 99, 100)
        }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="An unused folder for the new synthetic database")
    parser.add_argument("--tracks", type=int, default=60_001)
    args = parser.parse_args()
    if args.tracks < 3:
        parser.error("Use at least 3 tracks.")
    print(json.dumps(seed(args.folder.absolute(), args.tracks)), flush=True)


if __name__ == "__main__":
    main()
