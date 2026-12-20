"""v0.7.35: a Plex poster or local cover is offered only when it is the target album's.

Example: Full Auto changed Perry Como "O Holy Night" from "The Time-Life Treasury of
Christmas" to "Season's Greetings From Perry Como" and Darlene Love "Christmas (Baby Please Come
Home)" to "A Christmas Gift for You From Philles Records". No safe cover was found, so both files
kept the compilation's embedded cover. Plex then filed each file under its new album and took the
embedded cover as that album's poster: discovery offered only that "current Plex artwork", whose
Plex album now had the candidate's title, and an exact-scope embed put the compilation's cover
back. Another file (the other Perry Como "O Holy Night") is the counter-case: a sibling file of
the target album carried the right cover, and that local cover must stay on offer.

Images and Plex answers are synthetic; no provider or Plex server is contacted.
"""

from __future__ import annotations

import random
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TPE2
from PIL import Image

from beatneat.application.artwork_service import (
    ArtworkDiscovery,
    ArtworkDiscoveryService,
    recommended_artwork_candidate,
)
from beatneat.application.plex_artwork import PlexArtworkGateway
from beatneat.application.plex_integration import PlexTrack
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease
from beatneat.providers.local_artwork import LocalArtworkGateway, LocalArtworkImageClient

_SEASONS_GREETINGS = "Season's Greetings From Perry Como"
_TIME_LIFE = "The Time-Life Treasury of Christmas"
_POSTER_PATH = "/library/metadata/266777/thumb/1790890752"


def _cover(seed: int, *, size: int = 64, image_format: str = "PNG") -> bytes:
    """A structured synthetic cover; another seed is another design."""

    rng = random.Random(seed)
    small = Image.new("RGB", (9, 8))
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(72)])
    image = small.resize((size, size), Image.Resampling.NEAREST)
    buffer = BytesIO()
    if image_format == "JPEG":
        image.save(buffer, format="JPEG", quality=85)
    else:
        image.save(buffer, format=image_format)
    return buffer.getvalue()


_COMPILATION_COVER = _cover(1)
_ALBUM_COVER = _cover(2)


def _mp3(path: Path, *, album: str, cover: bytes | None, title: str = "O Holy Night") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["Perry Como"]))
    tags.add(TPE2(encoding=3, text=["Perry Como"]))
    tags.add(TALB(encoding=3, text=[album]))
    if cover is not None:
        mime = "image/jpeg" if cover.startswith(b"\xff\xd8\xff") else "image/png"
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Front", data=cover))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(b"\xff\xfb\x90\x64" + b"MP3-CLEANER-SYNTHETIC-AUDIO-PAYLOAD" * 64)
    return path


def _track(
    *,
    album: str | None = _SEASONS_GREETINGS,
    album_artist: str | None = "Perry Como",
    artist: str | None = None,
) -> PlexTrack:
    return PlexTrack(
        rating_key="195121",
        file_path="/music/Perry Como - O Holy Night.mp3",
        title="O Holy Night",
        artist=artist,
        album=album,
        date="1959",
        has_artwork=True,
        artwork_path=_POSTER_PATH,
        parent_rating_key="266777",
        album_artist=album_artist,
    )


class _PlexClient:
    server_url = "http://plex.invalid:32400"

    def __init__(self, track: PlexTrack) -> None:
        self._track = track

    def list_tracks(self, library_key: str, **_kwargs: Any) -> tuple[PlexTrack, ...]:
        return (self._track,)


class _Mapper:
    """Every synthetic source is the Plex track's file."""

    def to_plex(self, path: Path) -> str:
        return "/music/Perry Como - O Holy Night.mp3"


def _plex(track: PlexTrack) -> PlexArtworkGateway:
    return PlexArtworkGateway(_PlexClient(track), _Mapper(), "1")  # type: ignore[arg-type]


class _PlexImages:
    """Answers the Plex poster with ``poster`` bytes."""

    def __init__(self, poster: bytes) -> None:
        self._poster = poster

    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        assert url.startswith("plexart:///")
        with Image.open(BytesIO(self._poster)) as image:
            width, height = image.size
            content_type = f"image/{(image.format or 'png').lower()}"
        return ArtworkImageBytes(
            url=url,
            content_type=content_type,
            data=self._poster,
            width=width,
            height=height,
            final_url=url,
        )


class _Archive:
    def __init__(self, images: tuple[CoverArtImage, ...] = ()) -> None:
        self._images = images

    def release(self, release_id: str) -> CoverArtRelease:
        from datetime import UTC, datetime

        return CoverArtRelease(release_id, self._images, datetime(2026, 10, 1, tzinfo=UTC), False)


def _discover(
    source: Path,
    *,
    contextual: tuple[Any, ...],
    poster: bytes | None = None,
    archive: tuple[CoverArtImage, ...] = (),
    album: str = _SEASONS_GREETINGS,
) -> ArtworkDiscovery:
    clients: dict[str, Any] = {"local": LocalArtworkImageClient()}
    if poster is not None:
        clients["plex"] = _PlexImages(poster)
    if archive:
        clients["coverartarchive"] = _ArchiveImages()
    service = ArtworkDiscoveryService(
        _Archive(archive),
        None,
        contextual_gateways=contextual,
        provider_image_clients=clients,
    )
    return service.discover(
        "a7b1c2d3-0000-4000-8000-000000000001" if archive else None,
        artist="Perry Como",
        album=album,
        title="O Holy Night",
        context_id="candidate-season-greetings",
        source_path=source,
        album_artist="Perry Como",
    )


def _keys(discovery: ArtworkDiscovery) -> list[str]:
    return [candidate.image.provider_key for candidate in discovery.candidates]


# ---- the Plex album must be the candidate's ----------------------------------------------------


def _search(gateway: PlexArtworkGateway, **kwargs: Any) -> tuple[CoverArtImage, ...]:
    values: dict[str, Any] = {
        "source_path": Path("Perry Como - O Holy Night.mp3"),
        "artist": "Perry Como",
        "album": _SEASONS_GREETINGS,
        "title": "O Holy Night",
        "album_artist": "Perry Como",
    }
    values.update(kwargs)
    return gateway.search_context(**values)


@pytest.mark.parametrize(
    "plex_album",
    [
        _SEASONS_GREETINGS,
        "Season\N{RIGHT SINGLE QUOTATION MARK}s Greetings from Perry Como",
        "SEASON'S GREETINGS FROM PERRY COMO (Remastered)",
    ],
)
def test_the_poster_of_a_plex_album_with_the_candidates_title_is_offered(plex_album: str) -> None:
    images = _search(_plex(_track(album=plex_album)))

    assert [image.provider_key for image in images] == ["plex"]
    assert images[0].image_url.startswith("plexart:///")


def test_the_poster_of_the_files_previous_plex_album_is_not_offered() -> None:
    assert _search(_plex(_track(album=_TIME_LIFE))) == ()


def test_a_plex_track_without_an_album_is_not_the_candidates_album() -> None:
    assert _search(_plex(_track(album=None))) == ()


def test_without_a_candidate_album_the_files_plex_album_poster_is_offered_as_before() -> None:
    images = _search(_plex(_track(album=_TIME_LIFE)), album=None)

    assert [image.provider_key for image in images] == ["plex"]


def test_a_plex_album_of_another_act_with_the_candidates_title_is_not_offered() -> None:
    gateway = _plex(_track(album="Christmas", album_artist="Bing Crosby"))

    assert _search(gateway, album="Christmas") == ()


@pytest.mark.parametrize(
    ("plex_album_artist", "candidate_album_artist"),
    [
        ("Perry Como", "Perry Como"),
        ("Perry Como with The Ray Charles Singers", "Perry Como"),
        ("Various Artists", "Perry Como"),
        # A soundtrack's album artist is the candidate's album artist, not its artist.
        ("Mitchell Ayres and His Orchestra", "Mitchell Ayres and His Orchestra"),
        # Without the candidate's album artist the artist alone is compared.
        ("Perry Como", None),
    ],
)
def test_the_act_or_no_act_keeps_the_poster(
    plex_album_artist: str, candidate_album_artist: str | None
) -> None:
    gateway = _plex(_track(album_artist=plex_album_artist))

    images = _search(gateway, album_artist=candidate_album_artist)

    assert [image.provider_key for image in images] == ["plex"]


# ---- the file's own cover is no candidate --------------------------------------------------------


def test_perry_como_the_plex_poster_that_is_the_files_own_cover_is_not_offered(
    tmp_path: Path,
) -> None:
    """Plex took the compilation's cover still embedded in the file as the new album's poster."""

    source = _mp3(
        tmp_path / "Unknown Album" / "Perry Como - O Holy Night.mp3",
        album=_SEASONS_GREETINGS,
        cover=_COMPILATION_COVER,
    )

    discovery = _discover(source, contextual=(_plex(_track()),), poster=_COMPILATION_COVER)

    assert discovery.candidates == ()
    assert recommended_artwork_candidate(discovery.candidates) is None
    omitted = [item for item in discovery.source_outcomes if item.source.endswith("own cover")]
    assert [(item.source, item.state) for item in omitted] == [("Plex own cover", "no_match")]
    assert "file's own embedded cover" in omitted[0].summary


def test_the_same_cover_resized_and_re_encoded_by_plex_is_the_files_own(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "a" / "track.mp3", album=_SEASONS_GREETINGS, cover=_cover(7))
    poster = _cover(7, size=500, image_format="JPEG")

    discovery = _discover(source, contextual=(_plex(_track()),), poster=poster)

    assert discovery.candidates == ()


def test_a_plex_poster_of_another_image_is_still_offered(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "a" / "track.mp3", album=_SEASONS_GREETINGS, cover=_COMPILATION_COVER)

    discovery = _discover(source, contextual=(_plex(_track()),), poster=_ALBUM_COVER)

    assert _keys(discovery) == ["plex"]
    assert not any(item.source.endswith("own cover") for item in discovery.source_outcomes)


def test_without_an_embedded_cover_the_plex_poster_is_offered(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "a" / "track.mp3", album=_SEASONS_GREETINGS, cover=None)

    discovery = _discover(source, contextual=(_plex(_track()),), poster=_COMPILATION_COVER)

    assert _keys(discovery) == ["plex"]


def test_group_10_a_sibling_of_the_target_album_with_the_right_cover_is_offered(
    tmp_path: Path,
) -> None:
    """#712: the sibling of "Season's Greetings From Perry Como" carried that album's cover."""

    folder = tmp_path / "Perry Como" / "TimeLife Treasury Of Christmas"
    source = _mp3(
        folder / "Perry Como - O Holy Night.mp3",
        album=_SEASONS_GREETINGS,
        cover=_COMPILATION_COVER,
    )
    _mp3(
        folder / "Perry Como - Here We Come A-Caroling.mp3",
        album=_SEASONS_GREETINGS,
        cover=_ALBUM_COVER,
        title="Here We Come A-Caroling / We Wish You a Merry Christmas",
    )

    discovery = _discover(source, contextual=(LocalArtworkGateway(),))

    assert _keys(discovery) == ["local"]
    assert discovery.candidates[0].image.types == ("Front", "Sibling track")
    assert discovery.candidates[0].thumbnail is not None
    assert discovery.candidates[0].thumbnail.data == _ALBUM_COVER


def test_a_sibling_retagged_with_the_file_still_carrying_the_same_old_cover_is_not_offered(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "Christmas"
    source = _mp3(folder / "a.mp3", album=_SEASONS_GREETINGS, cover=_COMPILATION_COVER)
    _mp3(folder / "b.mp3", album=_SEASONS_GREETINGS, cover=_COMPILATION_COVER, title="Silent Night")
    _mp3(folder / "c.mp3", album=_TIME_LIFE, cover=_ALBUM_COVER, title="Ave Maria")

    discovery = _discover(source, contextual=(LocalArtworkGateway(),))

    assert discovery.candidates == ()
    assert [item.source for item in discovery.source_outcomes if "own cover" in item.source] == [
        "Local sibling track own cover"
    ]


class _ArchiveImages:
    def fetch(self, url: str, *, maximum_bytes: int) -> ArtworkImageBytes:
        return ArtworkImageBytes(
            url=url,
            content_type="image/png",
            data=_COMPILATION_COVER,
            width=64,
            height=64,
            final_url=url,
        )


def test_a_catalog_cover_equal_to_the_files_own_is_still_offered(tmp_path: Path) -> None:
    """Only the library's own views (folder, siblings, Plex) echo the file's cover."""

    source = _mp3(tmp_path / "a" / "track.mp3", album=_SEASONS_GREETINGS, cover=_COMPILATION_COVER)
    archive_image = CoverArtImage(
        image_id=41,
        image_url="https://coverartarchive.org/release/a7b1c2d3-0000-4000-8000-000000000001/41.jpg",
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
    )

    discovery = _discover(source, contextual=(), archive=(archive_image,))

    assert _keys(discovery) == ["coverartarchive"]


def test_an_unreadable_source_cover_omits_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.application.artwork_service as module

    source = _mp3(tmp_path / "a" / "track.mp3", album=_SEASONS_GREETINGS, cover=_COMPILATION_COVER)

    def unreadable(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("share unavailable")

    monkeypatch.setattr(module, "read_media_embedded_front_cover", unreadable)

    discovery = _discover(source, contextual=(_plex(_track()),), poster=_COMPILATION_COVER)

    assert _keys(discovery) == ["plex"]
