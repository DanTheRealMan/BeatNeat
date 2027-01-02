"""Recovery choices bind the checked folder and never authorize a partial preview."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0910_full_auto_run import researched
from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs

from beatneat.application.settings_profile import (
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.automation import full_auto_recovery, full_auto_selection
from beatneat.config import UserSettings


def test_recovery_response_is_portable_but_its_folder_stays_here(tmp_path):
    assert UserSettings().full_auto_recovery_response == "current"
    local = UserSettings(secondary_recovery_directory=str(tmp_path))
    profiles = SettingsProfileService()
    doc = profiles.portable_document(UserSettings(full_auto_recovery_response="cleanup"))
    assert "secondary_recovery_directory" not in doc["settings"]
    new = profiles.preview_document(doc, local).settings
    assert new.full_auto_recovery_response == "cleanup"
    assert new.secondary_recovery_directory == str(tmp_path)
    doc["schema"] = "mp3-cleaner-settings-profile-v117"
    for key in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del doc["settings"][key]
    assert profiles.preview_document(doc, new).settings == new


def _blocked(library, monkeypatch, response):
    paths = _songs(library, "1999")[:2]
    for path in paths:
        researched(library, path, approve=False, duration=0.7)
    _prepare(library, monkeypatch)
    primary = Path(library.service._settings().backup_directory)
    primary.mkdir(exist_ok=True)
    (primary / "saved").write_bytes(b"kept")
    library.service.update_settings(
        {
            "backup_strategy": "full_file",
            "recovery_max_file_count": 2,
            "full_auto_recovery_response": response,
            "secondary_recovery_directory": str(primary.parent / "Second"),
        }
    )
    return paths


@pytest.mark.parametrize("response", ["pause", "cleanup"])
def test_pause_before_confirmation_then_recheck_the_same_selection(tmp_path, monkeypatch, response):
    with named_library(tmp_path) as library:
        paths = _blocked(library, monkeypatch, response)
        run = full_auto_selection.FullAutoSelection(library.service, paths)
        for preview in (run.preview, lambda: library.service.preview_full_auto(paths)):
            with pytest.raises(full_auto_recovery.CapacityPause) as caught:
                preview()
            pause = caught.value
            assert pause.cleanup == (response == "cleanup")
            assert pause.assessment.planned_bytes == sum(p.stat().st_size for p in paths)
            assert pause.assessment.disk_free_bytes > 0
            assert "2" in str(pause)
        with pytest.raises(ValueError):
            run.execute(raise_limits=True)
        library.service.update_settings({"recovery_max_file_count": 3})
        assert run.preview()["space"].room is None
        result = run.execute(raise_limits=False)
        assert result["applied_count"] == 2
        assert (tmp_path / "backups" / "saved").read_bytes() == b"kept"


@pytest.mark.parametrize("desktop", [True, False])
def test_second_folder_confirmed_rechecked_and_undoable(tmp_path, monkeypatch, desktop):
    with named_library(tmp_path) as library:
        service = library.service
        paths = _blocked(library, monkeypatch, "secondary")
        originals = [p.read_bytes() for p in paths]
        second = tmp_path / "Second"
        second.mkdir()
        monkeypatch.setattr(full_auto_selection, "PAGE", 1)
        run = full_auto_selection.FullAutoSelection(service, paths)

        def preview():
            if desktop:
                assert run.preview()["space"].root == second
                return lambda: run.execute(raise_limits=False)
            plan = service.preview_full_auto(paths)
            assert plan["preview"]["settings"]["backup_directory"] == str(second)
            assert str(second) in plan["warning"]
            return lambda: service.execute_full_auto(paths, confirmation_id=plan["confirmation_id"])

        execute = preview()
        second.rename(tmp_path / "Former")
        second.mkdir()
        with pytest.raises(ValueError):
            execute()
        assert [p.read_bytes() for p in paths] == originals
        result = preview()()
        assert result["applied_count"] == 2
        assert service._settings().backup_directory == str(tmp_path / "backups")
        assert {p.name for p in (tmp_path / "backups").iterdir()} == {"saved"}
        copies = [p.read_bytes() for p in second.rglob("*") if p.is_file()]
        assert all(raw in copies for raw in originals)
        assert service.undo_bulk_review_apply(result["operation_id"])["undone_count"] == 2
        assert [p.read_bytes() for p in paths] == originals


def test_unusable_or_overlapping_second_folder_never_raises_the_limit(tmp_path, monkeypatch):
    with named_library(tmp_path) as library:
        paths = _blocked(library, monkeypatch, "secondary")
        service = library.service
        full = tmp_path / "Second"
        full.mkdir()
        (full / "kept").write_bytes(b"saved")
        for folder in (full, library.root, tmp_path, tmp_path / "backups", tmp_path / "missing"):
            service.update_settings({"secondary_recovery_directory": str(folder)})
            with pytest.raises(full_auto_recovery.CapacityPause):
                service.preview_full_auto(paths)
        assert all(p.exists() for p in paths)
        assert not (tmp_path / "missing").exists()


def test_replaced_second_folder_stops_a_later_reservation(tmp_path, monkeypatch):
    with named_library(tmp_path) as library:
        service = library.service
        _blocked(library, monkeypatch, "secondary")
        second = tmp_path / "Second"
        second.mkdir()
        chosen = full_auto_recovery.second_folder(service)
        with full_auto_recovery.using(service, chosen):
            second.rename(tmp_path / "Moved")
            second.mkdir()
            with pytest.raises(ValueError):
                service._recovery_capacity(second, planned_file_count=1, planned_bytes=1)
            assert not list(second.iterdir())


def test_refused_after_a_cover_write_is_never_requeued():
    row = dict(outcome="recovery_capacity_required", applied=False)
    assert full_auto_recovery.unwritten(row)
    for evidence in (
        dict(artwork_operation_ids=["cover"]),
        dict(truncated_frame_repair_operation_id="repair"),
        dict(metadata_operation_id="tags"),
        dict(recovery_required=True),
        dict(error="unverified"),
    ):
        assert not full_auto_recovery.unwritten({**row, **evidence})
