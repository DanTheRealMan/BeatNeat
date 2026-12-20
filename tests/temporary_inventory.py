"""Own a synthetic inventory and close its connections before removing it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from beatneat.db.engine import SessionFactory, create_database, create_session_factory

type TemporaryInventory = tuple[Path, SessionFactory]


@contextmanager
def temporary_inventory() -> Iterator[TemporaryInventory]:
    with TemporaryDirectory(prefix="mp3-cleaner-test-") as directory:
        folder = Path(directory)
        engine = create_database(folder / "inventory.sqlite3")
        try:
            yield folder, create_session_factory(engine)
        finally:
            engine.dispose()
