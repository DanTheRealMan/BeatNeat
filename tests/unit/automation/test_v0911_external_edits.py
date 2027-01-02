"""A report about a changed file carries no authority to write it."""

import json
import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v08xp2_genre_repair import (
    _copy,
    _genre,
    _mirror,
    _tagged,
)

from beatneat.application.settings_profile import (
    V0911_PROFILE_FIELDS,
    V0913_PROFILE_FIELDS,
    SettingsProfileService,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import SettingsUpdateRequest
from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings

FIELD = "external_edit_response"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Any]:
    seeded = seed_synthetic_uat(tmp_path / "beatneat-uat-outside")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield seeded, service


def test_audio_repair_rejects_an_outside_edit_before_staging(library: Any, tmp_path: Path) -> None:
    seeded, service = library
    song = _copy(service, seeded, "Outside", "Rock")
    service.update_settings({FIELD: "rescan"})
    operations = AudioRepairOperations(service)
    item = {"path": str(song), **operations._identity(song)}
    _tagged(song, "Jazz")
    edited = song.read_bytes()
    result = operations.repair_one(
        "duration_header",
        item,
        run="1" * 32,
        backup=tmp_path / "copies",
        stage=lambda *_args: pytest.fail("the earlier plan must never be staged"),
    )
    assert result["state"] == "FAILED" and result["code"] == "source_changed"
    assert result["external_edit"]["differences"]["contents"] == "changed"
    assert song.read_bytes() == edited


def test_profile_keeps_earlier_choices_and_does_not_grant_permission() -> None:
    profiles = SettingsProfileService()
    assert getattr(UserSettings(), FIELD, None) == "skip"
    current = UserSettings.model_validate({FIELD: "ask"})
    document = profiles.portable_document(current)
    assert document["schema"].endswith("-v119")
    assert document["settings"][FIELD] == "ask"
    assert profiles.preview_document(document, UserSettings()).settings == current
    document["schema"] = "mp3-cleaner-settings-profile-v117"
    for field in V0911_PROFILE_FIELDS | V0913_PROFILE_FIELDS:
        del document["settings"][field]
    chosen = UserSettings.model_validate({FIELD: "rescan"})
    assert profiles.preview_document(document, chosen).settings == chosen


def test_an_edit_cannot_rejoin_a_continued_plan_even_if_the_old_file_returns(library: Any) -> None:
    seeded, service = library
    song = _copy(service, seeded, "Restored", "Rock Music")
    previous = song.read_bytes()
    status = song.stat()
    preview = service.preview_genre_repair(paths=[song])
    _tagged(song, "Jazz")

    def write(plan: dict[str, Any]) -> dict[str, Any]:
        return service.execute_genre_repair(
            confirmation_id=plan["confirmation_id"], synchronize_plex=False
        )

    refused = write(preview)
    assert refused["written"] == 0
    song.write_bytes(previous)
    os.utime(song, ns=(status.st_atime_ns, status.st_mtime_ns))
    assert write(preview)["written"] == 0
    assert refused["status"] != "completed"
    assert song.read_bytes() == previous
    fresh = service.preview_genre_repair(paths=[song])
    assert fresh["confirmation_id"] != preview["confirmation_id"]
    assert write(fresh)["written"] == 1


def test_a_genre_plan_cannot_overwrite_an_edit_that_kept_size_time_and_genre(library: Any) -> None:
    seeded, service = library
    song = _copy(service, seeded, "Same", "Rock Music")
    status = song.stat()
    preview = service.preview_genre_repair(paths=[song])
    data = song.read_bytes()
    edited = data[:-1] + bytes([data[-1] ^ 1])
    song.write_bytes(edited)
    os.utime(song, ns=(status.st_atime_ns, status.st_mtime_ns))
    assert _genre(song) == "Rock Music"
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 0
    assert song.read_bytes() == edited


def test_matching_the_proposed_genre_is_not_proof_we_wrote_it(library: Any) -> None:
    seeded, service = library
    song = _copy(service, seeded, "Match", "Rock Music")
    service.update_settings({FIELD: "ask"})
    preview = service.preview_genre_repair(paths=[song])
    _tagged(song, "Rock")
    edited = song.read_bytes()
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["outcomes"] == {"changed_since_preview": 1}
    assert result["refused"][0]["external_edit"]["response"] == "ask"
    assert result["written"] == 0 and result["status"] != "completed"
    assert song.read_bytes() == edited


def test_shared_setting(
    library: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seeded, service = library
    assert service.invoke("settings.get", {})[FIELD] == "skip"
    for value in ("rescan", "ask"):
        update = SettingsUpdateRequest(changes={FIELD: value})
        assert service.invoke("settings.update", update.model_dump())[FIELD] == value
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {FIELD: "trust"}})
    assert service.get_settings()[FIELD] == "ask"
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    request = tmp_path / "choice.json"
    request.write_text(json.dumps({"changes": {FIELD: "skip"}}), encoding="utf-8")
    capsys.readouterr()
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    assert json.loads(capsys.readouterr().out)[FIELD] == "skip"
    assert main(["automation", "call", "settings.get"]) == 0
    assert json.loads(capsys.readouterr().out)[FIELD] == "skip"


@pytest.mark.parametrize("choice", ["skip", "ask", "rescan"])
def test_changed_song_never_joins_its_neighbour_or_its_undo(
    library: Any, tmp_path: Path, choice: str
) -> None:
    seeded, service = library
    changed = _copy(service, seeded, "First", "BadMusic")
    other = _copy(service, seeded, "Second", "Rock Music")
    original = other.read_bytes()
    mirror = _mirror(seeded, tmp_path, changed, "Jazz")
    service.update_settings(
        {FIELD: choice, "genre_restore_mirror_roots": [f"{seeded.media_directory}={mirror}"]}
    )
    preview = service.preview_genre_repair(paths=[changed, other])
    assert preview["file_count"] == 2
    _tagged(changed, "Blues")
    edited = changed.read_bytes()
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    assert result["written"] == 1 and _genre(other) == "Rock"
    (refused,) = result["refused"]
    assert refused["reason"] == "changed_since_preview"
    if choice == "skip":
        assert "external_edit" not in refused
    else:
        report = refused["external_edit"]
        assert report["response"] == choice and report["requires_preview"]
        if choice == "ask":
            assert "differences" not in report
        else:
            assert report["differences"]["genre"] == {"before": "BadMusic", "now": "Blues"}
    assert changed.read_bytes() == edited
    assert service.undo_genre_repair(result["batches"][0]["undo_operation_id"])["restored"]
    assert other.read_bytes() == original and changed.read_bytes() == edited
