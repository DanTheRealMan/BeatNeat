from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import insert, update

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.scope import ScanRoot


@pytest.fixture
def sessions(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    root = tmp_path / "Library"
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        for folder, filename, title, album, status, audio_state in (
            (root, "01.mp3", "=Track A", "Northern Lights", "ok", "attention"),
            (root, "02.mp3", "Track B", "Northern Lights", "ok", "pass"),
            (root, "03.flac", "Track C", "Southern Lights", "ok", "pass"),
            (root, ".04.mp3", "Hidden", "Northern Lights", "ok", "attention"),
            (root, "05.mp3", "Missing", "Northern Lights", "unavailable", "attention"),
            (tmp_path / "Other", "06.mp3", "Other", "Northern Lights", "ok", "attention"),
        ):
            path = folder / filename
            session.execute(
                insert(InventoryRecordModel).values(
                    path=str(path),
                    normalized_path=normalize_path(path),
                    filename=filename,
                    size_bytes=123,
                    modified_time_ns=456,
                    status=status,
                    discovered_at=datetime(2026, 8, 2, tzinfo=UTC),
                    title=title,
                    album=album,
                    album_artist="Studio Artists",
                    audio_integrity_state=audio_state,
                    audio_integrity_version=(
                        None if audio_state == "not_checked" else AUDIT_VERSION
                    ),
                    metadata_state="read",
                    playlist_bpm=120.5,
                    playlist_audio_ready=True,
                )
            )
    try:
        yield factory
    finally:
        engine.dispose()


def test_saved_view_replays_current_library_filter_and_order(sessions: SessionFactory) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import SavedViewInput

    view = SavedViewInput(
        name="Audited tracks",
        layout={
            "source": "tracks",
            "columns": ["audio_integrity", "title", "bpm", "plex_track_key"],
            "pipeline": "integrity_attention",
            "formats": ["mp3"],
        },
    )
    stored = SavedViews(sessions).save(view)
    reopened = SavedViews(sessions)
    assert reopened.listing("tracks") == (stored,)
    assert reopened.listing("albums") == ()
    page = reopened.read(view_id=stored.view_id)
    assert page.total == 1
    assert page.rows == (("attention", "=Track A", 120.5),)
    assert [column.key for column in page.columns] == list(view.layout.columns[:-1])


def test_saved_albums_reuse_the_album_groups_and_search(sessions: SessionFactory) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import SavedViewInput

    service = SavedViews(sessions)
    stored = service.save(
        SavedViewInput(
            name="Northern albums",
            layout={"source": "albums", "columns": ["tracks", "album"], "text": "NORTHERN"},
        )
    )
    assert service.read(view_id=stored.view_id).rows == ((2, "Northern Lights"),)


def test_names_are_unique_and_updates_check_the_saved_version(sessions: SessionFactory) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import SavedViewInput

    service = SavedViews(sessions)
    initial = SavedViewInput(name="Night shift", layout={"source": "tracks", "columns": ["title"]})
    stored = service.save(initial)
    with pytest.raises(ValueError, match="already uses that name"):
        service.save(initial.model_copy(update={"name": "NIGHT SHIFT"}))
    updated = service.save(
        initial,
        view_id=stored.view_id,
        expected_revision=stored.revision,
    )
    with pytest.raises(ValueError, match="changed"):
        service.delete(stored.view_id, stored.revision)
    renamed = service.save(
        initial.model_copy(update={"name": "Day shift"}),
        view_id=updated.view_id,
        expected_revision=updated.revision,
    )
    with pytest.raises(ValueError, match="could not be found"):
        service.read(view_id=updated.view_id)
    assert service.delete(renamed.view_id, renamed.revision)
    assert service.listing("tracks") == ()


def test_csv_preserves_columns_and_quotes_spreadsheet_formulas(sessions: SessionFactory) -> None:
    from beatneat.application.saved_views import SavedViews, write_view_csv
    from beatneat.domain.saved_views import TrackViewLayout

    layout = TrackViewLayout(
        columns=("filename", "title"),
        text="Northern",
        formats=("mp3",),
    )
    source = SavedViews(sessions)
    target = io.StringIO()
    assert write_view_csv(target, source.read(layout=layout)) == 2
    assert list(csv.reader(io.StringIO(target.getvalue()))) == [
        ["Filename", "Title"],
        ["01.mp3", "'=Track A"],
        ["02.mp3", "Track B"],
    ]


def test_export_never_replaces_an_existing_file_or_writes_to_library(
    tmp_path: Path, sessions: SessionFactory
) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    service = SavedViews(sessions)
    layout = TrackViewLayout(columns=("filename",))
    library = tmp_path / "Library"
    library.mkdir()
    forbidden = library / "report.csv"
    with pytest.raises(ValueError, match="outside the library"):
        service.export(target=forbidden, layout=layout)
    assert not forbidden.exists()
    output = tmp_path / "report.csv"
    assert service.export(target=output, layout=layout) == 3
    with pytest.raises(ValueError, match="new CSV"):
        service.export(target=output, layout=layout)
    assert list(csv.reader(io.StringIO(output.read_text(encoding="utf-8-sig")))) == [
        ["Filename"],
        ["01.mp3"],
        ["02.mp3"],
        ["03.flac"],
    ]


def test_export_never_replaces_a_destination_created_while_streaming(
    tmp_path: Path, sessions: SessionFactory
) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    output = tmp_path / "late-report.csv"

    def occupy(_done: int, _total: int) -> None:
        output.write_text("Another report", encoding="utf-8")

    with pytest.raises(ValueError, match="destination became occupied"):
        SavedViews(sessions).export(
            target=output, layout=TrackViewLayout(columns=("filename",)), progress=occupy
        )
    assert output.read_text(encoding="utf-8") == "Another report"
    assert list(tmp_path.glob("*.csv")) == [output]


def test_paused_export_continues_after_its_last_committed_csv_page(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_views
    from beatneat.domain.saved_views import TrackViewLayout

    monkeypatch.setattr(saved_views, "_BLOCK", 1)
    processed: list[str] = []

    def native(identity):
        with sessions() as session:
            # A reader holding a snapshot would make the truncate checkpoint report busy.
            busy, *_ = session.connection().exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").one()
        assert busy == 0
        processed.append(Path(identity[0]).name)
        return {"work": ("Cycle",)}

    monkeypatch.setattr(saved_views, "_native_tags", native)
    paths = {
        "target": tmp_path / "continued.csv",
        "checkpoint_root": tmp_path / "proof",
        "run_id": "1" * 32,
    }
    layout = TrackViewLayout(columns=("filename", "work"), sort_key="filename", descending=True)
    progress: list[tuple[int, int]] = []
    first = saved_views.SavedViews(sessions).export(
        layout=layout,
        **paths,
        progress=lambda done, total: progress.append((done, total)),
        is_cancelled=lambda: (1, 3) in progress,
    )
    assert first == 1 and not paths["target"].exists()
    assert processed == ["03.flac"]

    second = saved_views.SavedViews(sessions).export(layout=layout, **paths)
    assert second == 3
    assert processed == ["03.flac", "02.mp3", "01.mp3"]
    with paths["target"].open(encoding="utf-8-sig", newline="") as handle:
        assert list(csv.reader(handle)) == [
            ["Filename", "Work"],
            ["03.flac", "Cycle"],
            ["02.mp3", "Cycle"],
            ["01.mp3", "Cycle"],
        ]


def test_paused_export_refuses_to_mix_old_and_changed_rows(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_views
    from beatneat.domain.saved_views import TrackViewLayout

    monkeypatch.setattr(saved_views, "_BLOCK", 1)
    layout = TrackViewLayout(columns=("filename", "title"))
    target = tmp_path / "changed.csv"
    service = saved_views.SavedViews(sessions)
    paths = {
        "target": target,
        "checkpoint_root": tmp_path / "proof",
        "run_id": "2" * 32,
    }
    counts: list[int] = []
    service.export(
        layout=layout,
        **paths,
        progress=lambda done, _total: counts.append(done),
        is_cancelled=lambda: 1 in counts,
    )
    with sessions.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "02.mp3")
            .values(title="Changed")
        )
    with pytest.raises(ValueError, match="the values selected for the CSV changed") as refused:
        service.export(layout=layout, **paths)
    assert not target.exists()
    partial = tmp_path / "proof" / ("2" * 32) / "rows.csv.part"
    assert str(partial) in str(refused.value)
    assert partial.read_text(encoding="utf-8-sig").splitlines() == [
        "Filename,Title",
        "01.mp3,'=Track A",
    ]


def test_unselected_inventory_change_keeps_a_paused_csv_and_its_order(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_views
    from beatneat.domain.saved_views import TrackViewLayout

    monkeypatch.setattr(saved_views, "_BLOCK", 1)
    target = tmp_path / "resume.csv"
    layout = TrackViewLayout(columns=("filename",))
    service = saved_views.SavedViews(sessions)
    paths = {"target": target, "checkpoint_root": tmp_path / "proof", "run_id": "8" * 32}
    counts: list[int] = []
    service.export(
        layout=layout,
        **paths,
        progress=lambda done, _total: counts.append(done),
        is_cancelled=lambda: 1 in counts,
    )
    with sessions.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "01.mp3")
            .values(confidence_score=0.9)
        )
    assert service.export(layout=layout, **paths) == 3
    assert target.read_text(encoding="utf-8-sig").splitlines() == [
        "Filename",
        "01.mp3",
        "02.mp3",
        "03.flac",
    ]


def test_short_csv_pages_share_a_durability_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_view_csv_stage

    elapsed = [0.0]
    monkeypatch.setattr(saved_view_csv_stage, "monotonic", lambda: elapsed[0])
    saves: list[int] = []
    save = saved_view_csv_stage.SavedViewCsvStage._save

    def count_saves(stage, checkpoint):
        saves.append(checkpoint.done)
        return save(stage, checkpoint)

    monkeypatch.setattr(saved_view_csv_stage.SavedViewCsvStage, "_save", count_saves)
    stage = saved_view_csv_stage.SavedViewCsvStage(
        tmp_path, "9" * 32, tmp_path / "report.csv", "binding", "snapshot"
    )
    for done in range(1, 21):
        stage.append(b"track\r\n", done, 100)
    assert saves == [0]
    elapsed[0] = 2.0
    stage.append(b"track\r\n", 21, 100)
    assert saves == [0, 21]
    stage.append(b"uncommitted\r\n", 22, 100)
    assert saves == [0, 21]
    restored = saved_view_csv_stage.SavedViewCsvStage(
        tmp_path, "9" * 32, tmp_path / "report.csv", "binding", "snapshot"
    )
    assert restored.partial_path.read_bytes() == b"track\r\n" * 21
    restored.append(b"track\r\n", 22, 100)
    restored.flush()
    assert saves == [0, 21, 22]


def test_paused_custom_export_refuses_a_concurrent_projection_update(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from beatneat.application import saved_views
    from beatneat.db.custom_tag_values import CustomTagSnapshot, store_custom_tag_snapshots
    from beatneat.domain.saved_views import TrackViewLayout

    monkeypatch.setattr(saved_views, "_BLOCK", 1)
    service = saved_views.SavedViews(sessions)
    counters: list[int] = []
    layout = TrackViewLayout(columns=("filename", "custom:Studio"))
    file = tmp_path / "custom.csv"
    paths = {"target": file, "checkpoint_root": tmp_path / "stage", "run_id": "6" * 32}
    ordinary = TrackViewLayout(columns=("filename",))
    ordinary_file = tmp_path / "ordinary.csv"
    ordinary_paths = {
        "target": ordinary_file,
        "checkpoint_root": tmp_path / "stage",
        "run_id": "7" * 32,
    }
    service.export(
        layout=layout,
        **paths,
        progress=lambda done, _total: counters.append(done),
        is_cancelled=lambda: 1 in counters,
    )
    counters.clear()
    service.export(
        layout=ordinary,
        **ordinary_paths,
        progress=lambda done, _total: counters.append(done),
        is_cancelled=lambda: 1 in counters,
    )
    with sessions.begin() as session:
        record = session.scalars(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == "02.mp3")
        ).one()
        store_custom_tag_snapshots(
            session,
            (
                CustomTagSnapshot(
                    record.id,
                    record.normalized_path,
                    record.size_bytes,
                    record.modified_time_ns,
                    {"Studio": ("Main room",)},
                ),
            ),
        )
    with pytest.raises(ValueError, match="library changed"):
        service.export(layout=layout, **paths)
    assert not file.exists()
    assert service.export(layout=ordinary, **ordinary_paths) == 3
    assert ordinary_file.exists()


def test_export_replays_a_finished_link_after_an_interruption_without_replacing_it(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.saved_view_csv_stage import SavedViewCsvStage
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    target = tmp_path / "complete.csv"
    paths = {
        "target": target,
        "checkpoint_root": tmp_path / "proof",
        "run_id": "3" * 32,
    }
    layout = TrackViewLayout(columns=("filename", "title"))
    with monkeypatch.context() as patch:

        def interrupt(_stage: SavedViewCsvStage) -> None:
            raise KeyboardInterrupt

        patch.setattr(SavedViewCsvStage, "discard_data", interrupt)
        with pytest.raises(KeyboardInterrupt):
            SavedViews(sessions).export(layout=layout, **paths)
    contents = target.read_bytes()
    identity = target.stat()
    assert SavedViews(sessions).export(layout=layout, **paths) == 3
    assert target.read_bytes() == contents and target.stat().st_ino == identity.st_ino


def test_export_refuses_a_modified_resume_prefix(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_views
    from beatneat.domain.saved_views import TrackViewLayout

    monkeypatch.setattr(saved_views, "_BLOCK", 1)
    target = tmp_path / "tampered.csv"
    checkpoint_root = tmp_path / "proof"
    run_id = "4" * 32
    paths = {"target": target, "checkpoint_root": checkpoint_root, "run_id": run_id}
    layout = TrackViewLayout(columns=("filename", "title"))
    counts: list[int] = []
    saved_views.SavedViews(sessions).export(
        layout=layout,
        **paths,
        progress=lambda done, _total: counts.append(done),
        is_cancelled=lambda: 1 in counts,
    )
    staged = checkpoint_root / run_id / "rows.csv.part"
    data = staged.read_bytes()
    staged.write_bytes(data.replace(b"01.mp3", b"XX.mp3"))
    with pytest.raises(ValueError, match="does not match its committed rows"):
        saved_views.SavedViews(sessions).export(layout=layout, **paths)
    assert not target.exists()


def test_export_refuses_a_destination_folder_replaced_during_publication(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.saved_view_csv_stage import SavedViewCsvStage
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    folder = tmp_path / "reports"
    folder.mkdir()
    target = folder / "report.csv"
    verify = SavedViewCsvStage._matches
    replacement = None

    def swap(stage, path, proof):
        nonlocal replacement
        exact = verify(stage, path, proof)
        if exact:
            folder.rename(tmp_path / "previous")
            folder.mkdir()
            replacement = path
            path.write_bytes(b"Unrelated bytes kept in the replacement folder")
        return exact

    monkeypatch.setattr(SavedViewCsvStage, "_matches", swap)
    with pytest.raises(ValueError, match="destination folder changed"):
        SavedViews(sessions).export(
            target=target,
            layout=TrackViewLayout(columns=("filename",)),
            checkpoint_root=tmp_path / "stage",
            run_id="5" * 32,
        )
    assert not target.exists()
    assert replacement is not None
    assert replacement.read_bytes() == b"Unrelated bytes kept in the replacement folder"


def test_plex_columns_use_only_the_exact_current_inventory_identity(
    sessions: SessionFactory,
) -> None:
    from beatneat.application.saved_views import (
        SavedViewPlexFact,
        SavedViews,
        SavedViewTrackIdentity,
    )
    from beatneat.domain.saved_views import TrackViewLayout

    def facts(identities: tuple[SavedViewTrackIdentity, ...]) -> dict[int, SavedViewPlexFact]:
        current, stale, _missing = identities
        return {
            current.inventory_id: SavedViewPlexFact(
                current, track_key="11", rating=7.5, plays=4, playlist_count=2
            ),
            stale.inventory_id: SavedViewPlexFact(
                replace(stale, modified_time_ns=5), track_key="12", rating=8, plays=1
            ),
        }

    page = SavedViews(sessions, plex_facts=facts).read(
        layout=TrackViewLayout(
            columns=("plex_rating", "plex_track_key", "plex_plays", "plex_playlist_count")
        )
    )
    assert page.rows == ((7.5, "11", 4, 2), (None, None, None, None), (None, None, None, None))


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SADeprecationWarning:beatneat.application")
def test_album_keys_use_current_result_rows_and_skip_a_stale_track(
    sessions: SessionFactory,
) -> None:
    from beatneat.application.saved_views import (
        SavedViewPlexFact,
        SavedViews,
        SavedViewTrackIdentity,
    )
    from beatneat.domain.saved_views import AlbumViewLayout

    def facts(identities: tuple[SavedViewTrackIdentity, ...]) -> dict[int, SavedViewPlexFact]:
        current, stale = identities
        return {
            current.inventory_id: SavedViewPlexFact(current, track_key="11", album_key="15"),
            stale.inventory_id: SavedViewPlexFact(
                replace(stale, modified_time_ns=5), track_key="12", album_key="16"
            ),
        }

    page = SavedViews(sessions, plex_facts=facts).read(
        layout=AlbumViewLayout(columns=("album", "plex_album_key"), text="Northern")
    )
    assert page.rows == (("Northern Lights", "15"),)


def test_custom_view_columns_join_current_text_and_protect_csv(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from beatneat.application import saved_views
    from beatneat.db.custom_tag_values import CustomTagSnapshot, store_custom_tag_snapshots
    from beatneat.domain.saved_views import TrackViewLayout

    with sessions.begin() as session:
        rows = tuple(
            session.scalars(
                select(InventoryRecordModel)
                .where(InventoryRecordModel.filename.in_(("01.mp3", "02.mp3")))
                .order_by(InventoryRecordModel.filename)
            )
        )
        store_custom_tag_snapshots(
            session,
            (
                CustomTagSnapshot(
                    rows[0].id,
                    rows[0].normalized_path,
                    123,
                    456,
                    {
                        "ShelfCode": ("=A1", "Cabinet B"),
                        "=Private Note": ("Commercial",),
                        "LongText": ("x" * 70_000,),
                        "InvalidText": ("Unsafe\x00text",),
                        "InvalidSurrogate": ("\ud800",),
                    },
                ),
                CustomTagSnapshot(
                    rows[1].id,
                    rows[1].normalized_path,
                    123,
                    452,
                    {"ShelfCode": ("Stale",)},
                ),
            ),
        )

    def refuse_native_read(*_args, **_kwargs):
        raise AssertionError("A saved custom column reopened a track")

    monkeypatch.setattr(saved_views, "read_editable_tags", refuse_native_read)
    layout = TrackViewLayout(
        columns=(
            "filename",
            "custom:shelfcode",
            "custom:=Private Note",
            "custom:longtext",
            "custom:InvalidText",
            "custom:InvalidSurrogate",
        ),
        formats=("mp3",),
    )
    page = saved_views.SavedViews(sessions).read(layout=layout)
    assert page.unindexed_custom_tags == 1
    assert page.rows == (
        (
            "01.mp3",
            "=A1 · Cabinet B",
            "Commercial",
            "Too long to show",
            "Cannot display this value",
            "Cannot display this value",
        ),
        ("02.mp3", None, None, None, None, None),
    )
    target = io.StringIO()
    saved_views.write_view_csv(target, page)
    assert list(csv.reader(io.StringIO(target.getvalue()))) == [
        ["Filename", "shelfcode", "'=Private Note", "longtext", "InvalidText", "InvalidSurrogate"],
        [
            "01.mp3",
            "'=A1 · Cabinet B",
            "Commercial",
            "Too long to show",
            "Cannot display this value",
            "Cannot display this value",
        ],
        ["02.mp3", "", "", "", "", ""],
    ]
    with pytest.raises(ValueError, match="only once"):
        TrackViewLayout(columns=("custom:ShelfCode", "custom:shelfcode"))


def test_descending_indexed_sort_reverses_the_stable_tiebreaker(sessions: SessionFactory) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    columns = ("filename",)
    service = SavedViews(sessions)
    assert service.read(layout=TrackViewLayout(columns=columns, sort_key="album")).rows == (
        ("01.mp3",),
        ("02.mp3",),
        ("03.flac",),
    )
    assert service.read(
        layout=TrackViewLayout(columns=columns, sort_key="album", descending=True)
    ).rows == (("03.flac",), ("02.mp3",), ("01.mp3",))


def test_csv_link_support_is_verified_before_export_starts(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_view_csv_stage
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    output = tmp_path / "Reports"
    output.mkdir()
    destination = output / "new.csv"

    def unavailable(*_paths):
        raise OSError("Synthetic filesystem without hard links")

    monkeypatch.setattr(saved_view_csv_stage.os, "link", unavailable)
    with pytest.raises(ValueError, match="does not support publishing a CSV safely"):
        SavedViews(sessions).prepare_export(
            target=destination,
            view_id=None,
            layout=TrackViewLayout(columns=("filename",)),
            protected_dirs=(),
        )
    assert list(output.iterdir()) == []


def test_native_file_columns_use_the_ordered_read_pool(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import saved_views
    from beatneat.domain.saved_views import TrackViewLayout

    requests = []

    def pool(function, identities, **kwargs):
        requests.append((function, identities, kwargs["processes"], kwargs["window"]))
        yield from ({"work": (Path(identity[0]).stem,)} for identity in identities)

    monkeypatch.setattr(saved_views, "ordered_map", pool)
    page = saved_views.SavedViews(sessions, file_workers=lambda: 3).read(
        layout=TrackViewLayout(columns=("work", "filename"), descending=True)
    )
    assert page.rows == (("03", "03.flac"), ("02", "02.mp3"), ("01", "01.mp3"))
    [(function, identities, processes, window)] = requests
    assert function is saved_views._native_tags and processes == window == 3
    assert all(identity[1:] == (123, 456) for identity in identities)


def test_export_can_pause_before_materializing_its_row_plan(
    tmp_path: Path, sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.saved_views import SavedViews
    from beatneat.domain.saved_views import TrackViewLayout

    def refuse_read(*_args):
        pytest.fail("A paused export must leave before the initial ordered read.")

    monkeypatch.setattr(SavedViews, "_ordered_track_ids", refuse_read)
    target = tmp_path / "before-planning.csv"
    assert (
        SavedViews(sessions).export(
            target=target,
            layout=TrackViewLayout(columns=("filename",)),
            checkpoint_root=tmp_path / "proof",
            run_id="a" * 32,
            is_cancelled=lambda: True,
        )
        == 0
    )
    assert not target.exists()


def test_bpm_and_key_show_the_measured_values_when_the_file_has_no_tag(
    sessions: SessionFactory,
) -> None:
    """0.8.64: a measured tempo and key fill BPM and Musical key for a file without the tag,
    marked as measured in the read, the preview and the CSV; the tag always wins."""

    from beatneat.application.saved_views import SavedViews, write_view_csv
    from beatneat.db.track_measurements import MeasurementOutcome, TrackMeasurements
    from beatneat.domain.saved_views import TrackViewLayout

    with sessions.begin() as session:
        ids = dict(
            session.execute(
                InventoryRecordModel.__table__.select()
                .with_only_columns(InventoryRecordModel.filename, InventoryRecordModel.id)
                .where(InventoryRecordModel.filename.in_(("01.mp3", "02.mp3", "03.flac")))
            ).all()
        )
        # 01 keeps its tags; 02 has no BPM and no key tag; 03 has a key tag but no BPM.
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "01.mp3")
            .values(playlist_musical_key="am")
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename.in_(("02.mp3", "03.flac")))
            .values(playlist_bpm=None)
        )
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.filename == "03.flac")
            .values(playlist_musical_key="c")
        )
        TrackMeasurements(session).save(
            "tempo_key",
            [
                MeasurementOutcome(ids[name], 123, 456, "measured", 98.5, "F#m")
                for name in ("01.mp3", "02.mp3", "03.flac")
            ],
            run_id="e" * 32,
        )
    layout = TrackViewLayout(columns=("filename", "bpm", "initial_key"), text="Lights")
    page = SavedViews(sessions).read(layout=layout)
    assert page.rows == (
        ("01.mp3", 120.5, "am"),
        ("02.mp3", 98.5, "f#m"),
        ("03.flac", 98.5, "c"),
    )
    assert page.measured == ((), ("bpm", "initial_key"), ("bpm",))
    target = io.StringIO()
    write_view_csv(target, page)
    assert list(csv.reader(io.StringIO(target.getvalue())))[1:] == [
        ["01.mp3", "120.5", "am"],
        ["02.mp3", "98.5 (measured)", "f#m (measured)"],
        ["03.flac", "98.5 (measured)", "c"],
    ]
    with sessions.begin() as session:
        TrackMeasurements(session).save(
            "tempo_key",
            [MeasurementOutcome(ids[name], 123, 456, "insufficient_signal") for name in ids],
            run_id="f" * 32,
        )
    retained = SavedViews(sessions).read(layout=layout)
    assert retained.rows == page.rows
    assert retained.measured == ()
    assert retained.retained == ((), ("bpm", "initial_key"), ("bpm",))
    exported = io.StringIO()
    write_view_csv(exported, retained)
    assert list(csv.reader(io.StringIO(exported.getvalue())))[1:] == [
        ["01.mp3", "120.5", "am"],
        ["02.mp3", "98.5 (unconfirmed)", "f#m (unconfirmed)"],
        ["03.flac", "98.5 (unconfirmed)", "c"],
    ]
    # Without the columns there is nothing to mark.
    assert SavedViews(sessions).read(layout=TrackViewLayout(columns=("title",))).measured == ()
