"""The automation lane builds a different synthetic library for almost every case."""

from __future__ import annotations

import gc
from collections.abc import Iterator
from pathlib import Path
from weakref import ReferenceType, ref

import pytest

from beatneat.application.playlist_index import playlist_index_for
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot


@pytest.fixture(scope="module")
def retired_libraries() -> Iterator[dict[str, ReferenceType[object]]]:
    """Check after function fixtures have finished, even when run alone or on xdist."""
    references: dict[str, ReferenceType[object]] = {}
    yield references
    gc.collect()
    assert not [key for key, reference in references.items() if reference() is not None]


def test_retire_synthetic_library_after_case(
    tmp_path: Path, retired_libraries: dict[str, ReferenceType[object]]
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(engine)
        with factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(tmp_path), available=True)
        index = playlist_index_for(factory)
        assert index.full_listing_due()
        assert playlist_index_for(create_session_factory(engine)) is index
        retired_libraries["playlist index"] = ref(index)
        retired_libraries["compiled SQL dialect"] = ref(engine.dialect)
    finally:
        engine.dispose()
