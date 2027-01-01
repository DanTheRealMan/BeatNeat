"""0.7.98 part A: a duplicate removal carries the removed copy's user data (Plex
rating, plays, collections, labels and user-edited moods; file rating and play-count frames) to
the retained copy, journaled and undone with the removal's restore; a group whose user data cannot
be carried is refused under carry_or_refuse.

The requirement: "duplicate removal should check if the removed track is part of a
playlist, collection, or was given stars, or tagged. If so, the remaining track should have that
metadata applied so they are not lost when the lesser quality duplicate is removed." Example:
68 of 8,721 removed copies had Plex ratings or plays the kept copy did not share (local:// items).
Synthetic MPEG files, a temporary database and an in-process fake Plex; no Plex is contacted.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from mutagen.id3 import ID3, PCNT, POPM, TALB, TIT2, TPE1
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0789_playlist_repair import RepairingPlex

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

_ELEMENTS = {"collection": "Collection", "label": "Label", "mood": "Mood", "genre": "Genre"}


class UserDataPlex(RepairingPlex):
    """The 0.7.89 fake plus a listener's user data: rate, scrobble, unscrobble and tag edits."""

    def __init__(self) -> None:
        super().__init__()
        self.user: dict[str, dict[str, Any]] = {}
        self.fail_reads = False
        self.fail_scrobbles_after: int | None = None
        self.scrobbles = 0

    def data(self, key: str) -> dict[str, Any]:
        return self.user.setdefault(key, {"tags": {}, "locked": set()})

    def set_user(self, key: str, **values: Any) -> None:
        data = self.data(key)
        for name, value in values.items():
            if name in _ELEMENTS:
                data["tags"][name] = list(value)
            elif name == "locked":
                data["locked"] = set(value)
            else:
                data[name] = value

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float, limit: int
    ) -> bytes:
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        if path in {"/:/rate", "/:/scrobble", "/:/unscrobble"}:
            self.requests.append((method, path))
            assert query["identifier"] == ["com.plexapp.plugins.library"]
            data = self.data(query["key"][0])
            if path == "/:/rate":
                assert method == "PUT"
                rating = float(query["rating"][0])
                data["userRating"] = None if rating < 0 else rating
            elif path == "/:/scrobble":
                if self.fail_scrobbles_after is not None and (
                    self.scrobbles >= self.fail_scrobbles_after
                ):
                    raise PlexIntegrationError("Plex rejected the request with HTTP 500.")
                self.scrobbles += 1
                data["viewCount"] = int(data.get("viewCount") or 0) + 1
                data["lastViewedAt"] = int(time.time())
            else:
                data["viewCount"] = 0
            return b""
        if method == "PUT" and path == "/library/sections/1/all":
            self.requests.append((method, path))
            data = self.data(query["id"][0])
            for kind in _ELEMENTS:
                indexed = sorted(
                    (int(name[len(kind) + 1 : name.index("]")]), values[0])
                    for name, values in query.items()
                    if name.startswith(f"{kind}[")
                    and name.endswith("].tag.tag")
                    and not name.startswith(f"{kind}[]")
                )
                if indexed:
                    data["tags"][kind] = [value for _index, value in indexed]
                removal = query.get(f"{kind}[].tag.tag-")
                if removal:
                    names = {unquote(value) for value in removal[0].split(",")}
                    data["tags"][kind] = [
                        value for value in data["tags"].get(kind, []) if value not in names
                    ]
                locked = query.get(f"{kind}.locked")
                if locked:
                    (data["locked"].add if locked[0] == "1" else data["locked"].discard)(kind)
            return b""
        if method == "GET" and path.startswith("/library/metadata/") and self.fail_reads:
            raise PlexIntegrationError("Plex server is unavailable.")
        return super().__call__(method, url, headers, timeout, limit)

    def _row(self, key: str, entry: int | None) -> dict[str, Any]:
        row = super()._row(key, entry)
        row["librarySectionID"] = "1"
        data = self.user.get(key)
        if data:
            for name in ("userRating", "viewCount", "lastViewedAt", "skipCount"):
                if data.get(name) is not None:
                    row[name] = data[name]
            for kind, values in data["tags"].items():
                row[_ELEMENTS[kind]] = [{"tag": value} for value in values]
            row["Field"] = [{"name": kind, "locked": True} for kind in sorted(data["locked"])]
        return row


def _mp3(path: Path, frames: list[Any] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["High Hopes"]))
    tags.add(TPE1(encoding=3, text=["Panic! at the Disco"]))
    tags.add(TALB(encoding=3, text=["Pray for the Wicked"]))
    for frame in frames or []:
        tags.add(frame)
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=128))
    audio[200:204] = b"HOPE"
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


class _Library:
    def __init__(self, service: AutomationService, music: Path, plex: UserDataPlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex
        self.kept = _mp3(music / "Main Library" / "Panic" / "High Hopes.mp3")
        self.removed = _mp3(
            music / "Device Copies" / "iPod-1" / "High Hopes.mp3",
            [
                cast(Any, POPM)(email="no@email", rating=255, count=7),
                cast(Any, PCNT)(count=7),
            ],
        )
        service.scan(roots=[music])
        mapper = Mapper(music)
        plex.add_track("101", mapper.to_plex(self.kept))
        plex.add_track("104", mapper.to_plex(self.removed))
        plex.set_user(
            "104",
            userRating=8.0,
            viewCount=7,
            lastViewedAt=1792537644,
            skipCount=1,
            collection=["Road Trip"],
            label=["Party"],
            mood=["Upbeat"],
            locked=["collection", "label", "mood"],
        )

    @property
    def paths(self) -> list[Path]:
        return [self.kept, self.removed]

    def preview(self) -> dict[str, Any]:
        return self.service.preview_duplicate_copies_removal(
            paths=self.paths, synchronize_plex=False
        )

    def remove(self) -> dict[str, Any]:
        plan = self.preview()
        assert plan["confirmation_id"], plan["refused"]
        return self.service.execute_duplicate_copies_removal(
            paths=self.paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
        )


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def make_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    """The library of the tests (shared with the past-removals tests)."""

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
    plex = UserDataPlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, Mapper(music))
    )
    # Removals go to verified managed recovery (a network share), so they are restorable here.
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    monkeypatch.setattr("beatneat.automation.service.is_network_path", lambda _path: True)
    try:
        yield _Library(service, music, plex)
    finally:
        service.close()


def _events(service: AutomationService) -> list[dict[str, Any]]:
    return [
        event.payload.get("details", {})
        for event in DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=50)
        if event.event_type == "COMPLETED"
    ]


def test_the_removed_copys_user_data_is_carried_journaled_and_undone(library: _Library) -> None:
    plan = library.preview()
    (carry,) = plan["user_data_carries"]
    assert carry["target_path"] == str(library.kept)
    assert carry["plex"]["rating"] == {"before": None, "after": 8.0}
    assert carry["plex"]["plays_to_add"] == 7
    assert carry["plex"]["tags_to_add"] == {
        "collection": ["Road Trip"],
        "label": ["Party"],
        "mood": ["Upbeat"],
    }
    assert carry["plex"]["skips_not_carried"] == 1
    assert carry["file_write"] == "frames_only"
    assert library.plex.writes() == []  # the preview changes nothing

    result = library.remove()

    assert result["status"] == "completed", result
    kept = library.plex.user["101"]
    assert kept["userRating"] == 8.0 and kept["viewCount"] == 7
    assert kept["tags"] == {"collection": ["Road Trip"], "label": ["Party"], "mood": ["Upbeat"]}
    (outcome,) = result["user_data_carry"]["carries"]
    assert outcome["state"] == "CARRIED" and outcome["frames_written"] is True
    frames = read_user_frames(library.kept)
    assert frames is not None
    assert {(frame.identity, frame.rating, frame.play_count) for frame in frames.frames} == {
        ("id3:popm:no@email", "255", 7),
        ("id3:pcnt", None, 7),
    }
    # The removal journal holds what the removed copy had and names the carry.
    details = next(
        item for item in _events(library.service) if item["path"] == str(library.removed)
    )
    assert details["duplicate_user_data_carry_id"] == outcome["carry_id"]
    captured = details["duplicate_user_data"]
    assert captured["plex"]["user_rating"] == 8.0 and captured["plex"]["view_count"] == 7
    assert captured["file_frames"]["tag_system"] == "id3"
    journal = library.service.invoke("library.duplicates.user_data.journal", {})
    (entry,) = journal["entries"]
    assert entry["state"] == "CARRIED" and entry["run_id"] == result["run_id"]

    restore = library.service.restore_duplicate_copies(str(result["run_id"]))

    assert restore["restored_count"] == 1
    (undo,) = restore["user_data_carry_undo"]
    assert undo["result"] == "undone", undo
    kept = library.plex.user["101"]
    assert kept["userRating"] is None and kept["viewCount"] == 0
    assert kept["tags"] == {"collection": [], "label": [], "mood": []}
    assert kept["locked"] == set()
    frames = read_user_frames(library.kept)
    assert frames is not None and frames.frames == ()
    states = library.service.invoke("library.duplicates.user_data.journal", {})
    assert {item["state"] for item in states["entries"]} == {"UNDONE"}


def test_a_play_between_carry_and_undo_is_kept(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    library.plex.set_user("101", viewCount=2)
    result = library.remove()
    assert library.plex.user["101"]["viewCount"] == 9
    library.plex.user["101"]["viewCount"] = 10  # the listener played it once more

    library.service.restore_duplicate_copies(str(result["run_id"]))

    assert library.plex.user["101"]["viewCount"] == 3  # its own two plays and the new one


@pytest.mark.parametrize(
    ("policy", "rating"),
    [("prefer_kept", 6.0), ("prefer_highest", 8.0), ("prefer_removed", 8.0)],
)
def test_the_kept_copys_rating_stays_unless_the_setting_says_otherwise(
    library: _Library, policy: str, rating: float
) -> None:
    library.service.update_settings({"duplicate_copies_user_data_rating": policy})
    library.plex.set_user("101", userRating=6.0)

    library.remove()

    assert library.plex.user["101"]["userRating"] == rating


def test_settings_narrow_what_is_carried(library: _Library) -> None:
    library.service.update_settings(
        {
            "duplicate_copies_user_data_play_counts": "off",
            "duplicate_copies_user_data_tags": "collections_labels",
            "duplicate_copies_user_data_file_frames": "off",
        }
    )

    library.remove()

    kept = library.plex.user["101"]
    assert kept.get("viewCount") in (None, 0)
    assert kept["tags"] == {"collection": ["Road Trip"], "label": ["Party"]}
    frames = read_user_frames(library.kept)
    assert frames is not None and frames.frames == ()


def test_a_shared_plex_identity_carries_only_the_tags(library: _Library) -> None:
    library.plex.tracks["101"]["guid"] = "plex://track/5d07cdcf403c640290f61d67"
    library.plex.tracks["104"]["guid"] = "plex://track/5d07cdcf403c640290f61d67"
    library.plex.set_user("101", userRating=8.0, viewCount=7)

    plan = library.preview()

    (carry,) = plan["user_data_carries"]
    assert carry["plex"]["rating"] is None and carry["plex"]["plays_to_add"] == 0
    assert carry["plex"]["shared_identity"] == [str(library.removed)]
    assert carry["plex"]["tags_to_add"]["collection"] == ["Road Trip"]


def test_plex_unreadable_refuses_the_group_unless_best_effort(library: _Library) -> None:
    library.plex.fail_reads = True

    refused = library.preview()

    assert refused["confirmation_id"] is None
    assert refused["refused_by_reason"] == {"user_data_unreadable": 1}
    library.service.update_settings({"duplicate_copies_carry_user_data": "carry_best_effort"})
    best_effort = library.preview()
    assert best_effort["confirmation_id"] and best_effort["group_count"] == 1
    assert best_effort["user_data"]["plex"]["status"] == "unreadable"


def test_a_retained_copy_outside_plex_refuses_the_group(library: _Library) -> None:
    del library.plex.tracks["101"]

    refused = library.preview()

    assert refused["refused_by_reason"] == {"user_data_target_not_in_plex": 1}
    (group,) = refused["refused"]
    assert group["refusal_detail"]["user_data"][0]["path"] == str(library.kept)


def test_off_reads_nothing_and_journals_nothing(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})

    result = library.remove()

    assert result["status"] == "completed"
    assert result["user_data_carry"]["carries"] == []
    assert "userRating" not in library.plex.user.get("101", {})
    journal = library.service.invoke("library.duplicates.user_data.journal", {})
    assert journal["entries"] == []


def test_a_carry_that_fails_keeps_the_copies_and_undoes_what_it_applied(
    library: _Library,
) -> None:
    library.plex.fail_scrobbles_after = 3

    result = library.remove()

    assert result["files_removed"] == 0
    (group,) = result["groups"]
    assert group["status"] == "user_data_carry_failed"
    assert library.removed.exists()
    kept = library.plex.user["101"]
    assert kept.get("userRating") is None and kept["viewCount"] == 0
    assert kept["tags"].get("collection", []) == []
    frames = read_user_frames(library.kept)
    assert frames is not None and frames.frames == ()
    entries = library.service.invoke("library.duplicates.user_data.journal", {})["entries"]
    assert {entry["state"] for entry in entries} == {"UNDONE"}


def test_the_bulk_recovery_restore_undoes_the_carry(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    result = library.remove()
    preview = library.service.invoke(
        "library.recovery.restore.preview",
        {"run_ids": [result["run_id"]], "synchronize_plex": False},
    )

    restored = library.service.invoke(
        "library.recovery.restore.execute",
        {
            "run_ids": [result["run_id"]],
            "synchronize_plex": False,
            "confirmation_id": preview["confirmation_id"],
        },
    )

    assert restored["restored_count"] == 1
    (undo,) = restored["user_data_carry_undo"]
    assert undo["result"] == "undone"
    assert library.plex.user["101"]["userRating"] is None


def test_the_user_data_plan_is_bound_into_the_confirmation(library: _Library) -> None:
    plan = library.preview()
    library.plex.set_user("104", userRating=10.0)

    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.execute_duplicate_copies_removal(
            paths=library.paths,
            confirmation_id=str(plan["confirmation_id"]),
            synchronize_plex=False,
        )
    assert json.dumps(plan["user_data"]["settings"], sort_keys=True)


def test_a_retained_copy_is_looked_up_only_when_a_removed_copy_has_user_data(
    library: _Library,
) -> None:
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    library.plex.user["104"] = {"tags": {}, "locked": set()}
    library.plex.requests.clear()

    plan = library.preview()

    assert plan["confirmation_id"] and plan["user_data_carries"] == []
    lookups = [request for request in library.plex.requests if request[1].endswith("/all")]
    assert len(lookups) == 1  # the removed copy only; the kept copy is never looked up


def test_the_removal_journal_records_user_data_even_when_nothing_is_carried(
    library: _Library,
) -> None:
    """A removed copy sharing the kept copy's Plex identity gives nothing (its plays live on
    there), yet its removal journal still records what it held."""

    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    library.plex.tracks["101"]["guid"] = "plex://track/5d07cdcf403c640290f61d67"
    library.plex.tracks["104"]["guid"] = "plex://track/5d07cdcf403c640290f61d67"
    library.plex.set_user("104", collection=[], label=[], mood=[], locked=[])

    result = library.remove()

    assert result["status"] == "completed" and result["user_data_carry"]["carries"] == []
    details = next(
        item for item in _events(library.service) if item["path"] == str(library.removed)
    )
    assert details["duplicate_user_data"]["plex"]["view_count"] == 7
    assert "duplicate_user_data_carry_id" not in details
