"""Add an album research found nothing for to MusicBrainz: seed the website's Add Release form
(0.8.61).

MusicBrainz documents a list of fields a page may POST to ``https://musicbrainz.org/release/add``
to fill in ("seed") its release editor (wiki: Development/Seeding/Release Editor). This module
turns an album's reviewed tags and track lengths into those fields, and writes a small local page
that shows exactly what will be sent, with a button that posts it. The person then checks and
finishes the release on the website, signed in with their own account.

Only an album whose every track research looked for and found nothing (``unresolved``) is offered:
an album research hasn't finished looking for may still be found on MusicBrainz, and adding it
then makes a duplicate release that MusicBrainz's editors have to merge.

BeatNeat handles no credentials and submits nothing by itself: the page only opens the
editor, and nothing reaches MusicBrainz until the person presses the page's button (and the
release exists only once they submit it on the website). Pure: no network, no database.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date as calendar_date
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat import __version__
from beatneat.application.album_index import read_album_index
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.artist_names import split_featured_credit

ADD_RELEASE_URL: Final = "https://musicbrainz.org/release/add"
# The medium format when the files say nothing better: the album is a set of files.
DEFAULT_MEDIUM_FORMAT: Final = "Digital Media"
# The release group types and statuses the website accepts, in its own English names.
PRIMARY_TYPES: Final = ("Album", "Single", "EP", "Broadcast", "Other")
SECONDARY_TYPES: Final = (
    "Compilation",
    "Soundtrack",
    "Spokenword",
    "Interview",
    "Audiobook",
    "Audio drama",
    "Live",
    "Remix",
    "DJ-mix",
    "Mixtape/Street",
    "Demo",
)
STATUSES: Final = ("official", "promotion", "bootleg", "pseudo-release")
_DATE: Final = re.compile(r"^\s*(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?")
_BARCODE: Final = re.compile(r"^\d{6,14}$")
# C0 and C1 control characters (a damaged tag's NUL among them) read as a space; a lone
# surrogate, which no page or form can carry, is dropped.
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SURROGATE: Final = re.compile(r"[\ud800-\udfff]")
# The phrases between the two acts of a featured credit ("A feat. B", "A (feat. B)"), as the
# app reads them (``domain.artist_names.split_featured_credit``), and a bracketed credit's end.
_FEATURED_JOIN: Final = re.compile(r"\s*[\(\[]?\s*(?:feat(?:uring)?|ft|with)\.?\s*", re.IGNORECASE)
_BRACKET_END: Final = re.compile(r"\s*[\)\]]\s*")
# A page's file name: about this many readable characters, then a short hash of the album's key.
_READABLE_NAME: Final = 80


@dataclass(frozen=True, slots=True)
class SeedTrack:
    """One track of the album as its reviewed tags say."""

    title: str
    disc: int = 1
    number: str = ""
    artist: str = ""
    length_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class ReleaseSeed:
    """The album as it is seeded: what the person's reviewed tags say.

    The release type and status aren't in the tags: they are seeded as an official album, and
    the page's notes say to change them on the website for a single, an EP, a live recording or
    a bootleg.
    """

    title: str
    artist: str
    tracks: tuple[SeedTrack, ...]
    date: str = ""
    label: str = ""
    catalog_number: str = ""
    barcode: str = ""
    primary_type: str = "Album"
    secondary_types: tuple[str, ...] = ()
    status: str = "official"
    medium_format: str = DEFAULT_MEDIUM_FORMAT
    edit_note: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)


def _clean(value: object) -> str:
    """The text with spacing folded, control characters read as spaces and lone surrogates
    dropped, so a damaged tag can't put them in the page or the form."""

    text = _SURROGATE.sub("", _CONTROL.sub(" ", str(value or "")))
    return " ".join(text.split())


def _length(seconds: float | None) -> str:
    """The length the editor takes: whole milliseconds (it also takes MM:SS)."""

    if seconds is None or seconds <= 0:
        return ""
    return str(round(seconds * 1000))


def date_parts(value: str) -> tuple[int, ...]:
    """The year, month and day a date tag gives, as far as they form a real date.

    "1999-04-07" gives all three and "1999-04" the year and month; a month or a day that isn't
    real ("2001-13-45", "2001-02-30") leaves the year alone; no year (or year 0) gives nothing.
    """

    match = _DATE.match(value or "")
    if match is None or int(match.group(1)) < 1:
        return ()
    year = int(match.group(1))
    month, day = (int(part) if part else None for part in match.groups()[1:])
    if month is None:
        return (year,)
    if day is None:
        return (year, month) if 1 <= month <= 12 else (year,)
    try:
        calendar_date(year, month, day)
    except ValueError:
        return (year,)
    return (year, month, day)


def credit_names(credit: str) -> tuple[tuple[str, str], ...]:
    """A credit as MusicBrainz's artist credit names: (name, join phrase) pairs.

    A featured credit the app reads ("A feat. B", "A ft. B", "A featuring B", "A (feat. B)") is
    two artists, A then B, joined by the tag's own phrase. Any other credit is one name as the
    tag spells it: a joint credit ("Hall & Oates") names one act, and "A with B" may be a band's
    own name.
    """

    text = _clean(credit)
    if not text:
        return ()
    featured = split_featured_credit(text)
    if featured is None or featured.form == "with" or not text.startswith(featured.primary):
        return ((text, ""),)
    start = text.find(featured.guest, len(featured.primary))
    if start < 0:
        return ((text, ""),)
    join = text[len(featured.primary) : start]
    tail = text[start + len(featured.guest) :]
    if not _FEATURED_JOIN.fullmatch(join) or (tail and not _BRACKET_END.fullmatch(tail)):
        return ((text, ""),)
    return ((featured.primary, join), (featured.guest, tail))


def _credit_fields(prefix: str, names: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    for index, (name, join) in enumerate(names):
        entry = f"{prefix}.names.{index}"
        fields += [(f"{entry}.name", name), (f"{entry}.artist.name", name)]
        if join:
            fields.append((f"{entry}.join_phrase", join))
    return fields


def default_edit_note(track_count: int) -> str:
    return (
        f"Seeded by BeatNeat {__version__} from the reviewed tags and the measured track "
        f"lengths of {track_count} audio files."
    )


def seed_fields(seed: ReleaseSeed) -> list[tuple[str, str]]:
    """The form fields, in order, that seed MusicBrainz's release editor with ``seed``.

    Discs become mediums in disc order and tracks keep their tag order within a disc; a track
    whose artist differs from the album artist gets its own artist credit, and a featured credit
    is two artists (:func:`credit_names`). A date seeds the first release event's year, month and
    day as far as they form a real date (:func:`date_parts`). An empty value is left out, so the
    website's own default applies. Raises ``ValueError`` without a title or a track.
    """

    title = _clean(seed.title)
    if not title:
        raise ValueError("The album has no title to seed.")
    if not seed.tracks:
        raise ValueError("The album has no tracks to seed.")
    if seed.primary_type and seed.primary_type not in PRIMARY_TYPES:
        raise ValueError(f"Unknown release type: {seed.primary_type}.")
    unknown = [value for value in seed.secondary_types if value not in SECONDARY_TYPES]
    if unknown:
        raise ValueError(f"Unknown secondary type: {', '.join(unknown)}.")
    if seed.status and seed.status not in STATUSES:
        raise ValueError(f"Unknown release status: {seed.status}.")
    fields: list[tuple[str, str]] = [("name", title)]
    for value in (seed.primary_type, *seed.secondary_types):
        if value:
            fields.append(("type", value))
    if seed.status:
        fields.append(("status", seed.status))
    artist = _clean(seed.artist)
    fields += _credit_fields("artist_credit", credit_names(artist))
    for part, number in zip(("year", "month", "day"), date_parts(seed.date), strict=False):
        fields.append((f"events.0.date.{part}", str(number)))
    label = _clean(seed.label)
    catalog = _clean(seed.catalog_number)
    if label:
        fields.append(("labels.0.name", label))
    if catalog:
        fields.append(("labels.0.catalog_number", catalog))
    barcode = re.sub(r"\s+", "", seed.barcode or "")
    if barcode and _BARCODE.match(barcode):
        fields.append(("barcode", barcode))
    discs = sorted({track.disc if track.disc > 0 else 1 for track in seed.tracks})
    for medium, disc in enumerate(discs):
        prefix = f"mediums.{medium}"
        fields.append((f"{prefix}.format", _clean(seed.medium_format) or DEFAULT_MEDIUM_FORMAT))
        on_disc = [track for track in seed.tracks if (track.disc if track.disc > 0 else 1) == disc]
        for position, track in enumerate(on_disc):
            entry = f"{prefix}.track.{position}"
            fields.append((f"{entry}.name", _clean(track.title) or f"Track {position + 1}"))
            fields.append((f"{entry}.number", _clean(track.number) or str(position + 1)))
            length = _length(track.length_seconds)
            if length:
                fields.append((f"{entry}.length", length))
            own = _clean(track.artist)
            if own and own != artist:
                fields += _credit_fields(f"{entry}.artist_credit", credit_names(own))
    note = _clean(seed.edit_note) or default_edit_note(len(seed.tracks))
    fields.append(("edit_note", note))
    return fields


def seed_page(seed: ReleaseSeed, *, action: str = ADD_RELEASE_URL) -> str:
    """A self-contained HTML page: what will be sent, and a button that posts it.

    The page has no script and loads nothing: it opens MusicBrainz's editor only when the person
    presses the button, and the release exists only once they submit it there.
    """

    fields = seed_fields(seed)
    rows = "\n".join(
        f"      <tr><th>{html.escape(name)}</th><td>{html.escape(value)}</td></tr>"
        for name, value in fields
    )
    hidden = "\n".join(
        f'    <input type="hidden" name="{html.escape(name, quote=True)}" '
        f'value="{html.escape(value, quote=True)}">'
        for name, value in fields
    )
    notes = "".join(
        f"    <li>{html.escape(text)}</li>\n" for text in map(_clean, seed.notes) if text
    )
    title = html.escape(_clean(seed.title))
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Add {title} to MusicBrainz</title>
  <style>
    body {{ font: 15px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 56rem;
           padding: 0 1rem; color: #1b1b1f; background: #fbfbfd; }}
    table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
    th, td {{ text-align: left; border-bottom: 1px solid #d9d9e0; padding: .35rem .5rem;
             vertical-align: top; }}
    th {{ font-weight: 500; color: #55556a; white-space: nowrap; }}
    button {{ font: inherit; padding: .6rem 1.2rem; border-radius: .4rem; border: 0;
              background: #3d5afe; color: #fff; cursor: pointer; }}
    @media (prefers-color-scheme: dark) {{
      body {{ color: #e8e8ee; background: #16161c; }}
      th, td {{ border-color: #33333d; }}
      th {{ color: #a8a8b8; }}
    }}
  </style>
</head>
<body>
  <h1>Add {title} to MusicBrainz</h1>
  <p>Research found no MusicBrainz release for this album. The button below opens MusicBrainz's
  Add Release form filled in with these values from your reviewed tags. Check them there, sign in
  with your own MusicBrainz account, and submit the release yourself. Nothing is sent until you
  press the button, and nothing is added until you submit it on the website.</p>
  <ul>
{notes}  </ul>
  <form method="post" action="{html.escape(action, quote=True)}" accept-charset="utf-8">
{hidden}
    <button type="submit">Continue to MusicBrainz</button>
  </form>
  <h2>What will be sent</h2>
  <table>
{rows}
  </table>
</body>
</html>
"""


def page_name(stem: str, key: str = "") -> str:
    """A page's file name: ``stem``'s letters, digits, dots and dashes (at most about 80
    characters), then a short hash of ``key`` when given, so two albums whose titles read alike
    (or in a script these names don't keep) never share a page."""

    readable = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-.")[:_READABLE_NAME].strip("-.")
    readable = readable or "add-release"
    if key:
        digest = hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:10]
        readable = f"{readable}-{digest}"
    return f"{readable}.html"


def write_seed_page(
    seed: ReleaseSeed, folder: Path, *, stem: str = "add-release", key: str = ""
) -> Path:
    """Write :func:`seed_page` to ``folder`` (created as needed) as :func:`page_name`; returns
    the page's path. The same album's page is written over, so pages don't pile up."""

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / page_name(stem, key)
    path.write_text(seed_page(seed), encoding="utf-8", errors="replace")
    return path


_KNOWN_STATES: Final = frozenset({"identified", "ambiguous"})
# Research looked for the track and found nothing (``domain.pipeline.IdentificationState``).
_NOTHING_FOUND: Final = "unresolved"
NOTES: Final = (
    "The release is seeded as an official album: change the type and status on the website for "
    "a single, an EP, a live recording or a bootleg.",
    "The barcode and catalog number aren't kept for your files: add them on the website if the "
    "release has them.",
    "The medium format is seeded as Digital Media: change it on the website for a CD or vinyl.",
    "MusicBrainz asks you to check the artist, the release group and each track before you submit.",
)


def add_release_refusal(tracks: int, *, known: int, unresolved: int) -> str:
    """Why an album can't be added to MusicBrainz from here, or "" when it can.

    ``tracks`` is the album's track count, ``known`` how many MusicBrainz identifies (identified
    or ambiguous) and ``unresolved`` how many research looked for and found nothing. Only an
    album whose every track is unresolved is offered; the desktop's menu and the operation use
    this one rule.
    """

    noun = "track" if tracks == 1 else "tracks"
    if tracks <= 0:
        return "The album has no tracks in the Library."
    if known > 0:
        return (
            f"MusicBrainz already identifies {known} of the album's {tracks} {noun}: open its "
            "release on MusicBrainz instead of adding it again."
        )
    waiting = tracks - max(0, unresolved)
    if waiting >= tracks:
        return "Identify this album first: research hasn't looked for it on MusicBrainz yet."
    if waiting > 0:
        return (
            f"Identify this album first: research hasn't finished looking for {waiting} of its "
            f"{tracks} {noun} on MusicBrainz, and it may find the album there."
        )
    return ""


def _most_common(values: Sequence[str | None]) -> str:
    counts: dict[str, int] = {}
    for value in values:
        text = _clean(value)
        if text:
            counts[text] = counts.get(text, 0) + 1
    return min(counts.items(), key=lambda item: (-item[1], item[0]))[0] if counts else ""


def prepare_add_release(
    factory: sessionmaker[Session], album_key: str, folder: Path
) -> dict[str, object]:
    """Seed MusicBrainz's Add Release form for the Library album ``album_key``.

    Reads the album's tracks (database only: titles, artists, numbers, discs, measured lengths,
    date and publisher) and refuses (:func:`add_release_refusal`) an album MusicBrainz already
    identifies (open its release instead of adding a duplicate) or one research hasn't finished
    looking for (identify it first). Writes the page under ``folder`` and returns its path and
    the exact fields it will send. Nothing is sent.
    """

    record = InventoryRecordModel
    entry = read_album_index(factory).by_key.get(album_key)
    if entry is None:
        raise ValueError("No Library album has this key.")
    wanted = list(entry.record_ids)
    rows: dict[int, Any] = {}
    with factory() as session:
        for start in range(0, len(wanted), 500):
            chunk = wanted[start : start + 500]
            for row in session.execute(
                select(
                    record.id,
                    record.title,
                    record.artist,
                    record.album_artist,
                    record.date,
                    record.year,
                    record.track_number,
                    record.disc_number,
                    record.duration_seconds,
                    record.publisher,
                    record.identification_state,
                ).where(record.id.in_(chunk))
            ):
                rows[int(row[0])] = tuple(row)
    ordered = [rows[record_id] for record_id in wanted if record_id in rows]
    refusal = add_release_refusal(
        len(ordered),
        known=sum(1 for row in ordered if row[10] in _KNOWN_STATES),
        unresolved=sum(1 for row in ordered if row[10] == _NOTHING_FOUND),
    )
    if refusal:
        raise ValueError(refusal)
    album_artist = _most_common([row[3] or row[2] for row in ordered]) or _clean(entry.owner)
    date = _most_common([row[4] or (str(row[5]) if row[5] else None) for row in ordered])
    tracks = tracks_in_order(
        [
            SeedTrack(
                title=_clean(row[1]),
                disc=int(row[7] or 1),
                number=str(row[6]) if row[6] else "",
                artist=_clean(row[2]),
                length_seconds=float(row[8]) if row[8] else None,
            )
            for row in ordered
        ]
    )
    seed = ReleaseSeed(
        title=entry.title,
        artist=album_artist,
        tracks=tracks,
        date=date,
        label=_most_common([row[9] for row in ordered]),
        notes=NOTES,
    )
    fields = seed_fields(seed)
    page = write_seed_page(
        seed, folder, stem=f"add-release-{entry.title}-{album_artist}", key=album_key
    )
    return {
        "album_key": album_key,
        "title": _clean(entry.title),
        "artist": album_artist,
        "tracks": len(tracks),
        "discs": len({track.disc for track in tracks}),
        "page_path": str(page),
        "url": ADD_RELEASE_URL,
        "fields": [[name, value] for name, value in fields],
        "notes": list(NOTES),
        "sent": False,
    }


def tracks_in_order(tracks: Sequence[SeedTrack]) -> tuple[SeedTrack, ...]:
    """Tracks by disc, then by their track number's leading digits, then by title."""

    def key(track: SeedTrack) -> tuple[int, int, str]:
        digits = re.match(r"\s*(\d+)", track.number or "")
        return (
            track.disc if track.disc > 0 else 1,
            int(digits.group(1)) if digits else 10**6,
            track.title.casefold(),
        )

    return tuple(sorted(tracks, key=key))


__all__ = [
    "ADD_RELEASE_URL",
    "DEFAULT_MEDIUM_FORMAT",
    "NOTES",
    "PRIMARY_TYPES",
    "SECONDARY_TYPES",
    "STATUSES",
    "ReleaseSeed",
    "SeedTrack",
    "add_release_refusal",
    "credit_names",
    "date_parts",
    "default_edit_note",
    "page_name",
    "prepare_add_release",
    "seed_fields",
    "seed_page",
    "tracks_in_order",
    "write_seed_page",
]
