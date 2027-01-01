"""0.8.1 (unreleased): plex.posters.audit, .misidentified.audit and .repair (preview, execute,
undo, journal).

Example: 124 Plex albums pointed at poster images Plex no longer had
(HTTP 404) and 18 had none while their files embed good covers; 35 embed no cover and carry wrong
or placeholder tags. Later a write re-keyed an album (284328 -> 333023) with a 300 px
poster, and another album's poster answered 404 right after the write. The Plex server here is a
synthetic in-process fake at the client level; the tracks are real synthetic MP3 files.
"""

from __future__ import annotations

import functools
import hashlib
import json
import random
import threading
import time
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path, PurePath, PurePosixPath
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2
from PIL import Image

from beatneat.application.plex_integration import (
    PlexAlbum,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexPoster,
    PlexTrack,
)
from beatneat.audio.media import read_media_embedded_front_cover
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import service as service_module
from beatneat.automation.plex_poster_operations import PlexPosterOperations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

# -- synthetic files ---------------------------------------------------------------------------


def cover_image(seed: int, *, size: int = 64, image_format: str = "JPEG") -> bytes:
    rng = random.Random(seed)
    small = Image.new("RGB", (9, 8))
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(72)])
    buffer = BytesIO()
    small.resize((size, size), Image.Resampling.NEAREST).save(buffer, format=image_format)
    return buffer.getvalue()


@functools.lru_cache(maxsize=2)
def big_png(seed: int) -> bytes:
    """A PNG over Plex's 10 MB limit: large blocks (a stable perceptual hash) under noise."""

    rng = random.Random(seed)
    blocks = Image.new("RGB", (9, 8))
    blocks.putdata(
        [(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(72)]
    )
    side = 2400
    base = blocks.resize((side, side), Image.Resampling.NEAREST)
    noise = Image.frombytes("RGB", (side, side), random.Random(seed + 1).randbytes(side * side * 3))
    image = Image.blend(base, noise, 0.25)
    buffer = BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    data = buffer.getvalue()
    assert len(data) > 10_000_000
    return data


def write_track(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = None,
    cover: bytes | None = None,
    mime: str = "image/jpeg",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mpeg_frames(layer=3, frames=20))
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    if album_artist:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if cover is not None:
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Front", data=cover))
    tags.save(path, v2_version=3)
    return path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- the fake Plex -----------------------------------------------------------------------------


class Mapper:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.windows_root = root

    def to_plex(self, source: Path | str) -> str:
        return "/music/" + "/".join(Path(source).relative_to(self.root).parts)

    def to_windows(self, plex_path: str) -> PurePath | None:
        parts = PurePosixPath(plex_path).parts
        return self.root.joinpath(*parts[2:]) if parts[:2] == ("/", "music") else None


class FakePlex:
    """Albums with posters (an image, a 404, none), their tracks, poster listings and uploads
    with scripted effects: ``apply``, ``404`` (the new poster link answers 404), ``ignore``,
    ``forget_former`` (applies, Plex drops the posters it listed) and ``rekey_small:<key>``
    (Plex re-creates the album under ``<key>`` with a 300 px poster)."""

    def __init__(self) -> None:
        self.albums: dict[str, dict[str, Any]] = {}
        self.tracks: dict[str, dict[str, str]] = {}
        self.images: dict[str, bytes] = {}
        self.errors: dict[str, str] = {}
        self.posters: dict[str, list[list[Any]]] = {}
        self.effects: dict[str, list[str]] = {}
        self.uploads: list[tuple[str, bytes, str]] = []
        self.selections: list[tuple[str, str]] = []
        self.delays: dict[str, float] = {}
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.counter = 5000

    # building

    def album(
        self,
        key: str,
        title: str,
        artist: str,
        *,
        poster: bytes | str | None = "404",
        former: bool = True,
    ) -> str:
        thumb: str | None = None
        if poster is not None:
            thumb = f"/library/metadata/{key}/thumb/{self._next()}"
            if isinstance(poster, bytes):
                self.images[thumb] = poster
        self.albums[key] = {"title": title, "artist": artist, "thumb": thumb}
        self.posters[key] = (
            [[f"upload://posters/former-{key}", True, thumb]] if thumb and former else []
        )
        return key

    def track(self, key: str, album: str, plex_path: str) -> None:
        self.tracks[key] = {"album": album, "path": plex_path}

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    # reads

    def _album(self, key: str) -> PlexAlbum:
        album = self.albums[key]
        return PlexAlbum(
            rating_key=key,
            title=album["title"],
            artist_rating_key="9" + key,
            artist_title=album["artist"],
            thumb=album["thumb"],
        )

    def _track(self, key: str) -> PlexTrack:
        track = self.tracks[key]
        return PlexTrack(
            rating_key=key,
            file_path=track["path"],
            title=None,
            artist=None,
            album=None,
            date=None,
            has_artwork=False,
            file_paths=(track["path"],),
            parent_rating_key=track["album"],
        )

    def list_albums_page(
        self, library_key: str, *, offset: int, size: int = 2000
    ) -> tuple[PlexAlbum, ...]:
        assert library_key == "1"
        ordered = sorted(self.albums, key=lambda key: (self.albums[key]["title"], key))
        return tuple(self._album(key) for key in ordered[offset : offset + size])

    def read_albums(self, keys: Sequence[str]) -> tuple[PlexAlbum, ...]:
        return tuple(self._album(key) for key in keys if key in self.albums)

    def list_album_tracks(self, key: str) -> tuple[PlexTrack, ...]:
        return tuple(
            self._track(track) for track, facts in self.tracks.items() if facts["album"] == key
        )

    def list_tracks_by_rating_keys(self, keys: Sequence[str], **_: Any) -> tuple[PlexTrack, ...]:
        return tuple(self._track(key) for key in keys if key in self.tracks)

    def list_tracks_for_paths(
        self, library_key: str, *, path_titles: dict[str, Any], **_: Any
    ) -> tuple[PlexTrack, ...]:
        return tuple(
            self._track(key) for key, track in self.tracks.items() if track["path"] in path_titles
        )

    def artwork_bytes(self, path: str, *, maximum_bytes: int) -> bytes:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delays.get(path, 0.0))
            if path in self.errors:
                raise PlexIntegrationError(self.errors[path])
            if path not in self.images:
                raise PlexNotFoundError("Plex returned HTTP 404 for the request.")
            return self.images[path]
        finally:
            with self.lock:
                self.active -= 1

    def list_item_posters(self, key: str) -> tuple[PlexPoster, ...]:
        return tuple(
            PlexPoster(rating_key=ref, key=None, selected=selected, provider=None, thumb=thumb)
            for ref, selected, thumb in self.posters.get(key, [])
        )

    # writes

    def set_item_artwork(self, key: str, data: bytes, mime_type: str) -> None:
        if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError("Plex artwork must be JPEG, PNG, or WebP.")
        if not data or len(data) > 10_000_000:
            raise ValueError("Plex artwork must contain between 1 byte and 10 MB.")
        if key not in self.albums:
            raise PlexNotFoundError("Plex returned HTTP 404 for the request.")
        self.uploads.append((key, data, mime_type))
        scripted = self.effects.get(key) or []
        effect = scripted.pop(0) if scripted else "apply"
        if effect == "refuse":
            raise PlexIntegrationError("Plex returned HTTP 500 for the request.")
        if effect == "ignore":
            return
        if effect.startswith("rekey_small:"):
            new_key = effect.split(":", 1)[1]
            album = self.albums.pop(key)
            small = Image.open(BytesIO(data)).convert("RGB")
            small.thumbnail((300, 300))
            buffer = BytesIO()
            small.save(buffer, format="JPEG")
            thumb = f"/library/metadata/{new_key}/thumb/{self._next()}"
            self.images[thumb] = buffer.getvalue()
            self.albums[new_key] = {**album, "thumb": thumb}
            self.posters[new_key] = [[f"metadata://posters/{new_key}", True, thumb]]
            self.posters.pop(key, None)
            for track in self.tracks.values():
                if track["album"] == key:
                    track["album"] = new_key
            return
        thumb = f"/library/metadata/{key}/thumb/{self._next()}"
        if effect != "404":
            self.images[thumb] = data
        self.albums[key]["thumb"] = thumb
        listed = [] if effect == "forget_former" else self.posters.get(key, [])
        for poster in listed:
            poster[1] = False
        listed.append([f"upload://posters/{self._next()}", True, thumb])
        self.posters[key] = listed

    def select_item_poster(self, key: str, poster_key: str) -> None:
        self.selections.append((key, poster_key))
        for poster in self.posters.get(key, []):
            poster[1] = poster[0] == poster_key
            if poster[1]:
                self.albums[key]["thumb"] = poster[2]


# -- the service -------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PlexPosterOperations, "verify_delays_seconds", (0.0,))
    monkeypatch.setattr(PlexPosterOperations, "retry_delay_seconds", 0.0)


def _service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    plex: FakePlex,
    *,
    library: Path | None = None,
    **overrides: Any,
) -> tuple[AutomationService, PlexPosterOperations]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = library or tmp_path / "Music"
    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:synthetic",
        plex_library_key="1",
        plex_windows_root=str(library),
        plex_server_root="/music",
        **overrides,
    )
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (settings, plex, Mapper(library))
    )
    return service, PlexPosterOperations(service)


def _add_album(
    plex: FakePlex,
    library: Path,
    key: str,
    folder: str,
    rows: Sequence[dict[str, Any]],
    *,
    title: str,
    artist: str,
    poster: bytes | str | None = "404",
    former: bool = True,
) -> list[Path]:
    plex.album(key, title, artist, poster=poster, former=former)
    paths: list[Path] = []
    for index, row in enumerate(rows, start=1):
        values = dict(row)
        values.setdefault("title", f"Song {index}")
        values.setdefault("artist", artist)
        values.setdefault("album", title)
        path = write_track(library / folder / f"{index:02d} {values['title']}.mp3", **values)
        plex.track(f"{key}{index:02d}", key, "/music/" + "/".join((*Path(folder).parts, path.name)))
        paths.append(path)
    return paths


COVER_A = cover_image(2, size=1200)
COVER_B = cover_image(3, size=400)
COVER_C = cover_image(4)
COVER_D = cover_image(5)
COVER_E = cover_image(6)


def _audit_library(tmp_path: Path) -> FakePlex:
    library = tmp_path / "Music"
    plex = FakePlex()
    _add_album(
        plex,
        library,
        "100",
        "Main Library/Okay/Fine",
        [{}],
        title="Fine",
        artist="Okay",
        poster=cover_image(1),
    )
    _add_album(
        plex,
        library,
        "200",
        "Main Library/Metallica/Ride the Lightning",
        [{"cover": COVER_A}, {"cover": COVER_A}, {}],
        title="Ride the Lightning",
        artist="Metallica",
    )
    _add_album(
        plex,
        library,
        "21",
        "Main Library/Al Di Meola/Elegant Gypsy",
        [{"cover": COVER_B}, {"cover": COVER_B}],
        title="Elegant Gypsy",
        artist="Al Di Meola",
        poster=None,
    )
    _add_album(
        plex,
        library,
        "220",
        "Main Library/Mixed/Mixed Covers",
        [{"cover": COVER_C}, {"cover": COVER_C}, {"cover": COVER_D}, {"cover": COVER_E}],
        title="Mixed Covers",
        artist="Mixed",
    )
    _add_album(
        plex,
        library,
        "230",
        "Main Library/Frank Marino/Juggernaut",
        [{}, {}],
        title="Juggernaut",
        artist="Frank Marino",
    )
    _add_album(
        plex,
        library,
        "240",
        "Main Library/Metallica/Kill 'Em All",
        [{"title": "Satanic Rites", "artist": "Sodomia", "album": "Satanic Rites"}],
        title="Satanic Rites",
        artist="Sodomia",
    )
    plex.album("250", "Elsewhere", "Nobody")
    plex.track("25001", "250", "/other/share/x.mp3")
    plex.album("260", "Flaky", "Server")
    plex.errors[str(plex.albums["260"]["thumb"])] = "Plex returned HTTP 500 for the request."
    return plex


# -- the audit ---------------------------------------------------------------------------------


def test_audit_page_states_classes_and_next_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _audit_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    result = operations.audit(limit=500)

    assert [item["rating_key"] for item in result["items"]] == [
        "21",
        "100",
        "200",
        "220",
        "230",
        "240",
        "250",
        "260",
    ]
    by_key = {item["rating_key"]: item for item in result["items"]}
    assert (by_key["100"]["state"], by_key["100"]["class"]) == ("ok", None)
    assert (by_key["200"]["state"], by_key["200"]["class"]) == ("missing", "repairable")
    assert by_key["200"]["cover"]["votes"] == 2 and by_key["200"]["covered_track_count"] == 2
    assert (by_key["21"]["state"], by_key["21"]["class"]) == ("none", "repairable")
    assert by_key["220"]["class"] == "covers_disagree"
    assert by_key["230"]["class"] == "no_embedded_cover"
    assert by_key["240"]["class"] == "misidentified"
    assert by_key["240"]["reasons"][0]["folder_artist"] == "Metallica"
    assert by_key["250"]["class"] == "not_local"
    assert (by_key["260"]["state"], by_key["260"]["class"]) == ("unreadable", None)
    assert by_key["200"]["next_step"] == {
        "operation": "plex.posters.repair.preview",
        "arguments": {"rating_keys": ["200"]},
    }
    assert by_key["240"]["next_step"]["operation"] == "library.deep_research"
    assert by_key["240"]["next_step"]["arguments"]["paths"] == by_key["240"]["paths"]
    assert result["counts"]["states"] == {"ok": 1, "missing": 5, "none": 1, "unreadable": 1}
    assert result["counts"]["classes"]["repairable"] == 2
    steps = {step["operation"]: step["arguments"] for step in result["next_steps"]}
    assert steps["plex.posters.repair.preview"] == {"rating_keys": ["21", "200"]}
    assert len(steps["library.deep_research"]["paths"]) == 4 + 2 + 1
    assert steps["plex.posters.audit"] == {"rating_keys": ["260"]}
    assert result["next_offset"] is None and result["read_only"] is True
    assert result["media_changed"] is False and not plex.uploads


def test_audit_pages_by_rating_key_and_filters_statuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _audit_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    first = operations.audit(limit=3)
    assert [item["rating_key"] for item in first["items"]] == ["21", "100", "200"]
    assert first["next_offset"] == 3 and first["album_count"] == 8
    second = operations.audit(offset=first["next_offset"], limit=3, statuses=["covers_disagree"])
    assert [item["rating_key"] for item in second["items"]] == ["220"]
    assert second["counts"]["audited"] == 3 and second["next_offset"] == 6
    named = operations.audit(rating_keys=["240", "999"], classify=False)
    assert [item["class"] for item in named["items"]] == [None]
    assert named["not_found_rating_keys"] == ["999"]
    with pytest.raises(ValueError, match="statuses"):
        operations.audit(statuses=["broken"])
    with pytest.raises(ValueError, match="limit"):
        operations.audit(limit=0)


def test_audit_report_streams_every_album(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plex = _audit_library(tmp_path)
    service, operations = _service(tmp_path, monkeypatch, plex)
    result = operations.audit(report=True, statuses=["ok"])
    path = Path(result["report"]["path"])
    assert path.parent == service.paths.data_dir / "reports"
    assert path.name.startswith("plex-posters-") and path.suffix == ".jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["kind"] for line in lines] == ["header"] + ["album"] * 8 + ["summary"]
    assert [line["rating_key"] for line in lines[1:-1]] == [
        "21",
        "100",
        "200",
        "220",
        "230",
        "240",
        "250",
        "260",
    ]
    assert lines[-1]["counts"]["states"]["missing"] == 5
    assert "items" not in result
    assert [item["rating_key"] for item in result["broken"]] == [
        "21",
        "200",
        "220",
        "230",
        "240",
        "250",
    ]
    assert result["broken_count"] == 6 and result["mode"] == "report"


def test_audit_workers_are_bounded_and_the_output_deterministic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outputs = []
    for seed in (1, 2):
        plex = FakePlex()
        for number in range(1, 25):
            key = str(number * 7)
            plex.album(key, f"Album {25 - number:02d}", "Act", poster=cover_image(number))
        rng = random.Random(seed)
        for album in plex.albums.values():
            plex.delays[str(album["thumb"])] = rng.choice((0.0, 0.002, 0.01, 0.02))
        _, operations = _service(
            tmp_path / str(seed), monkeypatch, plex, plex_poster_audit_workers=3
        )
        result = operations.audit()
        assert 1 < plex.peak <= 3
        keys = [item["rating_key"] for item in result["items"]]
        assert keys == sorted(keys, key=int)
        for item in result["items"]:
            item.pop("thumb")
        outputs.append(result["items"])
    assert outputs[0] == outputs[1]


def test_audit_is_cancellable_and_resumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plex = FakePlex()
    for number in range(1, 13):
        plex.album(str(number), f"Album {number}", "Act", poster=cover_image(number))
    _, operations = _service(tmp_path, monkeypatch, plex, plex_poster_audit_workers=1)
    calls = {"count": 0}

    def cancelled() -> bool:
        calls["count"] += 1
        return calls["count"] > 4

    result = operations.audit(is_cancelled=cancelled)
    assert result["cancelled"] is True
    assert 0 < result["audited"] < 12 and result["next_offset"] == result["audited"]
    rest = operations.audit(offset=result["next_offset"])
    assert result["audited"] + rest["audited"] == 12 and rest["next_offset"] is None


# -- the misidentified audit -------------------------------------------------------------------


def _misidentified_library(tmp_path: Path) -> FakePlex:
    library = tmp_path / "Music"
    plex = FakePlex()
    _add_album(
        plex,
        library,
        "301",
        "Main Library/Frank Marino/[Unknown Album]",
        [{"title": "Intro", "artist": "Bokomaru", "album": "[Unknown Album]"}],
        title="[Unknown Album]",
        artist="Bokomaru",
    )
    _add_album(
        plex,
        library,
        "302",
        "Main Library/Eminem/The Slim Shady LP",
        [{"title": "title", "artist": "Canibus & Eminem", "album_artist": "Eminem"}],
        title="The Slim Shady LP",
        artist="Eminem",
    )
    _add_album(
        plex,
        library,
        "303",
        "Main Library/Metallica/Kill 'Em All",
        [{"title": "Satanic Rites", "artist": "Sodomia"}],
        title="Satanic Rites",
        artist="Sodomia",
    )
    _add_album(
        plex,
        library,
        "304",
        "Main Library/Al Di Meola/Casino",
        [{"title": "Bonanza", "artist": "Al Caiola"}],
        title="Golden Guitar",
        artist="Al Caiola",
    )
    _add_album(
        plex,
        library,
        "305",
        "Main Library/Billboard/Billboard 1961",
        [{"title": "Mystica", "artist": "Some Act", "album_artist": "Various Artists"}],
        title="Mystica Mysteria",
        artist="Various Artists",
    )
    for number in range(1, 8):
        key = str(310 + number)
        plex.album(key, "Dirty Work 13", f"Rapper {number}")
        path = write_track(
            library / "Unfiled" / "Dirty Work 13" / f"{number:02d}.mp3",
            title=f"Track {number:02d}",
            artist=f"Rapper {number}",
            album="Dirty Work 13",
        )
        plex.track(f"{key}01", key, f"/music/Unfiled/Dirty Work 13/{path.name}")
    _add_album(
        plex,
        library,
        "330",
        "Main Library/Al Di Meola/Elegant Gypsy",
        [{"title": "Flight Over Rio"}],
        title="Elegant Gypsy",
        artist="Al Di Meola",
    )
    _add_album(
        plex,
        library,
        "340",
        "Main Library/Okay/Fine",
        [{"cover": COVER_B}],
        title="Fine",
        artist="Okay",
    )
    return plex


def test_misidentified_audit_lists_the_production_examples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _misidentified_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    result = operations.misidentified_audit()

    flagged = {item["rating_key"]: item for item in result["misidentified"]}
    assert sorted(flagged, key=int) == [
        "301",
        "302",
        "303",
        "304",
        "305",
        "311",
        "312",
        "313",
        "314",
        "315",
        "316",
        "317",
    ]
    reasons = {key: {r["reason"]: r for r in item["reasons"]} for key, item in flagged.items()}
    assert set(reasons["301"]) == {"placeholder_tags", "folder_artist_disagrees"}
    assert reasons["301"]["folder_artist_disagrees"]["folder_artist"] == "Frank Marino"
    assert set(reasons["302"]) == {"placeholder_tags"}
    assert reasons["303"]["folder_artist_disagrees"]["folder_artist"] == "Metallica"
    assert reasons["304"]["folder_artist_disagrees"]["tag_artists"] == ["Al Caiola"]
    assert reasons["305"]["folder_album_disagrees"]["folder_album"] == "Billboard 1961"
    assert reasons["311"]["placeholder_tags"]["fields"][0]["value"] == "Track 01"
    files = flagged["301"]["files"]
    assert files[0]["artist"] == "Bokomaru" and files[0]["album"] == "[Unknown Album]"
    assert set(files[0]) == {"path", "title", "artist", "album", "album_artist"}
    assert flagged["301"]["folders"] == [
        str(tmp_path / "Music" / "Main Library" / "Frank Marino" / "[Unknown Album]")
    ]
    assert flagged["303"]["next_step"] == {
        "operation": "library.deep_research",
        "arguments": {"paths": flagged["303"]["paths"]},
    }
    assert [item["rating_key"] for item in result["no_embedded_cover"]] == ["330"]
    assert result["misidentified_count"] == 12 and result["no_embedded_cover_count"] == 1
    (step,) = result["next_steps"]
    assert step["operation"] == "library.deep_research" and len(step["arguments"]["paths"]) == 13
    assert result["read_only"] is True and not plex.uploads


def test_misidentified_check_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plex = _misidentified_library(tmp_path)
    _, operations = _service(
        tmp_path, monkeypatch, plex, plex_poster_misidentified_check="placeholders_only"
    )
    result = operations.misidentified_audit(rating_keys=["301", "303", "304", "330"])
    assert [item["rating_key"] for item in result["misidentified"]] == ["301"]
    assert [item["rating_key"] for item in result["no_embedded_cover"]] == ["303", "304", "330"]
    plex_off = _misidentified_library(tmp_path / "off")
    _, operations = _service(
        tmp_path / "off", monkeypatch, plex_off, plex_poster_misidentified_check="off"
    )
    audit = operations.audit(rating_keys=["301", "302"])
    assert [item["class"] for item in audit["items"]] == ["no_embedded_cover"] * 2


def test_misidentified_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plex = _misidentified_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    result = operations.misidentified_audit(report=True)
    lines = Path(result["report"]["path"]).read_text(encoding="utf-8").splitlines()
    albums = [json.loads(line) for line in lines if json.loads(line)["kind"] == "album"]
    assert len(albums) == 13 and result["report"]["albums_written"] == 13
    assert Path(result["report"]["path"]).name.startswith("plex-posters-misidentified-")


# -- the repair --------------------------------------------------------------------------------


def _repair_library(tmp_path: Path) -> tuple[FakePlex, dict[str, list[Path]]]:
    library = tmp_path / "Music"
    plex = FakePlex()
    files: dict[str, list[Path]] = {}
    files["200"] = _add_album(
        plex,
        library,
        "200",
        "Main Library/The Sign/The Sign",
        [{"cover": COVER_A}, {"cover": COVER_A}],
        title="The Sign",
        artist="Ace of Base",
    )
    plex.effects["200"] = ["rekey_small:333023"]
    files["300"] = _add_album(
        plex,
        library,
        "300",
        "Main Library/Act/Second Try",
        [{"cover": COVER_B}, {"cover": COVER_B}, {"cover": COVER_C}],
        title="Second Try",
        artist="Act",
    )
    plex.effects["300"] = ["404", "apply"]
    files["400"] = _add_album(
        plex,
        library,
        "400",
        "Main Library/Act/Never",
        [{"cover": COVER_D}],
        title="Never",
        artist="Act",
    )
    plex.effects["400"] = ["404", "ignore"]
    files["410"] = _add_album(
        plex,
        library,
        "410",
        "Main Library/Act/Lost",
        [{"cover": COVER_E}],
        title="Lost",
        artist="Act",
    )
    plex.effects["410"] = ["forget_former"]
    files["420"] = _add_album(
        plex,
        library,
        "420",
        "Main Library/Act/Bare",
        [{"cover": cover_image(8)}],
        title="Bare",
        artist="Act",
        poster=None,
    )
    files["500"] = _add_album(
        plex,
        library,
        "500",
        "Main Library/Act/Huge",
        [{"cover": big_png(9), "mime": "image/png"}],
        title="Huge",
        artist="Act",
    )
    files["600"] = _add_album(
        plex,
        library,
        "600",
        "Main Library/Act/Fine",
        [{"cover": COVER_C}],
        title="Fine",
        artist="Act",
        poster=COVER_C,
    )
    files["610"] = _add_album(
        plex, library, "610", "Main Library/Act/Bald", [{}], title="Bald", artist="Act"
    )
    return plex, files


def test_repair_preview_lists_the_chosen_covers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, files = _repair_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    preview = operations.repair_preview(["600", "610", "200", "300", "500", "777"])
    albums = {entry["rating_key"]: entry for entry in preview["albums"]}
    assert [entry["rating_key"] for entry in preview["albums"]] == [
        "200",
        "300",
        "500",
        "600",
        "610",
        "777",
    ]
    cover = albums["300"]["cover"]
    assert cover["source_path"] in {str(path) for path in files["300"][:2]}
    assert cover["sha256"] == hashlib.sha256(COVER_B).hexdigest()
    assert (cover["bytes"], cover["width"], cover["height"]) == (len(COVER_B), 400, 400)
    assert (cover["votes"], cover["covered_tracks"]) == (2, 3)
    assert albums["300"]["upload"]["reencode"] is False
    assert albums["500"]["upload"] == {
        "reencode": True,
        "reason": "over_10_mb",
        "limit_bytes": 10_000_000,
        "max_pixels": 3000,
        "jpeg_quality": 90,
    }
    assert albums["600"]["status"] == "poster_ok" and albums["600"]["action"] == "none"
    assert albums["610"]["status"] == "no_embedded_cover"
    assert albums["777"]["status"] == "not_found"
    assert {
        "operation": "plex.posters.misidentified.audit",
        "arguments": {"rating_keys": ["610"]},
    } in (preview["next_steps"])
    assert preview["upload_count"] == 3 and preview["executable"] is True
    assert len(preview["confirmation_id"]) == 64 and not plex.uploads
    assert preview["execute"]["arguments"]["confirmation_id"] == preview["confirmation_id"]


def test_repair_majority_strict_and_plurality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _audit_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    strict = operations.repair_preview(["220"])
    assert strict["albums"][0]["status"] == "covers_disagree" and not strict["executable"]
    assert strict["next_steps"][0]["operation"] == "library.deep_research"
    _, operations = _service(
        tmp_path / "p",
        monkeypatch,
        plex,
        library=tmp_path / "Music",
        plex_poster_repair_cover_choice="plurality",
    )
    plurality = operations.repair_preview(["220"])
    entry = plurality["albums"][0]
    assert entry["status"] == "upload_embedded_cover"
    assert entry["cover"]["sha256"] == hashlib.sha256(COVER_C).hexdigest()
    assert (entry["cover"]["votes"], entry["cover"]["covered_tracks"]) == (2, 4)


def test_repair_confirmation_mismatch_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, files = _repair_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    preview = operations.repair_preview(["300"])
    with pytest.raises(ValueError, match="confirmation does not match"):
        operations.repair_execute(["300"], confirmation_id="0" * 64)
    with files["300"][2].open("ab") as stream:
        stream.write(b"\x00" * 16)
    with pytest.raises(ValueError, match="confirmation does not match"):
        operations.repair_execute(["300"], confirmation_id=preview["confirmation_id"])
    assert not plex.uploads


def test_repair_execute_re_key_retry_and_unapplied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, _files = _repair_library(tmp_path)
    service, operations = _service(tmp_path, monkeypatch, plex)
    old_thumb = str(plex.albums["300"]["thumb"])
    service._plex_artwork_fingerprint_cache[old_thumb] = (
        service_module._PlexArtworkFingerprintCacheEntry(time.time() + 600, "0" * 16)
    )
    keys = ["200", "300", "400"]
    preview = operations.repair_preview(keys)
    result = operations.repair_execute(keys, confirmation_id=preview["confirmation_id"])
    outcomes = {item["rating_key"]: item for item in result["results"]}

    rekeyed = outcomes["200"]
    assert (rekeyed["state"], rekeyed["outcome"]) == ("REPAIRED", "repaired")
    assert rekeyed["current_rating_key"] == "333023" and rekeyed["re_keyed"] is True
    assert [upload[0] for upload in plex.uploads if upload[0] in {"200", "333023"}] == [
        "200",
        "333023",
    ]
    assert rekeyed["attempts"][0]["smaller"] is True

    retried = outcomes["300"]
    assert retried["state"] == "REPAIRED" and len(retried["attempts"]) == 2
    assert retried["attempts"][0]["poster_state"] == "missing"
    assert old_thumb not in service._plex_artwork_fingerprint_cache

    never = outcomes["400"]
    assert (never["state"], never["outcome"]) == ("UNVERIFIED", "poster_not_applied")
    assert never["seen"]["poster_state"] == "missing" and "poster missing" in never["message"]
    assert result["counts"] == {"REPAIRED": 2, "UNVERIFIED": 1}
    assert result["recheck"] == {
        "operation": "plex.posters.audit",
        "arguments": {"rating_keys": ["400"]},
    }
    assert result["undo"]["arguments"] == {"run_id": result["run_id"]}
    assert result["media_changed"] is False

    journal = operations.repair_journal(run_id=result["run_id"])
    states = {entry["scope"]: entry for entry in journal["entries"]}
    assert {scope: entry["state"] for scope, entry in states.items()} == {
        "200": "REPAIRED",
        "300": "REPAIRED",
        "400": "UNVERIFIED",
    }
    started = states["300"]["started"]
    assert started["selected_poster"] == "upload://posters/former-300"
    assert started["poster_reference"] == old_thumb and started["cover"]["votes"] == 2
    assert states["200"]["outcome"]["current_rating_key"] == "333023"


def test_repair_refused_twice_fails_and_one_failure_does_not_stop_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, _files = _repair_library(tmp_path)
    plex.effects["300"] = ["refuse", "refuse"]
    _, operations = _service(tmp_path, monkeypatch, plex)
    original = PlexPosterOperations._verify
    calls = {"count": 0}

    def explode_once(self: PlexPosterOperations, *args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("synthetic verification failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PlexPosterOperations, "_verify", explode_once)
    keys = ["300", "410", "420"]
    preview = operations.repair_preview(keys)
    result = operations.repair_execute(keys, confirmation_id=preview["confirmation_id"])
    outcomes = {item["rating_key"]: item for item in result["results"]}
    assert (outcomes["300"]["state"], outcomes["300"]["outcome"]) == ("FAILED", "upload_refused")
    assert [attempt["uploaded"] for attempt in outcomes["300"]["attempts"]] == [False, False]
    assert "HTTP 500" in outcomes["300"]["message"]
    assert (outcomes["410"]["state"], outcomes["410"]["outcome"]) == ("FAILED", "unexpected_error")
    assert outcomes["420"]["state"] == "REPAIRED"
    journal = operations.repair_journal(run_id=result["run_id"])
    assert sorted(entry["state"] for entry in journal["entries"]) == [
        "FAILED",
        "FAILED",
        "REPAIRED",
    ]
    undo = operations.repair_undo(run_id=result["run_id"])
    assert [item["reason"] for item in undo["results"] if item["state"] == "FAILED"] == [
        "not_undoable",
        "not_undoable",
    ]


def test_repair_reencodes_a_cover_over_10_mb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, files = _repair_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    (path,) = files["500"]
    before_file = sha256_file(path)
    cover_before = read_media_embedded_front_cover(path)
    assert cover_before is not None and len(cover_before.data) > 10_000_000
    preview = operations.repair_preview(["500"])
    result = operations.repair_execute(["500"], confirmation_id=preview["confirmation_id"])
    (outcome,) = result["results"]
    assert outcome["state"] == "REPAIRED"
    assert outcome["upload"]["reencoded"] is True and outcome["upload"]["mime_type"] == "image/jpeg"
    ((key, data, mime),) = plex.uploads
    assert (key, mime) == ("500", "image/jpeg") and len(data) <= 10_000_000
    with Image.open(BytesIO(data)) as image:
        assert image.format == "JPEG" and max(image.size) <= 3000
    cover_after = read_media_embedded_front_cover(path)
    assert cover_after is not None and cover_after.data == cover_before.data
    assert sha256_file(path) == before_file


def test_repair_undo_selects_the_former_poster_or_says_it_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex, _files = _repair_library(tmp_path)
    _, operations = _service(tmp_path, monkeypatch, plex)
    keys = ["300", "410", "420"]
    preview = operations.repair_preview(keys)
    result = operations.repair_execute(keys, confirmation_id=preview["confirmation_id"])
    assert result["counts"] == {"REPAIRED": 3}
    repair_ids = {item["rating_key"]: item["repair_id"] for item in result["results"]}

    undone = operations.repair_undo(run_id=result["run_id"])
    by_key = {item["rating_key"]: item for item in undone["results"]}
    assert by_key["300"]["state"] == "UNDONE" and by_key["300"]["undone"] is True
    assert plex.selections == [("300", "upload://posters/former-300")]
    assert by_key["410"]["state"] == "UNDO_FAILED"
    assert by_key["410"]["reason"] == "former_poster_gone"
    assert "the uploaded cover stays" in by_key["410"]["message"]
    assert by_key["420"]["reason"] == "no_former_poster"
    assert undone["counts"] == {"UNDONE": 1, "UNDO_FAILED": 2}

    again = operations.repair_undo(repair_ids=[repair_ids["300"], repair_ids["410"]])
    states = {item["rating_key"]: (item["state"], item.get("reason")) for item in again["results"]}
    assert states == {
        "300": ("UNDONE", "not_undoable"),
        "410": ("UNDO_FAILED", "former_poster_gone"),
    }
    with pytest.raises(ValueError, match="repair_ids or a run_id"):
        operations.repair_undo()
    with pytest.raises(ValueError, match="has no record of this change"):
        operations.repair_undo(run_id="f" * 32)
