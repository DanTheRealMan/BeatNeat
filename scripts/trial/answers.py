"""Made-up answers of the online sources, from ``demo_music``: MusicBrainz, AcoustID and covers.

In the trial no request leaves the program. The one transport every online source uses
(``providers.http.UrllibTransport.send``) is replaced: MusicBrainz, AcoustID and the Cover Art
Archive answer from the invented catalog, every other source answers "nothing found".
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlsplit

from scripts.trial import demo_music, isolation
from scripts.trial.demo_music import ALBUMS, VARIOUS, VARIOUS_ID, Album

FINGERPRINTS: Final = "fingerprints.json"
# What MusicBrainz "corrected" since the demo library's songs were matched: the MusicBrainz check
# finds these. ``before_corrections`` answers as it was then.
CORRECTED: Final = {
    "The Velvet Anchors/Dry Dock": "Dry Dock Blues",
    "The Velvet Anchors/The Long Pier": "The Longest Pier",
}
_corrected: ContextVar[bool] = ContextVar("beatneat_trial_corrected", default=True)

type Answer = tuple[int, dict[str, str], bytes]


@contextmanager
def before_corrections() -> Iterator[None]:
    """MusicBrainz as it answered when the demo library's songs were matched."""

    token = _corrected.set(False)
    try:
        yield
    finally:
        _corrected.reset(token)


def _credit(name: str) -> list[dict[str, Any]]:
    if name == VARIOUS:
        return [{"name": name, "artist": {"id": VARIOUS_ID, "name": name, "sort-name": name}}]
    known = demo_music.artist(name)
    return [
        {
            "name": name,
            "joinphrase": "",
            "artist": {
                "id": known.id,
                "name": name,
                "sort-name": known.sort_name or name,
                "type": "Person" if known.sort_name and "The " not in name else "Group",
            },
        }
    ]


def _group(album: Album) -> dict[str, Any]:
    return {
        "id": album.group_id,
        "title": album.title,
        "primary-type": album.kind,
        "secondary-types": list(album.more_kinds),
        "first-release-date": album.date,
        "artist-credit": _credit(album.artist),
        "genres": [{"name": album.genre.lower(), "count": 5}],
    }


def _title(album: Album, number: int) -> str:
    title = album.songs[number - 1]
    key = f"{album.song_artist(number)}/{title}"
    return CORRECTED.get(key, title) if _corrected.get() else title


def _release(album: Album, *, songs: bool, only: int | None = None) -> dict[str, Any]:
    document: dict[str, Any] = {
        "id": album.release_id,
        "title": album.title,
        "status": "Official",
        "date": album.date,
        "country": "XW",
        "packaging": None,
        "quality": "normal",
        "barcode": "",
        "disambiguation": "",
        "text-representation": {"language": "eng", "script": "Latn"},
        "artist-credit": _credit(album.artist),
        "release-group": _group(album),
        "label-info": [],
        "cover-art-archive": {"artwork": True, "front": True, "back": False, "count": 1},
        "release-events": [{"date": album.date, "area": {"iso-3166-1-codes": ["XW"]}}],
        "track-count": len(album.songs),
    }
    medium: dict[str, Any] = {
        "position": 1,
        "format": "Digital Media",
        "track-count": len(album.songs),
        "track-offset": 0,
        "title": "",
    }
    if songs or only is not None:
        numbers = [only] if only is not None else range(1, len(album.songs) + 1)
        medium["track-offset"] = (only or 1) - 1
        medium["tracks"] = [
            {
                "id": demo_music.made_up_id("track", f"{album.key}/{number}"),
                "number": str(number),
                "position": number,
                "title": _title(album, number),
                "length": demo_music.SECONDS * 1000,
                "artist-credit": _credit(album.song_artist(number)),
                "recording": _recording(album, number, releases=False),
            }
            for number in numbers
        ]
    document["media"] = [medium]
    return document


def _recording(album: Album, number: int, *, releases: bool, score: int = 100) -> dict[str, Any]:
    recording = album.recording_id(number)
    document: dict[str, Any] = {
        "id": recording,
        "title": _title(album, number),
        "length": demo_music.SECONDS * 1000,
        "disambiguation": "",
        "video": False,
        "artist-credit": _credit(album.song_artist(number)),
        "genres": [{"name": album.genre.lower(), "count": 3}],
        "score": score,
    }
    if releases:
        document["releases"] = [
            _release(known, songs=False, only=place) for known, place in _places(recording)
        ]
    return document


def _places(recording: str) -> list[tuple[Album, int]]:
    """The albums a song is on, the oldest first."""

    found = [
        (album, number)
        for album in ALBUMS
        for number in range(1, len(album.songs) + 1)
        if album.recording_id(number) == recording
    ]
    return sorted(found, key=lambda place: place[0].date)


def _of(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold())) - {"the", "a", "and", "of", "on"}


def _asked(query: str, field: str) -> set[str]:
    found = re.search(rf'\b{field}:(?:"((?:[^"\\]|\\.)*)"|\(([^)]*)\)|(\S+))', query)
    return _words(next((part for part in found.groups() if part), "")) if found else set()


def _matches(asked: set[str], text: str) -> int:
    if not asked:
        return 1
    words = _words(text)
    return 0 if not asked & words else round(100 * len(asked & words) / len(asked | words))


def musicbrainz(path: str, query: dict[str, str]) -> dict[str, Any] | None:
    """One MusicBrainz web service request (the part after ``/ws/2/``); None: not found."""

    kind, _, identifier = path.strip("/").partition("/")
    text = query.get("query", "")
    offset, limit = int(query.get("offset", "0")), int(query.get("limit", "25"))
    songs = [(album, n) for album in ALBUMS for n in range(1, len(album.songs) + 1)]
    if kind == "recording" and identifier:
        places = _places(identifier)
        return _recording(*places[0], releases=True) if places else None
    if kind == "recording":
        title, name = _asked(text, "recording"), _asked(text, "artist")
        seen: dict[str, dict[str, Any]] = {}
        for album, number in songs:
            score = _matches(title, album.songs[number - 1])
            if name:
                score = min(score, _matches(name, album.song_artist(number)))
            recording = album.recording_id(number)
            if score >= 30 and recording not in seen:
                seen[recording] = _recording(album, number, releases=True, score=score)
        found = sorted(seen.values(), key=lambda item: -item["score"])
        return _page("recordings", found, offset, limit)
    if kind == "release" and identifier:
        album = next((a for a in ALBUMS if a.release_id == identifier), None)
        return _release(album, songs=True) if album else None
    if kind == "release":
        albums = _browse(query) if not text else _search(text, "release")
        with_songs = "recordings" in query.get("inc", "")
        return _page("releases", [_release(a, songs=with_songs) for a in albums], offset, limit)
    if kind == "release-group" and identifier:
        album = next((a for a in ALBUMS if a.group_id == identifier), None)
        return _group(album) if album else None
    if kind == "release-group":
        albums = _browse(query) if not text else _search(text, "releasegroup")
        return _page("release-groups", [_group(a) for a in albums], offset, limit)
    if kind == "artist":
        return _artists(identifier, text, offset, limit)
    return None


def _browse(query: dict[str, str]) -> list[Album]:
    if name := query.get("artist"):
        return [a for a in ALBUMS if demo_music.artist(a.artist).id == name]
    if group := query.get("release-group"):
        return [a for a in ALBUMS if a.group_id == group]
    return [album for album, _number in _places(query.get("recording", ""))]


def _search(text: str, field: str) -> list[Album]:
    title, name = _asked(text, field), _asked(text, "artist")
    scored = [
        (_matches(title, a.title), a)
        for a in ALBUMS
        if _matches(title, a.title) >= 40 and _matches(name, a.artist)
    ]
    return [album for _score, album in sorted(scored, key=lambda item: -item[0])]


def _page(name: str, items: list[Any], offset: int, limit: int) -> dict[str, Any]:
    single = name.removesuffix("s")
    return {
        "created": "2026-01-01T00:00:00.000Z",
        "count": len(items),
        "offset": offset,
        f"{single}-count": len(items),
        f"{single}-offset": offset,
        name: items[offset : offset + limit],
    }


def _artists(identifier: str, text: str, offset: int, limit: int) -> dict[str, Any] | None:
    def document(known: demo_music.Artist, score: int = 100) -> dict[str, Any]:
        return {
            **_credit(known.name)[0]["artist"],
            "disambiguation": "made up for the trial",
            "score": score,
            "country": "XW",
            "area": {"name": "Harbor Town"},
            "life-span": {"begin": "1990", "end": None, "ended": False},
            "genres": [{"name": genre.lower(), "count": 4} for genre in known.genres],
            "relations": [],
            "aliases": [
                {
                    "name": name,
                    "sort-name": name,
                    "locale": locale,
                    "primary": True,
                    "type": "Artist name",
                }
                for name, locale in known.aliases
            ],
        }

    if identifier:
        known = next((a for a in demo_music.ARTISTS if a.id == identifier), None)
        return document(known) if known else None
    asked = _asked(text, "artist") or _asked(text, "alias") or _words(text)
    found = [
        document(known, score)
        for known in demo_music.ARTISTS
        if (
            score := max(
                _matches(asked, name) for name in (known.name, *(a[0] for a in known.aliases))
            )
        )
        >= 50
    ]
    return _page("artists", sorted(found, key=lambda item: -item["score"]), offset, limit)


def _cover(path: str) -> Answer:
    """The Cover Art Archive: a release's or album's picture, or the list with its address."""

    from scripts.trial.demo_library import picture

    parts = path.strip("/").split("/")
    album = next((a for a in ALBUMS if parts[1:] and parts[1] in (a.release_id, a.group_id)), None)
    if album is None:
        return 404, {}, b""
    if len(parts) > 2:
        return 200, {"content-type": "image/jpeg"}, picture(album.title, 1200)
    address = f"https://coverartarchive.org/release/{album.release_id}/1.jpg"
    document = {
        "release": f"https://musicbrainz.org/release/{album.release_id}",
        "images": [
            {
                "id": 1,
                "front": True,
                "back": False,
                "approved": True,
                "types": ["Front"],
                "image": address,
                "thumbnails": {"250": address, "500": address, "1200": address},
            }
        ],
    }
    return 200, {"content-type": "application/json"}, json.dumps(document).encode()


# Shops that sell nothing of these artists.
_EMPTY: Final[dict[str, dict[str, Any]]] = {
    "itunes.apple.com": {"resultCount": 0, "results": []},
    "api.deezer.com": {"data": [], "total": 0},
}


class MadeUpInternet:
    """Everything outside the computer, as the trial knows it."""

    def __init__(self, folder: Path, *, pace: float = 0.0) -> None:
        self._fingerprints = folder / FINGERPRINTS
        self._pace = pace
        self.asked: list[str] = []

    def acoustid(self, body: bytes) -> dict[str, Any]:
        fields = parse_qs(body.decode("ascii"))
        known: dict[str, str] = {}
        if self._fingerprints.is_file():
            known = json.loads(self._fingerprints.read_text(encoding="utf-8"))
        recording = known.get(fields.get("fingerprint", [""])[0])
        if recording is None:
            return {"status": "ok", "results": []}
        result = {
            "id": demo_music.made_up_id("acoustid", recording),
            "score": 0.97,
            "recordings": [{"id": recording}],
        }
        return {"status": "ok", "results": [result]}

    def answer(self, method: str, url: str, body: bytes | None) -> Answer:
        address = urlsplit(url)
        host = (address.hostname or "").casefold()
        self.asked.append(f"{method} {host}")
        time.sleep(self._pace)
        query = {key: values[0] for key, values in parse_qs(address.query).items()}
        document: dict[str, Any] | None = None
        if _of(host, "musicbrainz.org") and "/ws/2/" in address.path:
            document = musicbrainz(unquote(address.path.split("/ws/2/", 1)[1]), query)
        elif _of(host, "acoustid.org") and address.path.endswith("/lookup"):
            document = self.acoustid(body or b"")
        elif _of(host, "coverartarchive.org"):
            return _cover(unquote(address.path))
        elif host in _EMPTY:
            document = _EMPTY[host]
        if document is None:
            return 404, {"content-type": "application/json"}, b'{"error": "Not Found"}'
        return 200, {"content-type": "application/json"}, json.dumps(document).encode()


def no_drives(data: Path) -> None:
    """All trial music lives on one simulated volume. Never list or probe the host's drives."""
    from beatneat.application import moved_folder_finder
    from beatneat.application.volume_reachability import volume_root

    volume = volume_root(data)
    moved_folder_finder.connected_drives = lambda: ()
    moved_folder_finder.volume_answers = lambda root: root == volume


def install(folder: Path, *, pace: float = 0.0) -> MadeUpInternet:
    """Answer every online request of this process here, each after ``pace`` seconds. Nothing waits
    for a real server's pace."""

    from beatneat.providers import http

    # The demo maker and the tool rehearsals also run without the desktop window.
    # Tests using only the made-up web replies have no trial walls or volume.
    if os.environ.get(isolation.ENV_DATA):
        no_drives(isolation.active().data)
    internet = MadeUpInternet(folder, pace=pace)

    send_for_real = http.UrllibTransport.send

    def send(transport: Any, request: Any) -> Any:
        if urlsplit(request.url).hostname in ("127.0.0.1", "localhost", "::1"):
            return send_for_real(transport, request)  # the trial's own servers
        status, headers, body = internet.answer(request.method, request.url, request.body)
        return http.HttpResponse(
            status=status, headers=headers, body=body, final_url=str(request.url)
        )

    http.UrllibTransport.send = send  # type: ignore[method-assign]
    http.RateLimiter.acquire = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    return internet
