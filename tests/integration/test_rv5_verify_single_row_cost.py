"""Fourth verification (0.8.65, Review comparisons): reading ONE Review row must not cost more
as the Library grows. Invented names; a temporary database."""

from __future__ import annotations

import statistics
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.application.review_spellings import review_spelling_sources
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.artist_names import artist_spelling_key

_NOW = datetime(2026, 1, 2, tzinfo=UTC)
_TRACKS = 30_000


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


def test_reading_one_review_row_stays_quick_in_a_large_library(tmp_path: Path) -> None:
    """The server reads one row for every approval, Apply, Full Auto step and browser request;
    the released version takes about 6 ms whatever the Library's size. Each read here uses a
    new repository, as those callers do."""

    engine, path = _library(tmp_path, _TRACKS)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            assert IdentificationReviewRepository(session).get_queue_item(path) is not None
        timings = []
        for _ in range(5):
            with factory() as session:
                started = time.perf_counter()
                IdentificationReviewRepository(session).get_queue_item(path)
                timings.append(time.perf_counter() - started)
    finally:
        engine.dispose()
    milliseconds = statistics.median(timings) * 1000
    assert milliseconds < 60, f"{milliseconds:.0f} ms for one row of {_TRACKS:,} tracks"


def test_review_spelling_counts_are_shared_until_the_inventory_changes(tmp_path: Path) -> None:
    engine, _path = _library(tmp_path, 4)
    factory = create_session_factory(engine)
    key = artist_spelling_key("Artist 2")
    try:
        with factory() as session:
            artists, _albums = review_spelling_sources(session)
            initial = artists.get()
            assert initial.spelling(key) == "Artist 2"
        with factory() as session:
            artists, _albums = review_spelling_sources(session)
            assert artists.get() is initial
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE inventory_records SET artist='ARTIST 2', album_artist='ARTIST 2' WHERE id=2"
            )
        with factory() as session:
            artists, _albums = review_spelling_sources(session)
            assert artists.get().spelling(key) == "ARTIST 2"
    finally:
        engine.dispose()
