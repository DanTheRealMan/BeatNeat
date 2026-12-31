"""A saved limit requires explicit consent for the larger run."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_repair_files import (
    _EXECUTE,
    _PREVIEW,
    _args,
    _checksum,
    opened,  # noqa: F401
)
from tests.unit.automation.test_tag_editor_batches import TAG_BATCH_APPLY
from tests.unit.automation.test_tag_editor_batches import _preview as tag_plan
from tests.unit.automation.test_tag_editor_batches import library as tag_library  # noqa: F401
from tests.unit.automation.test_tempo_key_batch import (
    AutomationService,
    _candidate,
    _estimate_patches,
    seed_synthetic_uat,
)
from tests.unit.automation.test_whole_rename import EXECUTE, named_library
from tests.unit.automation.test_whole_rename import _preview as names_plan


def approved(plan):
    from beatneat.ui.run_capacity import recovery_question
    from beatneat.ui.write_confirmation import WriteConfirmationSpec

    assert not plan.get("confirmation_id")
    assert plan["raise_limits"]["files"] >= 2
    spec = recovery_question(WriteConfirmationSpec("Write", "Songs", (), ()), plan)
    assert "Raise" in spec.confirm_label and "backups" in spec.summary
    return {"confirmation_id": plan["raise_confirmation_id"]}


def test_tag_batch(tag_library):  # noqa: F811
    service, tracks = tag_library
    service.update_settings({"recovery_max_file_count": 1})
    preview = tag_plan(service, tracks)
    run = service.invoke(TAG_BATCH_APPLY, approved(preview))
    assert run["result"]["written"] == 5
    assert service._settings().recovery_max_file_count == 1


def test_rename(tmp_path):
    with named_library(tmp_path) as library:
        service = library.service
        library.album("Intake/A", 2)
        service.update_settings({"recovery_max_file_count": 1})
        plan = names_plan(service)
        assert plan["copy_recovery"]["raise_limits"]["files"] >= 2
        assert not plan["copy_confirmation_id"]
        run = service.invoke(
            EXECUTE, {"confirmation_id": plan["raise_copy_confirmation_id"], "keep_copies": True}
        )
        assert run["result"]["renamed_count"] == 2
        assert service._settings().recovery_max_file_count == 1


def test_repairs(tmp_path, opened):  # noqa: F811
    songs = [_checksum(tmp_path / "Music" / f"song{i}.mp3") for i in range(2)]
    service = opened(recovery_max_file_count=1)
    preview = service.invoke(_PREVIEW, _args(*songs))
    result = service.invoke(_EXECUTE, {**_args(*songs), **approved(preview)})
    assert result["repaired_count"] == 2
    assert service._settings().recovery_max_file_count == 1


@pytest.mark.usefixtures("temporary_worker_limit")
def test_tempo(tmp_path, monkeypatch):
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo")
    paths = [str(_candidate(seeded.source_path, f"track{i}.mp3")) for i in range(2)]
    _estimate_patches(monkeypatch)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[Path(paths[0]).parent])
        service.update_settings({"worker_processes": 1, "recovery_max_file_count": 1})
        measure = service.invoke("library.tempo_key.batch.measure", {"scope": {"paths": paths}})
        plan = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measure["run_id"], "paths": paths}
        )
        run = service.invoke("library.tempo_key.batch.execute", approved(plan))
        assert run["result"]["written_count"] == 2
        assert service._settings().recovery_max_file_count == 1


def test_genres(tmp_path):
    from tests.unit.automation.test_v08xp2_genre_repair import _copy, _mirror

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-styles")
    with closing(AutomationService.open(seed.app_paths)) as service:
        songs = [_copy(service, seed, name, "BadMusic") for name in ("Lake", "Shore")]
        for song in songs:
            root = _mirror(seed, tmp_path, song, "Country")
        service.update_settings(
            {
                "genre_restore_mirror_roots": [f"{seed.media_directory}={root}"],
                "recovery_max_file_count": 1,
            }
        )
        preview = service.preview_genre_repair(paths=songs)
        written = service.execute_genre_repair(
            **approved(preview), batch_size=1, synchronize_plex=False
        )
        assert written["written"] == 2
        assert service._settings().recovery_max_file_count == 1


def test_leveling(tmp_path):
    from tests.unit.automation.test_v0910r_leveling_review import _Run

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-levels")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"recovery_max_file_count": 1})
        run = _Run(service, seed.media_directory)
        for i in range(2):
            run.track(f"Song {i}.flac", -10 - i)
        run.finish()
        preview = run.preview(target_lufs=-14)
        bound = run.bound(approved(preview))
        assert bound.room["files"] >= 2 and len(bound.items) == 2


def test_convert(tmp_path):
    from beatneat.automation.format_conversion_operations import FormatConversionOperations

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-convert")
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"recovery_max_file_count": 1})
        ops = FormatConversionOperations(service)
        result = ops.preview_room(seed.backup_directory, 2, 5000)
        assert result.allowed
        assert not service._recovery_capacity(
            seed.backup_directory, planned_file_count=2, planned_bytes=5000, reserve=False
        ).allowed


def test_cover_parts(tmp_path):
    from tests.unit.automation.test_v0770_cover_only_writes import _REVIEWED, _add_track

    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-cover")
    songs = [
        _add_track(seed, f"Track {i}.mp3", album="Shelf", album_artist="Artist", title=f"Tune {i}")
        for i in range(2)
    ]
    image = tmp_path / "front.png"
    image.write_bytes(_REVIEWED)
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings({"backup_strategy": "full_file", "recovery_max_file_count": 1})
        docs = [service.preview_cover_only(p, image_path=str(image), scope="exact") for p in songs]
        from beatneat.ui.run_capacity import cover_allowance

        assert cover_allowance(docs)["files"] == 2
        for doc in docs:
            result = service.execute_cover_only_batch(
                [{"path": doc["source"], "confirmation_id": doc["confirmation_id"]}],
                raise_limits=True,
                synchronize_plex=False,
            )
            assert result["status"] == "completed"
            assert len(result["result"]["receipts"]) == 1
        assert service._settings().recovery_max_file_count == 1


def test_comment_repair(tmp_path, monkeypatch):
    import pytest
    from tests.unit.automation.test_v0757_comment_frames import _written

    service, _, song = _written(tmp_path, monkeypatch, keep_backup=True)
    with closing(service):
        service.update_settings({"backup_strategy": "full_file", "recovery_max_file_count": 1})
        plan = service.preview_comment_frames_repair(paths=[song])
        approval = approved(plan)
        service.update_settings({"recovery_max_file_count": 5})
        with pytest.raises(ValueError, match="changed"):
            service.execute_comment_frames_repair(paths=[song], **approval)
        service.update_settings({"recovery_max_file_count": 1})
        result = service.execute_comment_frames_repair(paths=[song], **approval)
        assert result["status"] == "completed"
        assert service._settings().recovery_max_file_count == 1
