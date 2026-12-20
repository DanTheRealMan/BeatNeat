"""0.7.97 part B: Plex agent matches of same-named acts (for example "The
Other Ones", the Grateful Dead offshoot, matched to the Australian-German band). The read-only
detector compares the artist's agent match (the MusicBrainz id Plex lists) with the files'
MusicBrainz artist ids; the fix (preview, confirmation) matches the right agent entry or
unmatches, journaled and undoable. A fake Plex only."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TXXX

import beatneat.automation.plex_agent_mismatch_operations as operations_module
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.domain.plex_agent_mismatch import judge

OFFSHOOT = "11111111-2222-3333-4444-555555555555"  # The Other Ones (Grateful Dead offshoot)
AUSSIE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"  # The Other Ones (Australian-German band)
GUID_AUSSIE = "plex://artist/5d07bbfc403c6402904a0001"
GUID_OFFSHOOT = "plex://artist/5d07bbfc403c6402904a0002"


class Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class AgentPlex:
    """Artists with agent guids and external ids, their tracks, Fix Match and unmatch."""

    def __init__(self) -> None:
        self.artists: dict[str, dict[str, Any]] = {}
        self.tracks: dict[str, dict[str, str]] = {}
        self.candidates: list[dict[str, Any]] = []
        self.writes: list[tuple[str, str, dict[str, list[str]]]] = []
        self.ids_of_guid = {GUID_AUSSIE: AUSSIE, GUID_OFFSHOOT: OFFSHOOT}
        self.ignore_writes = False

    def artist(self, key: str, title: str, guid: str) -> None:
        self.artists[key] = {"title": title, "guid": guid}

    def track(self, key: str, artist: str, file: str) -> None:
        self.tracks[key] = {"artist": artist, "file": file}

    def _artist_item(self, key: str) -> dict[str, Any]:
        artist = self.artists[key]
        item: dict[str, Any] = {
            "ratingKey": key,
            "type": "artist",
            "title": artist["title"],
            "guid": artist["guid"],
        }
        identifier = self.ids_of_guid.get(artist["guid"])
        if identifier:
            item["Guid"] = [{"id": f"mbid://{identifier}"}]
        return item

    @staticmethod
    def _container(items: list[dict[str, Any]], key: str = "Metadata") -> bytes:
        return json.dumps(
            {"MediaContainer": {key: items, "size": len(items), "totalSize": len(items)}}
        ).encode()

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], _t: float, _m: int
    ) -> bytes:
        parsed = urlparse(url)
        path = parsed.path
        query = parse_qs(parsed.query)
        parts = path.split("/")
        if method == "PUT":
            self.writes.append((method, path, query))
            if self.ignore_writes:
                return b""
            key = parts[3]
            if path.endswith("/unmatch"):
                self.artists[key]["guid"] = f"local://{key}"
            elif path.endswith("/match"):
                self.artists[key]["guid"] = query["guid"][0]
            return b""
        assert method == "GET", (method, path)
        if path == "/library/sections/1/all":
            assert query.get("type") == ["8"]
            start = int(headers.get("X-Plex-Container-Start", "0"))
            size = int(headers.get("X-Plex-Container-Size", "50"))
            keys = sorted(self.artists, key=int)[start : start + size]
            return json.dumps(
                {"MediaContainer": {"Metadata": [self._artist_item(key) for key in keys]}}
            ).encode()
        if path.endswith("/allLeaves"):
            key = parts[3]
            items = [
                {
                    "ratingKey": track_key,
                    "type": "track",
                    "grandparentRatingKey": key,
                    "title": PurePosixPath(track["file"]).stem,
                    "Media": [{"Part": [{"file": track["file"]}]}],
                }
                for track_key, track in self.tracks.items()
                if track["artist"] == key
            ]
            return self._container(items)
        if path.endswith("/matches"):
            return self._container(self.candidates, key="SearchResult")
        if path.startswith("/library/metadata/"):
            items = [self._artist_item(key) for key in parts[3].split(",") if key in self.artists]
            return self._container(items)
        raise AssertionError(path)


def _write(path: Path, *, artist_id: str | None, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The Other Ones"]))
    tags.add(TPE2(encoding=3, text=["The Other Ones"]))
    tags.add(TALB(encoding=3, text=["The Strange Remain"]))
    if artist_id is not None:
        tags.add(TXXX(encoding=3, desc="MusicBrainz Album Artist Id", text=[artist_id]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + bytes(413))


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        operations_module.PlexAgentMismatchOperations, "verify_delays_seconds", (0.0,)
    )


def _service(
    tmp_path: Path, *, files_id: str | None = OFFSHOOT, **settings: Any
) -> tuple[AutomationService, AgentPlex]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    plex = AgentPlex()
    plex.artist("700", "The Other Ones", GUID_AUSSIE)
    plex.artist("701", "Grateful Dead", "plex://artist/5d07bbfc403c6402904a0003")
    for index, title in enumerate(("Banyan Tree", "Sappho", "Corrina"), start=1):
        relative = f"The Other Ones/The Strange Remain/{title}.mp3"
        _write(library / relative, artist_id=files_id, title=title)
        plex.track(str(800 + index), "700", "/music/" + relative)
    configured = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
        **settings,
    )
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    service._configured_plex = lambda **_kwargs: (configured, client, Mapper(library))  # type: ignore[method-assign]
    service._settings = lambda: configured  # type: ignore[method-assign]
    return service, plex


def test_the_verdicts() -> None:
    def verdict(agent: tuple[str, ...], files: list[list[str]], **kw: Any) -> str:
        return judge(agent_matched=True, agent_ids=agent, file_ids=files, min_files=2, **kw).verdict

    assert verdict((AUSSIE,), [[OFFSHOOT], [OFFSHOOT], []]) == "mismatch"
    assert verdict((AUSSIE,), [[OFFSHOOT], [AUSSIE]]) == "match_confirmed"
    assert verdict((), [[OFFSHOOT], [OFFSHOOT]]) == "agent_ids_unknown"
    assert verdict((AUSSIE,), [[OFFSHOOT]]) == "files_unknown"
    other = "99999999-2222-3333-4444-555555555555"
    assert verdict((AUSSIE,), [[OFFSHOOT], [other], [OFFSHOOT, other]]) == "mixed"
    assert (
        judge(agent_matched=False, agent_ids=(), file_ids=(), min_files=2).verdict
        == "not_agent_matched"
    )


def test_the_audit_finds_the_wrong_band(tmp_path: Path) -> None:
    service, plex = _service(tmp_path)
    try:
        audit = service.invoke("plex.artists.agent_mismatch.audit", {})
        named = service.invoke("plex.artists.agent_mismatch.audit", {"names": ["the other ones"]})
    finally:
        service.close()

    assert audit["counts"] == {"agent_ids_unknown": 1, "mismatch": 1}
    mismatch = next(item for item in audit["items"] if item["verdict"] == "mismatch")
    assert mismatch["rating_key"] == "700"
    assert mismatch["agent_musicbrainz_ids"] == [AUSSIE]
    assert mismatch["files_musicbrainz_id"] == OFFSHOOT
    assert mismatch["files_read"] == 3
    assert mismatch["next_step"]["operation"] == "plex.artists.agent_mismatch.preview"
    assert [item["rating_key"] for item in named["items"]] == ["700"]
    assert plex.writes == []


def test_match_to_the_listed_entry_of_the_files_artist_then_undo(tmp_path: Path) -> None:
    service, plex = _service(tmp_path)
    plex.candidates = [
        {"guid": GUID_AUSSIE, "name": "The Other Ones", "score": 100, "year": 1986},
        {
            "guid": GUID_OFFSHOOT,
            "name": "The Other Ones",
            "score": 95,
            "year": 1998,
            "Guid": [{"id": f"mbid://{OFFSHOOT}"}],
        },
    ]
    try:
        preview = service.invoke("plex.artists.agent_mismatch.preview", {"rating_keys": ["700"]})
        result = service.invoke(
            "plex.artists.agent_mismatch.execute",
            {"rating_keys": ["700"], "confirmation_id": preview["confirmation_id"]},
        )
        fixed_guid = plex.artists["700"]["guid"]
        journal = service.invoke(
            "plex.artists.agent_mismatch.journal", {"run_id": result["run_id"]}
        )
        undone = service.invoke("plex.artists.agent_mismatch.undo", {"run_id": result["run_id"]})
    finally:
        service.close()

    (plan,) = preview["artists"]
    assert plan["action"] == "match" and plan["target_guid"] == GUID_OFFSHOOT
    assert plan["chosen_by"] == "musicbrainz_id"
    assert [candidate["verified"] for candidate in plan["candidates"]] == [False, True]
    assert result["counts"] == {"FIXED": 1}
    assert fixed_guid == GUID_OFFSHOOT
    (entry,) = journal["entries"]
    assert entry["state"] == "FIXED" and entry["started"]["previous_guid"] == GUID_AUSSIE
    assert undone["results"][0]["state"] == "UNDONE"
    assert plex.artists["700"]["guid"] == GUID_AUSSIE


def test_unmatch_when_no_listed_entry_carries_the_files_id(tmp_path: Path) -> None:
    service, plex = _service(tmp_path)
    plex.candidates = [{"guid": GUID_AUSSIE, "name": "The Other Ones", "score": 100}]
    try:
        preview = service.preview_plex_agent_mismatch(["700"])
        result = service.execute_plex_agent_mismatch(
            ["700"], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert preview["artists"][0]["action"] == "unmatch"
    assert result["counts"] == {"FIXED": 1}
    assert plex.artists["700"]["guid"] == "local://700"
    assert [path for _method, path, _query in plex.writes] == ["/library/metadata/700/unmatch"]


def test_a_hand_picked_guid_must_be_listed_and_report_mode_changes_nothing(
    tmp_path: Path,
) -> None:
    service, plex = _service(tmp_path, plex_agent_mismatch_fix="report")
    plex.candidates = [{"guid": GUID_OFFSHOOT, "name": "The Other Ones"}]
    try:
        report = service.preview_plex_agent_mismatch(["700"])
        wrong = service.preview_plex_agent_mismatch(
            ["700"], guids={"700": "plex://artist/notlisted"}
        )
        picked = service.preview_plex_agent_mismatch(["700"], guids={"700": GUID_OFFSHOOT})
        confirmed = service.preview_plex_agent_mismatch(["701"])
    finally:
        service.close()

    assert report["artists"][0]["status"] == "report" and report["executable"] is False
    assert wrong["artists"][0]["reason"] == "guid_not_listed"
    assert picked["artists"][0]["action"] == "match"
    assert picked["artists"][0]["chosen_by"] == "guids"
    assert confirmed["artists"][0]["status"] == "refused"
    assert plex.writes == []


def test_a_fix_plex_does_not_apply_is_unverified(tmp_path: Path) -> None:
    service, plex = _service(tmp_path, plex_agent_mismatch_fix="unmatch")
    plex.ignore_writes = True
    try:
        preview = service.preview_plex_agent_mismatch(["700"])
        result = service.execute_plex_agent_mismatch(
            ["700"], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert result["counts"] == {"UNVERIFIED": 1}


def test_detection_off_reads_nothing(tmp_path: Path) -> None:
    service, _plex = _service(tmp_path, plex_agent_mismatch_detection="off")
    try:
        audit = service.audit_plex_agent_mismatch()
    finally:
        service.close()

    assert audit["items"] == [] and audit["detection"] == "off"
    assert UserSettings().plex_agent_mismatch_fix == "match_or_unmatch"
    assert UserSettings().plex_agent_mismatch_min_files == 2
