"""Make the demo library's files: drawn covers, generated sound and the tags of ``demo_music``.

ffmpeg generates a few seconds of plain tones for every song, a different tune for each. The songs
of the workshop (``workshop.py``) have music of their own (``audio_sounds.py``) and their faults
(``audio_faults.py``). Nothing is downloaded and no real recording or picture is used.
"""

from __future__ import annotations

import io
import math
import random
import shutil
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, cast

from scripts.trial import audio_faults, audio_sounds, demo_music, workshop
from scripts.trial.demo_music import SECONDS, Song

COMMENT: Final = "Copied by an old ripper"
# Credits of the songs an earlier version wrote: more than it kept.
CREDITS: Final = (
    ("engineer", "Tilda Moss"),
    ("producer", "Rowan Pike"),
    ("producer", "Ines Calder"),
    ("mix", "Tilda Moss"),
)
LABELS: Final = ("Gull & Lantern Records", "Low Tide Music")
_CODECS: Final[dict[str, tuple[str, ...]]] = {
    "mp3": ("-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3"),
    "flac": ("-c:a", "flac", "-f", "flac"),
    "m4a": ("-c:a", "aac", "-b:a", "128k", "-f", "ipod"),
    "wav": ("-c:a", "pcm_s16le", "-f", "wav"),
    "aiff": ("-c:a", "pcm_s16be", "-f", "aiff"),
    "ogg": ("-c:a", "libvorbis", "-q:a", "5", "-f", "ogg"),
    "opus": ("-c:a", "libopus", "-b:a", "128k", "-f", "opus"),
    # Workshop songs that need more than the usual.
    "mp3 best": ("-c:a", "libmp3lame", "-q:a", "0", "-f", "mp3"),
    "mp3 plain": ("-c:a", "libmp3lame", "-q:a", "2", "-write_xing", "0", "-f", "mp3"),
    "mp3 poor": ("-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"),
    "m4a fast": ("-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "ipod"),
    "flac 24": ("-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", "-f", "flac"),
    "alac": ("-c:a", "alac", "-f", "ipod"),
}


def _seed(text: str) -> random.Random:
    return random.Random(f"beatneat-trial:{text}")


def tune(sound: str) -> str:
    """One song's sound as an ffmpeg expression: a four-note tune over a bass."""

    chance = _seed(sound)
    scale = [220.0 * 2 ** (step / 12) for step in (0, 2, 4, 7, 9, 12, 14, 16)]
    notes = chance.sample(scale, 4)
    length = chance.choice((0.25, 0.3, 0.4, 0.5))
    position = f"mod(t,{4 * length})"
    melody = f"{notes[3]:.3f}"
    for index in (2, 1, 0):
        melody = f"if(lt({position},{(index + 1) * length}),{notes[index]:.3f},{melody})"
    bass = notes[0] / 2
    fade = f"min(1,min(4*t,4*({SECONDS}-t)))"
    return (
        f"{fade}*(0.22*sin(2*PI*t*({melody}))+0.18*sin(2*PI*{bass:.3f}*t)"
        f"*(0.6+0.4*sin(2*PI*{1 / length:.3f}*t)))"
    )


def make_sound(path: Path, song: Song, codec: str) -> None:
    if song.music is not None:
        drawn = path.with_name(f"{path.name}.source.wav")
        audio_sounds.write_wave(drawn, song.music)
        encode(path, ("-i", str(drawn)), codec)
        drawn.unlink()
    else:
        # The high faint noise is what recordings have: a FLAC of clean tones alone is smaller than
        # an MP3, and looks poorer. It is too high for a fingerprint to hear.
        high = ",".join(["highpass=f=9000"] * 3)
        source = (
            f"aevalsrc='{tune(song.sound)}':s=44100:d={SECONDS},aformat=channel_layouts=stereo[tune];"
            f"anoisesrc=r=44100:d={SECONDS}:a=0.001:seed=1,{high},aformat=channel_layouts=stereo[air];"
            "[tune][air]amix=normalize=0"
        )
        encode(path, ("-f", "lavfi", "-i", source, "-ac", "2"), codec)


def encode(path: Path, source: tuple[str, ...], codec: str) -> None:
    program = shutil.which("ffmpeg")
    if program is None:
        raise RuntimeError("The demo library needs ffmpeg.")
    done = subprocess.run(
        [
            program,
            *("-hide_banner", "-loglevel", "error", "-nostdin", "-y"),
            *source,
            *("-map_metadata", "-1"),
            *_CODECS[codec],
            str(path),
        ],
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg did not make {path.name}: {done.stderr.strip()[-300:]}")


def picture(name: str, size: int = 1000) -> bytes:
    """A drawn cover: circles and bars in colors of its own, with the album's name."""

    from PIL import Image, ImageDraw, ImageFont

    chance = _seed(f"cover {name}")
    hue = chance.random()
    image = Image.new("RGB", (size, size), _color(hue, 0.45, 0.32))
    draw = ImageDraw.Draw(image)
    for index in range(7):
        radius = size * chance.uniform(0.06, 0.3)
        x, y = size * chance.random(), size * chance.random()
        color = _color(hue + 0.08 * index, 0.55, chance.uniform(0.4, 0.9))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    draw.rectangle((0, size * 0.78, size, size), fill=_color(hue + 0.5, 0.5, 0.18))
    font = ImageFont.load_default(size=max(12, size // 14))
    draw.text((size * 0.06, size * 0.83), name, fill=(245, 240, 230), font=font)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


def _color(hue: float, saturation: float, value: float) -> tuple[int, int, int]:
    import colorsys

    return cast(
        "tuple[int, int, int]",
        tuple(round(255 * part) for part in colorsys.hsv_to_rgb(hue % 1, saturation, value)),
    )


def cover_of(song: Song) -> bytes | None:
    if song.cover is None:
        return None
    if song.cover.startswith("small "):
        return picture(song.cover.removeprefix("small "), 180)
    return picture(song.cover)


def musicbrainz_values(song: Song) -> dict[str, tuple[str, ...]]:
    """The made-up MusicBrainz IDs the file carries, as Picard would write them."""

    if not song.ids or song.known is None:
        return {}
    album = demo_music.BY_KEY[song.known[0]]
    if song.note == "release ids":
        # Still the sampler's: the song came from there.
        album = demo_music.BY_KEY[f"{demo_music.VARIOUS}/Harbor Town Sampler"]
    various = album.artist == demo_music.VARIOUS
    recording_album = demo_music.BY_KEY[song.known[0]]
    return {
        "album_id": (album.release_id,),
        "release_group_id": (album.group_id,),
        "album_artist_ids": (
            demo_music.VARIOUS_ID if various else demo_music.artist(album.artist).id,
        ),
        "artist_ids": (demo_music.artist(recording_album.song_artist(song.known[1])).id,),
        "recording_id": (recording_album.recording_id(song.known[1]),),
        "album_type": ("album", "compilation") if various else (album.kind.lower(),),
        "album_status": ("official",),
        "release_country": ("XW",),
    }


def write_tags(path: Path, song: Song, kind: str) -> None:
    from beatneat.audio import release_identity
    from beatneat.domain.release_identity import MusicBrainzTags

    values = musicbrainz_values(song)
    ids = MusicBrainzTags(**cast(Any, values)) if values else None
    cover = cover_of(song)
    if kind == "mp3":
        _write_id3(path, song, cover, ids, release_identity.apply_id3_musicbrainz)
    elif kind in ("aiff", "wav"):
        _write_chunk(path, song, cover, kind)
    elif kind in ("ogg", "opus"):
        _write_ogg(path, song, cover, kind)
    elif kind == "flac":
        from mutagen.flac import FLAC, Picture

        flac = cast(Any, FLAC)(path)
        _vorbis(flac, song)
        if ids is not None:
            release_identity.apply_vorbis_musicbrainz(flac.tags, ids)
        if cover is not None:
            image = cast(Any, Picture)()
            image.type, image.mime, image.data = 3, "image/jpeg", cover
            image.width = image.height = 180 if (song.cover or "").startswith("small") else 1000
            image.depth = 24
            flac.add_picture(image)
        flac.save()
    elif kind == "m4a":
        _write_mp4(path, song, cover, ids, release_identity.apply_mp4_musicbrainz)


def _write_id3(path: Path, song: Song, cover: bytes | None, ids: Any, apply: Any) -> None:
    from mutagen import id3

    make = cast(Any, id3)
    tags = make.ID3()
    _id3_texts(tags, song)
    if song.note == "credits":
        tags.add(make.TIPL(encoding=1, people=[list(pair) for pair in CREDITS]))
        tags.add(make.TPUB(encoding=1, text=list(LABELS)))
    if cover is not None:
        tags.add(make.APIC(encoding=0, mime="image/jpeg", type=3, desc="Cover", data=cover))
    if ids is not None:
        apply(tags, ids)
    version = 4 if song.note == "credits" else 3
    tags.save(path, v1=2 if song.note == "comment" else 0, v2_version=version)
    if song.note == "comment":
        data = bytearray(path.read_bytes())
        start = len(data) - 128 + 97
        data[start : start + 28] = COMMENT.encode("latin-1").ljust(28, b"\0")
        path.write_bytes(bytes(data))


def _write_chunk(path: Path, song: Song, cover: bytes | None, kind: str) -> None:
    """The workshop's wave and AIFF files carry the same tags as an MP3, in a chunk of their own.
    The older wave file ("Big old wave") has none."""

    from mutagen import aiff, id3, wave

    if song.music is None:
        return
    audio = cast(Any, aiff.AIFF if kind == "aiff" else wave.WAVE)(path)
    if audio.tags is None:
        audio.add_tags()
    _id3_texts(audio.tags, song)
    if cover is not None:
        make = cast(Any, id3)
        audio.tags.add(make.APIC(encoding=0, mime="image/jpeg", type=3, desc="Cover", data=cover))
    audio.save(v2_version=3)


def _write_ogg(path: Path, song: Song, cover: bytes | None, kind: str) -> None:
    import base64

    from mutagen.flac import Picture
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    audio = cast(Any, OggOpus if kind == "opus" else OggVorbis)(path)
    _vorbis(audio, song)
    if cover is not None:
        image = cast(Any, Picture)()
        image.type, image.mime, image.data = 3, "image/jpeg", cover
        image.width = image.height = 1000
        image.depth = 24
        audio["METADATA_BLOCK_PICTURE"] = [base64.b64encode(image.write()).decode("ascii")]
    audio.save()


def _id3_texts(tags: Any, song: Song) -> None:
    from mutagen import id3

    make = cast(Any, id3)
    texts = {
        "TIT2": (song.title,),
        "TPE1": (song.artist,),
        "TALB": (song.album,),
        "TPE2": (song.album_artist or "",),
        "TCON": song.genre,
        "TDRC": (song.date,),
        "TRCK": (f"{song.number}/{song.total}" if song.total else str(song.number or ""),),
    }
    for frame, values in texts.items():
        if any(values):
            tags.add(getattr(make, frame)(encoding=1, text=list(values)))


def _vorbis(audio: Any, song: Song) -> None:
    values = {
        "TITLE": (song.title,),
        "ARTIST": (song.artist,),
        "ALBUM": (song.album,),
        "ALBUMARTIST": (song.album_artist or "",),
        "GENRE": song.genre,
        "DATE": (song.date,),
        "TRACKNUMBER": (str(song.number or ""),),
        "TRACKTOTAL": (str(song.total or ""),),
    }
    for key, entries in values.items():
        if any(entries):
            audio[key] = list(entries)


def _write_mp4(path: Path, song: Song, cover: bytes | None, ids: Any, apply: Any) -> None:
    from mutagen.mp4 import MP4, MP4Cover

    audio = cast(Any, MP4)(path)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    for key, entries in {
        "\xa9nam": (song.title,),
        "\xa9ART": (song.artist,),
        "\xa9alb": (song.album,),
        "aART": (song.album_artist or "",),
        "\xa9gen": song.genre,
        "\xa9day": (song.date,),
    }.items():
        if any(entries):
            tags[key] = list(entries)
    if song.number:
        tags["trkn"] = [(song.number, song.total)]
    if cover is not None:
        tags["covr"] = [cast(Any, MP4Cover)(cover, imageformat=MP4Cover.FORMAT_JPEG)]
    if ids is not None:
        apply(tags, ids)
    audio.save()


def damage(path: Path) -> None:
    """Spoil some of the sound in the middle: the file opens and plays, a full decode notices."""

    data = bytearray(path.read_bytes())
    chance = _seed(path.name)
    middle = len(data) // 2
    for start in range(middle, middle + 6000, 600):
        data[start : start + 90] = chance.randbytes(90)
    path.write_bytes(bytes(data))


def _made(song: Song) -> tuple[str, str]:
    """The kind of a file and how it is encoded."""

    kind = song.kind or song.name.rsplit(".", 1)[-1]
    return kind, song.codec or kind


def make_file(root: Path, song: Song, sounds: Path) -> Path:
    path = root / song.path
    path.parent.mkdir(parents=True, exist_ok=True)
    kind, codec = _made(song)
    prepared = sounds / f"{demo_music.made_up_id('sound', f'{song.sound}/{codec}')}.{kind}"
    if not prepared.is_file():
        make_sound(prepared, song, codec)
    working = prepared.with_name(f"{demo_music.made_up_id('file', song.path)}.{kind}")
    shutil.copyfile(prepared, working)
    write_tags(working, song, kind)
    if song.fault:
        working.write_bytes(audio_faults.FAULTS[song.fault](working.read_bytes()))
    shutil.move(working, path)
    if song.note == "damaged":
        damage(path)
    return path


def make_backup(root: Path, backup: Path, sounds: Path) -> None:
    """The copy of the library on the made-up backup drive, from before anything went wrong.

    One of its songs is poorer than the library's, one the library never had, and the two songs
    that are damaged in the library are whole."""

    shutil.copytree(root, backup)
    songs = [replace(song, note="") for song in workshop.ALL_FILES if song.note == "damaged"]
    poorer = workshop.song(workshop.SAFE, "Poorer")
    songs.append(replace(poorer, codec="mp3 poor"))
    songs.append(replace(poorer, name="07 Only in the backup.mp3", title="Only in the backup"))
    for song in songs:
        make_file(backup, song, sounds)


# Lists of songs in the folders, as players keep them. One names a song twice and one a song that
# is not there.
PLAYLISTS: Final = {
    "Playlists/Rainy Sunday.m3u8": (
        "Marlow Finchley/Paper Lanterns/02 Kitchen Window.mp3",
        "Quiet Lighthouse/Beam/02 Fog Signal.flac",
        "Marlow Finchley/Paper Lanterns/02 Kitchen Window.mp3",
        "The Velvet Anchors/Undertow/03 Signal Flags.mp3",
    ),
    "Playlists/Kitchen Radio.m3u8": (
        "Copper Kettle Club/Steam and Sugar/02 Tea at Nine.mp3",
        "Juniper Vale/Glasshouse/02 Ember.flac",
        "Juniper Vale/Glasshouse/09 Gone.flac",
        "DJ Paperclip/Office Hours/03 Lunch Break.mp3",
    ),
}


def make_library(root: Path, sounds: Path, *, progress: Callable[[str], None] = print) -> int:
    """Write every file of ``workshop.ALL_FILES`` below ``root``. ``sounds`` keeps the raw tones."""

    root.mkdir(parents=True, exist_ok=True)
    sounds.mkdir(parents=True, exist_ok=True)
    tunes: dict[tuple[str, str], Song] = {}
    for song in workshop.ALL_FILES:
        tunes.setdefault((song.sound, _made(song)[1]), song)
    with ThreadPoolExecutor(8) as pool:
        # One file of each tune first, so no two workers make the same one.
        list(pool.map(lambda song: make_file(root, song, sounds), tunes.values()))
        first = {song.path for song in tunes.values()}
        rest = [song for song in workshop.ALL_FILES if song.path not in first]
        list(pool.map(lambda song: make_file(root, song, sounds), rest))
    # Pictures beside the songs. The last one lies between songs of several albums.
    for name, title in {
        "Orla Penhallow/The Tin Whistle Year": "The Tin Whistle Year",
        "Quiet Lighthouse/Beam": "Beam",
        "Mixed bag": "Loose Songs",
    }.items():
        (root / name / "cover.jpg").write_bytes(picture(title))
    for name, entries in PLAYLISTS.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["#EXTM3U", *("../" + entry for entry in entries)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    count = len(workshop.ALL_FILES)
    seconds = sum(song.music.seconds if song.music else SECONDS for song in workshop.ALL_FILES)
    progress(f"{count} songs, {math.ceil(seconds / 60)} minutes of generated sound")
    return count
