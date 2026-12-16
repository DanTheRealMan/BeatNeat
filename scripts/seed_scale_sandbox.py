"""Seed a large, fully synthetic sandbox for the UI sweep's write runs (0.8.35, part QC).

Test functions that move, change or remove files on a sandbox with hundreds of thousands
of synthetic tracks. This developer tool (never imported by the application)
builds that sandbox:

* a ``seed-uat`` root (``mp3-cleaner-uat-*``: the completed marker, the database at the
  sandbox's own application paths, the recovery folder ``backups``), so ``scripts/ui_sweep.py
  --env uat`` accepts it;
* ``--tracks`` (default 300,000, about twice production) real, small, invented audio files under
  ``media/library``: tagged MP3s (about 87 %) and FLACs (about 13 %) of one to two seconds,
  most with an embedded cover, in artist and album folders, with Various Artists compilations,
  multi-disc albums, about 400 genres, untidy folders and names, copies of tracks elsewhere
  (duplicate groups), all-zero and garbage files (unreadable) and empty files (zero-length);
* the database rows a long-used library has, in production's proportions (measured read-only on
  the production-size copy of 2026-11-20, ``PRODUCTION`` below): inventory rows filled from the
  application's own inspector, rows of tracks that went away (``unavailable``, no file),
  fingerprints, identification runs and candidates with their evidence, proposals waiting in
  Review (about 57 % of the tracks have candidates), approved and kept decisions, reviewer
  decisions, cover facts, unsupported files, Activity events, and the history: file Apply
  transactions (about 0.9 per track, 7 to 9 events each) and cover writes (about 0.4 per track,
  7 events each), well over a million journal events.

**Fully synthetic.** Nothing is read from the production copy except the counts in
``PRODUCTION``; every name, path and identifier is invented here. Every path stored anywhere
(every path-bearing column and journal payload) is inside the sandbox root, which
``scan_sandbox_paths`` proves at the end, and the sweep proves again before each write run.

**Valid history.** The journal rows are built with the application's own builders
(``build_mutation_manifest``, the mutation payloads, ``serialize_artwork_execution_snapshot``,
the compressed-text encoder and lookup fields), so they read like real writes. The first
``--guarded`` transactions of each journal are inserted with every guard trigger of the schema
active (proof that the shape passes them); the rest are inserted with the journal's guard
triggers suspended and then restored from their saved SQL. The schema is compared with a fresh
``create_database`` at the end: tables, indexes, triggers and views must be identical.

Usage::

    uv run python -I scripts/seed_scale_sandbox.py SANDBOX_ROOT
        [--tracks 300000] [--workers 6] [--seed 835] [--history 1.0]

``SANDBOX_ROOT`` must be an absolute path ending in a folder named
``mp3-cleaner-uat-<name>``. Windows uses the temporary sandbox parent listed below.

It writes ``scale-sandbox.json`` in the root: the counts, the sizes and each phase's time.

**Parallel and deterministic.** The files are written (and read back with the inspector) by a
pool of ``--workers`` processes, a thousand tracks a task; the rows go in with batched
transactions of 20,000 rows (2,000 transactions for the journals). Everything comes from
``--seed`` and the track's own number, never from the worker that handled it, so the same seed
gives the same files and the same rows whatever the worker count; only what the file system
gives (file times, file ids) differs between two runs.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import random
import re
import sqlite3
import sys
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Any, Final

ALLOWED_PARENT: Final = Path(r"C:\Temp\mp3-cleaner-test-temp")
ROOT_PREFIX: Final = "mp3-cleaner-uat-"
LIBRARY: Final = "library"
NOW: Final = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
HISTORY_DAYS: Final = 425
FRAMES_PER_SECOND: Final = 44_100 / 1152

# Production's shape (the production-size copy of 2026-11-20, read-only counts, 2026-11-21).
PRODUCTION: Final[dict[str, float]] = {
    "tracks_ok": 146_086,
    "unavailable": 44_309,
    "error": 224,
    "zero_length": 307,
    "with_candidates": 83_910,
    "review_required": 61_623,
    "file_apply_operations": 175_100,
    "file_apply_moved": 30_918,
    "artwork_apply_operations": 56_978,
    "review_decisions": 182_837,
    "kept_unresolved": 1_805,
    "reviewer_decisions": 24_049,
    "candidates": 512_628,
    "candidate_evidence": 2_260_440,
    "identification_runs": 275_629,
    "fingerprints": 176_369,
    "cover_facts_picture": 144_444,
    "workflow_activity_events": 16_401,
    "distinct_artists": 9_946,
    "distinct_albums": 24_176,
    "distinct_genres": 1_946,
    "various_artists_tracks": 7_507,
    "multi_disc_tracks": 33_537,
    "file_events": 1_290_865,
    "artwork_events": 398_288,
    "distinct_album_artists": 7_140,
}

_ADJECTIVES = (  # noqa: SIM905 - a word list
    "Amber Velvet Paper Silver Hollow Northern Quiet Electric Golden Wild Crimson Lunar Copper "
    "Salt Glass Iron Neon Static Midnight Coastal Hidden Broken Distant Gentle Restless Faded "
    "Burning Frozen Painted Silent Scarlet Emerald Cobalt Dusty Rusty Pale Little Lost Last First"
).split()
_NOUNS = (  # noqa: SIM905 - a word list
    "Foxes Lights Harbor Engines Choir Atlas Rivers Lanterns Hearts Signals Gardens Ferries "
    "Pilots Ghosts Kites Wolves Tides Echoes Orchards Comets Sparrows Satellites Machines "
    "Mountains Islands Avenues Mirrors Horses Lakes Bridges Towers Valleys Winters Summers "
    "Strangers Saints Sailors Painters Dreamers Rebels"
).split()
_FIRST = (  # noqa: SIM905 - a word list
    "Mara Jonah Ines Theo Ruth Kofi Lena Arlo Nia Silas Freya Omar Clara Hugo Asha Felix Ida "
    "Rafael Yara Bruno Selma Elio Wren Marek Noor Calla Dorian Hana Idris Juno Kasper Leila Milo "
    "Nadia Otto Petra Quinn Rosa Soren Tove"
).split()
_LAST = (  # noqa: SIM905 - a word list
    "Okafor Vale Brandt Moreau Lindqvist Achebe Castell Ferreira Haldane Ibarra Jansen Kowal "
    "Laurent Mbeki Novak Oduya Pereira Quist Rinaldi Sato Thorne Ulloa Varga Whitlock Xu Yilmaz "
    "Zeller Abara Bellamy Corvin Delacroix Esposito Falk Garamond Hollis Ivers Jorgensen Kincaid "
    "Lazlo Marchetti"
).split()
_WORDS = (  # noqa: SIM905 - a word list
    "love night day light rain fire heart river road home dream blue city summer winter star sky "
    "ocean wind shadow moon sun morning evening song dance gold silver glass stone paper train "
    "station letter window door garden field forest mountain island bridge tower street radio "
    "static signal engine motor wheel highway diner ferry harbor lantern ember echo season engine "
    "mirror horizon velvet thunder honey lemon coffee midnight sunrise sunset ghost angel devil "
    "saint sinner stranger lover friend brother sister mother father child promise secret story "
    "memory reason answer question wonder hollow glory fever spark storm tide wave shore sand "
    "salt water ice snow frost bloom petal leaf branch root seed harvest"
).split()
_GENRE_BASE = (  # noqa: SIM905 - a word list
    "Rock Pop Indie Alternative Folk Jazz Blues Soul Funk Disco Electronic House Techno Ambient "
    "Country Bluegrass Classical Opera Hip-Hop Rap R&B Reggae Ska Punk Metal Hard Rock Grunge "
    "Shoegaze Post-Punk New Wave Synthpop Latin Bossa Nova Samba World Gospel Soundtrack Singer- "
    "Songwriter Lo-Fi Trip-Hop Drum & Bass Dubstep Garage Swing Big Band Bebop Fusion"
).split()
_GENRE_PREFIX = ("", "Alt. ", "Indie ", "Modern ", "Classic ", "Progressive ", "Acoustic ", "Dark ")
_JUNK_GENRES = ("Other", "Unknown", "genre", "(255)", "Misc", "Default", "None", "Various")


# Proposals whose candidates no longer wait in Review but are still open decisions.
DECIDED_SHARE: Final = 0.03
_WITH_CANDIDATES: Final = ("proposal", "decided", "settled")


def _windows_safe(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip().rstrip(".")
    return cleaned or "Untitled"


def _mbid(*parts: object) -> str:
    digest = hashlib.md5("|".join(map(str, parts)).encode(), usedforsecurity=False).hexdigest()
    return str(uuid.UUID(digest))


def _stamp(moment: datetime) -> str:
    """SQLAlchemy's stored DATETIME text."""

    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _history_time(gen: random.Random) -> datetime:
    """A moment in the last ``HISTORY_DAYS`` days, denser lately."""

    return NOW - timedelta(days=HISTORY_DAYS * (gen.random() ** 2.2), seconds=gen.randint(0, 86399))


# --------------------------------------------------------------------------------------------
# The library plan (deterministic from the seed)
# --------------------------------------------------------------------------------------------


@dataclass(slots=True)
class Track:
    index: int
    relative: Path  # below media/library
    fmt: str  # mp3 | flac | zero | garbage | absent
    tags: dict[str, Any]  # what the file holds
    clean: dict[str, Any]  # what a candidate proposes
    cover: int | None  # cover image number (embedded), or None
    frames: int
    kind: str  # clean | proposal | unresolved | not_started | duplicate | unreadable | ...
    fingerprint_of: int | None = None  # a duplicate shares this track's fingerprint
    candidates: int = 0
    applied: bool = False
    artwork_applied: bool = False
    moved_from: Path | None = None  # an Apply that renamed it: the old relative path


@dataclass(slots=True)
class Plan:
    tracks: list[Track] = field(default_factory=list)
    artists: int = 0
    albums: int = 0
    genres: set[str] = field(default_factory=set)


def _artist_name(gen: random.Random, used: set[str]) -> str:
    while True:
        style = gen.random()
        if style < 0.35:
            name = f"The {gen.choice(_ADJECTIVES)} {gen.choice(_NOUNS)}"
        elif style < 0.7:
            name = f"{gen.choice(_FIRST)} {gen.choice(_LAST)}"
        elif style < 0.85:
            name = f"{gen.choice(_ADJECTIVES)} {gen.choice(_NOUNS)}"
        else:
            name = f"{gen.choice(_FIRST)} {gen.choice(_LAST)} & the {gen.choice(_NOUNS)}"
        if name not in used:
            used.add(name)
            return name
        if len(used) > 60_000:
            name = f"{name} {gen.randint(2, 999)}"
            if name not in used:
                used.add(name)
                return name


def _title(gen: random.Random) -> str:
    a, b = gen.choice(_WORDS), gen.choice(_WORDS)
    style = gen.random()
    if style < 0.4:
        return f"{a.title()} {b.title()}"
    if style < 0.6:
        return f"{a.title()} of the {b.title()}"
    if style < 0.75:
        return f"{a.title()}"
    if style < 0.9:
        return f"The {a.title()} {b.title()}"
    return f"{a.title()} & {b.title()}"


def _genres(gen: random.Random) -> list[str]:
    names = [prefix + base for base in _GENRE_BASE for prefix in _GENRE_PREFIX]
    names += [name.lower() for name in names[::3]]
    names += list(_JUNK_GENRES)
    gen.shuffle(names)
    return names[:420]


def plan_library(tracks: int, seed: int) -> Plan:
    """Artists, albums and tracks in production's proportions (``tracks`` available files)."""

    gen = random.Random(seed)
    plan = Plan()
    genres = _genres(gen)
    used_artists: set[str] = set()
    artist_count = max(
        3, round(tracks * PRODUCTION["distinct_album_artists"] / PRODUCTION["tracks_ok"])
    )
    artists = [_artist_name(gen, used_artists) for _ in range(artist_count)]
    plan.artists = len(artists)
    va_share = PRODUCTION["various_artists_tracks"] / PRODUCTION["tracks_ok"]
    multi_disc_share = PRODUCTION["multi_disc_tracks"] / (
        PRODUCTION["tracks_ok"] + PRODUCTION["unavailable"]
    )
    candidate_share = PRODUCTION["with_candidates"] / PRODUCTION["tracks_ok"]
    required_share = PRODUCTION["review_required"] / PRODUCTION["with_candidates"]
    apply_share = min(0.95, PRODUCTION["file_apply_operations"] / PRODUCTION["tracks_ok"] * 0.75)
    moved_share = PRODUCTION["file_apply_moved"] / PRODUCTION["file_apply_operations"]
    artwork_share = PRODUCTION["artwork_apply_operations"] / PRODUCTION["tracks_ok"]
    index = 0
    album_number = 0
    folders: set[str] = set()
    while index < tracks:
        album_number += 1
        compilation = gen.random() < va_share / 0.9
        size = max(1, min(30, round(gen.gauss(12, 4))))
        size = min(size, tracks - index)
        discs = 2 if size >= 10 and gen.random() < multi_disc_share * 1.6 else 1
        album_title = _title(gen)
        year = gen.randint(1958, 2026)
        genre = gen.choice(genres)
        plan.genres.add(genre)
        album_artist = "Various Artists" if compilation else gen.choice(artists)
        cover = None if gen.random() < 0.03 else album_number % 2000
        untidy = gen.random() < 0.06
        safe_album = _windows_safe(album_title)
        base = Path(
            _windows_safe(album_artist),
            safe_album if compilation else f"{year} - {safe_album}",
        )
        # Two albums of one name (and artist) get their own folders, as Windows compares names
        # without letter case.
        folder, copy = base, 1
        while folder.as_posix().casefold() in folders:
            copy += 1
            folder = base.with_name(f"{base.name} ({copy})")
        folders.add(folder.as_posix().casefold())
        per_disc = -(-size // discs)
        for number in range(size):
            disc = number // per_disc + 1
            track_number = number % per_disc + 1
            artist = gen.choice(artists) if compilation else album_artist
            title = _title(gen)
            clean = {
                "title": title,
                "artist": artist,
                "album_artist": album_artist,
                "album": album_title,
                "track_number": track_number,
                "track_total": per_disc,
                "disc_number": disc,
                "disc_total": discs,
                "date": str(year),
                "genre": genre,
            }
            prefix = f"{disc}-{track_number:02d}" if discs > 1 else f"{track_number:02d}"
            name = (
                f"{prefix} - {_windows_safe(artist)} - {_windows_safe(title)}"
                if compilation
                else f"{prefix} - {_windows_safe(title)}"
            )
            if untidy:
                name = f"track{number + 1:02d}"
            roll = gen.random()
            if roll < candidate_share:
                kind = "proposal"
            elif roll < candidate_share + 0.17:
                kind = "unresolved"
            elif roll < candidate_share + 0.30:
                kind = "not_started"
            else:
                kind = "clean"
            tags = dict(clean)
            if kind in ("proposal", "unresolved"):
                tags = _untidy_tags(gen, clean, untidy)
            fmt = "flac" if gen.random() < 0.13 else "mp3"
            track = Track(
                index=index,
                relative=folder / f"{name}.{fmt}",
                fmt=fmt,
                tags=tags,
                clean=clean,
                cover=cover,
                # MP3s of 3 to 5 s (Chromaprint refuses clips under 3 s; FLACs are 2 s).
                frames=gen.randint(120, 200),
                kind=kind,
            )
            if kind == "proposal":
                track.candidates = _candidate_count(gen)
            if gen.random() < apply_share and kind in ("clean", "proposal"):
                track.applied = True
                if gen.random() < moved_share and not untidy:
                    track.moved_from = folder / f"track{number + 1:02d}.{fmt}"
            if kind == "proposal" and gen.random() >= required_share:
                # Candidates that no longer wait: mostly settled (applied or current); about
                # 3 % of them are still open as approved or kept (production: 585 of 22,287).
                track.kind = "decided" if gen.random() < DECIDED_SHARE else "settled"
            track.artwork_applied = cover is not None and gen.random() < artwork_share
            plan.tracks.append(track)
            index += 1
    plan.albums = album_number
    _add_special(plan, gen, tracks)
    return plan


def _untidy_tags(gen: random.Random, clean: dict[str, Any], untidy: bool) -> dict[str, Any]:
    tags = dict(clean)
    roll = gen.random()
    if untidy or roll < 0.25:
        tags.update(title=f"Track {clean['track_number']:02d}", album=None, genre=None)
        tags["artist"] = str(clean["artist"]).lower()
        tags["album_artist"] = None
    elif roll < 0.5:
        tags["title"] = str(clean["title"]).lower() + " (radio edit)"
    elif roll < 0.7:
        tags["artist"] = str(clean["artist"]).upper()
        tags["date"] = None
    elif roll < 0.85:
        tags["album"] = None
        tags["track_total"] = None
    else:
        tags["genre"] = gen.choice(_JUNK_GENRES)
    return tags


def _candidate_count(gen: random.Random) -> int:
    roll = gen.random()
    for count, share in ((1, 0.22), (2, 0.15), (3, 0.53), (4, 0.03), (5, 0.02)):
        if roll < share:
            return count
        roll -= share
    return 6


def _add_special(plan: Plan, gen: random.Random, tracks: int) -> None:
    """Copies elsewhere (duplicate groups), unreadable and empty files, gone tracks."""

    originals = [t for t in plan.tracks if t.kind in ("clean", "proposal", "decided", "settled")]
    copies = max(2, round(tracks * 0.03))
    for number, original in enumerate(gen.sample(originals, min(copies, len(originals)))):
        tags = dict(original.tags)
        artist = _windows_safe(str(original.clean["artist"]))
        name = f"{artist} - {_windows_safe(str(original.clean['title']))}"
        plan.tracks.append(
            Track(
                index=len(plan.tracks),
                relative=Path(
                    "_Incoming", f"{number // 500:03d}", f"{name} ({number}).{original.fmt}"
                ),
                fmt=original.fmt,
                tags=tags,
                clean=original.clean,
                cover=None,
                frames=original.frames,
                kind="duplicate",
                fingerprint_of=original.index,
            )
        )
    error_share = PRODUCTION["error"] / PRODUCTION["tracks_ok"]
    zero_share = PRODUCTION["zero_length"] / PRODUCTION["tracks_ok"]
    for kind, share, fmt in (("unreadable", error_share, "garbage"), ("empty", zero_share, "zero")):
        for number in range(max(2, round(tracks * share))):
            plan.tracks.append(
                Track(
                    index=len(plan.tracks),
                    relative=Path("_Problems", kind, f"{kind} {number:05d}.mp3"),
                    fmt=fmt,
                    tags={},
                    clean={},
                    cover=None,
                    frames=0,
                    kind=kind,
                )
            )
    gone = round(tracks * PRODUCTION["unavailable"] / PRODUCTION["tracks_ok"] * 0.6)
    for number in range(gone):
        clean = dict(gen.choice(originals).clean)
        clean["title"] = _title(gen)
        name = f"{number:06d} - {_windows_safe(clean['title'])}.mp3"
        plan.tracks.append(
            Track(
                index=len(plan.tracks),
                relative=Path("_Gone", f"{number // 400:04d}", name),
                fmt="absent",
                tags=clean,
                clean=clean,
                cover=None,
                frames=60,
                kind="unavailable",
            )
        )


# --------------------------------------------------------------------------------------------
# Files (worker processes): write, then read back with the application's own inspector
# --------------------------------------------------------------------------------------------

_COVER_SIZES: Final = (600, 500, 1000, 300, 600, 1200, 500, 200)


@lru_cache(maxsize=4096)
def cover_image(number: int) -> bytes:
    """A small invented front cover (PNG): two colours, a circle, sizes like real covers."""

    from PIL import Image, ImageDraw

    gen = random.Random(number * 7919)
    side = _COVER_SIZES[number % len(_COVER_SIZES)]
    first = tuple(gen.randint(0, 255) for _ in range(3))
    second = tuple(gen.randint(0, 255) for _ in range(3))
    image = Image.new("RGB", (side, side), first)  # type: ignore[arg-type]
    draw = ImageDraw.Draw(image)
    radius = side // gen.randint(3, 6)
    x, y = gen.randint(radius, side - radius), gen.randint(radius, side - radius)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=second)  # type: ignore[arg-type]
    draw.rectangle((0, int(side * 0.8), side, side), fill=second)  # type: ignore[arg-type]
    stream = io.BytesIO()
    image.save(stream, format="PNG", optimize=True)
    return stream.getvalue()


@lru_cache(maxsize=256)
def _mpeg_audio(frames: int, kbps: int = 32) -> bytes:
    from beatneat.audio.synthetic_media import mpeg_frames

    return mpeg_frames(layer=3, frames=frames, kbps=kbps)


@lru_cache(maxsize=64)
def _flac_audio(seconds_tenths: int) -> tuple[bytes, bytes]:
    """FLAC frames and STREAMINFO for a tone (computed once per length)."""

    from beatneat.audio.synthetic_media import flac_bytes

    whole = flac_bytes(seconds=seconds_tenths / 10, padding=0)
    # fLaC + one STREAMINFO block (4-byte header + 34 bytes, last-block flag set) + frames.
    streaminfo = whole[8:42]
    return streaminfo, whole[42:]


def _id3_bytes(tags: dict[str, Any], cover: bytes | None) -> bytes:
    from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK

    frame = ID3()
    text = {
        TIT2: tags.get("title"),
        TPE1: tags.get("artist"),
        TPE2: tags.get("album_artist"),
        TALB: tags.get("album"),
        TCON: tags.get("genre"),
        TDRC: tags.get("date"),
    }
    for kind, value in text.items():
        if value:
            frame.add(kind(encoding=3, text=[str(value)]))
    if tags.get("track_number"):
        total = tags.get("track_total")
        frame.add(
            TRCK(
                encoding=3,
                text=[f"{tags['track_number']}/{total}" if total else str(tags["track_number"])],
            )
        )
    if tags.get("disc_number"):
        frame.add(TPOS(encoding=3, text=[f"{tags['disc_number']}/{tags.get('disc_total') or 1}"]))
    if cover is not None:
        frame.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover", data=cover))
    stream = io.BytesIO()
    frame.save(stream, v2_version=3)
    return stream.getvalue()


def _flac_file(tags: dict[str, Any], cover: bytes | None, frames: int) -> bytes:
    from beatneat.audio.synthetic_media import picture_block, vorbis_comment_block

    streaminfo, audio = _flac_audio(max(8, min(20, frames // 4)))
    names = {
        "title": "TITLE",
        "artist": "ARTIST",
        "album_artist": "ALBUMARTIST",
        "album": "ALBUM",
        "genre": "GENRE",
        "date": "DATE",
        "track_number": "TRACKNUMBER",
        "track_total": "TRACKTOTAL",
        "disc_number": "DISCNUMBER",
        "disc_total": "DISCTOTAL",
    }
    comments = {names[k]: str(v) for k, v in tags.items() if k in names and v not in (None, "")}
    blocks: list[tuple[int, bytes]] = [(0, streaminfo), (4, vorbis_comment_block(comments))]
    if cover is not None:
        blocks.append((6, picture_block(cover, "image/png", description="Front cover")))
    metadata = bytearray(b"fLaC")
    for number, (kind, payload) in enumerate(blocks):
        metadata.append((0x80 if number == len(blocks) - 1 else 0) | kind)
        metadata += len(payload).to_bytes(3, "big") + payload
    return bytes(metadata) + audio


def file_bytes(track: Track) -> bytes | None:
    """The file's content (``None``: no file, the track went away)."""

    if track.fmt == "absent":
        return None
    if track.fmt == "zero":
        return b""
    if track.fmt == "garbage":
        gen = random.Random(track.index)
        if track.index % 2:
            return bytes(4096)  # all zeros
        return bytes(gen.getrandbits(8) for _ in range(4096))
    cover = cover_image(track.cover) if track.cover is not None else None
    if track.fmt == "flac":
        return _flac_file(track.tags, cover, track.frames)
    kbps = 64 if track.kind == "duplicate" else 32
    return _id3_bytes(track.tags, cover) + _mpeg_audio(track.frames, kbps)


_INSPECTED_KEYS: Final = (
    "status",
    "error_message",
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "year",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "artwork_count",
    "duration_seconds",
    "header_duration_seconds",
    "bitrate",
    "sample_rate",
    "channels",
)


def write_chunk(
    library: str, tracks: list[Track]
) -> list[tuple[int, int, int, str, dict[str, Any]]]:
    """Write a chunk of files and inspect each like a scan; return their identities."""

    from beatneat.audio.media import inspect_media

    root = Path(library)
    results = []
    made: set[Path] = set()
    for track in tracks:
        data = file_bytes(track)
        if data is None:
            continue
        path = root / track.relative
        if path.parent not in made:
            path.parent.mkdir(parents=True, exist_ok=True)
            made.add(path.parent)
        with open(path, "xb") as handle:
            handle.write(data)
        stat = path.stat()
        inspected = inspect_media(path)
        record = inspected.to_record() if hasattr(inspected, "to_record") else dict(inspected)
        results.append(
            (
                track.index,
                stat.st_size,
                stat.st_mtime_ns,
                hashlib.sha256(data).hexdigest(),
                {key: record.get(key) for key in _INSPECTED_KEYS}
                | {"_file": (stat.st_dev, stat.st_ino)},
            )
        )
    return results


# --------------------------------------------------------------------------------------------
# The path guard (also used by scripts/ui_sweep.py before every write run)
# --------------------------------------------------------------------------------------------

_PATH_COLUMN = re.compile(r"path|source|target|backup|staged|folder|directory|location|file", re.I)
_DOCUMENT_COLUMN = re.compile(r"payload|document|details|value|json|summary", re.I)
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|//)")
# On Linux and macOS a sandbox's own paths start with "/" (CI found the guard checking nothing
# there): any "/name" string counts as an absolute path, so it must be inside the root too.
_ABSOLUTE_POSIX = re.compile(r"^/[^/\s]")


def _is_absolute(text: str) -> bool:
    return bool(_ABSOLUTE.match(text) or (os.name != "nt" and _ABSOLUTE_POSIX.match(text)))


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
        if value[:1] in "{[":
            with contextlib.suppress(ValueError):
                yield from _strings(json.loads(value))
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _inside(path: str, root: str) -> bool:
    candidate = os.path.normcase(os.path.abspath(path))
    return candidate == root or candidate.startswith(root.rstrip("\\/") + os.sep)


def scan_sandbox_paths(database: Path, root: Path, *, limit: int = 20) -> dict[str, Any]:
    """Every absolute path stored in ``database`` that is not inside ``root``.

    Scans every TEXT column whose name says it holds a path (``path``, ``source``, ``target``,
    ``backup``, ``folder``…) and every document column (journal payloads, compressed or not,
    manifests, snapshots, settings values, details), JSON-decoded recursively: any string that
    is an absolute Windows or UNC path must be inside ``root``. Returns the counts and up to
    ``limit`` offending values (``outside``: empty when the sandbox is clean).
    """

    from beatneat.db.compressed_text import decode, is_compressed

    root_key = os.path.normcase(os.path.abspath(root))
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    outside: list[dict[str, str]] = []
    checked = 0
    columns_checked: list[str] = []
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            for _cid, name, kind, *_rest in connection.execute(f'PRAGMA table_info("{table}")'):
                kind = str(kind or "").upper()
                textual = any(word in kind for word in ("TEXT", "CHAR", "CLOB", "BLOB")) or not kind
                if not textual or not (_PATH_COLUMN.search(name) or _DOCUMENT_COLUMN.search(name)):
                    continue
                columns_checked.append(f"{table}.{name}")
                cursor = connection.execute(
                    f'SELECT "{name}" FROM "{table}" WHERE "{name}" IS NOT NULL'
                )
                for (value,) in cursor:
                    if isinstance(value, bytes):
                        if not is_compressed(value):
                            continue
                        value = decode(value)
                    for text in _strings(value):
                        if not _is_absolute(text):
                            continue
                        checked += 1
                        if not _inside(text, root_key):
                            if len(outside) < limit:
                                outside.append({"column": f"{table}.{name}", "value": text[:300]})
                            else:
                                outside.append({"column": "…", "value": "(more)"})
                                return _guard_result(checked, columns_checked, outside)
    finally:
        connection.close()
    return _guard_result(checked, columns_checked, outside)


def _guard_result(
    checked: int, columns: list[str], outside: list[dict[str, str]]
) -> dict[str, Any]:
    return {"paths_checked": checked, "columns": columns, "outside": outside}


# --------------------------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------------------------


def _connect(database: Path) -> sqlite3.Connection:
    from beatneat.db.engine import register_sqlite_validation_functions

    connection = sqlite3.connect(database, isolation_level=None)
    register_sqlite_validation_functions(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    connection.execute("PRAGMA cache_size = -400000")
    return connection


def _schema(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Every table, index, trigger and view (not SQLite's own ``sqlite_stat1``)."""

    return sorted(
        (str(kind), str(name), str(sql))
        for kind, name, sql in connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE "
            "'sqlite_%'"
        )
    )


def _items(sql: str) -> tuple[str, ...]:
    """A CREATE TABLE's column and constraint items, sorted (their order is not stable: two
    fresh databases made by ``create_database`` in two processes can list one table's CHECK
    constraints in a different order)."""

    start, depth, items, current = sql.find("("), 0, [], []
    if start < 0:
        return (sql,)
    for character in sql[start + 1 : sql.rfind(")")]:
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        if character == "," and depth == 0:
            items.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    items.append("".join(current).strip())
    return (sql[:start].strip(), *sorted(items))


def same_schema_ignoring_item_order(left: sqlite3.Connection, right: sqlite3.Connection) -> bool:
    """Whether two databases have the same tables, indexes, triggers and views (a table's
    items compared in any order)."""

    def normal(connection: sqlite3.Connection) -> list[tuple[str, str, tuple[str, ...]]]:
        return sorted(
            (kind, name, _items(sql) if kind == "table" else (" ".join(sql.split()),))
            for kind, name, sql in _schema(connection)
        )

    return normal(left) == normal(right)


@contextlib.contextmanager
def suspended_triggers(connection: sqlite3.Connection, tables: Sequence[str]) -> Iterator[None]:
    """Drop the triggers of ``tables`` for a bulk insert; restore them from their saved SQL."""

    saved = connection.execute(
        f"SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN "
        f"({','.join('?' * len(tables))})",
        tuple(tables),
    ).fetchall()
    connection.execute("BEGIN")
    for name, _sql in saved:
        connection.execute(f'DROP TRIGGER "{name}"')
    connection.execute("COMMIT")
    try:
        yield
    finally:
        connection.execute("BEGIN")
        for _name, sql in saved:
            connection.execute(sql)
        connection.execute("COMMIT")


def _many(
    connection: sqlite3.Connection, sql: str, rows: Iterable[Sequence[Any]], chunk: int = 20_000
) -> int:
    total = 0
    batch: list[Sequence[Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= chunk:
            connection.execute("BEGIN")
            connection.executemany(sql, batch)
            connection.execute("COMMIT")
            total += len(batch)
            batch = []
    if batch:
        connection.execute("BEGIN")
        connection.executemany(sql, batch)
        connection.execute("COMMIT")
        total += len(batch)
    return total


def _fingerprint_text(index: int) -> str:
    digest = hashlib.sha256(f"fp|{index}".encode()).hexdigest()
    return "AQAD" + (digest * 12)[:760]


@dataclass(slots=True)
class Built:
    """What the bulk phases need from each written track."""

    record_id: dict[int, int] = field(default_factory=dict)
    identity: dict[int, tuple[int, int, str]] = field(default_factory=dict)
    file_id: dict[int, tuple[int, int]] = field(default_factory=dict)  # (st_dev, st_ino)
    candidate: dict[int, str] = field(default_factory=dict)  # top candidate per track
    applied_candidate: dict[int, str] = field(default_factory=dict)
    runs: list[str] = field(default_factory=list)
    fingerprints: list[int] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)


def insert_library(
    connection: sqlite3.Connection,
    library: Path,
    plan: Plan,
    files: dict[int, tuple[int, int, str, dict[str, Any]]],
    gen: random.Random,
) -> Built:
    """Inventory, fingerprints, runs, candidates, evidence and cover facts."""

    from beatneat.application.cover_fact_reader import facts_from_picture
    from beatneat.db.compressed_text import encode
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.domain.library import CURRENT_METADATA_INSPECTION_VERSION

    built = Built()
    first_id = connection.execute("SELECT COALESCE(MAX(id), 0) FROM inventory_records").fetchone()[
        0
    ]
    first_fp = connection.execute("SELECT COALESCE(MAX(id), 0) FROM fingerprints").fetchone()[0]
    fingerprint_ids: dict[int, int] = {}
    fingerprint_rows = []
    for track in plan.tracks:
        if track.fingerprint_of is not None or track.kind in ("unreadable", "empty"):
            continue
        if track.kind == "not_started" and track.index % 3 == 0:
            continue
        fingerprint_ids[track.index] = first_fp + len(fingerprint_rows) + 1
        text = _fingerprint_text(track.index)
        fingerprint_rows.append(
            (
                fingerprint_ids[track.index],
                "chromaprint",
                "2",
                round(track.frames / FRAMES_PER_SECOND * 1000),
                encode(text),
                hashlib.sha256(text.encode()).hexdigest(),
                _stamp(_history_time(gen)),
            )
        )
    built.counts["fingerprints"] = _many(
        connection,
        "INSERT INTO fingerprints (id, algorithm, algorithm_version, duration_ms, "
        "fingerprint_payload, fingerprint_digest, generated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        fingerprint_rows,
    )
    for track in plan.tracks:
        if track.fingerprint_of is not None:
            fingerprint_ids[track.index] = fingerprint_ids[track.fingerprint_of]

    def inventory_rows() -> Iterator[tuple[Any, ...]]:
        for track in plan.tracks:
            record_id = first_id + track.index + 1
            built.record_id[track.index] = record_id
            path = library / track.relative
            discovered = _stamp(_history_time(gen))
            if track.fmt == "absent":
                size, mtime, sha, inspected = 4_000_000, 1_700_000_000 * 10**9, "", dict(track.tags)
                inspected.update(status="unavailable", artwork_count=1, duration_seconds=180.0)
            else:
                size, mtime, sha, inspected = files[track.index]
                built.identity[track.index] = (size, mtime, sha)
                built.file_id[track.index] = inspected["_file"]
            fingerprint_id = fingerprint_ids.get(track.index)
            identified = track.kind in (
                "clean",
                "proposal",
                "decided",
                "settled",
                "duplicate",
            ) and (fingerprint_id is not None)
            state = (
                "ambiguous"
                if track.kind in _WITH_CANDIDATES and track.candidates > 1
                else "identified"
                if identified
                else "unresolved"
                if track.kind == "unresolved"
                else "not_started"
            )
            review = "required" if track.kind == "proposal" else "not_ready"
            band = (
                "certain"
                if state == "identified"
                else "likely"
                if state == "ambiguous"
                else "unmatched"
            )
            yield (
                record_id,
                str(path),
                normalize_path(path),
                path.name,
                size,
                mtime,
                inspected.get("status") or "ok",
                inspected.get("error_message"),
                discovered,
                discovered,
                inspected.get("title"),
                inspected.get("artist"),
                inspected.get("album_artist"),
                inspected.get("album"),
                inspected.get("track_number"),
                inspected.get("track_total"),
                inspected.get("disc_number"),
                inspected.get("disc_total"),
                inspected.get("year"),
                inspected.get("date"),
                inspected.get("genre"),
                int(inspected.get("artwork_count") or 0),
                inspected.get("duration_seconds"),
                inspected.get("bitrate"),
                inspected.get("sample_rate"),
                inspected.get("channels"),
                "failed" if inspected.get("status") == "error" else "read",
                "ready" if fingerprint_id is not None else "not_started",
                None,
                track.frames / FRAMES_PER_SECOND if fingerprint_id is not None else None,
                discovered if fingerprint_id is not None else None,
                state,
                0.9 if state == "identified" else 0.7 if state == "ambiguous" else None,
                review,
                "No confident match" if state == "unresolved" else None,
                track.candidates if track.kind in _WITH_CANDIDATES else 0,
                discovered if state in ("identified", "ambiguous") else None,
                "completed" if state != "not_started" else "not_started",
                fingerprint_id,
                band,
                0.88 if band != "unmatched" else None,
                band,
                discovered,
                CURRENT_METADATA_INSPECTION_VERSION,
                inspected.get("header_duration_seconds"),
                2 if fingerprint_id is not None else None,
                1 if fingerprint_id is not None else 0,
            )

    built.counts["inventory_records"] = _many(
        connection,
        "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, error_message, discovered_at, inspected_at, title, artist, "
        "album_artist, album, track_number, track_total, disc_number, disc_total, year, date, "
        "genre, artwork_count, duration_seconds, bitrate, sample_rate, channels, metadata_state, "
        "fingerprint_state, fingerprint, fingerprint_duration_seconds, fingerprinted_at, "
        "identification_state, confidence_score, review_state, unresolved_reason, "
        "candidate_count, identified_at, provider_lookup_state, current_fingerprint_id, "
        "recording_confidence_band, release_confidence_score, release_confidence_band, "
        "pipeline_updated_at, metadata_inspection_version, header_duration_seconds, "
        "fingerprint_engine_version, fingerprint_shared) VALUES (" + ",".join("?" * 47) + ")",
        inventory_rows(),
    )
    _runs_and_candidates(connection, plan, built, fingerprint_ids, gen)
    # Cover facts: every file's front picture (read from the image the file embeds).
    facts_cache: dict[int, Any] = {}

    def cover_rows() -> Iterator[tuple[Any, ...]]:
        read_at = NOW.strftime("%Y-%m-%dT%H:%M:%S.%f") + "+00:00"
        for track in plan.tracks:
            if track.index not in built.identity or track.fmt not in ("mp3", "flac"):
                continue
            size, mtime, _sha = built.identity[track.index]
            if track.cover is None:
                yield (
                    built.record_id[track.index],
                    size,
                    mtime,
                    1,
                    "no_picture",
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    "scan",
                    read_at,
                )
                continue
            facts = facts_cache.get(track.cover)
            if facts is None:
                facts = facts_cache[track.cover] = facts_from_picture(
                    cover_image(track.cover), "image/png"
                )
            yield (
                built.record_id[track.index],
                size,
                mtime,
                1,
                "picture",
                facts.width,
                facts.height,
                facts.byte_count,
                facts.mime_type,
                facts.sha256,
                facts.fingerprint,
                "scan",
                read_at,
            )

    built.counts["cover_facts"] = _many(
        connection,
        "INSERT INTO cover_facts (inventory_record_id, size_bytes, modified_time_ns, "
        "facts_version, status, width, height, byte_count, mime_type, sha256, fingerprint, "
        "source, read_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        cover_rows(),
    )
    return built


def _runs_and_candidates(
    connection: sqlite3.Connection,
    plan: Plan,
    built: Built,
    fingerprint_ids: dict[int, int],
    gen: random.Random,
) -> None:
    from beatneat.application.identification_service import IDENTIFICATION_RESOLVER_VERSION

    runs: list[tuple[Any, ...]] = []
    candidates: list[tuple[Any, ...]] = []
    evidence: list[tuple[Any, ...]] = []
    current_run: list[tuple[str, int]] = []
    policy = "conservative-v4-earliest-keep-featuring"
    for track in plan.tracks:
        fingerprint_id = fingerprint_ids.get(track.index)
        if fingerprint_id is None or track.kind in ("not_started", "unavailable"):
            continue
        record_id = built.record_id[track.index]
        size, mtime, _sha = built.identity.get(track.index, (1, 1, ""))
        created = _history_time(gen)
        wanted = track.candidates if track.kind in _WITH_CANDIDATES else 0
        disposition = (
            "review_required"
            if wanted
            else "unresolved"
            if track.kind == "unresolved"
            else "current_metadata"
        )
        run_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
        runs.append(
            (
                run_id,
                record_id,
                fingerprint_id,
                size,
                mtime,
                IDENTIFICATION_RESOLVER_VERSION,
                policy,
                "completed",
                disposition,
                f"{disposition.replace('_', ' ')}",
                _stamp(created),
                _stamp(created),
                _stamp(created + timedelta(seconds=4)),
            )
        )
        current_run.append((run_id, record_id))
        clean = track.clean
        options = wanted + (1 if track.applied else 0)
        for rank in range(1, options + 1):
            candidate_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
            applied = track.applied and rank == options
            status = "applied" if applied else "proposed"
            album = (
                clean.get("album")
                if rank == 1 or applied
                else f"{clean.get('album')} (Deluxe Edition)"
            )
            score = round(0.97 - 0.08 * (rank - 1) - gen.random() * 0.1, 3)
            release = _mbid("release", clean.get("album_artist"), album)
            band = "certain" if score > 0.9 else "likely"
            candidates.append(
                (
                    candidate_id,
                    record_id,
                    "acoustid+musicbrainz",
                    _mbid("recording", clean.get("artist"), clean.get("title")),
                    release,
                    clean.get("title") or "Untitled",
                    clean.get("artist") or "Unknown",
                    album,
                    _mbid("group", clean.get("album_artist"), clean.get("album")),
                    clean.get("date"),
                    clean.get("date"),
                    status,
                    "AcoustID fingerprint match; MusicBrainz recording and release; the tags "
                    "differ from the release's title and artist spelling.",
                    _stamp(created),
                    run_id,
                    score,
                    band,
                    score,
                    band,
                    clean.get("genre"),
                    clean.get("album_artist"),
                    clean.get("track_number"),
                    clean.get("track_total"),
                    clean.get("disc_number"),
                    clean.get("disc_total"),
                    score,
                    1 if applied else rank,
                )
            )
            if rank == 1 and not applied:
                built.candidate[track.index] = candidate_id
            if applied:
                built.applied_candidate[track.index] = candidate_id
            for source, kind, weight in (
                ("AcoustID", "fingerprint", 0.45),
                ("MusicBrainz", "recording", 0.3),
                ("Existing tags", "metadata_similarity", 0.15),
                ("MusicBrainz", "release_chronology", 0.1),
            )[: 4 if rank == 1 else 1]:
                evidence.append(
                    (
                        candidate_id,
                        source,
                        kind,
                        1,
                        weight,
                        f"{source} {kind.replace('_', ' ')} agrees.",
                        _stamp(created),
                    )
                )
    built.counts["identification_runs"] = _many(
        connection,
        "INSERT INTO identification_runs (id, inventory_record_id, fingerprint_id, "
        "source_size_bytes, source_modified_time_ns, resolver_version, scoring_policy_version, "
        "status, final_disposition, summary, created_at, started_at, completed_at) VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        runs,
    )
    built.counts["identification_candidates"] = _many(
        connection,
        "INSERT INTO identification_candidates (id, inventory_record_id, provider, "
        "provider_recording_id, provider_release_id, title, artist, album, release_group_id, "
        "release_date, original_release_date, status, query_summary, retrieved_at, "
        "identification_run_id, confidence_score, recording_confidence_band, "
        "release_confidence_score, release_confidence_band, genre, album_artist, "
        "release_track_number, release_track_total, release_disc_number, release_disc_total, "
        "recording_confidence_score, rank) VALUES (" + ",".join("?" * 27) + ")",
        candidates,
    )
    built.counts["candidate_evidence"] = _many(
        connection,
        "INSERT INTO candidate_evidence (candidate_id, source, kind, supports, weight, summary, "
        "retrieved_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        evidence,
    )
    _many(
        connection,
        "UPDATE inventory_records SET current_identification_run_id = ? WHERE id = ?",
        current_run,
    )
    built.runs = [run_id for run_id, _record in current_run]
    built.fingerprints = sorted(set(fingerprint_ids.values()))


# --------------------------------------------------------------------------------------------
# History: review decisions, file Apply transactions, cover writes
# --------------------------------------------------------------------------------------------

_APPLY_STEPS: Final = (
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "COMMITTED",
)
_MOVED_STEPS: Final = (
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "TARGET_PROMOTED",
    "SOURCE_REMOVAL_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "COMMITTED",
)


def _random_sha(gen: random.Random) -> str:
    return f"{gen.getrandbits(256):064x}"


def file_apply_rows(
    track: Track,
    library: Path,
    backups: Path,
    record_id: int,
    candidate_id: str,
    identity: tuple[int, int, str],
    when: datetime,
    gen: random.Random,
    backup_bytes: bytes | None = None,
) -> tuple[tuple[Any, ...], tuple[Any, ...], list[tuple[Any, ...]]]:
    """One committed file Apply: its decision row, execution snapshot and events.

    With ``backup_bytes`` the Apply stays undoable: its backup file (the file as it was before,
    those bytes) is written where the manifest names it."""

    from beatneat.application.metadata_mutation import _intent_payload, _payload
    from beatneat.application.mutation_plan import (
        MutationAuthorization,
        SourceIdentity,
        build_mutation_manifest,
        serialize_mutation_manifest,
    )
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.db.compressed_text import encode
    from beatneat.db.models import file_event_lookup_fields

    clean = track.clean
    decision_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
    batch_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
    current = library / track.relative
    source = library / track.moved_from if track.moved_from else current
    size, mtime, after_sha = identity
    before = SourceIdentity(
        path=source,
        size_bytes=len(backup_bytes) if backup_bytes else max(1, size + gen.randint(-200, 200)),
        modified_time_ns=mtime - gen.randint(10**12, 10**15),
        sha256_hex=hashlib.sha256(backup_bytes).hexdigest() if backup_bytes else _random_sha(gen),
    )
    values = ManagedID3Values(
        title=clean["title"],
        artist=clean["artist"],
        album_artist=clean["album_artist"],
        album=clean["album"],
        track_number=clean["track_number"],
        track_total=clean["track_total"],
        disc_number=clean["disc_number"],
        disc_total=clean["disc_total"],
        date=clean["date"],
        genre=clean["genre"],
    )
    manifest = build_mutation_manifest(
        decision_id=decision_id,
        source=before,
        managed_values=values,
        library_root=library,
        target_relative_path=PureWindowsPath(*track.relative.parts),
        backup_root=backups,
    )
    if backup_bytes:
        manifest.backup_path.parent.mkdir(parents=True, exist_ok=True)
        manifest.backup_path.write_bytes(backup_bytes)
        os.utime(manifest.backup_path, ns=(before.modified_time_ns, before.modified_time_ns))
    authorization = MutationAuthorization(
        manifest_id=manifest.manifest_id,
        apply_authorized=True,
        source_removal_authorized=manifest.requires_source_removal,
        review_candidate_id=candidate_id,
    )
    after = SourceIdentity(
        path=current, size_bytes=size, modified_time_ns=mtime, sha256_hex=after_sha
    )
    common = {
        "manifest": manifest,
        "authorization": authorization,
        "source": source,
        "target": manifest.target_path,
        "backup": manifest.backup_path,
        "staged": manifest.staging_path,
        "before": before,
    }
    intent = _intent_payload(**common)
    payload = _payload(**common, after=after)
    decided = when - timedelta(minutes=gen.randint(1, 600))
    decision = (
        decision_id,
        batch_id,
        record_id,
        candidate_id,
        str(source),
        "approved",
        None,
        "acoustid+musicbrainz",
        _mbid("recording", clean["artist"], clean["title"]),
        _mbid("release", clean["album_artist"], clean["album"]),
        clean["title"],
        clean["artist"],
        clean["album"],
        0.93,
        decided.strftime("%Y-%m-%d %H:%M:%S.%f"),
        clean["date"],
        clean["genre"],
        "full_auto" if gen.random() < 0.09 else "manual",
    )
    document = serialize_mutation_manifest(manifest)
    snapshot = (
        manifest.manifest_id,
        decision_id,
        candidate_id,
        str(source),
        encode(document),
        1,
        1 if manifest.requires_source_removal else 0,
        _stamp(decided),
    )
    operation_id = uuid.UUID(int=gen.getrandbits(128), version=4).hex
    steps = _MOVED_STEPS if manifest.requires_source_removal else _APPLY_STEPS
    events = []
    committed = when + timedelta(seconds=2)
    for number, event_type in enumerate(steps, start=1):
        body = dict(intent if number == 1 else payload)
        if event_type in (
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
            "COMMITTED",
        ):
            body["filesystem_committed_at"] = committed.isoformat()
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        fields = file_event_lookup_fields(text)
        stored = encode(text)
        compressed = isinstance(stored, bytes)
        events.append(
            (
                operation_id,
                number,
                None,
                "file_apply",
                event_type,
                None if compressed else stored,
                _stamp(when + timedelta(milliseconds=300 * number)),
                stored if compressed else None,
                fields["manifest_decision_id"],
                fields["before_size_bytes"],
                fields["before_sha256"],
            )
        )
    return decision, snapshot, events


def artwork_apply_rows(
    track: Track,
    library: Path,
    backups: Path,
    candidate_id: str,
    identity: tuple[int, int, str],
    when: datetime,
    gen: random.Random,
    file_id: tuple[int, int] = (1, 1),
    backup_bytes: bytes | None = None,
) -> tuple[tuple[Any, ...], tuple[Any, ...], list[tuple[Any, ...]]]:
    """One committed cover write: its authorization, execution snapshot and events (``after``
    is the file as it is now; with ``backup_bytes`` its backup is written, so it is undoable)."""

    from beatneat.application.artwork_mutation import (
        ArtworkMutationAuthorization,
        ArtworkProvenance,
        FileIdentity,
        _event_payload,
    )
    from beatneat.db.artwork_execution_repository import serialize_artwork_execution_snapshot
    from beatneat.db.compressed_text import encode
    from beatneat.db.models import artwork_event_lookup_fields

    source = library / track.relative
    size, mtime, after_sha = identity
    decision_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
    release = _mbid("release", track.clean.get("album_artist"), track.clean.get("album"))
    image = f"{gen.getrandbits(40)}"
    provenance = ArtworkProvenance(
        provider_key="coverartarchive",
        provider_name="Cover Art Archive",
        candidate_id=f"caa-{release}-{image}",
        context_id=candidate_id,
        expected_url=f"https://coverartarchive.org/release/{release}/{image}.jpg",
        final_url=f"https://coverartarchive.org/release/{release}/{image}.jpg",
        payload_sha256=hashlib.sha256(cover_image(track.cover or 0)).hexdigest(),
    )
    authorization = ArtworkMutationAuthorization(
        decision_id=decision_id, review_candidate_id=candidate_id, apply_authorized=True
    )
    operation_id = uuid.UUID(int=gen.getrandbits(128), version=4).hex
    backup = backups / "artwork" / operation_id / source.name
    staged = source.with_name(f".{source.stem}.{operation_id[:12]}.art-stage{source.suffix}")
    before = FileIdentity(
        size_bytes=len(backup_bytes) if backup_bytes else max(1, size - 2000),
        modified_time_ns=mtime - 10**13,
        sha256=hashlib.sha256(backup_bytes).hexdigest() if backup_bytes else _random_sha(gen),
        device_id=file_id[0],
        file_id=gen.getrandbits(40),
    )
    after = FileIdentity(
        size_bytes=size,
        modified_time_ns=mtime,
        sha256=after_sha,
        device_id=file_id[0],
        file_id=file_id[1],
    )
    if backup_bytes:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(backup_bytes)
        os.utime(backup, ns=(before.modified_time_ns, before.modified_time_ns))
    authorized = when - timedelta(minutes=gen.randint(1, 300))
    authorization_row = (decision_id, candidate_id, str(source), _stamp(authorized))
    snapshot = (
        decision_id,
        candidate_id,
        str(source),
        encode(
            serialize_artwork_execution_snapshot(
                source=source, provenance=provenance, authorization=authorization
            )
        ),
        1,
        _stamp(authorized),
    )
    events = []
    for number, event_type in enumerate(_APPLY_STEPS, start=1):
        body = _event_payload(
            source=source,
            backup=backup,
            staged=staged,
            before=before,
            after=None if number == 1 else after,
            provenance=provenance,
            authorization=authorization,
        )
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        fields = artwork_event_lookup_fields(text)
        stored = encode(text)
        compressed = isinstance(stored, bytes)
        events.append(
            (
                operation_id,
                number,
                None,
                "artwork_apply",
                event_type,
                None if compressed else stored,
                _stamp(when + timedelta(milliseconds=250 * number)),
                stored if compressed else None,
                fields["review_decision_id"],
                fields["before_size_bytes"],
                fields["before_sha256"],
            )
        )
    return authorization_row, snapshot, events


_DECISION_SQL: Final = (
    "INSERT INTO review_decisions (id, batch_id, inventory_record_id, candidate_id, path, "
    "decision, reason, provider, provider_recording_id, provider_release_id, proposed_title, "
    "proposed_artist, proposed_album, confidence_score, decided_at, proposed_date, "
    "proposed_genre, origin) VALUES (" + ",".join("?" * 18) + ")"
)
_SNAPSHOT_SQL: Final = (
    "INSERT INTO review_execution_snapshots (manifest_id, decision_id, candidate_id, "
    "source_path, manifest_document, apply_authorized, source_removal_authorized, created_at) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
)
_FILE_EVENT_SQL: Final = (
    "INSERT INTO file_transaction_events (operation_id, event_index, parent_operation_id, "
    "transaction_kind, event_type, payload_document, occurred_at, payload_compressed, "
    "manifest_decision_id, before_size_bytes, before_sha256) VALUES (" + ",".join("?" * 11) + ")"
)
_ART_AUTH_SQL: Final = (
    "INSERT INTO artwork_authorizations (id, candidate_id, source_path, authorized_at) VALUES "
    "(?, ?, ?, ?)"
)
_ART_SNAPSHOT_SQL: Final = (
    "INSERT INTO artwork_execution_snapshots (decision_id, candidate_id, source_path, "
    "snapshot_document, apply_authorized, created_at) VALUES (?, ?, ?, ?, ?, ?)"
)
_ART_EVENT_SQL: Final = (
    "INSERT INTO artwork_transaction_events (operation_id, event_index, parent_operation_id, "
    "transaction_kind, event_type, payload_document, occurred_at, payload_compressed, "
    "review_decision_id, before_size_bytes, before_sha256) VALUES (" + ",".join("?" * 11) + ")"
)


UNDOABLE_FILE_APPLIES: Final = 150
UNDOABLE_COVER_WRITES: Final = 50


def _before_bytes(track: Track, *, cover: bool = True) -> bytes:
    """The file as it was before a recorded write: untidy tags, or no cover."""

    gen = random.Random(track.index * 31)
    before = Track(
        index=track.index,
        relative=track.relative,
        fmt=track.fmt,
        tags=_untidy_tags(gen, track.clean, False) if cover else dict(track.tags),
        clean=track.clean,
        cover=track.cover if cover else None,
        frames=track.frames,
        kind=track.kind,
    )
    data = file_bytes(before)
    assert data is not None
    return data


def insert_history(
    connection: sqlite3.Connection,
    library: Path,
    backups: Path,
    plan: Plan,
    built: Built,
    gen: random.Random,
    guarded: int,
) -> None:
    """The applies and cover writes, the decisions that waited, the first ``guarded`` of each
    with every guard active."""

    def write(transactions: Sequence[tuple[Any, Any, list[Any]]], sqls: Sequence[str]) -> None:
        if not transactions:
            return
        connection.execute("BEGIN")
        connection.executemany(sqls[0], [first for first, _second, _events in transactions])
        connection.executemany(sqls[1], [second for _first, second, _events in transactions])
        connection.executemany(sqls[2], [row for *_head, events in transactions for row in events])
        connection.execute("COMMIT")

    def load(
        transactions: Iterator[tuple[Any, Any, list[Any]]],
        sqls: Sequence[str],
        tables: Sequence[str],
        name: str,
    ) -> None:
        # The first transactions with every guard active: proof the shape passes the schema.
        head = [item for _number, item in zip(range(guarded), transactions, strict=False)]
        write(head, sqls)
        built.counts[f"guarded_{name}"] = len(head)
        with suspended_triggers(connection, tables):
            batch: list[tuple[Any, Any, list[Any]]] = []
            for item in transactions:
                batch.append(item)
                if len(batch) >= 2_000:
                    write(batch, sqls)
                    batch = []
            write(batch, sqls)

    applies = [t for t in plan.tracks if t.applied and t.index in built.applied_candidate]
    times = sorted(_history_time(gen) for _ in applies)
    # The newest Applies stay undoable (a backup of the file as it was), as production's are.
    undoable = [t.index for t in applies if not t.artwork_applied and t.fmt in ("mp3", "flac")]
    newest_files = set(undoable[-UNDOABLE_FILE_APPLIES:])
    load(
        (
            file_apply_rows(
                track,
                library,
                backups,
                built.record_id[track.index],
                built.applied_candidate[track.index],
                built.identity[track.index],
                when,
                gen,
                backup_bytes=_before_bytes(track) if track.index in newest_files else None,
            )
            for track, when in zip(applies, times, strict=True)
        ),
        (_DECISION_SQL, _SNAPSHOT_SQL, _FILE_EVENT_SQL),
        ("review_decisions", "review_execution_snapshots", "file_transaction_events"),
        "file_applies",
    )
    built.counts["file_apply_operations"] = len(applies)

    covers = [
        t
        for t in plan.tracks
        if t.artwork_applied
        and t.index in built.identity
        and (t.index in built.applied_candidate or t.index in built.candidate)
    ]
    cover_times = sorted(_history_time(gen) for _ in covers)
    undoable_covers = [t.index for t in covers if not t.applied and t.fmt in ("mp3", "flac")]
    newest_covers = set(undoable_covers[-UNDOABLE_COVER_WRITES:])
    load(
        (
            artwork_apply_rows(
                track,
                library,
                backups,
                built.applied_candidate.get(track.index) or built.candidate[track.index],
                built.identity[track.index],
                when,
                gen,
                file_id=built.file_id[track.index],
                backup_bytes=_before_bytes(track, cover=False)
                if track.index in newest_covers
                else None,
            )
            for track, when in zip(covers, cover_times, strict=True)
        ),
        (_ART_AUTH_SQL, _ART_SNAPSHOT_SQL, _ART_EVENT_SQL),
        ("artwork_authorizations", "artwork_execution_snapshots", "artwork_transaction_events"),
        "artwork_applies",
    )
    built.counts["artwork_apply_operations"] = len(covers)

    # Decisions of proposals that no longer wait: approved (not yet applied) or kept unresolved.
    decided = [t for t in plan.tracks if t.kind == "decided" and t.index in built.candidate]
    # Production's open decisions: 198 approved, 387 kept as is.
    kept_share = 387 / (198 + 387)

    states: list[tuple[str, int]] = []

    def decision_rows() -> Iterator[tuple[Any, ...]]:
        for track in decided:
            clean = track.clean
            keep = gen.random() < kept_share
            states.append(("rejected" if keep else "approved", built.record_id[track.index]))
            yield (
                str(uuid.UUID(int=gen.getrandbits(128), version=4)),
                str(uuid.UUID(int=gen.getrandbits(128), version=4)),
                built.record_id[track.index],
                built.candidate[track.index],
                str(library / track.relative),
                "kept_unresolved" if keep else "approved",
                "Kept as is: the tags are right." if keep else None,
                "acoustid+musicbrainz",
                None,
                None,
                clean["title"],
                clean["artist"],
                clean["album"],
                0.9,
                _history_time(gen).strftime("%Y-%m-%d %H:%M:%S.%f"),
                clean["date"],
                clean["genre"],
                "manual",
            )

    built.counts["open_decisions"] = _many(connection, _DECISION_SQL, decision_rows())
    # Only the open decisions change a track's Review state (an applied track's decision is
    # history: the track stays not ready).
    _many(connection, "UPDATE inventory_records SET review_state = ? WHERE id = ?", states)


def insert_other(
    connection: sqlite3.Connection, root: Path, plan: Plan, built: Built, gen: random.Random
) -> None:
    """Activity events, unsupported files."""

    from beatneat.db.inventory_scope import normalize_path

    library = root / "media" / LIBRARY
    kinds = (
        ("plex_sync", 0.75),
        ("full_auto", 0.12),
        ("metadata_apply", 0.1),
        ("research", 0.012),
        ("artwork_embed", 0.004),
        ("tool_run", 0.003),
        ("bulk_apply", 0.001),
    )
    total = round(
        len(plan.tracks)
        * PRODUCTION["workflow_activity_events"]
        / (PRODUCTION["tracks_ok"] + PRODUCTION["unavailable"])
    )
    sample = [t for t in plan.tracks if t.index in built.identity]

    def workflow_rows() -> Iterator[tuple[Any, ...]]:
        written = 0
        while written < total:
            roll, kind = gen.random(), "plex_sync"
            for name, share in kinds:
                if roll < share:
                    kind = name
                    break
                roll -= share
            operation_id = uuid.UUID(int=gen.getrandbits(128), version=4).hex
            when = _history_time(gen)
            path = str(library / gen.choice(sample).relative)
            yield (
                operation_id,
                0,
                kind,
                "STARTED",
                path,
                f"{kind.replace('_', ' ').capitalize()} started.",
                _stamp(when),
            )
            yield (
                operation_id,
                1,
                kind,
                "COMPLETED",
                path,
                f"{kind.replace('_', ' ').capitalize()} finished.",
                _stamp(when + timedelta(seconds=gen.randint(1, 900))),
            )
            written += 2

    built.counts["workflow_activity_events"] = _many(
        connection,
        "INSERT INTO workflow_activity_events (operation_id, event_index, operation_kind, "
        "event_type, source_path, message, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        workflow_rows(),
    )
    folder = library / "_Unsupported"
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for number in range(max(4, len(plan.tracks) // 1500)):
        suffix = (".aif", ".dsf", ".mka", ".ac3")[number % 4]
        path = folder / f"unsupported {number:04d}{suffix}"
        path.write_bytes(b"\x00synthetic unsupported audio" + bytes(64))
        stat = path.stat()
        seen = _history_time(gen).isoformat()
        rows.append(
            (
                str(path),
                normalize_path(path),
                suffix,
                stat.st_size,
                stat.st_mtime_ns,
                None,
                "present",
                seen,
                seen,
                None,
            )
        )
    built.counts["unsupported_media_files"] = _many(
        connection,
        "INSERT INTO unsupported_media_files (path, normalized_path, suffix, size_bytes, "
        "modified_time_ns, content, status, first_seen_at, last_seen_at, scan_job_id) VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


_PROVIDER_KINDS: Final = (
    ("acoustid", "fingerprint"),
    ("musicbrainz", "recording"),
    ("musicbrainz", "release"),
    ("coverartarchive", "artwork"),
    ("musicbrainz", "recording_search"),
    ("discogs", "release"),
)
_JOB_STATUS: Final = (
    ("succeeded", 0.6),
    ("no_match", 0.25),
    ("failed_terminal", 0.05),
    ("failed_retryable", 0.02),
    ("blocked", 0.01),
    ("queued", 0.04),
    ("superseded", 0.03),
)


def _pick(gen: random.Random, choices: Sequence[tuple[str, float]]) -> str:
    roll = gen.random()
    for value, share in choices:
        if roll < share:
            return value
        roll -= share
    return choices[-1][0]


def insert_providers(
    connection: sqlite3.Connection, rows: int, built: Built, gen: random.Random
) -> None:
    """Provider lookup jobs, attempts and cache entries at production's rate per track (the
    cache answers are kept short: about 500 bytes instead of production's several KB)."""

    if not built.fingerprints or not built.runs:
        return
    per_row = rows / 190_678
    jobs = round(876_577 * per_row)
    attempts = round(1_050_555 * per_row)
    entries = round(730_773 * per_row * 0.5)
    answer = json.dumps({"recordings": [{"id": "synthetic", "title": "x" * 420}]})

    def cache_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(entries):
            retrieved = _history_time(gen)
            provider, kind = _PROVIDER_KINDS[index % len(_PROVIDER_KINDS)]
            yield (
                index + 1,
                provider,
                f"https://{provider}.invalid/ws/2/{kind}/{uuid.UUID(int=index + 7)}?inc=all",
                answer,
                _stamp(retrieved),
                None if index % 10 == 0 else _stamp(retrieved + timedelta(days=180)),
            )

    built.counts["provider_cache_entries"] = _many(
        connection,
        "INSERT INTO provider_cache_entries (id, provider, cache_key, payload, retrieved_at, "
        "expires_at) VALUES (?, ?, ?, ?, ?, ?)",
        cache_rows(),
    )
    job_ids: list[str] = []

    def job_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(jobs):
            fingerprint = built.fingerprints[index % len(built.fingerprints)]
            provider, kind = _PROVIDER_KINDS[
                (index // len(built.fingerprints)) % len(_PROVIDER_KINDS)
            ]
            status = _pick(gen, _JOB_STATUS)
            failed = status.startswith("failed") or status == "blocked"
            when = _stamp(_history_time(gen))
            job_id = str(uuid.UUID(int=gen.getrandbits(128), version=4))
            job_ids.append(job_id)
            yield (
                job_id,
                fingerprint,
                provider,
                kind,
                hashlib.sha256(f"{fingerprint}|{index}".encode()).hexdigest(),
                f"{provider} {kind} lookup",
                status,
                1,
                None,
                503 if failed else 200,
                "Service unavailable" if failed else None,
                (index % entries) + 1 if status == "succeeded" and entries else None,
                when,
                when,
            )

    built.counts["provider_lookup_jobs"] = _many(
        connection,
        "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, lookup_key, "
        "request_summary, status, attempt_count, next_attempt_at, last_http_status, last_error, "
        "cache_entry_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        job_rows(),
    )

    def attempt_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(attempts):
            failed = gen.random() < 0.08
            when = _stamp(_history_time(gen))
            yield (
                str(uuid.UUID(int=gen.getrandbits(128), version=4)),
                built.runs[index % len(built.runs)],
                job_ids[index % len(job_ids)],
                "failed_retryable" if failed else "succeeded",
                503 if failed else 200,
                "HTTP 503: the provider did not answer." if failed else None,
                when,
                when,
            )

    built.counts["provider_lookup_attempts"] = _many(
        connection,
        "INSERT INTO provider_lookup_attempts (id, identification_run_id, provider_lookup_job_id, "
        "status, http_status, error, created_at, completed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        attempt_rows(),
    )


def insert_reviewer_decisions(database: Path, plan: Plan, built: Built, gen: random.Random) -> None:
    """Reviewer decisions through the application's own repository (keep, hold, reject)."""

    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository

    total = round(
        len(built.identity) * PRODUCTION["reviewer_decisions"] / PRODUCTION["tracks_ok"] * 0.5
    )
    pool = [
        t
        for t in plan.tracks
        if t.index in built.identity and t.kind in ("proposal", "clean", "decided", "settled")
    ]
    chosen = gen.sample(pool, min(total, len(pool)))
    engine = create_database(database)
    factory = create_session_factory(engine)
    written = 0
    try:
        for start in range(0, len(chosen), 1_000):
            with factory.begin() as session:
                repository = ReviewerDecisionRepository(session)
                for track in chosen[start : start + 1_000]:
                    record = session.get(InventoryRecordModel, built.record_id[track.index])
                    if record is None:
                        continue
                    roll = gen.random()
                    if roll < 0.45:
                        repository.record(
                            record, kind="keep", note="The tags are right as they are."
                        )
                    elif roll < 0.8:
                        repository.record(
                            record, kind="hold", note="Hold for a listen before deciding."
                        )
                    else:
                        release = _mbid(
                            "release",
                            track.clean.get("album_artist"),
                            f"{track.clean.get('album')} (Deluxe Edition)",
                        )
                        repository.record(
                            record, kind="reject", note="Not this edition.", release_id=release
                        )
                    written += 1
    finally:
        engine.dispose()
    built.counts["reviewer_decisions"] = written


# --------------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------------


def _validate_root(root: Path, allow_anywhere: bool) -> Path:
    root = root.absolute()
    if not root.name.startswith(ROOT_PREFIX):
        raise SystemExit(f"refused: the sandbox root's name starts with {ROOT_PREFIX}")
    if root.exists():
        raise SystemExit(f"refused: {root} exists; give a new root")
    parent = os.path.normcase(str(ALLOWED_PARENT))
    if not allow_anywhere and not os.path.normcase(str(root)).startswith(parent + os.sep):
        raise SystemExit(f"refused: the sandbox must be inside {ALLOWED_PARENT}")
    return root


def _folder_size(folder: Path) -> tuple[int, int]:
    files = size = 0
    for current, _dirs, names in os.walk(folder):
        for name in names:
            files += 1
            with contextlib.suppress(OSError):
                size += os.stat(os.path.join(current, name)).st_size
    return files, size


def build(
    root: Path, *, tracks: int, seed: int, workers: int, guarded: int, history: float = 1.0
) -> dict[str, Any]:
    """Build the sandbox; return the report (also written to ``scale-sandbox.json``)."""

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.db.engine import create_database

    timings: dict[str, float] = {}
    started = time.perf_counter()

    def phase(name: str, since: float) -> float:
        now = time.perf_counter()
        timings[name] = round(now - since, 1)
        print(f"{name}: {timings[name]} s", flush=True)
        return now

    mark = started
    seeded = seed_synthetic_uat(root)
    mark = phase("seed_uat", mark)
    gen = random.Random(seed)
    plan = plan_library(tracks, seed)
    if history != 1.0:
        for track in plan.tracks:
            track.applied = track.applied and gen.random() < history
            track.artwork_applied = track.artwork_applied and gen.random() < history
    mark = phase("plan", mark)
    library = seeded.media_directory / LIBRARY
    library.mkdir()
    chunks = [plan.tracks[start : start + 1_000] for start in range(0, len(plan.tracks), 1_000)]
    files: dict[int, tuple[int, int, str, dict[str, Any]]] = {}
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(write_chunk, [str(library)] * len(chunks), chunks):
                for index, size, mtime, sha, inspected in result:
                    files[index] = (size, mtime, sha, inspected)
    else:
        for chunk in chunks:
            for index, size, mtime, sha, inspected in write_chunk(str(library), chunk):
                files[index] = (size, mtime, sha, inspected)
    mark = phase("files", mark)
    database = seeded.app_paths.database_path
    fresh_dir = root / "sweep-profile" / "fresh-schema"
    fresh_dir.mkdir(parents=True)
    fresh_engine = create_database(fresh_dir / "fresh.sqlite3")
    fresh_engine.dispose()
    connection = _connect(database)
    seeded_schema = _schema(connection)
    try:
        with suspended_triggers(
            connection, ("inventory_records", "identification_candidates", "cover_facts")
        ):
            built = insert_library(connection, library, plan, files, gen)
        mark = phase("library_rows", mark)
        insert_history(connection, library, seeded.backup_directory, plan, built, gen, guarded)
        mark = phase("history", mark)
        insert_other(connection, root, plan, built, gen)
        insert_providers(connection, len(plan.tracks), built, gen)
        connection.execute("UPDATE data_generations SET generation = generation + 1")
        mark = phase("other_rows", mark)
    finally:
        connection.close()
    insert_reviewer_decisions(database, plan, built, gen)
    mark = phase("reviewer_decisions", mark)
    connection = _connect(database)
    try:
        connection.execute("ANALYZE")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        # The bulk load left the schema exactly as create_database made it (the suspended
        # triggers are back), and it matches a fresh database's (items in any order).
        same_as_seeded = _schema(connection) == seeded_schema
        fresh = sqlite3.connect(fresh_dir / "fresh.sqlite3")
        same_as_fresh = same_schema_ignoring_item_order(fresh, connection)
        fresh.close()
        same_schema = same_as_seeded and same_as_fresh
        counts = {
            name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        shape = {
            "inventory_status": dict(
                connection.execute(
                    "SELECT status, COUNT(*) FROM inventory_records GROUP BY 1"
                ).fetchall()
            ),
            "review_state": dict(
                connection.execute(
                    "SELECT review_state, COUNT(*) FROM inventory_records GROUP BY 1"
                ).fetchall()
            ),
            "with_candidates": connection.execute(
                "SELECT COUNT(*) FROM inventory_records WHERE candidate_count > 0"
            ).fetchone()[0],
            "zero_length": connection.execute(
                "SELECT COUNT(*) FROM inventory_records WHERE size_bytes = 0"
            ).fetchone()[0],
            "duplicate_fingerprint_groups": connection.execute(
                "SELECT COUNT(*) FROM (SELECT current_fingerprint_id FROM inventory_records WHERE "
                "current_fingerprint_id IS NOT NULL AND status = 'ok' GROUP BY 1 "
                "HAVING COUNT(*) > 1)"
            ).fetchone()[0],
            "various_artists_tracks": connection.execute(
                "SELECT COUNT(*) FROM inventory_records WHERE album_artist = 'Various Artists'"
            ).fetchone()[0],
            "multi_disc_tracks": connection.execute(
                "SELECT COUNT(*) FROM inventory_records WHERE disc_total > 1"
            ).fetchone()[0],
            "distinct_genres": connection.execute(
                "SELECT COUNT(DISTINCT genre) FROM inventory_records"
            ).fetchone()[0],
            "distinct_album_artists": connection.execute(
                "SELECT COUNT(DISTINCT album_artist) FROM inventory_records"
            ).fetchone()[0],
        }
    finally:
        connection.close()
    guard = scan_sandbox_paths(database, root)
    mark = phase("verify", mark)
    media_files, media_bytes = _folder_size(seeded.media_directory)
    report = {
        "root": str(root),
        "database": str(database),
        "seed": seed,
        "tracks_requested": tracks,
        "files_written": len(files),
        "media_files": media_files,
        "media_bytes": media_bytes,
        "database_bytes": database.stat().st_size,
        "schema_identical_to_seeded": same_as_seeded,
        "schema_matches_fresh": same_as_fresh,
        "schema_identical_to_fresh": same_schema,
        "path_guard": {k: guard[k] for k in ("paths_checked", "outside")},
        "counts": counts,
        "shape": shape,
        "built": dict(built.counts),
        "timings_s": timings,
        "total_s": round(time.perf_counter() - started, 1),
        "production": {k: v for k, v in PRODUCTION.items() if not k.endswith("_ratio")},
    }
    with open(root / "scale-sandbox.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1, default=str)
    if not same_schema or guard["outside"]:
        raise SystemExit("the sandbox failed its checks; see scale-sandbox.json")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path)
    parser.add_argument("--tracks", type=int, default=300_000)
    parser.add_argument("--seed", type=int, default=835)
    parser.add_argument("--workers", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)))
    parser.add_argument(
        "--guarded", type=int, default=300, help="transactions inserted with every guard"
    )
    parser.add_argument(
        "--history", type=float, default=1.0, help="scale the applies and cover writes"
    )
    parser.add_argument("--allow-anywhere", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--check-paths", action="store_true", help="only run the path guard on ROOT"
    )
    args = parser.parse_args(argv)
    if args.check_paths:
        from beatneat.config import AppPaths

        result = scan_sandbox_paths(
            AppPaths.from_base(args.root.absolute()).database_path, args.root.absolute()
        )
        print(json.dumps({k: result[k] for k in ("paths_checked", "outside")}, indent=1))
        return 1 if result["outside"] else 0
    root = _validate_root(args.root, args.allow_anywhere)
    report = build(
        root,
        tracks=args.tracks,
        seed=args.seed,
        workers=args.workers,
        guarded=args.guarded,
        history=args.history,
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "files_written",
                    "media_bytes",
                    "database_bytes",
                    "schema_identical_to_fresh",
                    "path_guard",
                    "total_s",
                )
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
