"""A Full Auto change has one durable Undo, even without the closing callback."""

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0930_release_folders import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs

from beatneat.application.activity_feed import read_activity


@pytest.mark.parametrize("stop", ["finish", "cancel", "interrupt"])
@pytest.mark.parametrize("strategy", ["database_history", "full_file"])
def test_whole_run(tmp_path, monkeypatch, stop, strategy):
    from pathlib import Path

    with named_library(tmp_path) as library:
        songs = _songs(library, "1999")[:3]
        before = {song: song.read_bytes() for song in songs}
        for song in songs:
            researched(library, song, approve=False, duration=0.7)
        _prepare(library, monkeypatch)
        service = library.service
        service.update_settings({"backup_strategy": strategy})
        preview = service.preview_full_auto(songs)
        written = []

        class PowerCut(BaseException):
            pass

        def report(event):
            if event["event"] in {"metadata_applied", "filename_applied"}:
                written.append(event)
                if stop == "interrupt":
                    raise PowerCut()

        try:
            result = service.execute_full_auto(
                songs,
                confirmation_id=preview["confirmation_id"],
                event_callback=report,
                is_cancelled=lambda: bool(written) and stop == "cancel",
            )
            assert stop != "interrupt"
            assert result["cancelled"] == (stop == "cancel")
        except PowerCut:
            assert stop == "interrupt"
        assert written
        from beatneat.db.full_auto_runs import latest

        assert latest(service.session_factory)[1]
        entries = [
            e
            for e in read_activity(service.session_factory).entries
            if e.source == "full_auto" and e.undo_operation == "review.bulk_undo"
        ]
        assert len(entries) == 1
        entry = entries[0]
        assert entry.undo_applies and entry.count == len(written)
        assert latest(service.session_factory)[1] == entry.undo_operation_id
        if stop == "interrupt":
            assert songs[0].parent.name in entry.detail and "Undo" in entry.detail
        if strategy == "database_history":
            assert not any(
                p.is_file() for p in Path(service._settings().backup_directory).rglob("*")
            )
        answer = service.invoke("review.bulk_undo", {"operation_id": entry.undo_operation_id})
        assert answer["undone_count"] == len(written)
        with pytest.raises(ValueError, match="No Full Auto"):
            service.undo_bulk_review_apply(entry.undo_operation_id)
        assert {path: path.read_bytes() for path in songs} == before
        assert not any(
            e.undo_operation_id == entry.undo_operation_id
            for e in read_activity(service.session_factory).entries
        )


def test_changed_file_is_named_and_others_return(tmp_path, monkeypatch):
    from pathlib import Path

    from tests.unit.automation.test_v0950_full_auto_names import _run

    with named_library(tmp_path) as library:
        songs = _songs(library, "1999")[:3]
        for song in songs:
            researched(library, song, approve=False, duration=0.7)
        library.service.update_settings({"backup_strategy": "database_history"})
        _, result = _run(library, songs, monkeypatch)
        assert all(item["undo"]["operation"] == "review.undo" for item in result["items"])
        changed = Path(result["items"][1]["target_path"])
        changed.write_bytes(b"Further edit")
        answer = library.service.undo_bulk_review_apply(result["operation_id"])
        assert answer["status"] == "partial"
        assert answer["undone_count"] == 2
        assert answer["left_out"][0]["path"] == str(songs[1])
        assert changed.read_bytes() == b"Further edit"
        assert songs[0].exists() and songs[2].exists()


@pytest.mark.parametrize("separate", [True, False])
def test_history_keeps_original_for_cover(tmp_path, monkeypatch, separate):
    from tests.unit.automation import test_v0717_single_rewrite as cover

    seed = cover.seed_synthetic_uat(tmp_path / "beatneat-uat-album")
    original = seed.source_path.read_bytes()
    service = cover._service(seed, monkeypatch)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        if separate:
            stage = cover.metadata_mutation_module.stage_id3_copy

            def tags_only(*args, **kwargs):
                if kwargs.get("artwork") is not None:
                    raise cover.ID3WriteError("Separate cover")
                return stage(*args, **kwargs)

            monkeypatch.setattr(cover.metadata_mutation_module, "stage_id3_copy", tags_only)
        result = cover._run_full_auto(service, seed, [], monkeypatch)
        assert result["artwork_embedded_count"] == 1
        assert bool(result["items"][0]["artwork_operation_ids"]) == separate
        copies = [p for p in seed.backup_directory.rglob("*") if p.is_file()]
        # A failed combined stage can leave its own recovery evidence.
        assert copies and all(p.read_bytes() == original for p in copies)
        if not separate:
            assert len(copies) == 1
        assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 1
        assert seed.source_path.read_bytes() == original
    finally:
        service.close()


def test_modified_membership_never_undoes_a_different_song(tmp_path, monkeypatch):
    from sqlalchemy import text
    from tests.unit.automation.test_v0950_full_auto_names import _run

    with named_library(tmp_path) as library:
        songs = _songs(library, "1999")[:2]
        for song in songs:
            researched(library, song, approve=False, duration=0.7)
        _, result = _run(library, songs, monkeypatch)
        service = library.service
        with service.session_factory.begin() as session:
            session.execute(
                text("UPDATE bulk_write_runs SET created_at='changed' WHERE position=0")
            )
        with pytest.raises(ValueError, match="has changed"):
            service.undo_bulk_review_apply(result["operation_id"])
        assert not any(song.exists() for song in songs)
