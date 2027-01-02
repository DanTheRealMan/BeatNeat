"""What the album comparison reads from each format, on files that this test makes."""

from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.apev2 import APEv2
from mutagen.asf import ASF
from mutagen.id3 import ID3, TALB, TCMP, TIT2, TPE1, TPE2, TPOS, TRCK, TSO2, TSOA, TXXX
from mutagen.mp4 import MP4
from mutagen.wave import WAVE

from beatneat.audio.album_tags import AlbumTags, read_album_tags
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.synthetic_media import (
    matroska_tag,
    mpeg_frames,
    write_ape,
    write_flac,
    write_m4a,
    write_matroska,
    write_ogg_opus,
    write_ogg_vorbis,
    write_wav,
    write_wma,
)

_ID = "bbcaadd8-d5c0-416f-aad4-006257dc723d"


def _id3(tags: Any) -> None:
    for frame in (
        TIT2(encoding=3, text=["First"]),
        TALB(encoding=3, text=["Glass  Park "]),
        TPE1(encoding=3, text=["Ann", "Ben"]),
        TPE2(encoding=3, text=["Cloud Loom", "Quiet Hills"]),
        TRCK(encoding=3, text=["3/10"]),
        TPOS(encoding=3, text=["2/2"]),
        TCMP(encoding=3, text=["1"]),
        TSOA(encoding=3, text=["Park"]),
        TSO2(encoding=3, text=["Loom"]),
        TXXX(encoding=3, desc="MusicBrainz Album Id", text=[_ID]),
        TXXX(encoding=3, desc="ALBUMVERSION", text=["Live"]),
    ):
        tags.add(frame)


def _song(path: Path) -> Path:
    comments = {
        "TITLE": ["First"],
        "ALBUM": ["Glass  Park "],
        "ARTIST": ["Ann", "Ben"],
        "ALBUMARTIST": ["Cloud Loom", "Quiet Hills"],
        "TRACKNUMBER": ["3"],
        "DISCNUMBER": ["2"],
        "COMPILATION": ["1"],
        "ALBUMSORT": ["Park"],
        "ALBUMARTISTSORT": ["Loom"],
        "MUSICBRAINZ_ALBUMID": [_ID],
        "ALBUMVERSION": ["Live"],
    }
    if path.suffix == ".mp3":
        path.write_bytes(mpeg_frames(layer=3))
        tags = ID3()
        _id3(tags)
        tags.save(path)
    elif path.suffix == ".wav":
        write_wav(path)
        wave = cast(Any, WAVE)(path)
        wave.add_tags()
        _id3(wave.tags)
        wave.save()
    elif path.suffix == ".m4a":
        audio = cast(Any, MP4)(write_m4a(path))
        if audio.tags is None:
            audio.add_tags()
        audio.tags.update(
            {
                "\xa9nam": ["First"],
                "\xa9alb": ["Glass  Park "],
                "\xa9ART": ["Ann", "Ben"],
                "aART": ["Cloud Loom", "Quiet Hills"],
                "trkn": [(3, 10)],
                "disk": [(2, 2)],
                "cpil": True,
                "soal": ["Park"],
                "soaa": ["Loom"],
                "----:com.apple.iTunes:MusicBrainz Album Id": [_ID.encode()],
                "----:com.apple.iTunes:ALBUMVERSION": [b"Live"],
            }
        )
        audio.save()
    elif path.suffix == ".wma":
        wma = cast(Any, ASF)(write_wma(path))
        wma.tags["Title"] = ["First"]
        wma.tags["WM/AlbumTitle"] = ["Glass  Park "]
        wma.tags["Author"] = ["Ann", "Ben"]
        wma.tags["WM/AlbumArtist"] = ["Cloud Loom", "Quiet Hills"]
        wma.tags["WM/TrackNumber"] = ["3"]
        wma.tags["WM/PartOfSet"] = ["2"]
        wma.tags["WM/IsCompilation"] = ["1"]
        wma.tags["WM/AlbumSortOrder"] = ["Park"]
        wma.tags["WM/AlbumArtistSortOrder"] = ["Loom"]
        wma.tags["MusicBrainz/Album Id"] = [_ID]
        wma.tags["ALBUMVERSION"] = ["Live"]
        wma.save()
    elif path.suffix == ".ape":
        write_ape(path)
        try:
            ape = cast(Any, APEv2)(path)
        except Exception:
            ape = cast(Any, APEv2)()
        names = {"TITLE": "Title", "ALBUM": "Album", "ARTIST": "Artist", "TRACKNUMBER": "Track"}
        names |= {"ALBUMARTIST": "Album Artist", "DISCNUMBER": "Disc"}
        for name, values in comments.items():
            ape[names.get(name, name)] = values
        ape.save(path)
    elif path.suffix == ".mka":
        write_matroska(
            path,
            tags=[
                matroska_tag(
                    [
                        ("TITLE", "First"),
                        ("ALBUM", "Glass  Park "),
                        ("ARTIST", "Ann"),
                        ("ARTIST", "Ben"),
                        ("ALBUM_ARTIST", "Cloud Loom"),
                        ("ALBUM_ARTIST", "Quiet Hills"),
                        ("PART_NUMBER", "3"),
                        ("DISC", "2"),
                        ("COMPILATION", "1"),
                        ("ALBUMSORT", "Park"),
                        ("ALBUMARTISTSORT", "Loom"),
                        ("MUSICBRAINZ_ALBUMID", _ID),
                        ("ALBUMVERSION", "Live"),
                    ]
                )
            ],
        )
    else:
        {".flac": write_flac, ".ogg": write_ogg_vorbis, ".opus": write_ogg_opus}[path.suffix](
            path, comments=comments
        )
    return path


@pytest.mark.parametrize(
    "suffix", [".mp3", ".wav", ".flac", ".ogg", ".opus", ".m4a", ".wma", ".ape", ".mka"]
)
def test_every_format_gives_the_same_values(tmp_path: Path, suffix: str) -> None:
    path = _song(tmp_path / f"song{suffix}")
    before = path.read_bytes()
    found = read_album_tags(path)
    # The readers of these three trim a text. A space at the end is no difference there.
    trimmed = suffix in {".wma", ".ape", ".mka"}
    assert found == AlbumTags(
        "First",
        "Glass  Park" if trimmed else "Glass  Park ",
        ("Cloud Loom", "Quiet Hills"),
        ("Ann", "Ben"),
        3,
        2,
        _ID,
        "Live",
        True,
        found.others,
    )
    assert dict(found.others) == {
        "format": suffix[1:],
        "album_sort": "Park",
        "album_artist_sort": "Loom",
    }
    assert path.read_bytes() == before


def test_a_song_without_tags_and_a_song_that_cannot_be_read(tmp_path: Path) -> None:
    bare = tmp_path / "bare.mp3"
    bare.write_bytes(mpeg_frames(layer=3))
    assert read_album_tags(bare) == AlbumTags(others=(("format", "mp3"),))
    broken = tmp_path / "broken.flac"
    broken.write_bytes(b"not music")
    with pytest.raises(ID3WriteError):
        read_album_tags(broken)
    with pytest.raises((ID3WriteError, OSError)):
        read_album_tags(tmp_path / "gone.mp3")
