"""More evidence for hard tracks (0.8.37 part AC; every source off by default).

Research's proposals under the routing threshold (``research_hard_track_threshold``, 0.85 by
default) gather evidence from sources research did not use before, each behind its own setting:

* **catalogue identity** (``research_catalog_identity_evidence``): Apple's song search (owner
  decision A6: Deezer is not used for identification); a catalogue song with the same title and
  artist whose length is within a few seconds of the file's is identity evidence, and the
  earliest album carrying it is an album suggestion;
* **album duration sequence** (``research_album_sequence_evidence``): the file's folder, its
  tracks' lengths in track-number order, compared with the tracklists of candidate releases (a
  TOC-like match); a match names the release and the file's position and title on it;
* **Live Music Archive** (``research_live_music_archive``): a show date in the file's or folder's
  name looks up the artist's recordings of that show; a track with a matching title and length
  names the show (date, venue) as the album;
* **original tags in a backup copy** (``research_backup_tags``, roots in
  ``research_backup_tag_roots``): the file's tags as the backup copy of the library has them,
  read only;
* **lyrics** (``research_lyrics_evidence``): a transcript of the file's vocals (the speech
  add-on) compared with a candidate's lyrics from LRCLIB, and its repeated phrases looked up as
  titles;
* **stored AI answers** (0.8.37 part AI, ``ai_evidence_in_research``): the track's AI research
  report and cover reading, read from the database (``application/ai_evidence``); nothing is
  sent.

Evidence never changes a proposal, its rank or its score, and never writes: it is added to the
candidates as supporting or contradicting evidence (Review shows it), with a plain-language
summary that names the suggested alternative. A suggestion counts as **corroborated** only when
two independent sources agree on it (:func:`corroborated`).

The pure functions take values, never paths beyond the backup mapping; the service
(:class:`HardTrackEvidence`) takes its sources as protocols so tests use fakes.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import PureWindowsPath
from typing import Any, Final, Literal, Protocol

from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.placeholder_tags import is_library_container

DEFAULT_THRESHOLD: Final = 0.85
DURATION_TOLERANCE_SECONDS: Final = 3.0
DURATION_TOLERANCE_SHARE: Final = 0.02
SEQUENCE_MINIMUM_TRACKS: Final = 4
SEQUENCE_MINIMUM_SHARE: Final = 0.8
LYRICS_SUPPORT: Final = 0.35
LYRICS_CONTRADICT: Final = 0.08

type Field = Literal["title", "artist", "album", "date"]
FIELDS: Final[tuple[Field, ...]] = ("title", "artist", "album", "date")


# ---------------------------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------------------------

_BRACKETS: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_LEADING_THE: Final = re.compile(r"^the\s+", re.IGNORECASE)
_CREDIT_SPLIT: Final = re.compile(
    r"\s*(?:,|;|/|&|\+|\band\b|\bfeat\.?|\bfeaturing\b|\bft\.?|\bwith\b|\bx\b|\bvs\.?)\s*",
    re.IGNORECASE,
)
_COMPILATION: Final = re.compile(
    r"\b(greatest hits|best of|very best|collection|anthology|essential|gold|platinum|"
    r"hits|classics|ultimate|definitive|number ones|#1'?s|retrospective|compilation|"
    r"jukebox|oldies|memories|love songs|legends|masters|treasury|time ?life|ronco|k-tel|"
    r"vol\.?|volume|now that'?s)\b",
    re.IGNORECASE,
)


def fold(value: object) -> str:
    """Case, accent and punctuation insensitive form ("&" reads "and")."""

    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.casefold().replace("&", " and "))


def title_key(value: object) -> str:
    return fold(_BRACKETS.sub("", str(value or ""))) or fold(value)


def same_title(left: object, right: object) -> bool:
    return bool(title_key(left)) and title_key(left) == title_key(right)


def title_similarity(left: object, right: object) -> float:
    a, b = title_key(left), title_key(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _names(value: object) -> set[str]:
    return {
        fold(_LEADING_THE.sub("", part.strip()))
        for part in _CREDIT_SPLIT.split(str(value or ""))
        if len(fold(part)) >= 2
    }


def same_artist(left: object, right: object) -> bool:
    """One act in two credits; never a tribute or namesake act of the other (0.8.37, ID-15)."""

    from beatneat.application.proposal_quality import names_tribute_of

    a, b = fold(_LEADING_THE.sub("", str(left or ""))), fold(_LEADING_THE.sub("", str(right or "")))
    if not a or not b:
        return False
    if a != b and (
        names_tribute_of(str(left), str(right)) or names_tribute_of(str(right), str(left))
    ):
        return False
    return a == b or a in b or b in a or bool(_names(left) & _names(right))


def same_album(left: object, right: object) -> bool:
    a, b = title_key(left), title_key(right)
    return bool(a) and a == b


def year_of(value: object) -> str | None:
    match = re.match(r"\s*(\d{4})", str(value or ""))
    return match.group(1) if match else None


def durations_match(local: float | None, reference: float | None) -> bool:
    if local is None or reference is None or local <= 0 or reference <= 0:
        return False
    tolerance = max(DURATION_TOLERANCE_SECONDS, DURATION_TOLERANCE_SHARE * reference)
    return abs(local - reference) <= tolerance


def looks_like_compilation(album: object) -> bool:
    return bool(_COMPILATION.search(str(album or "")))


# ---------------------------------------------------------------------------------------------
# Suggestions and corroboration
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Suggestion:
    """What one source says the track is (any field may be unknown)."""

    source: str
    kind: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    date: str | None = None
    track_number: int | None = None
    summary: str = ""
    url: str | None = None
    # identity: the source vouches for title and artist; release: also for album and date.
    scope: Literal["identity", "release"] = "release"

    def values(self) -> dict[str, Any]:
        return {"title": self.title, "artist": self.artist, "album": self.album, "date": self.date}


def same_value(field_name: str, left: object, right: object) -> bool | None:
    """Whether two values of one field agree (None: either is unknown)."""

    if not left or not right:
        return None
    if field_name == "title":
        return same_title(left, right)
    if field_name == "artist":
        return same_artist(left, right)
    if field_name == "album":
        return same_album(left, right)
    return year_of(left) == year_of(right)


def agrees(suggestion: Suggestion, values: Mapping[str, Any], field_name: Field) -> bool | None:
    """Whether a suggestion agrees with ``values`` on one field (None: it says nothing)."""

    return same_value(field_name, getattr(suggestion, field_name), values.get(field_name))


@dataclass(frozen=True, slots=True)
class Corroboration:
    """The values two or more independent sources agree on, per field."""

    values: dict[str, Any]
    sources: dict[str, tuple[str, ...]]

    def complete(self) -> bool:
        return all(self.values.get(name) for name in ("title", "artist", "album"))


def corroborated(suggestions: Sequence[Suggestion], *, minimum_sources: int = 2) -> Corroboration:
    """Per field, the value at least ``minimum_sources`` distinct sources agree on.

    Sources are independent by name: Apple twice is one source. A field with two values each
    backed by enough sources takes neither (a conflict is not corroboration).
    """

    values: dict[str, Any] = {}
    sources: dict[str, tuple[str, ...]] = {}
    for field_name in FIELDS:
        groups: list[tuple[str, set[str]]] = []
        for suggestion in suggestions:
            value = getattr(suggestion, field_name)
            if not value or (suggestion.scope == "identity" and field_name in {"album", "date"}):
                continue
            for existing, members in groups:
                if same_value(field_name, existing, value):
                    members.add(suggestion.source)
                    break
            else:
                groups.append((str(value), {suggestion.source}))
        strong = [(value, members) for value, members in groups if len(members) >= minimum_sources]
        if len(strong) == 1:
            values[field_name] = strong[0][0]
            sources[field_name] = tuple(sorted(strong[0][1]))
    return Corroboration(values=values, sources=sources)


# ---------------------------------------------------------------------------------------------
# Catalogue identity (Apple)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CatalogSong:
    source: str
    title: str
    artist: str
    album: str | None
    release_date: str | None
    duration_seconds: float | None
    url: str | None = None
    verified_album: bool = False


def catalog_suggestions(
    songs: Iterable[CatalogSong],
    *,
    title: str,
    artist: str,
    duration_seconds: float | None,
) -> list[Suggestion]:
    """Per catalogue, the earliest non-compilation album carrying a same-length take.

    A song counts when its title and artist match and its length is within
    :data:`DURATION_TOLERANCE_SECONDS` (or 2 %) of the file's. Without a length on either side
    only identity is vouched for.
    """

    by_source: dict[str, list[CatalogSong]] = {}
    for song in songs:
        if not (same_title(song.title, title) and same_artist(song.artist, artist)):
            continue
        by_source.setdefault(song.source, []).append(song)
    suggestions: list[Suggestion] = []
    for source, matches in by_source.items():
        timed = [
            song for song in matches if durations_match(duration_seconds, song.duration_seconds)
        ]
        if not timed:
            continue
        albums = [song for song in timed if song.album and not looks_like_compilation(song.album)]
        pool = albums or timed
        pool.sort(key=lambda song: (song.release_date or "9999", not song.verified_album))
        best = pool[0]
        suggestions.append(
            Suggestion(
                source=source,
                kind="catalog_identity",
                title=best.title,
                artist=best.artist,
                album=best.album,
                date=best.release_date,
                url=best.url,
                summary=(
                    f'{source} lists "{best.artist} - {best.title}" at '
                    f"{_minutes(best.duration_seconds)}, within seconds of the file, earliest on "
                    f'"{best.album}" ({year_of(best.release_date) or "undated"}).'
                ),
            )
        )
    return suggestions


def first_edition_date_suggestion(
    proposal: CandidateProposal, songs: Iterable[CatalogSong]
) -> Suggestion | None:
    """A catalog year fills an undated proposal for the same song and album."""

    if year_of(proposal.original_release_date) or year_of(proposal.release_date):
        return None
    best: CatalogSong | None = None
    for song in songs:
        if not (
            same_album(song.album, proposal.album)
            and same_title(song.title, proposal.title)
            and same_artist(song.artist, proposal.artist)
            and year_of(song.release_date)
        ):
            continue
        if best is None or str(song.release_date) < str(best.release_date):
            best = song
    if best is None:
        return None
    year = year_of(best.release_date)
    master = "discogs" in best.source.casefold()
    return Suggestion(
        source=best.source,
        kind="first_edition_date",
        title=proposal.title,
        artist=proposal.artist,
        album=proposal.album,
        date=best.release_date,
        url=best.url,
        summary=(
            (
                f'The Discogs master of "{best.album}" dates its first edition {year}'
                if master
                else f'{best.source} dates "{best.album}" {year}'
            )
            + ", and the proposal has no year."
        ),
    )


def _minutes(seconds: float | None) -> str:
    if seconds is None:
        return "an unknown length"
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


# ---------------------------------------------------------------------------------------------
# Album duration sequence (TOC-like)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FolderTrack:
    track_number: int | None
    disc_number: int | None
    duration_seconds: float | None
    is_subject: bool = False


@dataclass(frozen=True, slots=True)
class SequenceMatch:
    compared: int
    matched: int
    share: float
    subject_position: int | None
    subject_title: str | None
    subject_artist: str | None

    @property
    def strong(self) -> bool:
        return self.compared >= SEQUENCE_MINIMUM_TRACKS and self.share >= SEQUENCE_MINIMUM_SHARE


def sequence_match(
    folder: Sequence[FolderTrack],
    release: Sequence[tuple[int, int, str, str, float | None]],
) -> SequenceMatch:
    """Compare a folder's lengths by track number with a release's (disc, position, title,
    artist, length) tracks. Single-disc folders also match disc 1 of a multi-disc release."""

    positions = {
        (disc, position): (title, artist, length)
        for disc, position, title, artist, length in release
    }
    compared = matched = 0
    subject_position = None
    subject_title = subject_artist = None
    for track in folder:
        if track.track_number is None or track.duration_seconds is None:
            continue
        key = (track.disc_number or 1, track.track_number)
        entry = positions.get(key)
        if entry is None:
            continue
        compared += 1
        if durations_match(track.duration_seconds, entry[2]):
            matched += 1
            if track.is_subject:
                subject_position = track.track_number
                subject_title, subject_artist = entry[0], entry[1]
    share = matched / compared if compared else 0.0
    return SequenceMatch(
        compared, matched, round(share, 4), subject_position, subject_title, subject_artist
    )


def toc_from_durations(durations: Sequence[float]) -> str | None:
    """A MusicBrainz disc-id ``toc`` parameter from track lengths (75 sectors a second, a
    150-sector lead-in), for the fuzzy disc lookup of a rip; None without lengths."""

    if not durations or any(value <= 0 for value in durations):
        return None
    offsets = [150]
    for value in durations[:-1]:
        offsets.append(offsets[-1] + round(value * 75))
    leadout = offsets[-1] + round(durations[-1] * 75)
    return " ".join(str(part) for part in [1, len(durations), leadout, *offsets])


# ---------------------------------------------------------------------------------------------
# Lyrics
# ---------------------------------------------------------------------------------------------

_WORD: Final = re.compile(r"[a-z0-9']+")
_STOP: Final = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "i",
        "i'm",
        "in",
        "is",
        "it",
        "it's",
        "me",
        "my",
        "no",
        "not",
        "of",
        "oh",
        "on",
        "or",
        "so",
        "that",
        "the",
        "this",
        "to",
        "up",
        "we",
        "what",
        "when",
        "with",
        "you",
        "your",
        "yeah",
        "ooh",
        "la",
        "na",
    }
)


def words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return _WORD.findall(folded)


def lyric_overlap(transcript: str, lyrics: str) -> float:
    """Share of the transcript's word pairs found in the lyrics (0-1); content words only
    weigh in when the transcript is short."""

    heard = words(transcript)
    text = words(lyrics)
    if len(heard) < 4 or len(text) < 4:
        return 0.0
    pairs = set(pairwise(heard))
    known = set(pairwise(text))
    pair_share = len(pairs & known) / len(pairs)
    content = {word for word in heard if word not in _STOP and len(word) > 2}
    if not content:
        return round(pair_share, 4)
    word_share = len(content & set(text)) / len(content)
    return round(0.7 * pair_share + 0.3 * word_share, 4)


def title_phrases(transcript: str, *, maximum: int = 4) -> list[str]:
    """Repeated phrases (3-6 words) of a transcript, most repeated first (chorus candidates)."""

    heard = words(transcript)
    counts: Counter[tuple[str, ...]] = Counter()
    for size in (6, 5, 4, 3):
        for start in range(0, max(0, len(heard) - size + 1)):
            gram = tuple(heard[start : start + size])
            if sum(1 for word in gram if word not in _STOP) >= 2:
                counts[gram] += 1
    phrases: list[str] = []
    for gram, count in sorted(counts.items(), key=lambda item: (-item[1], -len(item[0]))):
        if count < 2:
            break
        text = " ".join(gram)
        if any(text in chosen for chosen in phrases):
            continue
        phrases.append(text)
        if len(phrases) >= maximum:
            break
    return phrases


# ---------------------------------------------------------------------------------------------
# Live shows
# ---------------------------------------------------------------------------------------------

_ISO_DATE: Final = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-._ ](0[1-9]|1[0-2])[-._ ](0[1-9]|[12]\d|3[01])(?!\d)"
)
_US_DATE: Final = re.compile(
    r"(?<!\d)(0?[1-9]|1[0-2])[-._](0?[1-9]|[12]\d|3[01])[-._]((?:19|20)?\d{2})(?!\d)"
)
_TAPER_DATE: Final = re.compile(
    r"(?<![a-z0-9])[a-z]{2,6}((?:19|20)?\d{2})[-.]?(\d{2})[-.]?(\d{2})(?!\d)", re.IGNORECASE
)


def show_date(names: str) -> str | None:
    """A show date (YYYY-MM-DD) in file or folder names: 2002-03-23, 12-28-02, gd77-05-08."""

    match = _ISO_DATE.search(names)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    for pattern, order in ((_TAPER_DATE, "ymd"), (_US_DATE, "mdy")):
        match = pattern.search(names)
        if not match:
            continue
        first, second, third = match.groups()
        year, month, day = (first, second, third) if order == "ymd" else (third, first, second)
        if len(year) == 2:
            year = ("19" if int(year) > 30 else "20") + year
        if 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            return f"{year}-{int(month):02d}-{int(day):02d}"
    return None


def show_album(date: str, venue: str | None, coverage: str | None) -> str:
    """The library's live-show album: "YYYY-MM-DD Venue, City, ST"."""

    place = ", ".join(part for part in (venue, coverage) if part)
    return f"{date} {place}".strip()


def match_show_track(
    title: str | None,
    duration_seconds: float | None,
    tracks: Sequence[tuple[str, float | None]],
) -> int | None:
    """Index of the show track with this title (similar spelling) or, failing a title, the one
    track with this length and a resembling title. Without a usable title (a taper's
    "gd77-05-08d1t08"), the only track whose length is within 1.5 s of the file's."""

    best: tuple[float, int] | None = None
    usable = bool(title) and not SHOW_FILE_CODE.fullmatch(str(title).strip())
    for index, (name, length) in enumerate(tracks):
        similarity = title_similarity(title, name) if usable else 0.0
        timed = durations_match(duration_seconds, length)
        score = similarity + (0.15 if timed else 0.0)
        qualifies = similarity >= 0.85 or (timed and similarity >= 0.6)
        if qualifies and (best is None or score > best[0]):
            best = (score, index)
    if best is not None or usable or duration_seconds is None:
        return None if best is None else best[1]
    close = [
        index
        for index, (_name, length) in enumerate(tracks)
        if length is not None and abs(length - duration_seconds) <= 1.5
    ]
    return close[0] if len(close) == 1 else None


# A taper's file name without a song title: "gd77-05-08aud-d1t08", "sci2016-07-16.akg481.t09",
# "phish2010-07-03_mk41_s2t08", "20d104".
SHOW_FILE_CODE: Final = re.compile(
    r"(?:[a-z]{0,8}\d{2,4}[-._]?\d{2}[-._]?\d{2})?[a-z0-9._-]*?(?:(?:d|s|cd|set)?\d{1,2})?t\d{1,3}|"
    r"\d{1,2}d\d{1,3}|t?\d{1,3}",
    re.IGNORECASE,
)


_SHOW_FOLDER_NOISE: Final = re.compile(
    r"\b(boots?|bootlegs?|live|shows?|concerts?|flac\d*|shnf?|mp3|ogg|wav|disc|cd|set|"
    r"sbd|aud|matrix|\d{2,4}[-._]\d{2}[-._]\d{2})\b",
    re.IGNORECASE,
)


def show_artist_from_path(path: str, containers: Sequence[str] | None = None) -> str | None:
    """The act a live show's file sits under: the nearest folder above the file that is not a
    show, format or bootleg folder (the artist folder above "Boots" and the show folder). A
    library container folder (0.8.59: ``library_container_folders``; ``None``: the generic
    defaults) names no act."""

    parts = [part for part in str(path).replace("/", "\\").split("\\")[:-1] if part]
    for part in reversed(parts[1:]):
        if _SHOW_FOLDER_NOISE.search(part) or show_date(part):
            continue
        if is_library_container(part, containers):
            return None
        return part
    return None


# ---------------------------------------------------------------------------------------------
# Backup copies
# ---------------------------------------------------------------------------------------------


def backup_path(path: str, library_roots: Sequence[str], backup_root: str) -> str | None:
    """The same relative path under ``backup_root`` for a file under one of ``library_roots``
    (Windows paths; never resolves a mapped drive). None outside every root or on ``..``."""

    candidate = PureWindowsPath(path)
    for root in library_roots:
        base = PureWindowsPath(root)
        try:
            relative = candidate.relative_to(base)
        except ValueError:
            continue
        if any(part == ".." for part in relative.parts) or not relative.parts:
            return None
        return str(PureWindowsPath(backup_root) / relative)
    return None


def backup_suggestion(
    tags: Mapping[str, Any], *, source: str = "Backup copy tags"
) -> Suggestion | None:
    title, artist = tags.get("title"), tags.get("artist")
    if not title or not artist:
        return None
    return Suggestion(
        source=source,
        kind="backup_tags",
        title=str(title),
        artist=str(artist),
        album=str(tags["album"]) if tags.get("album") else None,
        date=str(tags["date"]) if tags.get("date") else None,
        track_number=tags.get("track_number")
        if isinstance(tags.get("track_number"), int)
        else None,
        summary=(
            f'The backup copy of the library tags this file "{artist} - {title}"'
            + (f' on "{tags["album"]}"' if tags.get("album") else "")
            + (f" ({year_of(tags.get('date'))})" if year_of(tags.get("date")) else "")
            + "."
        ),
    )


# ---------------------------------------------------------------------------------------------
# Evidence items for a candidate
# ---------------------------------------------------------------------------------------------


def evidence_for(
    proposal: CandidateProposal,
    suggestions: Sequence[Suggestion],
    *,
    retrieved_at: datetime,
) -> tuple[EvidenceItem, ...]:
    """One supporting or contradicting item per suggestion, judged against this candidate."""

    values = {
        "title": proposal.title,
        "artist": proposal.artist,
        "album": proposal.album,
        "date": proposal.original_release_date or proposal.release_date,
    }
    items: list[EvidenceItem] = []
    for suggestion in suggestions:
        fields = ("title", "artist") if suggestion.scope == "identity" else FIELDS
        verdicts = [agrees(suggestion, values, name) for name in fields]
        known = [verdict for verdict in verdicts if verdict is not None]
        if not known:
            continue
        supports = all(known)
        differing = [
            name for name, verdict in zip(fields, verdicts, strict=True) if verdict is False
        ]
        summary = suggestion.summary or f"{suggestion.source} names this track."
        if not supports:
            summary += " This candidate differs in " + ", ".join(differing) + "."
        items.append(
            EvidenceItem(
                source=suggestion.source,
                kind=suggestion.kind,
                supports=supports,
                weight=0.6 if supports else 0.4,
                summary=summary[:500],
                source_url=suggestion.url,
                retrieved_at=retrieved_at,
            )
        )
    return tuple(items)


def with_evidence(
    proposals: Sequence[CandidateProposal],
    suggestions: Sequence[Suggestion],
    *,
    retrieved_at: datetime,
) -> tuple[CandidateProposal, ...]:
    """The proposals with the suggestions' evidence appended; values, ranks and scores kept."""

    if not suggestions:
        return tuple(proposals)
    corroboration = corroborated(suggestions)
    out: list[CandidateProposal] = []
    for proposal in proposals:
        items = evidence_for(proposal, suggestions, retrieved_at=retrieved_at)
        if corroboration.complete() and proposal.rank == 1:
            agreed = corroboration.values
            matches_lead = all(
                same_value(name, agreed.get(name), values) is not False
                for name, values in (
                    ("title", proposal.title),
                    ("artist", proposal.artist),
                    ("album", proposal.album),
                    ("date", proposal.original_release_date or proposal.release_date),
                )
            )
            names = sorted({source for group in corroboration.sources.values() for source in group})
            items += (
                EvidenceItem(
                    source=", ".join(names)[:64],
                    kind="corroborated_alternative" if not matches_lead else "corroborated_lead",
                    supports=matches_lead,
                    weight=0.8,
                    summary=(
                        (
                            "Independent sources agree on this candidate."
                            if matches_lead
                            else 'Independent sources agree on another answer: "'
                            f'{agreed.get("artist")} - {agreed.get("title")}" on '
                            f'"{agreed.get("album")}"'
                            + (f" ({year_of(agreed.get('date'))})" if agreed.get("date") else "")
                            + "."
                        )
                        + " Sources: "
                        + ", ".join(names)
                        + "."
                    )[:500],
                    source_url=None,
                    retrieved_at=retrieved_at,
                ),
            )
        out.append(
            replace(proposal, evidence=tuple(proposal.evidence) + items) if items else proposal
        )
    return tuple(out)


FIRST_EDITION_PROVIDER: Final = "first-edition-date"


def with_first_edition_proposal(
    proposals: Sequence[CandidateProposal],
    suggestions: Sequence[Suggestion],
    *,
    retrieved_at: datetime,
) -> tuple[CandidateProposal, ...]:
    """A first-edition year a store or a Discogs master
    gives the lead proposal's album becomes a Review proposal: the lead's values with that date,
    ranked after every other candidate and scored just under the lead, so it is never Review's
    first choice and never written automatically. The earliest such year is proposed."""

    if not proposals:
        return tuple(proposals)
    lead = proposals[0]
    dated = sorted(
        (
            suggestion
            for suggestion in suggestions
            if suggestion.kind == "first_edition_date" and year_of(suggestion.date)
        ),
        key=lambda suggestion: str(suggestion.date),
    )
    if not dated:
        return tuple(proposals)
    best = dated[0]
    if year_of(lead.original_release_date) or year_of(lead.release_date):
        return tuple(proposals)
    summary = (
        f"First-edition year: {best.summary} Review only: the lead "
        "proposal's values with this date; it is never written automatically."
    )
    alternative = replace(
        lead,
        provider=FIRST_EDITION_PROVIDER,
        original_release_date=best.date,
        rank=max(item.rank for item in proposals) + 1,
        confidence_score=max(0.0, round(lead.confidence_score - 0.01, 4)),
        recording_confidence_score=lead.recording_confidence_score,
        # The lead's own sentence (its markers settle research the same way), then why the date.
        query_summary=f"{lead.query_summary.rstrip()} {summary}"[:8000],
        retrieved_at=retrieved_at,
        evidence=(
            *lead.evidence,
            EvidenceItem(
                source=best.source,
                kind="first_edition_date",
                supports=True,
                weight=0.6,
                summary=best.summary[:500] or "A first-edition year.",
                source_url=best.url,
                retrieved_at=retrieved_at,
            ),
        ),
    )
    return (*proposals, alternative)


# ---------------------------------------------------------------------------------------------
# The service research calls
# ---------------------------------------------------------------------------------------------


class CatalogSongSource(Protocol):
    def songs(self, *, title: str, artist: str) -> Sequence[CatalogSong]: ...


class TracklistSource(Protocol):
    def candidate_tracklists(
        self,
        proposals: Sequence[CandidateProposal],
        folder_album: str | None,
        folder_artist: str | None,
        track_count: int,
    ) -> Sequence[
        tuple[str, str, str | None, Sequence[tuple[int, int, str, str, float | None]]]
    ]: ...


class LiveShowSource(Protocol):
    def show_tracks(
        self, *, artist: str, date: str
    ) -> Sequence[tuple[str, str | None, str | None, str, Sequence[tuple[str, float | None]]]]: ...


class BackupTagSource(Protocol):
    def tags(self, path: str) -> Mapping[str, Any] | None: ...


@dataclass(frozen=True, slots=True)
class ReleaseFact:
    """One release of a fingerprint-matched recording."""

    title: str
    date: str | None
    status: str | None
    primary_type: str | None
    secondary_types: tuple[str, ...] = ()
    group_first_date: str | None = None


@dataclass(frozen=True, slots=True)
class FingerprintRecording:
    """A recording the file's stored fingerprint matched, with its releases."""

    title: str
    artist: str
    releases: tuple[ReleaseFact, ...]


_NOT_ORIGINAL: Final = frozenset(
    {"Compilation", "Live", "Soundtrack", "Remix", "DJ-mix", "Mixtape/Street"}
)


def fingerprint_release_suggestion(
    recordings: Sequence[FingerprintRecording], *, title: str | None
) -> Suggestion | None:
    """The earliest official album (no compilation, live, soundtrack or remix release group)
    among the fingerprint's recordings with this title (all of them when none has it)."""

    named = [rec for rec in recordings if title and same_title(rec.title, title)] or list(
        recordings
    )
    best: tuple[str, FingerprintRecording, ReleaseFact] | None = None
    for rec in named:
        for release in rec.releases:
            date = release.group_first_date or release.date
            if (
                not date
                or release.primary_type != "Album"
                or release.status not in (None, "Official")
                or set(release.secondary_types) & _NOT_ORIGINAL
            ):
                continue
            if best is None or str(date) < best[0]:
                best = (str(date), rec, release)
    if best is None:
        return None
    date, rec, release = best
    return Suggestion(
        source="Fingerprint releases",
        kind="fingerprint_release",
        title=rec.title,
        artist=rec.artist,
        album=release.title,
        date=date,
        summary=(
            f'The file\'s fingerprint matches "{rec.artist} - {rec.title}", first on the album '
            f'"{release.title}" ({year_of(date)}).'
        ),
    )


class FingerprintSource(Protocol):
    def recordings(self, path: str) -> Sequence[FingerprintRecording]: ...


class AiAnswerSource(Protocol):
    """0.8.37 part AI: a track's stored AI answers as suggestions (the database only)."""

    def suggestions(self, path: str) -> Sequence[Suggestion]: ...


class LyricsSource(Protocol):
    def transcript(self, path: str) -> str | None: ...

    def lyrics(self, *, title: str, artist: str, duration_seconds: float | None) -> str | None: ...


@dataclass(frozen=True, slots=True)
class TrackFacts:
    """What the service reads of a track."""

    path: str
    title: str | None
    artist: str | None
    duration_seconds: float | None
    names: str
    folder: Sequence[FolderTrack] = ()
    folder_album: str | None = None
    folder_artist: str | None = None
    # 0.8.37 part AC2: the file's own album and date tags (the evidence confidence reads them).
    album: str | None = None
    date: str | None = None


@dataclass(slots=True)
class HardTrackEvidence:
    """Gathers the enabled sources' suggestions for a track under the threshold."""

    threshold: float = DEFAULT_THRESHOLD
    routing: str = "score"
    catalogs: Sequence[CatalogSongSource] = ()
    catalog_identity: bool = True
    first_edition_dates: bool = False
    # 0.8.37 part AC2: catalogues asked for first-edition dates only
    # (the Discogs masters), for proposals without a year.
    first_edition_catalogs: Sequence[CatalogSongSource] = ()
    tracklists: TracklistSource | None = None
    live_shows: LiveShowSource | None = None
    backup_tags: BackupTagSource | None = None
    lyrics: LyricsSource | None = None
    fingerprints: FingerprintSource | None = None
    # 0.8.37 part AI: the stored AI research report and cover reading.
    ai_answers: AiAnswerSource | None = None
    now: Callable[[], datetime] = field(default=datetime.now)
    # 0.8.59: the library container folders (``library_container_folders``); None: the generic
    # defaults. A live show's act is never one of them.
    library_containers: tuple[str, ...] | None = None

    @property
    def enabled(self) -> bool:
        return bool(
            self.catalogs
            or (self.first_edition_dates and self.first_edition_catalogs)
            or self.tracklists
            or self.live_shows
            or self.backup_tags
            or self.lyrics
            or self.fingerprints
            or self.ai_answers
        )

    def applies(self, proposals: Sequence[CandidateProposal], file: Any = None) -> bool:
        """Whether the lead proposal is under the threshold. Under calibrated routing (0.8.37
        part AC2) its evidence confidence is compared (``application/evidence_confidence``;
        ``file``: the file's tags as ``FileFacts``), otherwise research's score."""

        from beatneat.application.confidence_calibration import routing_value

        if not self.enabled:
            return False
        if not proposals:
            return True
        if self.routing == "calibrated":
            from beatneat.application.evidence_confidence import (
                evidence_confidence,
                proposal_facts,
            )

            lead = proposals[0]
            value = evidence_confidence(
                proposal_facts(lead, candidates=proposals, file=file)
            ).overall
            return value < self.threshold
        return routing_value(proposals[0].confidence_score, self.routing) < self.threshold

    def suggestions(
        self, facts: TrackFacts, proposals: Sequence[CandidateProposal]
    ) -> list[Suggestion]:
        found: list[Suggestion] = []
        lead = proposals[0] if proposals else None
        title = facts.title or (lead.title if lead else None)
        artist = facts.artist or (lead.artist if lead else None)
        if self.backup_tags is not None:
            tags = self.backup_tags.tags(facts.path)
            suggestion = None if tags is None else backup_suggestion(tags)
            if suggestion is not None:
                found.append(suggestion)
                title = title or suggestion.title
                artist = artist or suggestion.artist
        if title and artist:
            for catalog in self.catalogs:
                songs = catalog.songs(title=title, artist=artist)
                if self.catalog_identity:
                    found += catalog_suggestions(
                        songs, title=title, artist=artist, duration_seconds=facts.duration_seconds
                    )
                if self.first_edition_dates and lead is not None:
                    dated = first_edition_date_suggestion(lead, songs)
                    if dated is not None:
                        found.append(dated)
            # Discogs masters date only a proposal without a year: on a production-size
            # copy their earlier year was the decided one for 23 of 30 undated proposals, but
            # for 4 of 134 dated ones (a master's year one earlier than MusicBrainz's was
            # wrong 132 times of 133).
            if (
                self.first_edition_dates
                and lead is not None
                and year_of(lead.original_release_date or lead.release_date) is None
            ):
                for catalog in self.first_edition_catalogs:
                    dated = first_edition_date_suggestion(
                        lead, catalog.songs(title=lead.title, artist=lead.artist)
                    )
                    if dated is not None:
                        found.append(dated)
        if self.tracklists is not None and len(facts.folder) >= SEQUENCE_MINIMUM_TRACKS:
            found += self._sequence(facts, proposals)
        show_act = artist or show_artist_from_path(facts.path, self.library_containers)
        if self.live_shows is not None and show_act:
            # An untagged taper file is looked up by its folder's act and matched by length.
            found += self._live(facts, title, show_act)
        if self.fingerprints is not None:
            found_release = fingerprint_release_suggestion(
                self.fingerprints.recordings(facts.path), title=title
            )
            if found_release is not None:
                found.append(found_release)
        if self.lyrics is not None and proposals:
            found += self._lyrics(facts, proposals)
        if self.ai_answers is not None:
            found += list(self.ai_answers.suggestions(facts.path))
        return found

    def annotate(
        self, facts: TrackFacts, proposals: Sequence[CandidateProposal]
    ) -> tuple[CandidateProposal, ...]:
        if not self.applies(proposals, _file_facts(facts)):
            return tuple(proposals)
        found = self.suggestions(facts, proposals)
        annotated = with_evidence(proposals, found, retrieved_at=self.now())
        return with_first_edition_proposal(annotated, found, retrieved_at=self.now())

    def _sequence(
        self, facts: TrackFacts, proposals: Sequence[CandidateProposal]
    ) -> list[Suggestion]:
        if self.tracklists is None:  # the source is off
            return []
        best: tuple[SequenceMatch, str, str, str | None] | None = None
        for release_title, release_artist, date, tracks in self.tracklists.candidate_tracklists(
            proposals, facts.folder_album, facts.folder_artist, len(facts.folder)
        ):
            match = sequence_match(facts.folder, tracks)
            if (
                match.strong
                and match.subject_title
                and (best is None or match.share > best[0].share)
            ):
                best = (match, release_title, release_artist, date)
        if best is None:
            return []
        match, release_title, _release_artist, date = best
        return [
            Suggestion(
                source="Album track lengths",
                kind="album_sequence",
                title=match.subject_title,
                artist=match.subject_artist,
                album=release_title,
                date=date,
                track_number=match.subject_position,
                summary=(
                    f'The folder\'s track lengths match "{release_title}" ({match.matched} of '
                    f"{match.compared} tracks within seconds); this file is track "
                    f'{match.subject_position}, "{match.subject_title}".'
                ),
            )
        ]

    def _live(self, facts: TrackFacts, title: str | None, artist: str) -> list[Suggestion]:
        if self.live_shows is None:  # the source is off
            return []
        date = show_date(facts.names)
        if date is None:
            return []
        for creator, venue, coverage, identifier, tracks in self.live_shows.show_tracks(
            artist=artist, date=date
        ):
            index = match_show_track(title, facts.duration_seconds, tracks)
            if index is None:
                continue
            return [
                Suggestion(
                    source="Live Music Archive",
                    kind="live_show",
                    title=tracks[index][0],
                    artist=creator,
                    album=show_album(date, venue, coverage),
                    date=date,
                    track_number=index + 1,
                    url=f"https://archive.org/details/{identifier}",
                    summary=(
                        f"The Live Music Archive has {creator}'s show of {date}"
                        + (f" at {venue}" if venue else "")
                        + f' with "{tracks[index][0]}" as track {index + 1}.'
                    ),
                )
            ]
        return []

    def _lyrics(
        self, facts: TrackFacts, proposals: Sequence[CandidateProposal]
    ) -> list[Suggestion]:
        if self.lyrics is None:  # the source is off
            return []
        transcript = self.lyrics.transcript(facts.path)
        if not transcript or len(words(transcript)) < 8:
            return []
        found: list[Suggestion] = []
        for proposal in proposals[:3]:
            text = self.lyrics.lyrics(
                title=proposal.title,
                artist=proposal.artist,
                duration_seconds=facts.duration_seconds,
            )
            if not text:
                continue
            overlap = lyric_overlap(transcript, text)
            if overlap >= LYRICS_SUPPORT:
                found.append(
                    Suggestion(
                        source="Lyrics (LRCLIB)",
                        kind="lyrics_match",
                        title=proposal.title,
                        artist=proposal.artist,
                        scope="identity",
                        summary=(
                            f'The words sung in the file match the lyrics of "{proposal.artist} - '
                            f'{proposal.title}" ({round(overlap * 100)} % of word pairs).'
                        ),
                    )
                )
        return found


def _file_facts(facts: TrackFacts) -> Any:
    from beatneat.application.evidence_confidence import FileFacts

    return FileFacts(title=facts.title, artist=facts.artist, album=facts.album, date=facts.date)
