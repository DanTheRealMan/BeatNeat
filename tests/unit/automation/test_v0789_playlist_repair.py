"""0.7.89: a removed duplicate's playlist entries go to the preferred retained copy, and
the entries past removals left behind are audited, repaired (confirmed, journaled) and undone.

The requirement: "When the system is removing duplicates, it should also repair any
playlists which point to the removed duplicates by updating the pointer to the retained version,
preferring the highest quality (lossless) version by default, but optionally the smaller lossy
version." Synthetic FLAC and MPEG files, a temporary database and the 0.7.45 in-process fake Plex
(playlists that purge and relink); no Plex is ever contacted.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from sqlalchemy import select
from tests.unit.automation.test_v0745_plex_playlist_carry import FakePlex, Mapper

from beatneat.application.plex_integration import PlexClient
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path


class RepairingPlex(FakePlex):
    """The 0.7.45 fake plus fresh metadata reads by rating key (the undo asks whether Plex still
    has the stale item)."""

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        path = unquote(urlparse(url).path)
        if method == "GET" and path.startswith("/library/metadata/"):
            self.requests.append((method, path))
            keys = path.removeprefix("/library/metadata/").split(",")
            rows = [self._row(key, None) for key in keys if key in self.tracks]
            return json.dumps({"MediaContainer": {"size": len(rows), "Metadata": rows}}).encode()
        return super().__call__(method, url, headers, timeout, limit)


def _mp3(path: Path, *, kbps: int, marker: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Love Shack"]))
    tags.add(TPE1(encoding=3, text=["The B-52's"]))
    tags.add(TALB(encoding=3, text=["Cosmic Thing"]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=kbps))
    audio[200:204] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


def _flac(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_flac(
        path,
        comments={"TITLE": "Love Shack", "ARTIST": "The B-52's", "ALBUM": "Cosmic Thing"},
        seconds=10.45,
        sample_rate=44_100,
        channels=2,
    )


def _fingerprint(service: AutomationService, paths: list[Path]) -> None:
    with service.session_factory.begin() as session:
        fingerprint = FingerprintModel(
            algorithm="chromaprint",
            algorithm_version="2",
            duration_ms=10_000,
            fingerprint_payload="AQAD-synthetic",
            fingerprint_digest="b" * 64,
            generated_at=datetime.now(UTC),
        )
        session.add(fingerprint)
        session.flush()
        for path in paths:
            model = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            assert model is not None
            model.current_fingerprint_id = fingerprint.id
            model.fingerprint_state = "ready"


class _Library:
    def __init__(self, service: AutomationService, music: Path, plex: RepairingPlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex
        filed = music / "Main Library" / "B-52s"
        backups = music / "Device Copies" / "iPod-1"
        self.flac = _flac(filed / "Love Shack.flac")
        self.flac_copy = _flac(backups / "Love Shack.flac")
        self.mp3 = _mp3(filed / "Love Shack.mp3", kbps=320, marker=b"MP3A")
        self.mp3_copy = _mp3(backups / "Love Shack.mp3", kbps=128, marker=b"MP3B")
        service.scan(roots=[music])
        _fingerprint(service, [self.flac, self.mp3, self.mp3_copy])
        mapper = Mapper(music)
        self.keys = {
            "flac": "101",
            "flac_copy": "102",
            "mp3": "103",
            "mp3_copy": "104",
        }
        for name, key in self.keys.items():
            plex.add_track(key, mapper.to_plex(getattr(self, name)))
        plex.add_track("p", "/music/p.mp3")
        plex.add_track("q", "/music/q.mp3")

    def remove(self, *, carry: bool = True) -> dict[str, Any]:
        paths = [self.flac, self.flac_copy, self.mp3, self.mp3_copy]
        plan = self.service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
        assert plan["confirmation_id"], plan
        (group,) = plan["groups"]
        assert sorted(group["kept_paths"]) == sorted([str(self.flac), str(self.mp3)])
        return self.service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "backups"),
            "duplicate_copies_location_priority": [
                str(music / "Main Library"),
                "*",
                str(music / "Device Copies"),
            ],
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    service.add_root(music)
    plex = RepairingPlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, Mapper(music))
    )
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash", lambda raw: Path(raw).unlink()
    )
    try:
        yield _Library(service, music, plex)
    finally:
        service.close()


# -- the removal's carry follows duplicate_copies_playlist_target ------------------------------


@pytest.mark.parametrize(
    ("policy", "target"),
    [("lossless", "flac"), ("lossy", "mp3"), ("same_class", "mp3")],
)
def test_a_removed_copys_entry_goes_to_the_retained_copy_the_setting_chooses(
    library: _Library, policy: str, target: str
) -> None:
    library.service.update_settings({"duplicate_copies_playlist_target": policy})
    library.plex.add_playlist("900", "Party", ["p", library.keys["mp3_copy"], "q"])

    result = library.remove()

    assert result["files_removed"] == 2, result
    assert library.plex.keys("900") == ["p", library.keys[target], "q"]
    removed = {entry["path"]: entry for group in result["groups"] for entry in group["removed"]}
    entry = removed[str(library.mp3_copy)]
    assert entry["playlist_target"] == str(getattr(library, target))
    # The copy it was removed for is still the kept copy of its class (the re-audit's anchor).
    assert entry["successor_path"] == str(library.mp3)
    events = DuplicateRecoveryEventStore(library.service.session_factory).list_recent(limit=20)
    details = [
        event.payload["details"]
        for event in events
        if event.event_type == "COMPLETED"
        and "duplicate_playlist_target" in event.payload.get("details", {})
    ]
    mp3_copy = next(item for item in details if item["path"] == str(library.mp3_copy))
    assert mp3_copy["duplicate_playlist_policy"] == policy
    assert {copy["path"] for copy in mp3_copy["duplicate_retained_paths"]} == {
        str(library.flac),
        str(library.mp3),
    }
    assert {copy["format_class"] for copy in mp3_copy["duplicate_retained_paths"]} == {
        "lossless",
        "lossy",
    }


def test_the_playlist_target_is_bound_into_the_removal_confirmation(library: _Library) -> None:
    paths = [library.flac, library.flac_copy, library.mp3, library.mp3_copy]
    plan = library.service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    library.service.update_settings({"duplicate_copies_playlist_target": "lossy"})
    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.execute_duplicate_copies_removal(
            paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
        )


# -- past removals --------------------------------------------------------------------------------


def _past_removal(library: _Library) -> None:
    """A removal whose entries no carry followed (carry off and Plex off at the time)."""

    library.service.update_settings({"plex_enabled": False, "plex_playlist_carry": False})
    result = library.remove()
    assert result["files_removed"] == 2
    library.service.update_settings({"plex_enabled": True, "plex_playlist_carry": True})


def test_the_audit_lists_the_entries_past_removals_left_with_their_targets(
    library: _Library,
) -> None:
    library.plex.add_playlist("900", "Party", ["p", library.keys["mp3_copy"], "q"])
    library.plex.add_playlist(
        "901", "Has it", [library.keys["mp3_copy"], library.keys["flac"], "q"]
    )
    library.plex.add_playlist("902", "Smart", [library.keys["mp3_copy"]], smart=True)
    _past_removal(library)

    audit = library.service.invoke("plex.playlists.duplicate_removals.audit", {})

    assert audit["read_only"] is True and audit["policy"] == "lossless"
    counts = audit["counts"]
    assert counts["playlists"] == 2  # the smart playlist is never read
    assert counts["stale_entries"] == 2 and counts["replace"] == 1 and counts["remove_stale"] == 1
    by_playlist = {item["playlist_key"]: item for item in audit["items"]}
    party = by_playlist["900"]
    assert party["removed_path"] == str(library.mp3_copy)
    assert party["target_path"] == str(library.flac) and party["action"] == "replace"
    assert party["target_rating_key"] == library.keys["flac"] and party["position"] == 2
    assert by_playlist["901"]["action"] == "remove_stale"
    assert "local playlist" in audit["local_playlists"]
    # Read-only: nothing changed.
    assert library.plex.writes() == []
    # The lossy choice targets the retained MP3.
    library.service.update_settings({"duplicate_copies_playlist_target": "lossy"})
    lossy = library.service.invoke("plex.playlists.duplicate_removals.audit", {})
    party = next(item for item in lossy["items"] if item["playlist_key"] == "900")
    assert party["target_path"] == str(library.mp3)


def test_the_repair_keeps_the_position_never_duplicates_and_is_undone(library: _Library) -> None:
    library.plex.add_playlist("900", "Party", ["p", library.keys["mp3_copy"], "q"])
    library.plex.add_playlist(
        "901", "Has it", [library.keys["mp3_copy"], library.keys["flac"], "q"]
    )
    _past_removal(library)
    preview = library.service.invoke("plex.playlists.duplicate_removals.repair.preview", {})
    assert preview["change_count"] == 2 and preview["confirmation_id"]
    assert {item["action"] for item in preview["items"]} == {"replace", "remove_stale"}
    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.invoke(
            "plex.playlists.duplicate_removals.repair.execute", {"confirmation_id": "0" * 64}
        )

    result = library.service.invoke(
        "plex.playlists.duplicate_removals.repair.execute",
        {"confirmation_id": preview["confirmation_id"]},
    )

    assert result["status"] == "completed", result
    assert result["counts"] == {"replaced": 1, "removed_stale": 1}
    assert library.plex.keys("900") == ["p", library.keys["flac"], "q"]
    assert library.plex.keys("901") == [library.keys["flac"], "q"]
    assert all(item.get("verified") for item in result["items"])
    journal = library.service.invoke(
        "plex.playlists.duplicate_removals.journal", {"run_id": result["run_id"]}
    )
    assert sorted(entry["state"] for entry in journal["entries"]) == ["EDITED", "EDITED"]
    # Nothing is left to repair.
    again = library.service.invoke("plex.playlists.duplicate_removals.audit", {})
    assert again["counts"]["stale_entries"] == 0

    undo = library.service.invoke(
        "plex.playlists.duplicate_removals.repair.undo",
        {"operation_id": result["undo"]["operation_id"]},
    )

    assert undo["status"] == "completed" and undo["counts"] == {"undone": 2}
    assert library.plex.keys("900") == ["p", library.keys["mp3_copy"], "q"]
    assert library.plex.keys("901") == [library.keys["mp3_copy"], library.keys["flac"], "q"]
    states = library.service.invoke(
        "plex.playlists.duplicate_removals.journal", {"run_id": result["run_id"]}
    )
    assert {entry["state"] for entry in states["entries"]} == {"UNDONE"}
    # An undo of an undone run changes nothing.
    assert (
        library.service.invoke(
            "plex.playlists.duplicate_removals.repair.undo",
            {"operation_id": result["undo"]["operation_id"]},
        )["status"]
        == "nothing_to_undo"
    )


def test_two_stale_entries_for_one_target_never_make_a_second_copy(library: _Library) -> None:
    library.plex.add_playlist(
        "900", "Twice", ["p", library.keys["mp3_copy"], library.keys["flac_copy"], "q"]
    )
    _past_removal(library)

    preview = library.service.invoke("plex.playlists.duplicate_removals.repair.preview", {})
    actions = [
        item["action"] for item in sorted(preview["items"], key=lambda item: item["position"])
    ]
    assert actions == ["replace", "remove_stale"]
    library.service.invoke(
        "plex.playlists.duplicate_removals.repair.execute",
        {"confirmation_id": preview["confirmation_id"]},
    )
    assert library.plex.keys("900") == ["p", library.keys["flac"], "q"]


def test_a_target_plex_does_not_list_is_reported_and_left(library: _Library) -> None:
    library.plex.add_playlist("900", "Party", ["p", library.keys["mp3_copy"]])
    _past_removal(library)
    library.plex.tracks.pop(library.keys["flac"])

    audit = library.service.invoke("plex.playlists.duplicate_removals.audit", {})

    (item,) = audit["items"]
    assert item["action"] == "target_not_in_plex"
    preview = library.service.invoke("plex.playlists.duplicate_removals.repair.preview", {})
    assert preview["confirmation_id"] is None and preview["change_count"] == 0
    assert preview["not_changed"][0]["action"] == "target_not_in_plex"


def test_the_operations_are_in_the_catalog_and_the_undo_is_confirmed_by_its_run() -> None:
    from beatneat.automation.runs import spec_of
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item for item in _CAPABILITIES}
    assert catalog["plex.playlists.duplicate_removals.repair.undo"].confirmation == "operation_id"
    assert not catalog["plex.playlists.duplicate_removals.audit"].mutates_database
    assert catalog["plex.playlists.duplicate_removals.repair.execute"].mutates_database
    spec = spec_of("plex.playlists.duplicate_removals.repair.execute")
    assert spec.resume == "all_new_confirmation"
    assert spec.preview == "plex.playlists.duplicate_removals.repair.preview"
