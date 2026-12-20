"""Third verification (0.8.65, Review comparisons): reading the Review queue must not run
database statements for every row. Invented names; a temporary database."""

from dataclasses import replace
from pathlib import Path

from sqlalchemy import event
from tests.integration.test_review_repository import _candidate, _inspected_file

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository


def _statements_for(tmp_path: Path, tracks: int) -> int:
    folder = tmp_path / str(tracks)
    folder.mkdir()
    engine = create_database(folder / "inventory.sqlite3")
    factory = create_session_factory(engine)
    for index in range(tracks):
        path = folder / f"Artist {index % 7} - Song {index}.mp3"
        _inspected_file(factory, path)
        with factory.begin() as session:
            IdentificationReviewRepository(session).replace_candidates(
                path,
                (
                    replace(
                        _candidate(),
                        title=f"Song {index}",
                        artist=f"Artist {index % 7}",
                        album=f"Album {index % 11}",
                    ),
                ),
            )
    statements = 0

    def count(*_args: object) -> None:
        nonlocal statements
        statements += 1

    event.listen(engine, "before_cursor_execute", count)
    try:
        with factory() as session:
            rows = IdentificationReviewRepository(session).list_full_queue()
    finally:
        event.remove(engine, "before_cursor_execute", count)
        engine.dispose()
    assert len(rows) == tracks
    return statements


def test_reading_the_queue_runs_no_statements_per_row(tmp_path: Path) -> None:
    """The released version reads any queue in 5 statements. The owner's queue has about
    57,000 rows; the design size is 300,000. A statement or more per row turns a read of
    seconds into minutes, on every load, in the desktop, the browser and the server."""

    small = _statements_for(tmp_path, 40)
    large = _statements_for(tmp_path, 160)
    assert large <= small + 10, (small, large)
