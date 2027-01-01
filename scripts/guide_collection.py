"""An invented music collection for the guide's Home, Albums, Analytics and Genre pictures.

Imported by guide_widgets only after guide_pictures isolated the process. Every artist, album,
song and cover is made up here: the names come from word lists, the covers are drawn with PIL
and only the first song of each album is a real (tiny) file, so its cover can be read.
"""

from __future__ import annotations

import io
import json
import math
import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).resolve().parents[1] / "src" / "beatneat" / "assets" / "fonts"
NOW = datetime.now(UTC)

# The ten families of the Genre explorer, with real genre names and the share of each decade
# (1960s to 2020s) in which their artists started: rock in the 70s and 80s, hip hop and
# electronic music rising later.
FAMILIES: dict[str, tuple[tuple[str, ...], tuple[int, ...], int]] = {
    "rock": (
        (
            "Classic Rock",
            "Hard Rock",
            "Progressive Rock",
            "Punk Rock",
            "Alternative Rock",
            "Grunge",
            "Indie Rock",
            "Blues Rock",
            "Post-Punk",
        ),
        (8, 15, 13, 9, 5, 3, 2),
        28,
    ),
    "metal": (
        ("Heavy Metal", "Thrash Metal", "Doom Metal", "Power Metal", "Nu Metal"),
        (0, 3, 7, 5, 4, 2, 1),
        10,
    ),
    "pop": (
        ("Pop", "Synth-pop", "Dance-pop", "Indie Pop", "Vocal"),
        (6, 5, 9, 6, 7, 8, 7),
        16,
    ),
    "electronic": (
        ("Electronic", "House", "Techno", "Ambient", "Trance", "Drum and Bass", "Disco"),
        (0, 3, 4, 8, 8, 9, 7),
        15,
    ),
    "hiphop": (
        ("Hip Hop", "Boom Bap", "Gangsta Rap", "Trap", "Conscious Hip Hop"),
        (0, 0, 2, 7, 8, 9, 9),
        13,
    ),
    "soul": (
        ("Soul", "Funk", "R&B", "Motown", "Neo-Soul"),
        (9, 8, 4, 4, 4, 2, 2),
        11,
    ),
    "jazz": (
        ("Jazz", "Cool Jazz", "Hard Bop", "Jazz Fusion", "Blues", "Electric Blues"),
        (10, 6, 2, 2, 2, 1, 1),
        11,
    ),
    "folk": (
        ("Folk", "Country", "Bluegrass", "Americana", "Singer-Songwriter"),
        (7, 7, 3, 3, 4, 5, 3),
        10,
    ),
    "classical": (
        ("Classical", "Baroque", "Romantic", "Opera", "Soundtrack"),
        (3, 2, 2, 2, 2, 2, 2),
        6,
    ),
    "world": (
        ("Latin", "Reggae", "Bossa Nova", "Salsa", "Afrobeat", "Cumbia"),
        (3, 4, 3, 2, 3, 3, 4),
        9,
    ),
}
# Typical song length in seconds, and its spread.
LENGTHS = {
    "rock": (250, 70),
    "metal": (300, 80),
    "pop": (215, 35),
    "electronic": (330, 100),
    "hiphop": (225, 45),
    "soul": (225, 50),
    "jazz": (370, 140),
    "folk": (210, 50),
    "classical": (470, 230),
    "world": (260, 70),
}

_ADJECTIVES = [
    "Velvet",
    "Copper",
    "Paper",
    "Hollow",
    "Amber",
    "Silent",
    "Neon",
    "Winter",
    "Golden",
    "Crimson",
    "Lunar",
    "Northern",
    "Glass",
    "Static",
    "Marble",
    "Faded",
    "Coral",
    "Iron",
    "Saffron",
    "Cobalt",
    "Ivory",
    "Feral",
    "Quiet",
    "Juniper",
    "Rusted",
    "Solar",
    "Tidal",
    "Wandering",
    "Painted",
    "Distant",
    "Burning",
    "Silver",
    "Hidden",
    "Restless",
    "Sleepless",
    "Electric",
    "Gentle",
]
_NOUNS = [
    "Orchards",
    "Lanterns",
    "Harbours",
    "Foxes",
    "Comets",
    "Signals",
    "Pilots",
    "Atlases",
    "Meadows",
    "Engines",
    "Tides",
    "Ravens",
    "Lighthouses",
    "Satellites",
    "Rivers",
    "Kites",
    "Cartographers",
    "Owls",
    "Glaciers",
    "Parades",
    "Monsoons",
    "Archers",
    "Ferries",
    "Orbits",
    "Canyons",
    "Sparrows",
    "Embers",
    "Mirrors",
    "Valleys",
    "Gardens",
    "Thunders",
    "Bridges",
]
_PLACES = [
    "Aldermoor",
    "Wrenfield",
    "Kestrelby",
    "Marrowgate",
    "Thistlecombe",
    "Oakhallow",
    "Brackenridge",
]
_ENSEMBLES = ("Chamber Orchestra", "Philharmonic", "String Quartet", "Consort", "Ensemble")
_ALBUM_WORDS = [
    "Weather",
    "Satellites",
    "Lightning",
    "Hymns",
    "Postcards",
    "Machines",
    "Fever",
    "Horizons",
    "Echoes",
    "Rooms",
    "Summer",
    "Motel",
    "Neon",
    "Gravity",
    "Ribbons",
    "Static",
    "Telegrams",
    "Daylight",
    "Harbour",
    "Avenue",
    "Signals",
    "Islands",
    "Velocity",
    "Embers",
    "Paper",
    "Mirrors",
    "Undertow",
    "Atlas",
    "Lanterns",
    "Monsoon",
    "Carousel",
    "Frontier",
    "Engines",
    "Afterglow",
    "Wildfire",
    "Orbit",
    "Tangerine",
    "Midnight",
    "Cathedral",
    "Saltwater",
    "Highways",
    "Ghosts",
    "Gardens",
]
_ALBUM_FIRST = [
    "Glass",
    "Slow",
    "Northbound",
    "Golden",
    "Broken",
    "Electric",
    "Second",
    "Long",
    "Quiet",
    "Silver",
    "Last",
    "Hidden",
    "Bright",
    "Distant",
    "Lonely",
    "Burning",
    "Paper",
    "Crooked",
    "Velvet",
    "Endless",
    "Faraway",
    "Sudden",
    "Little",
    "Open",
    "Secret",
]
_SONG_WORDS = [
    "Rain",
    "Letters",
    "Shadows",
    "Fire",
    "Wires",
    "Bloom",
    "Drift",
    "Static",
    "Hearts",
    "Waves",
    "Stars",
    "Night",
    "Engines",
    "Dust",
    "Light",
    "Gold",
    "Glass",
    "Winter",
    "Dawn",
    "Echo",
    "Fever",
    "Ghost",
    "River",
    "Tide",
    "Smoke",
    "Sparks",
    "Window",
    "Thunder",
]

_PALETTES = (
    ((30, 27, 75), (219, 39, 119), (250, 204, 21)),
    ((12, 74, 110), (45, 212, 191), (254, 240, 138)),
    ((69, 10, 10), (234, 88, 12), (253, 230, 138)),
    ((20, 83, 45), (163, 230, 53), (236, 252, 203)),
    ((49, 46, 129), (129, 140, 248), (224, 231, 255)),
    ((88, 28, 135), (244, 114, 182), (253, 242, 248)),
    ((15, 23, 42), (56, 189, 248), (241, 245, 249)),
    ((124, 45, 18), (251, 146, 60), (255, 237, 213)),
    ((6, 78, 59), (52, 211, 153), (209, 250, 229)),
    ((30, 41, 59), (148, 163, 184), (248, 113, 113)),
    ((131, 24, 67), (251, 113, 133), (254, 205, 211)),
    ((23, 37, 84), (96, 165, 250), (253, 186, 116)),
)


@dataclass(frozen=True, slots=True)
class Album:
    artist: str
    title: str
    year: int
    family: str
    genre: str
    suffix: str
    tracks: tuple[str, ...]
    added: datetime
    seed: int


# ---- covers ------------------------------------------------------------------------------------
@cache
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def _gradient(
    side: int, first: tuple[int, ...], second: tuple[int, ...], angle: int
) -> Image.Image:
    mask = Image.linear_gradient("L").rotate(angle, expand=False).resize((side, side))
    return Image.composite(
        Image.new("RGB", (side, side), second), Image.new("RGB", (side, side), first), mask
    )


def _fit(text: str, name: str, width: int, largest: int) -> ImageFont.FreeTypeFont:
    size = largest
    while size > 12 and _font(name, size).getlength(text) > width:
        size -= 2
    return _font(name, size)


def _motif(
    draw: ImageDraw.ImageDraw,
    side: int,
    rng: random.Random,
    colours: Sequence[Any],
    kind: int,
) -> None:
    """Draw one of six abstract motifs."""

    dark, middle, light = colours
    if kind == 0:  # rings around an off-centre point
        x, y = rng.uniform(0.25, 0.75) * side, rng.uniform(0.2, 0.55) * side
        for step in range(9, 0, -1):
            radius = step * side * 0.06
            fill = (*light, 30 + step * 8) if step % 2 else (*dark, 60)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)
    elif kind == 1:  # diagonal bands
        width = side // rng.choice((7, 9, 11))
        for offset in range(-side, side * 2, width * 2):
            draw.polygon(
                (
                    (offset, 0),
                    (offset + width, 0),
                    (offset + width - side, side),
                    (offset - side, side),
                ),
                fill=(*light, 70),
            )
    elif kind == 2:  # a sun over a striped horizon
        radius = side * rng.uniform(0.2, 0.28)
        x, y = side / 2, side * 0.52
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*light, 235))
        for line in range(8):
            top = y + line * side * 0.032 - side * 0.02
            draw.rectangle((0, top, side, top + side * 0.012 + line), fill=(*dark, 255))
        draw.rectangle((0, y + side * 0.24, side, side), fill=(*dark, 255))
    elif kind == 3:  # a grid of circles, some filled
        cells = rng.choice((4, 5, 6))
        size = side / cells
        for row in range(cells):
            for column in range(cells):
                inset = size * 0.14
                box = (
                    column * size + inset,
                    row * size * 0.8 + inset,
                    (column + 1) * size - inset,
                    (row * 0.8 + 1) * size - inset,
                )
                if rng.random() < 0.45:
                    draw.ellipse(box, fill=(*rng.choice((light, middle)), 200))
                else:
                    draw.ellipse(box, outline=(*light, 160), width=max(2, side // 160))
    elif kind == 4:  # overlapping translucent blocks
        for _ in range(7):
            x, y = rng.uniform(-0.1, 0.8) * side, rng.uniform(-0.1, 0.6) * side
            w, h = rng.uniform(0.2, 0.55) * side, rng.uniform(0.15, 0.5) * side
            draw.rectangle((x, y, x + w, y + h), fill=(*rng.choice((light, middle, dark)), 110))
    else:  # flowing lines
        for line in range(14):
            base = side * (0.08 + line * 0.045)
            phase = rng.uniform(0, 6.28)
            points = [
                (x, base + side * 0.05 * math.sin(phase + x / side * 6.28 * 1.5))
                for x in range(0, side + 8, 8)
            ]
            draw.line(points, fill=(*light, 90 + line * 9), width=max(2, side // 120))


def cover_art(title: str, artist: str, seed: int, *, side: int = 600, dull: bool = False) -> bytes:
    """An abstract square cover with the album's invented title and artist, as JPEG bytes.
    ``dull``: a small, faded and soft version, as an old rip's embedded cover often is."""

    rng = random.Random(seed)
    colours = _PALETTES[seed % len(_PALETTES)]
    image = _gradient(side, colours[0], colours[1], rng.choice((0, 30, 45, 90, 135, 180)))
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    _motif(ImageDraw.Draw(layer), side, rng, colours, (seed // len(_PALETTES)) % 6)
    image = Image.alpha_composite(image.convert("RGBA"), layer)
    margin = side // 14
    heading = _fit(title.upper(), "Barlow-SemiBold.ttf", side - 2 * margin, side // 9)
    byline = _fit(artist, "IBMPlexMono-SemiBold.ttf", side - 2 * margin, side // 20)
    bottom = side - margin
    shade = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    ImageDraw.Draw(shade).rectangle((0, bottom - side * 0.26, side, side), fill=(0, 0, 0, 90))
    image = Image.alpha_composite(image, shade.filter(ImageFilter.GaussianBlur(side // 30)))
    draw = ImageDraw.Draw(image)
    draw.text((margin, bottom), title.upper(), font=heading, fill=colours[2], anchor="ld")
    draw.text(
        (margin, bottom - heading.size * 1.1),
        artist,
        font=byline,
        fill=(255, 255, 255),
        anchor="ld",
    )
    picture = image.convert("RGB")
    if dull:
        small = picture.resize((side // 4, side // 4), Image.Resampling.BILINEAR)
        picture = small.resize((side // 2, side // 2), Image.Resampling.BILINEAR)
        grey = picture.convert("L").convert("RGB")
        picture = Image.blend(picture, grey, 0.6)
    output = io.BytesIO()
    picture.save(output, format="JPEG", quality=55 if dull else 88)
    return output.getvalue()


# ---- the collection ----------------------------------------------------------------------------
def _singular(noun: str) -> str:
    if noun.endswith("ies"):
        return noun[:-3] + "y"
    if noun.endswith(("xes", "ses")):
        return noun[:-2]
    return noun.removesuffix("s")


def _artist_name(family: str, rng: random.Random, used: set[str]) -> str:
    while True:
        adjective, noun = rng.choice(_ADJECTIVES), rng.choice(_NOUNS)
        if family == "classical":
            name = f"{rng.choice(_PLACES)} {rng.choice(_ENSEMBLES)}"
        elif family == "jazz":
            group = rng.choice(("Trio", "Quartet", "Quintet"))
            name = f"The {adjective} {_singular(noun)} {group}"
        elif family == "hiphop":
            name = f"{adjective} {noun} {rng.choice(('Collective', 'Syndicate', 'Crew'))}"
        elif family == "world":
            name = f"Orquesta {adjective} {noun}" if rng.random() < 0.4 else f"{adjective} {noun}"
        else:
            name = f"The {adjective} {noun}" if rng.random() < 0.45 else f"{adjective} {noun}"
        if name not in used:
            used.add(name)
            return name


def _album_title(rng: random.Random, used: set[str]) -> str:
    while True:
        title = f"{rng.choice(_ALBUM_FIRST)} {rng.choice(_ALBUM_WORDS)}"
        if rng.random() < 0.18:
            title = rng.choice(_ALBUM_WORDS)
        if title not in used:
            used.add(title)
            return title


def _format(year: int, rng: random.Random) -> str:
    roll = rng.random()
    if year < 2000:
        return "mp3" if roll < 0.52 else "flac" if roll < 0.9 else "m4a"
    return "mp3" if roll < 0.48 else "flac" if roll < 0.78 else "m4a"


def albums(seed: int = 912) -> list[Album]:
    """The same invented collection on every run."""

    rng = random.Random(seed)
    used_artists: set[str] = set()
    found: list[Album] = []
    first_added = datetime(2019, 3, 1, tzinfo=UTC)
    span = (NOW - timedelta(days=2) - first_added).total_seconds()
    for family, (styles, decades, artists) in FAMILIES.items():
        for _artist in range(artists):
            artist = _artist_name(family, rng, used_artists)
            # The first styles of a family are the common ones.
            main = rng.choices(
                styles, weights=[(len(styles) - i) ** 2 for i in range(len(styles))]
            )[0]
            decade = rng.choices(range(7), weights=decades)[0]
            year = 1960 + decade * 10 + rng.randrange(10 if decade < 6 else 5)
            titles: set[str] = set()
            for _number in range(rng.choice((2, 3, 3, 4, 4, 5))):
                if year > 2025:
                    break
                genre = main if rng.random() < 0.8 else rng.choice(styles)
                count = rng.randint(6, 9) if family == "classical" else rng.randint(9, 13)
                songs = tuple(
                    f"{rng.choice(_SONG_WORDS)} {rng.choice(_SONG_WORDS)}"
                    if rng.random() < 0.6
                    else rng.choice(_SONG_WORDS)
                    for _song in range(count)
                )
                # More albums were added in the last two years.
                added = first_added + timedelta(seconds=span * rng.random() ** 0.6)
                found.append(
                    Album(
                        artist,
                        _album_title(rng, titles),
                        year,
                        family,
                        genre,
                        _format(year, rng),
                        songs,
                        added,
                        rng.randrange(1_000_000),
                    )
                )
                year += rng.choice((1, 2, 2, 3, 4, 6))
    return found


@cache
def _cover(album: Album) -> bytes:
    return cover_art(album.title, album.artist, album.seed, side=520)


def _write_first_song(path: Path, album: Album, song: str) -> None:
    from beatneat.audio import synthetic_media

    picture = (_cover(album), "image/jpeg")
    tags = {
        "title": song,
        "artist": album.artist,
        "album": album.title,
        "track": f"1/{len(album.tracks)}",
        "date": str(album.year),
        "genre": album.genre,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    if album.suffix == "flac":
        comments = {key.upper(): value for key, value in tags.items() if key != "track"}
        synthetic_media.write_flac(path, comments=comments, seconds=0.3, picture=picture)
    elif album.suffix == "m4a":
        from mutagen.mp4 import MP4, MP4Cover

        synthetic_media.write_m4a(path, seconds=0.5, title=song)
        media = MP4(path)
        media["covr"] = [MP4Cover(picture[0], imageformat=MP4Cover.FORMAT_JPEG)]
        media["\xa9ART"] = [album.artist]
        media["\xa9alb"] = [album.title]
        media.save()
    else:
        body = synthetic_media.id3_tag_bytes(tags, cover=picture)
        with path.open("xb") as stream:
            stream.write(body + synthetic_media.mpeg_frames(layer=3, frames=30, kbps=128))


def _rate(suffix: str, year: int, rng: random.Random) -> tuple[int, int]:
    if suffix == "flac":
        return rng.randint(780, 1_080) * 1000, rng.choice((44_100,) * 6 + (48_000, 96_000))
    if suffix == "m4a":
        return rng.choice((256_000, 256_000, 192_000)), 44_100
    if year < 2000:
        rates = (128_000, 160_000, 192_000, 192_000, 256_000, 320_000)
    else:
        rates = (192_000, 245_000, 256_000, 320_000, 320_000)
    return rng.choice(rates), 44_100


def _rows(root: Path, collection: Sequence[Album]) -> Iterator[dict[str, Any]]:
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.domain.audit_currency import AUDIT_VERSION

    rng = random.Random(77)
    for album in collection:
        folder = root / "library" / album.artist / f"{album.title} ({album.year})"
        mean, spread = LENGTHS[album.family]
        for number, song in enumerate(album.tracks, start=1):
            path = folder / f"{number:02d} {song}.{album.suffix}"
            seconds = max(48.0, min(1_500.0, rng.gauss(mean, spread)))
            bitrate, sample_rate = _rate(album.suffix, album.year, rng)
            size = int(bitrate * seconds / 8) + 40_000
            modified = 1_700_000_000_000_000_000 + rng.randrange(10**15)
            if number == 1:
                _write_first_song(path, album, song)
                stat = path.stat()
                size, modified = stat.st_size, stat.st_mtime_ns
            roll = rng.random()
            yield {
                "path": str(path),
                "normalized_path": normalize_path(path),
                "filename": path.name,
                "size_bytes": size,
                "modified_time_ns": modified,
                "status": "ok",
                "discovered_at": album.added + timedelta(seconds=number),
                "inspected_at": album.added + timedelta(minutes=5),
                "title": song,
                "artist": album.artist,
                "album_artist": album.artist,
                "album": album.title,
                "track_number": number,
                "track_total": len(album.tracks),
                "disc_number": 1,
                "disc_total": 1,
                "year": album.year,
                "genre": album.genre,
                "genres": json.dumps([album.genre]),
                "artwork_count": 1,
                "duration_seconds": round(seconds, 2),
                "bitrate": bitrate,
                "sample_rate": sample_rate,
                "channels": 1 if album.year < 1964 and rng.random() < 0.5 else 2,
                "metadata_state": "read",
                "fingerprint_state": "ready" if roll < 0.97 else "not_started",
                "identification_state": (
                    "identified" if roll < 0.9 else "ambiguous" if roll < 0.95 else "unresolved"
                ),
                "audio_integrity_state": "pass",
                "audio_integrity_version": AUDIT_VERSION,
                "recording_confidence_band": (
                    "certain" if roll < 0.72 else "likely" if roll < 0.93 else "review"
                ),
            }


def build(root: Path) -> Any:
    """Write the collection's database and first songs under ``root``; returns its sessions."""

    from sqlalchemy import insert, text

    from beatneat.application.library_statistics import LibraryStatisticsService
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.models import InventoryRecordModel
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.library import ScanRoot

    library = root / "library"
    library.mkdir()
    factory = create_session_factory(create_database(root / "inventory.sqlite3"))
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
    rows = sorted(_rows(root, albums()), key=lambda row: row["discovered_at"])
    # A snapshot a fortnight over the last year and each day of the last two weeks, taken as
    # the tracks arrived, so Home and Analytics have a history.
    today = NOW.astimezone().date()
    days = [today - timedelta(days=14 * step) for step in range(26, 1, -1)]
    days += [today - timedelta(days=step) for step in range(14, 0, -1)]
    statistics = LibraryStatisticsService(factory)
    done = 0
    for day in days:
        moment = datetime.combine(day, time(3, 0)).astimezone(UTC)
        chunk = []
        while done < len(rows) and rows[done]["discovered_at"] <= moment:
            chunk.append(rows[done])
            done += 1
        if chunk:
            with factory.begin() as session:
                session.execute(insert(InventoryRecordModel), chunk)
        statistics.take("daily", now=moment)
    if done < len(rows):
        with factory.begin() as session:
            session.execute(insert(InventoryRecordModel), rows[done:])
    statistics.take("daily", now=NOW - timedelta(hours=1))
    with factory.begin() as session:
        moment = (NOW - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S.%f")
        session.execute(
            text(
                "INSERT INTO scan_jobs (id, scope_snapshot, status, files_seen, files_completed, "
                "error_count, created_at, updated_at, started_at, finished_at) VALUES "
                "('guide-scan', '{}', 'completed', :count, :count, 0, :at, :at, :at, :at)"
            ),
            {"count": len(rows), "at": moment},
        )
        revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    # A verified database backup two days ago, as Settings records one.
    from beatneat.application.database_maintenance import _BACKUP_RECEIPTS

    receipts = root / _BACKUP_RECEIPTS
    receipts.mkdir()
    completed = NOW - timedelta(days=2, hours=5)
    receipt = {
        "schema": 1,
        "completed_at": completed.isoformat(),
        "size_bytes": (root / "inventory.sqlite3").stat().st_size,
        "schema_revision": revision,
    }
    stamp = completed.strftime("%Y%m%dT%H%M%S%fZ")
    (receipts / f"backup-{stamp}-guide.json").write_text(json.dumps(receipt), encoding="utf-8")
    return factory


# ---- changes over time -------------------------------------------------------------------------
@cache
def _change_times() -> tuple[tuple[datetime, str], ...]:
    """Invented changes over the last thirteen months: tag writes, renames, covers, removals,
    restores and Undos, busier on some weeks than others."""

    rng = random.Random(31)
    found: list[tuple[datetime, str]] = []
    for day in range(400, 0, -1):
        moment = NOW - timedelta(days=day)
        busy = 1.0 + 0.8 * ((day // 9) % 4 == 0) + (400 - day) / 300
        for kind, rate in (
            ("tags", 22),
            ("renames", 6),
            ("covers", 5),
            ("removals", 1.2),
            ("restores", 0.25),
            ("undos", 0.6),
        ):
            for _event in range(int(rng.expovariate(1 / (rate * busy)))):
                found.append((moment + timedelta(minutes=rng.randrange(1_400)), kind))
    return tuple(sorted(found))


def change_counts(_session: object, *, starts: Sequence[datetime | None]) -> list[dict[str, int]]:
    """``library_analytics.change_counts`` over the invented changes (the same spans)."""

    events = _change_times()
    edges = [events[0][0] if start is None else start for start in starts]
    spans: list[dict[str, int]] = [{} for _start in starts]
    for moment, kind in events:
        for index in range(len(edges) - 1, -1, -1):
            if moment >= edges[index]:
                spans[index][kind] = spans[index].get(kind, 0) + 1
                break
    return spans


def written_songs(_factory: object, days: int) -> int:
    """``home_files.written_songs`` over the invented changes."""

    return sum(moment >= NOW - timedelta(days=days) for moment, _kind in _change_times())


# ---- the pictures ------------------------------------------------------------------------------
def capture(root: Path, settings: Any, save: Callable[[Any, str], None]) -> None:
    """Home, the Albums view, Analytics' Overview and the Genre explorer, on the collection."""

    from unittest.mock import patch

    from scripts.guide_widgets import _close, _show

    from beatneat.application import home_files, library_analytics
    from beatneat.ui.main_window import MainWindow

    root = root / "collection"  # beside the Review example's own library
    root.mkdir()
    factory = build(root)
    # This PC's own free space is not part of the picture.
    settings = settings.model_copy(
        update={"cache_space_warning_percent": 2, "cache_space_danger_percent": 1}
    )
    try:
        # The journals stay empty: the changes per week and month are the invented ones.
        with (
            patch.object(library_analytics, "change_counts", change_counts),
            patch.object(home_files, "written_songs", written_songs),
        ):
            window = MainWindow(factory, user_settings=settings)
            try:
                _show(window, 1720, 1040)
                window.banners.area.clear()
                _home(window, save)
                _albums(window, save)
                _analytics(window, save)
                _genres(window, save)
                _settings(window, save)
                _guide(window, save)
            finally:
                _close(window)
    finally:
        factory.kw["bind"].dispose()


def _pump(seconds: float) -> None:
    """Run the window's events for ``seconds``, sleeping between turns: a sleep lets the
    background reads take the interpreter lock (QTest.qWait keeps it while it waits)."""

    import time as clock

    from PySide6.QtWidgets import QApplication

    deadline = clock.monotonic() + seconds
    while clock.monotonic() < deadline:
        QApplication.processEvents()
        clock.sleep(0.01)


def settle(ready: Callable[[], bool], what: str, seconds: float = 60) -> None:
    """Wait for ``ready`` while the window's events and background reads run."""

    import time as clock

    from PySide6.QtWidgets import QApplication

    deadline = clock.monotonic() + seconds
    while not ready():
        if clock.monotonic() >= deadline:
            raise RuntimeError(f"{what} did not finish reading.")
        QApplication.processEvents()
        clock.sleep(0.01)
    _pump(0.3)


def _home(window: Any, save: Callable[[Any, str], None]) -> None:
    from beatneat.ui.home_configuration_panel import ConfigurationPanel
    from beatneat.ui.navigation_map import Workspace

    window.navigation.setCurrentRow(Workspace.HOME)
    home = window.home_workspace
    panel = home.findChild(ConfigurationPanel)

    def ready() -> bool:
        decisions = home.decisions_panel
        return (
            home.overview is not None
            and panel is not None
            and not panel._empty.isVisible()
            and decisions is not None
            and not decisions.reading
        )

    settle(ready, "Home")
    _home_story(home)
    _pump(1.5)
    # At this width the panel wraps its weeks line beside the chart, over the line below it.
    weeks = home.decisions_panel._weeks_text
    weeks.setWordWrap(False)
    _pump(0.5)
    save(window, "home")


def _home_story(home: Any) -> None:
    """What the journals and Review would hold after some weeks of use. The guide's database
    has neither, so Home is handed the rows its reads would give."""

    from beatneat.application.activity_feed import ActivityEntry, entry_for_change
    from beatneat.application.home_overview import RecentChange
    from beatneat.application.home_status import DecisionWeek
    from beatneat.application.library_analytics import week_start
    from beatneat.application.review_pace import BulkReviewPace, ReviewPace
    from beatneat.ui.pipeline_ribbon import PipelineCounts

    def change(category: str, journal: str, minutes: int, count: int, **more: Any) -> Any:
        at = NOW - timedelta(minutes=minutes)
        operation = f"{minutes:032x}"
        return RecentChange(category, False, journal, (operation,), count, 0, at, at, **more)  # type: ignore[arg-type]

    changes = (
        change("batch", "bulk", 18, 36),
        change("artwork", "artwork", 55, 12),
        change("filename", "filename", 140, 14),
        change("tags", "file", 190, 1, name="07 Glass Weather.flac"),
        change("duplicate_removal", "recovery", 60 * 26, 6),
        change("batch", "bulk", 60 * 27, 120),
        change("folder_art", "folder_art", 60 * 49, 9),
    )
    entries = [entry_for_change(item) for item in changes]
    scan = NOW - timedelta(hours=3)
    entries.insert(
        3,
        ActivityEntry(
            key="scan:guide",
            kind="read",
            filters=("scans",),
            title="Scan finished",
            detail="4,291 files read · 13 new",
            at=scan,
            first_at=scan - timedelta(minutes=4),
            journal="scan",
        ),
    )
    home.set_recent_activity(changes, tuple(sorted(entries, key=lambda e: e.at, reverse=True)))
    home.set_oldest_proposal(NOW - timedelta(days=6, hours=2))
    home.set_pipeline_counts(
        PipelineCounts(
            indexed=4_291,
            not_fingerprinted=115,
            ready_to_identify=0,
            awaiting_review=148,
            approved=23,
            scope_items=4_291,
            identified=3_868,
        )
    )
    monday = week_start(NOW.astimezone().date())
    weeks = tuple(
        DecisionWeek(monday - timedelta(weeks=8 - index), approved, kept)
        for index, (approved, kept) in enumerate(
            ((120, 18), (64, 9), (210, 31), (96, 12), (150, 22), (48, 5), (175, 20), (88, 11))
        )
    )
    home.set_decisions(weeks, ReviewPace(6.0, 180), BulkReviewPace(40.0, 25, 14))


def _albums(window: Any, save: Callable[[Any, str], None]) -> None:
    window.open_albums("all")
    controller = window.albums_controller
    settle(
        lambda: controller.index is not None and controller.facts.loaded and not controller.reading,
        "Albums",
    )
    offer = window.albums_view.facts_dismiss_button
    if offer.isVisible():
        offer.click()  # "Not now", in the throwaway profile
    settle(lambda: not controller.thumbnails.busy, "The album covers")
    _pump(1)
    settle(lambda: not controller.thumbnails.busy and not controller.reading, "The album covers")
    save(window, "albums")


def _analytics(window: Any, save: Callable[[Any, str], None]) -> None:
    from beatneat.ui.navigation_map import Workspace

    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("overview")
    page = workspace.page("overview")

    def ready() -> bool:
        return bool(page.cards) and all(
            card.result is not None and not card.loading() for card in page.cards.values()
        )

    settle(ready, "Analytics")
    _pump(1)
    save(window, "analytics")


def _genres(window: Any, save: Callable[[Any, str], None]) -> None:
    from beatneat.ui.genres_time_section import SECTION_TAB, GenresTimeSection

    workspace = window.analytics_workspace
    workspace.show_tab(SECTION_TAB)
    section = window.findChild(GenresTimeSection)
    if section is None:
        raise RuntimeError("The Genre explorer did not open.")
    section.show_view("stream")

    def drawn() -> bool:
        chart = section.chart("stream")
        return chart is not None and chart.has_figure() and bool(chart.targets())

    settle(drawn, "Genres over time")
    chart = section.chart("stream")
    cells = [target.pick for target in chart.targets() if target.pick is not None]
    # Rock's two busiest years of the 70s and 80s: the panel lists the family's largest styles.
    rock = [pick for pick in cells if pick.key[1] == "rock" and "1970" <= pick.key[2] < "1990"]
    wanted = sorted(rock, key=lambda pick: pick.tracks, reverse=True)[:2]
    if len(wanted) != 2:
        raise RuntimeError("The guide's rock years are not on the chart.")
    section.selection.set_picks(wanted)
    settle(
        lambda: section.show_button.isEnabled() and "Show " in section.show_button.text(),
        "The selected tracks",
    )
    _pump(1)
    save(window, "genre-explorer")


def _settings(window: Any, save: Callable[[Any, str], None]) -> None:
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.setting_info import SettingInfoButton

    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    workspace.open_group("albums")
    _pump(1)
    editor = workspace.open_field("original_album_policy")
    if editor is None:
        raise RuntimeError("Settings has no album choice rules.")
    info = workspace.findChild(SettingInfoButton, f"{editor.objectName()}InfoButton")
    if info is None:
        raise RuntimeError("The album choice rule has no details button.")
    info.click()
    _pump(1.5)
    save(window, "settings")


def _guide(window: Any, save: Callable[[Any, str], None]) -> None:
    from beatneat.ui.navigation_map import Workspace

    window.navigation.setCurrentRow(Workspace.DOCUMENTATION)
    guide = window.documentation_workspace
    _pump(1)
    guide.open_section("business-logic")
    _pump(3)
    save(window, "guide")
