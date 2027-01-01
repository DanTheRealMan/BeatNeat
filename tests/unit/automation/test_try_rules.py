"""Trials compare two sets of rules on one selection without touching the selected files."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from tests.unit.automation.test_v0761_duplicate_copies import (
    _fingerprint,
    _mp3,
    _record_id,
    _scan,
)
from tests.unit.automation.test_v0761_duplicate_copies import library as library

from beatneat.application import duplicate_copies
from beatneat.automation.service import AutomationService
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderResultModel,
)
from beatneat.domain.cover_facts import CoverFacts


def _pair(service: AutomationService, root: Path) -> list[int]:
    paths = [
        _mp3(root / folder / "Light.mp3", title="Light", artist="North", album="Blue", track=2)
        for folder in ("Main Library", "Device Copies")
    ]
    _scan(service, root)
    _fingerprint(service, paths, "f" * 64)
    return [_record_id(service, path) for path in paths]


def test_compare_saved_only(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, root = library
    ids = _pair(service, root)
    before = service.get_settings()
    engine = service.session_factory.kw["bind"]

    def check_query(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        assert statement.strip().split()[0].upper() in {"SELECT", "WITH", "PRAGMA", "BEGIN"}

    def guard(method: Any) -> Any:
        def checked(path: Path, *args: Any, **kwargs: Any) -> Any:
            if path.is_relative_to(root):
                pytest.fail("The trial tried to read a file")
            return method(path, *args, **kwargs)

        return checked

    with monkeypatch.context() as patch:
        patch.setattr(duplicate_copies, "mapped_drive_roots", lambda: pytest.fail("Drive lookup"))
        patch.setattr(Path, "open", guard(Path.open))
        patch.setattr(Path, "stat", guard(Path.stat))
        event.listen(engine, "before_cursor_execute", check_query)
        try:
            result = service.invoke(
                "settings.try_rules",
                {
                    "record_ids": ids,
                    "changes": {
                        "artist_name_preferred_spellings": "North = NORTH",
                        "naming_template": "{artist} - {title}.mp3",
                        "duplicate_copies_location_priority": [str(root / "Device Copies"), "*"],
                    },
                },
            )
        finally:
            event.remove(engine, "before_cursor_execute", check_query)
    assert service.get_settings() == before
    assert [item["record_id"] for item in result["tracks"]] == ids
    first = result["tracks"][0]
    assert first["saved"]["artist"]["value"] == "North"
    assert first["draft"]["artist"] == {"value": "NORTH", "rule": "Preferred spelling"}
    assert first["draft"]["filename"]["value"] == "NORTH - Light.mp3"
    assert first["saved"]["filename"] != first["draft"]["filename"]
    assert first["saved"]["album"]["value"] == "Blue"
    assert set(first["saved"]) == {"album", "artist", "cover", "filename", "plex"}
    assert result["keepers"]["saved"] == [{"record_id": ids[0], "rule": "Folder priority"}]
    assert result["keepers"]["draft"] == [{"record_id": ids[1], "rule": "Folder priority"}]


@pytest.mark.parametrize(
    ("title", "limits"),
    [("L" * 80, {"filename_max_characters": 32}), ("光" * 45, {"filename_max_utf8_bytes": 64})],
)
def test_trial_uses_rename_metadata_and_limits_on_each_side(
    library: tuple[AutomationService, Path], title: str, limits: dict[str, int]
) -> None:
    service, root = library
    path = _mp3(root / "Track.mp3", title=title, artist="North", album="Blue", track=2)
    _scan(service, root)
    service.update_settings(
        {"path_update_mode": "standardized", "naming_template": "{album_artist} - {title}.mp3"}
    )
    key = _record_id(service, path)
    track = service.try_rules([key], limits)["tracks"][0]
    before = service.preview_filename_rename([path])
    service.update_settings(limits)
    after = service.preview_filename_rename([path])
    assert track["draft"]["filename"]["value"] == Path(after["changes"][0]["target"]).name
    assert track["saved"]["filename"]["value"] == Path(before["changes"][0]["target"]).name
    assert track["saved"]["filename"] != track["draft"]["filename"]


def test_insufficient_proof_is_unknown(library: tuple[AutomationService, Path]) -> None:
    service, root = library
    ids = _pair(service, root)
    report = service.invoke(
        "settings.try_rules",
        {"record_ids": ids, "changes": {"duplicate_copies_required_proof": "identical_audio"}},
    )
    assert report["keepers"]["saved"]
    assert report["keepers"]["draft"] is None
    missing = service.invoke("settings.try_rules", {"record_ids": [*ids, 99999]})
    assert missing["tracks"][-1]["saved"] is None
    assert missing["keepers"]["saved"] is None


def test_refuse_ambiguous_selection(library: tuple[AutomationService, Path]) -> None:
    from scripts.operation_reference import dispatch_arguments

    service, _ = library
    with pytest.raises(ValueError):
        service.invoke("settings.try_rules", {})
    assert dispatch_arguments()["settings.try_rules"].required == ("record_ids",)
    for ids in ([], [1, 1], [0], [True], list(range(1, 26)), None):
        with pytest.raises(ValueError):
            service.invoke("settings.try_rules", {"record_ids": ids})
    with pytest.raises(ValueError):
        service.invoke("settings.try_rules", {"record_ids": [1], "changes": {"no_such_key": 1}})


def test_last_tie_break_and_incomplete_group(library: tuple[AutomationService, Path]) -> None:
    service, root = library
    ids = _pair(service, root)
    report = service.try_rules(ids, {"duplicate_copies_location_priority": ["*"]})
    assert report["keepers"]["draft"] == [
        {"record_id": ids[0], "rule": "Shorter path, then A to Z"}
    ]
    # The stored comparison must not imply a new group without proof.
    with service.session_factory.begin() as session:
        row = session.get(InventoryRecordModel, ids[-1])
        assert row is not None
        row.fingerprint_state = "not_started"
        row.current_fingerprint_id = None
    assert service.try_rules(ids)["keepers"] == {"saved": None, "draft": None}


@pytest.mark.parametrize("kind", ["Album", "Single"])
def test_current_recording_reranks_and_stale_evidence_drops_out(
    library: tuple[AutomationService, Path],
    kind: str,
) -> None:
    service, root = library
    key, _ = _pair(service, root)
    now = datetime.now(UTC)
    factory = service.session_factory
    with factory.begin() as session:
        row = session.get(InventoryRecordModel, key)
        assert row is not None
        row.album_artist = "North"
        entry = FactEntry(
            key,
            row.size_bytes,
            row.modified_time_ns,
            CoverFacts("picture", 500, 400, 1024, "image/jpeg", "a" * 64),
        )
        session.add(
            IdentificationRunModel(
                id="run",
                inventory_record_id=key,
                fingerprint_id=row.current_fingerprint_id,
                source_size_bytes=row.size_bytes,
                source_modified_time_ns=row.modified_time_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=now,
            )
        )
        session.flush()
        row.current_identification_run_id = "run"
        session.add(
            IdentificationCandidateModel(
                id="candidate",
                inventory_record_id=key,
                identification_run_id="run",
                provider="musicbrainz",
                provider_recording_id="song",
                provider_release_id="album",
                title="Light",
                artist="North",
                album="Blue",
                rank=1,
                confidence_score=0.9,
                status="proposed",
                query_summary="Test",
                retrieved_at=now,
            )
        )
        session.add(
            ProviderResultModel(
                id="lookup",
                identification_run_id="run",
                provider="musicbrainz",
                result_kind="recording",
                external_id="song",
                retrieved_at=now,
                payload=json.dumps(
                    {
                        "recording_id": "song",
                        "artist_credit": "North",
                        "releases": [
                            {
                                "release_id": "album",
                                "title": "Blue",
                                "date": "2005",
                                "primary_type": kind,
                                "status": "Official",
                            },
                            {
                                "release_id": "single",
                                "title": "Green",
                                "date": "2000",
                                "primary_type": "Single",
                                "status": "Official",
                            },
                        ],
                    }
                ),
            )
        )
    CoverFactsStore(factory).put_many([entry])
    changes = {
        "original_album_policy": "earliest_release",
        "albums_small_cover_min_pixels": 450,
        "naming_template": "{album} - {title}.mp3",
    }
    track = service.try_rules([key], changes)["tracks"][0]
    if kind == "Album":
        assert track["saved"]["album"]["value"] == "Blue"
        assert track["draft"]["album"]["value"] == "Blue"
        assert track["draft"]["album"]["rule"] == "Earliest release"
        assert track["draft"]["filename"]["value"] == "Blue - Light.mp3"
        assert track["draft"]["plex"]["value"] == "1 · North · Blue"
    else:
        for side in ("saved", "draft"):
            assert track[side]["album"] is None
            assert track[side]["plex"] is None
            assert track[side]["filename"] is None
    assert track["saved"]["cover"]["value"] == "Large enough"
    assert track["draft"]["cover"]["value"] == "Small cover"
    with factory.begin() as session:
        row = session.get(InventoryRecordModel, key)
        assert row is not None
        row.modified_time_ns += 1
    stale = service.try_rules([key], changes)["tracks"][0]["draft"]
    assert stale["cover"] is None
    assert stale["album"] == {"value": "Blue", "rule": "Saved tag"}
