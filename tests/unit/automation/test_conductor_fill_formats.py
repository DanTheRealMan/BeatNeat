"""A confirmed Fill changes only the missing conductor on an applied recording."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import mutagen
import pytest
from mutagen.id3 import ID3, IPLS, TIPL, TMCL, TMOO
from tests.unit.application.test_disc_titles import RECORDING, approve
from tests.unit.audio.test_conductor import _FORMATS
from tests.unit.audio.test_sort_names import _source
from tests.unit.automation.test_classical_review_apply import _execute, _preview
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.providers.test_musicbrainz_performance_roles import _conductor, cache_performance

from beatneat.application import uat_seed
from beatneat.audio.conductor import StoredConductor, read_conductor
from beatneat.audio.media import media_audio_payload_digest
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_PREVIEW
from beatneat.db.repositories import ProviderCacheRepository

_PEOPLE = [["producer", "Sunrise"], ["engineer", "Twilight"]]
_HARP = [["harp", "Snow"]]


@pytest.mark.parametrize("artists", [False, True])
@pytest.mark.parametrize("fill", [False, True], ids=["apply", "fill"])
def test_artist_option_alone_controls_v24_when_adding_tpe3_and_undo_restores_source(
    tmp_path: Path, monkeypatch, artists: bool, fill: bool
) -> None:
    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", lambda path: _source(path, version=4))
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-conductor", media_format="mp3")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        path = seeded.source_path
        if fill:
            service.update_settings({"fill_missing_song_artists": True})
            path = Path(_execute(service, seeded, _preview(service, seeded))["target_path"])
        original = path.read_bytes()
        assert original.startswith(b"ID3\x04") and "TPE3" not in ID3(path)
        with service.session_factory.begin() as session:
            cache_performance(ProviderCacheRepository(session), RECORDING, now=datetime.now(UTC))
        service.update_settings(
            {"fill_missing_conductor": True, "fill_missing_song_artists": artists}
        )
        if fill:
            result = apply(service, preview(service, whole_library=True))
            assert result["written"] == 1, result["left_out"]
            target = path
        else:
            result = _execute(service, seeded, _preview(service, seeded))
            target = Path(result["target_path"])
        tags = ID3(target, translate=False)
        assert tags["TPE3"].text == ["Mira Dahl"]
        assert tags.version[1] == (4 if artists else 3)
        after_credit = target.read_bytes()
        service.update_settings({"tag_editor_enabled": True})
        edit = service.invoke(
            TAG_BATCH_PREVIEW,
            {
                "tracks": [
                    {"inventory_id": service.get_inventory(target)["id"], "path": str(target)}
                ],
                "actions": [{"action": "case", "field": "title", "mode": "upper"}],
            },
        )["result"]
        changed = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": edit["confirmation_id"]})
        assert changed["result"]["written"] == 1
        edited = ID3(target, translate=False)
        assert edited.version == tags.version
        assert edited["TPE3"].text == tags["TPE3"].text
        service.invoke("library.tags.undo", {"operation_id": changed["result"]["operation_id"]})
        assert target.read_bytes() == after_credit
        if fill:
            service.invoke("library.tags.undo", {"operation_id": result["operation_id"]})
        else:
            service.undo_review_apply(result["operation_id"])
        assert path.read_bytes() == original


def _write_fixture(path: Path, native: str) -> None:
    version = 4 if native == "id3v24" else 3
    _source(path, version=version)
    if native.startswith("id3"):
        tags = ID3(path, translate=False)
        if version == 4:
            # Keep the file at 2.4 through the earlier, unrelated Review Apply.
            tags.add(TMOO(encoding=3, text=["Calm"]))
            tags.add(TIPL(encoding=3, people=_PEOPLE))
            tags.add(TMCL(encoding=3, people=_HARP))
        else:
            tags.add(IPLS(encoding=1, people=_PEOPLE))
        tags.save(path, v2_version=version)


def _check_tags(path: Path, native: str) -> None:
    assert read_conductor(path) == StoredConductor(native, "Mira Dahl")
    if native.startswith("id3"):
        tags = ID3(path, translate=False)
        assert tags["TPE3"].text == ["Mira Dahl"]
        if native == "id3v24":
            assert tags["TIPL"].people == _PEOPLE
            assert tags["TMCL"].people == _HARP
        else:
            assert tags["IPLS"].people == _PEOPLE
    elif native == "mp4":
        assert mutagen.File(path)["----:com.apple.iTunes:CONDUCTOR"] == [b"Mira Dahl"]
    else:
        assert mutagen.File(path)["CONDUCTOR"] == ["Mira Dahl"]


@pytest.mark.parametrize(("suffix", "native"), _FORMATS)
def test_confirmed_fill_reads_back_once_and_undo_restores_exact_bytes(
    tmp_path: Path, monkeypatch, suffix: str, native: str
) -> None:
    fmt = suffix.removeprefix(".")
    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, fmt, lambda path: _write_fixture(path, native))
    seeded = uat_seed.seed_synthetic_uat(tmp_path / "beatneat-uat-conductor", media_format=fmt)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        approve(service, seeded)
        finished = _execute(service, seeded, _preview(service, seeded))
        path = Path(finished["target_path"])
        assert read_conductor(path) == StoredConductor(native)
        before = path.read_bytes()
        audio = media_audio_payload_digest(path)

        without_work = suffix == ".opus"
        with service.session_factory.begin() as session:
            cache_performance(
                ProviderCacheRepository(session),
                RECORDING,
                now=datetime.now(UTC),
                relations=[_conductor()] if without_work else None,
            )
        service.update_settings({"fill_missing_conductor": True})
        proposed = preview(service, whole_library=True)
        assert proposed["fields_changed"] == {"conductor": 1}, proposed["left_out"]
        assert proposed["conductor_counts"]["ready"] == 1
        assert proposed["conductor_counts"]["without_work"] == int(without_work)
        (item,) = proposed["items"]
        assert item["conductor"]["recording_id"] == RECORDING
        (change,) = item["changes"]
        assert change["field"] == "conductor" and change["before"] == []
        assert change["after"] == ["Mira Dahl"]
        assert path.read_bytes() == before

        result = apply(service, proposed)
        assert result["written"] == 1, result["left_out"]
        assert Path(item["backup_path"]).read_bytes() == before
        _check_tags(path, native)
        assert media_audio_payload_digest(path) == audio
        again = preview(service, whole_library=True)
        assert again["write_count"] == 0 and "confirmation_id" not in again
        assert again["conductor_counts"]["present"] == 1
        restored = service.invoke("library.tags.undo", {"operation_id": result["operation_id"]})
        assert restored["restored_count"] == 1
        assert path.read_bytes() == before
