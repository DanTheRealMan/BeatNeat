"""Read-only taxonomy audit against synthetic inventory rows."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from beatneat.application.genre_hierarchy_audit import audit_genre_hierarchy
from beatneat.application.genre_taxonomy import GenreTaxonomy
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.genre_values import genres_document
from beatneat.domain.library import InventoryFilter


def test_audit_uses_complete_scoped_inventory_and_keeps_protected_genres(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    current = ("Rock", "Jazz", "Alternative Rock")
    inputs = (
        ("Current", "ok", current),
        ("Unread", "ok", None),
        ("Already specific", "ok", ("Alternative Rock", "Rock")),
        ("Protected", "ok", ("Rock", "Alternative Rock", "Anime")),
        ("Merged", "ok", ("Rock", "Alternative Rock", "R&B/Soul")),
        ("Unavailable", "unavailable", current),
        ("Outside scope", "ok", current),
    )
    paths = tuple(tmp_path / f"{name}.mp3" for name, _, _ in inputs)
    with session_factory.begin() as session:
        for path, (_, state, genres) in zip(paths, inputs, strict=True):
            session.add(
                InventoryRecordModel(
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=path.name,
                    size_bytes=123,
                    modified_time_ns=456,
                    status=state,
                    discovered_at=datetime.now(UTC),
                    genre=genres[0] if genres else "Rock;Alternative Rock",
                    genres=genres_document(genres) if genres is not None else None,
                )
            )
    hierarchy = GenreHierarchy(
        {"rock": "Rock", "alt": "Alternative Rock", "book": "Anime"},
        (("rock", "alt"), ("rock", "book")),
    )
    taxonomy = GenreTaxonomy(hierarchy, "20260102-123001", "a" * 64, "b" * 64)
    scope = InventoryFilter(scope_required=True, scope_files=paths[:-1])
    progress = []

    audit = audit_genre_hierarchy(
        session_factory,
        GenrePolicy(),
        scope,
        taxonomy=taxonomy,
        progress=lambda done, total, _phase: progress.append((done, total)),
    )

    assert (audit.total, audit.examined, audit.unread, audit.stopped) == (5, 5, 1, False)
    assert (audit.snapshot, audit.taxonomy_sha256) == (taxonomy.snapshot, taxonomy.sha256)
    assert progress[-1] == (5, 5)
    assert [(Path(row.path).name, row.hold) for row in audit.findings] == [
        (paths[0].name, None),
        (paths[3].name, "content_label"),
        (paths[4].name, "genre_rules"),
    ]
    assert audit.findings[0].current == current
    assert audit.findings[0].proposed == ("Alternative Rock", "Jazz", "Rock")
    assert (audit.findings[0].size_bytes, audit.findings[0].modified_time_ns) == (123, 456)
    with session_factory() as session:
        assert session.scalars(
            select(InventoryRecordModel.genres).order_by(InventoryRecordModel.id)
        ).all() == [
            genres_document(genres) if genres is not None else None for _, _, genres in inputs
        ]
    assert not any(path.exists() for path in paths)

    stopped = audit_genre_hierarchy(
        session_factory, GenrePolicy(), scope, taxonomy=taxonomy, is_cancelled=lambda: True
    )
    assert stopped.stopped and stopped.examined == 0 and not stopped.findings

    # A repair request can name more files than SQLite's expression-depth limit.
    selected = (paths[0], *(tmp_path / f"Untracked {index}.mp3" for index in range(1500)))
    subset = audit_genre_hierarchy(
        session_factory, GenrePolicy(), scope, taxonomy=taxonomy, paths=selected
    )
    assert (subset.total, subset.examined) == (1, 1)
    assert [Path(row.path) for row in subset.findings] == [paths[0]]
