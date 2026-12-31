"""Library views share exact scope and indexed facts for their counts and rows."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from beatneat.db import recent_file_changes
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.library import InventoryFilter, LibraryBrowse
from beatneat.domain.pipeline import MetadataState, ReviewState
from beatneat.domain.scope import ScanRoot


def test_track_views_compose_with_facets_and_share_exact_scope(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "Music"
    with factory() as session:
        repository = InventoryRepository(session)
        for folder, name, size in (
            (root, "01.flac", 1),
            (root, "02.mp3", 2),
            (root, "03.m4a", 3),
            (root, "04.mp3", 4),
            (root, "05.mp3", 5),
            (tmp_path / "Other", "06.flac", 6),
        ):
            repository.upsert_discovered_file(
                path=folder / name,
                size_bytes=size,
                modified_time_ns=size,
                status="unavailable" if size == 5 else "ok",
            )
        models = {row.filename: row for row in session.scalars(select(InventoryRecordModel))}
        for row in models.values():
            row.title = "Track"
            row.genre = "Jazz"
            row.artwork_count = 1
            row.metadata_state = MetadataState.READ.value
            row.year = 2003
        models["01.flac"].title = "  "
        models["01.flac"].artwork_count = 0
        models["01.flac"].genres = '["Jazz", "Indie Rock"]'
        models["01.flac"].review_state = ReviewState.REQUIRED.value
        models["02.mp3"].genre = "Junk"
        models["02.mp3"].year = 1998
        models["04.mp3"].metadata_state = MetadataState.PENDING.value
        models["04.mp3"].artwork_count = 0
        models["06.flac"].title = None
        session.commit()

        scope = InventoryFilter(
            scope_roots=(ScanRoot(root, recursive=True),),
            scope_required=True,
            include_unavailable=False,
            browse=LibraryBrowse(junk_genres=("Junk",)),
        )
        counts = repository.track_view_counts(scope)
        assert (counts.all, counts.needs_attention, counts.ready_to_review) == (4, 2, 1)
        assert (counts.no_cover, counts.lossless) == (1, 1)
        sorted_rows = repository.list_page(
            limit=4, offset=0, sort_column=18, inventory_filter=scope, include_needs=True
        )
        assert [row.filename for row in sorted_rows] == ["03.m4a", "04.mp3", "02.mp3", "01.flac"]

        selected = replace(
            scope,
            browse=LibraryBrowse(
                view="no_cover", genre="indie rock", year=2003, quality="lossless"
            ),
        )
        total, records = repository.count_and_page(
            limit=3, inventory_filter=selected, include_needs=True
        )
        assert total == 1
        assert [(record.filename, record.needs) for record in records] == [
            ("01.flac", ("no_cover", "no_title")),
        ]
        selected = replace(
            scope,
            browse=LibraryBrowse(need="no_genre", quality="lossy", junk_genres=("Junk",)),
        )
        assert [
            record.filename
            for record in repository.list_page(
                limit=3, offset=0, inventory_filter=selected, include_needs=True
            )
        ] == ["02.mp3"]
        selected = replace(scope, browse=LibraryBrowse(quality="unknown"))
        assert [
            record.filename
            for record in repository.list_page(limit=3, offset=0, inventory_filter=selected)
        ] == ["03.m4a"]


def test_track_view_rejects_unknown_fields_and_impossible_years() -> None:
    for argument in (
        {"view": "file_name"},
        {"quality": "MP3"},
        {"need": "anything"},
        {"year": True},
    ):
        with pytest.raises(ValueError):
            LibraryBrowse(**argument)


def test_recent_changes_use_verified_timestamps_and_order_before_paging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime.now(UTC)
    with factory() as session:
        repository = InventoryRepository(session)
        for name, age in (("Recent.mp3", 1), ("Older.mp3", 10), ("Future.mp3", -1)):
            modified = now - timedelta(days=age)
            repository.upsert_discovered_file(
                path=tmp_path / name,
                size_bytes=100,
                modified_time_ns=int(modified.timestamp()) * 1_000_000_000,
                status="ok",
            )
        session.commit()
        view = LibraryBrowse(view="recently_changed", recent_days=7)
        assert repository.count(inventory_filter=InventoryFilter(browse=view)) == 0

        verified = {
            normalize_path(tmp_path / "Recent.mp3"): now - timedelta(days=5),
            normalize_path(tmp_path / "Older.mp3"): now - timedelta(days=2),
        }
        monkeypatch.setattr(
            "beatneat.db.repositories.recent_verified_changes",
            lambda _session, _cutoff, **_kwargs: verified,
        )
        scope = InventoryFilter(browse=view)
        counts = repository.track_view_counts(scope)
        count, rows = repository.count_and_page(limit=10, inventory_filter=scope)
        assert count == counts.recently_changed == 2
        assert [(row.filename, row.recent_change) for row in rows] == [
            ("Older.mp3", "verified"),
            ("Recent.mp3", "verified"),
        ]
        assert repository.list_page(limit=1, offset=1, inventory_filter=scope)[0].filename == (
            "Recent.mp3"
        )


def test_recent_journal_reads_are_reused_until_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cutoff = datetime(2026, 10, 12, 9, 30, tzinfo=UTC)
    recorded = cutoff + timedelta(minutes=3)
    filename = str(tmp_path / "Confirmed.mp3")
    calls: list[datetime] = []

    def read_applies(
        _session: object,
        model: object,
        _journal: str,
        _field: str,
        since: datetime,
        active_only: bool,
    ) -> list[tuple[str, datetime]]:
        assert not active_only
        if model is recent_file_changes.FileTransactionEventModel:
            calls.append(since)
            if recorded >= since:
                return [(filename, recorded)]
        return []

    monkeypatch.setattr(recent_file_changes, "_recent_applies", read_applies)
    with factory() as session:
        first = recent_file_changes.recent_verified_changes(session, cutoff, include_restores=True)
        assert len(first) == 1
        first.clear()
        later = cutoff + timedelta(minutes=5)
        assert (
            recent_file_changes.recent_verified_changes(session, later, include_restores=True) == {}
        )
        assert len(calls) == 1

        with factory() as writer:
            InventoryRepository(writer).upsert_discovered_file(
                path=Path(filename), size_bytes=100, modified_time_ns=100, status="ok"
            )
            writer.commit()

        assert (
            len(recent_file_changes.recent_verified_changes(session, cutoff, include_restores=True))
            == 1
        )
        assert len(calls) == 2
        assert (
            recent_file_changes.recent_verified_change_for_path(
                session,
                recent_file_changes.normalize_path(Path(filename)),
                cutoff.replace(tzinfo=None),
            )
            == recorded
        )
        assert len(calls) == 2

        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "Rolled back.mp3", size_bytes=100, modified_time_ns=100, status="ok"
        )
        recent_file_changes.recent_verified_changes(session, cutoff, include_restores=True)
        assert len(calls) == 3
        session.rollback()
        recent_file_changes.recent_verified_changes(session, cutoff, include_restores=True)
        assert len(calls) == 4


@pytest.mark.parametrize("include_outside", [False, True])
def test_recent_order_combines_verified_times_and_opt_in_scan_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, include_outside: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime.now(UTC)

    def modified(days_ago: int) -> int:
        return int((now - timedelta(days=days_ago)).timestamp()) * 1_000_000_000

    # The scan notes B's outside change a day ago. Taken from the clock, that moment fell in the
    # same tick as Z's verified time below whenever the clock was coarse (Python 3.12 on Windows
    # reads a 1-15.6 ms system clock), and B then sorted first.
    monkeypatch.setattr("beatneat.db.repositories.time_ns", lambda: modified(1))
    with factory() as session:
        repository = InventoryRepository(session)
        for name in ("A older.mp3", "B outside.mp3", "Z latest.mp3"):
            repository.upsert_discovered_file(
                path=tmp_path / name,
                size_bytes=100,
                modified_time_ns=modified(21),
                status="ok",
                observed_by_scan=True,
            )
        repository.upsert_discovered_file(
            path=tmp_path / "B outside.mp3",
            size_bytes=102,
            modified_time_ns=modified(2),
            status="ok",
            observed_by_scan=True,
        )
        repository.upsert_discovered_file(
            path=tmp_path / "First scan.mp3",
            size_bytes=100,
            modified_time_ns=modified(0),
            status="ok",
            observed_by_scan=True,
        )
        session.commit()
        verified = {
            normalize_path(tmp_path / "Z latest.mp3"): now,
            normalize_path(tmp_path / "A older.mp3"): now - timedelta(days=3),
        }
        monkeypatch.setattr(
            "beatneat.db.repositories.recent_verified_changes",
            lambda _session, _cutoff, **_kwargs: verified,
        )
        scope = InventoryFilter(
            browse=LibraryBrowse(
                view="recently_changed", recent_days=7, recent_include_outside=include_outside
            )
        )
        expected = [("Z latest.mp3", "verified"), ("A older.mp3", "verified")]
        if include_outside:
            expected.insert(1, ("B outside.mp3", "outside"))
        total, first = repository.count_and_page(limit=1, inventory_filter=scope)
        remaining = repository.list_page(limit=10, offset=1, inventory_filter=scope)
        assert total == repository.track_view_counts(scope).recently_changed == len(expected)
        assert [(row.filename, row.recent_change) for row in first + remaining] == expected
        selected = repository.list_selection_rows(inventory_filter=scope)
        assert [Path(row[1]).name for row in selected] == [name for name, _ in expected]
