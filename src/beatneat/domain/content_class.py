"""Non-music content: its classes and the albums that group it (0.7.96, part B).

Rule (cn): non-music and convention content (comedy, test tones and the like) gets an
appropriate album, artist and metadata that groups similar content which does not fit typical
music groupings, based on the best information from the file names and data. Rules (co)-(cu)
fix the shape, each the default of a setting (``config.UserSettings``):

* (co) a source (show, film, comedian, brand, station) with three or more distinct clips gets
  its own album ``<Source> - Clips`` (an en dash; ``Radio Bits``, ``Commercials``), artist and
  album artist the source; a smaller source shares its class's album (Comedy, Sound Bites,
  TV Themes) under Various Artists, the source as the track artist (``content_grouping_shape``,
  ``content_grouping_min_clips``);
* (cp) a single-source grouping takes the year its source first appeared (The Simpsons 1989,
  Caddyshack 1980); a mixed grouping takes no date, a stale date cleared
  (``content_grouping_date``);
* (cq) the comedy genre is "Comedy" (``content_comedy_genre``);
* (cr) an unidentified sound bite takes the artist "[unknown]" (``content_unidentified_artist``);
* (cs) a sound-effects release credited to MusicBrainz's "[no artist]" takes its series or label
  (``content_no_artist_credit``);
* (ct) personal recordings go to the private grouping "Personal Recordings" and stay out of
  research (``content_personal_recordings``);
* (cu) a film or TV clip is credited to the show or film, not the actor
  (``content_clip_credit``).

This module is pure: :func:`classify` reads :class:`ContentFacts` (names, tags, duration and,
when measured, the audio's speech share and test-signal shape) and names a class with its
reasons; :func:`personal_markers` finds the strong signs of a personal recording research must
skip; :func:`plan_groupings` turns classified clips into the values rows the rulings give
(album, artists, genre, date, track, the fields to clear). A clip that is a track of a real
release keeps that release ("real release first"). ``application/content_classes`` reads the
library and the audio; ``automation`` exposes ``library.content_classes.audit`` and
``library.content_classes.groupings`` (read-only: the rows go to Review or a tranche).
"""

from __future__ import annotations

import ntpath
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import PurePath, PureWindowsPath
from typing import Final, Literal

from beatneat.domain.curation_rule_names import rule_name
from beatneat.domain.naming_parts import without_leading_year

type ContentClass = Literal[
    "music",
    "clip",
    "sound_bite",
    "radio_bit",
    "commercial",
    "radio_promo",
    "tv_theme",
    "test_signal",
    "sound_effects",
    "personal",
    "spoken_word",
]
type GroupingShape = Literal["by_source_size", "shared_albums", "own_album_per_source"]
type GroupingDate = Literal["source_first_year", "no_date", "keep_file_dates"]
type ComedyGenre = Literal["comedy", "comedy_performance"]
type UnidentifiedArtist = Literal["unknown", "various_artists", "hold"]
type NoArtistCredit = Literal["label_or_series", "no_artist"]
type PersonalRecordings = Literal["private_grouping", "hold", "off"]
# 0.8.x (unreleased; part Y): when a name's personal words count (content_personal_name_words).
type PersonalNameWords = Literal["untagged_only", "always", "off"]
type ClipCredit = Literal["show_or_film", "performer"]
type TestSignal = Literal["tone", "sweep", "noise", "silence"]

CONTENT_CLASSES: Final[tuple[str, ...]] = (
    "music",
    "clip",
    "sound_bite",
    "radio_bit",
    "commercial",
    "radio_promo",
    "tv_theme",
    "test_signal",
    "sound_effects",
    "personal",
    "spoken_word",
)
# The classes a grouping album collects (music and spoken word keep their releases).
GROUPED_CLASSES: Final = frozenset(
    {
        "clip",
        "sound_bite",
        "radio_bit",
        "commercial",
        "radio_promo",
        "tv_theme",
        "test_signal",
        "sound_effects",
        "personal",
    }
)
VARIOUS_ARTISTS: Final = "Various Artists"
UNKNOWN_ARTIST: Final = "[unknown]"
NO_ARTIST: Final = "[no artist]"
PERSONAL_ALBUM: Final = "Personal Recordings"
PERSONAL_GENRE: Final = "Personal"
# The dash of an own album's title (an en dash: "The Simpsons <dash> Clips").
ALBUM_DASH: Final = "\u2013"
# A sound bite is a quote under this length (short quotes, under about 30 s).
SOUND_BITE_MAX_SECONDS: Final = 30.0
# Chromaprint cannot fingerprint a clip this short (example: 0.5 s test-tone chirps).
TOO_SHORT_TO_FINGERPRINT_SECONDS: Final = 3.0
# The decoded audio's speech share above which a file is speech, and below which music.
SPEECH_SHARE: Final = 0.6
MUSIC_SHARE: Final = 0.25

# Each class's shared album (a mixed grouping under Various Artists) and own-album kind.
SHARED_ALBUMS: Final[Mapping[str, str]] = {
    "clip": "Comedy",
    "sound_bite": "Sound Bites",
    "radio_bit": "Comedy",
    "commercial": "Commercials",
    "radio_promo": "Radio Promos",
    "tv_theme": "TV Themes",
    "test_signal": "Test Tones",
    "sound_effects": "Sound Effects",
    "personal": PERSONAL_ALBUM,
}
OWN_ALBUM_KINDS: Final[Mapping[str, str]] = {
    "clip": "Clips",
    "sound_bite": "Clips",
    "radio_bit": "Radio Bits",
    "commercial": "Commercials",
    "radio_promo": "Promos",
    "tv_theme": "Themes",
}
# Rule (cq): the comedy genre; the other classes' genres.
COMEDY_GENRES: Final[Mapping[str, str]] = {
    "comedy": "Comedy",
    "comedy_performance": "Comedy Performance",
}
CLASS_GENRES: Final[Mapping[str, str]] = {
    "commercial": "Commercials",
    "radio_promo": "Radio Promos",
    "tv_theme": "Soundtrack",
    "test_signal": "Audio Test",
    "sound_effects": "Sound Effects",
    "personal": PERSONAL_GENRE,
}
_COMEDY_CLASSES: Final = frozenset({"clip", "sound_bite", "radio_bit"})

# ---- names ------------------------------------------------------------------------------------

# Folder names (a whole path segment, folded) that name a class.
_FOLDER_CLASSES: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"^(?:_?)(?:test ?tones?|test signals?|audio tests?)$"), "test_signal"),
    (re.compile(r"^(?:sound ?effects?|sfx)$"), "sound_effects"),
    (
        re.compile(
            r"^(?:personal(?: recordings?)?|home recordings?|voice ?memos?|voice recorder|"
            r"dictaphone|my recordings)$"
        ),
        "personal",
    ),
    (re.compile(r"^(?:commercials?|ads|adverts?|jingles)$"), "commercial"),
    (re.compile(r"^(?:\w+ )?(?:carts?|radio spots?|station ids?|promos?|psas?)$"), "radio_promo"),
    (re.compile(r"^(?:tv themes?|theme songs?|themes)$"), "tv_theme"),
    (
        re.compile(r"^(?:_?)(?:sounds?|sound ?bites?|soundbites|movie quotes?|quotes|wavs?)$"),
        "sound_bite",
    ),
    (re.compile(r"^(?:_?)(?:\w+ )?comedy$"), "clip"),
    (re.compile(r"^(?:audio ?books?|spoken word)$"), "spoken_word"),
)
# Words in a file name (or title) that name a class.
_NAME_CLASSES: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (
        re.compile(
            r"\b\d+(?:[.,]\d+)?\s*k?hz\b|\bdbfs\b|\b(?:pink|white|brown) noise\b|"
            r"\btest tones?\b|\bsine (?:wave|sweep)\b|\bfrequency sweep\b|\bchirp\b"
        ),
        "test_signal",
    ),
    (re.compile(r"\bsound effects?\b|\bsfx\b"), "sound_effects"),
    (re.compile(r"\bcommercial\b|\bjingle\b|\badvert(?:isement)?\b"), "commercial"),
    (re.compile(r"\bstation id\b|\bpromo\b|\bpsa\b|\bcart \d+\b"), "radio_promo"),
    (re.compile(r"\b(?:tv )?theme(?: song)?\b"), "tv_theme"),
    (
        re.compile(
            r"\banswering machine\b|\bphone (?:error )?message\b|\bprank(?: phone)? calls?\b|"
            r"\bmovie quotes?\b|\bquotes\b|\bspeech\b|\bskit\b|\bparody\b|\bclip\b|\bmonologue\b"
        ),
        "clip",
    ),
)
# Genre tags that name a class.
_GENRE_CLASSES: Final[Mapping[str, str]] = {
    "comedy": "clip",
    "comedy performance": "clip",
    "stand up comedy": "clip",
    "stand-up comedy": "clip",
    "sound effects": "sound_effects",
    "sfx": "sound_effects",
    "audio test": "test_signal",
    "test tones": "test_signal",
    "spoken word": "spoken_word",
    "audiobook": "spoken_word",
    "audio book": "spoken_word",
    "speech": "spoken_word",
    "personal": "personal",
    "commercials": "commercial",
    "radio promos": "radio_promo",
}
# Album tags of the groupings themselves.
_ALBUM_CLASSES: Final[Mapping[str, str]] = {
    "comedy": "clip",
    "sound bites": "sound_bite",
    "test tones": "test_signal",
    "personal recordings": "personal",
    "tv themes": "tv_theme",
    "commercials": "commercial",
    "radio promos": "radio_promo",
    "sound effects": "sound_effects",
}
# MusicBrainz release-group secondary types of spoken releases.
_SPOKEN_TYPES: Final = frozenset({"spokenword", "audiobook", "audio drama", "interview"})
# Names that identify no source: placeholders, the groupings' own album names, class words.
_GENERIC_SOURCES: Final = frozenset(
    {
        "",
        "various",
        "various artists",
        "va",
        "unknown",
        "unknown artist",
        "[unknown]",
        "[no artist]",
        "no artist",
        "artist",
        "none",
        "comedy",
        "sound bites",
        "sounds",
        "sound",
        "test tones",
        "tv themes",
        "commercials",
        "radio promos",
        "personal recordings",
        "untitled",
        "track",
        "my music",
        "music",
        "sound effects",
        "clips",
        "quotes",
        "movie quotes",
        "misc",
        "miscellaneous",
    }
)
# Voice-recorder and phone file names: "REC001", "VN-0045", "DM450012", "Voice 003", "Memo 12",
# "New Recording 7", "UNTITLED1" (ruling ct's school report).
_RECORDER_NAME: Final = re.compile(
    r"^(?:rec|vn|dm|ws|ds|dw|lsr|zoom|voice|memo|voice memo|new recording|recording|"
    r"untitled|audio)[\s_-]*\d{1,6}$"
)
_PERSONAL_WORDS: Final = re.compile(
    r"\bhome (?:recording|video|movie)s?\b|\bvoice ?memos?\b|\bvoicemail from\b|\bfamily\b|"
    r"\bbirthday (?:message|party)\b|\bschool report\b|\bmy (?:son|daughter|kids?)\b"
)
_UNREADABLE_TAG: Final = re.compile(r"^[?\s\ufffd]+$")
_SEPARATOR: Final = re.compile(r"\s+[-\u2013\u2014]\s+")
# 0.9.2: also "02-07 - ", the disc and the track as BeatNeat writes them.
_TRACK_PREFIX: Final = re.compile(r"^\s*(?:\d{1,2}-\d{1,3}\s+-\s+|\d{1,3}[\s._-]+|\(\d{1,3}\)\s*)")
_COPY_SUFFIX: Final = re.compile(r"(?:[\s_-]*copy\s*\(\d+\)|\s*\(\d+\)|\[\d+\])$", re.IGNORECASE)


@lru_cache(maxsize=16_384)
def fold(value: str | None) -> str:
    """Case, accent and punctuation folding for name matching ("Neil Rogers Show")."""

    text = unicodedata.normalize("NFKD", (value or "").casefold())
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = re.sub(r"[_]+", " ", text)
    text = re.sub(r"[^\w\s&'+\-/.]", " ", text)
    return " ".join(text.split())


def _windows(path: str) -> bool:
    return "\\" in path or ":" in path


def _segments(path: str) -> tuple[str, ...]:
    pure: PurePath = PureWindowsPath(path) if _windows(path) else PurePath(path)
    return tuple(fold(part) for part in pure.parts[:-1] if part not in {"\\", "/"})


def file_stem(path: str) -> str:
    """The file name without extension, track-number prefix or copy suffix."""

    pure: PurePath = PureWindowsPath(path) if _windows(path) else PurePath(path)
    stem = pure.stem
    stem = _COPY_SUFFIX.sub("", stem).strip()
    stem = _TRACK_PREFIX.sub("", without_leading_year(stem)).strip()
    return without_leading_year(stem)


def is_generic_source(name: str | None, generic_names: Collection[str] = ()) -> bool:
    folded = fold(name)
    return (
        folded in _GENERIC_SOURCES
        or folded in generic_names
        or bool(_UNREADABLE_TAG.match(name or "?"))
    )


# ---- facts and classification -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SignalFacts:
    """What the decoded audio says (``audio/content_signal``): None where not measured."""

    speech_share: float | None = None
    test_signal: TestSignal | None = None
    dominant_hz: float | None = None

    def document(self) -> dict[str, object]:
        return {
            "speech_share": None if self.speech_share is None else round(self.speech_share, 3),
            "test_signal": self.test_signal,
            "dominant_hz": None if self.dominant_hz is None else round(self.dominant_hz, 1),
        }


@dataclass(frozen=True, slots=True)
class ContentFacts:
    """One file as the classifier reads it."""

    path: str
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    genre: str | None = None
    date: str | None = None
    duration_seconds: float | None = None
    release_secondary_types: tuple[str, ...] = ()
    release_artist: str | None = None
    # A MusicBrainz release (or an AcoustID-linked recording) identifies the file's release.
    real_release: bool = False
    signal: SignalFacts | None = None


@dataclass(frozen=True, slots=True)
class Classification:
    """A class, why, and whether the file is too short to fingerprint."""

    content_class: str
    reasons: tuple[str, ...]
    personal: bool = False
    too_short_to_fingerprint: bool = False
    real_release: bool = False
    speech: bool | None = None

    def document(self) -> dict[str, object]:
        return {
            "content_class": self.content_class,
            "reasons": list(self.reasons),
            "personal": self.personal,
            "too_short_to_fingerprint": self.too_short_to_fingerprint,
            "real_release": self.real_release,
            "speech": self.speech,
        }


def untagged(facts: ContentFacts) -> bool:
    """No readable artist and no album: the test the voice-recorder name rule uses (a tag of
    question marks or replacement characters is unreadable)."""

    unreadable = any(
        value and _UNREADABLE_TAG.match(value)
        for value in (facts.artist, facts.album, facts.album_artist)
    )
    return unreadable or not (facts.artist or facts.album)


@lru_cache(maxsize=4_096)
def _personal_folders(folder: str) -> tuple[str, ...]:
    """The personal folders among the ones of ``folder`` (the same for all of its files)."""

    pure: PurePath = PureWindowsPath(folder) if _windows(folder) else PurePath(folder)
    return tuple(
        f"folder {segment!r}"
        for segment in (fold(part) for part in pure.parts if part not in {"\\", "/"})
        for pattern, content_class in _FOLDER_CLASSES
        if content_class == "personal" and pattern.match(segment)
    )


def personal_markers(
    facts: ContentFacts, *, name_words: PersonalNameWords = "untagged_only"
) -> tuple[str, ...]:
    """The strong signs of a personal recording (ruling ct): a personal folder, the private
    grouping's own tags, a voice-recorder file name, or personal words in the name. Research and
    provider lookups skip a file with any of them (``content_personal_recordings``).

    0.8.x (unreleased; part Y, ``content_personal_name_words``): the personal words ("family",
    "my son", "home recordings"...) count only for an untagged file under ``untagged_only`` (the
    default: 199 commercial tracks such as Sly & the Family Stone's "Family Affair" were skipped
    from research), wherever they appear under ``always`` (0.7.96's rule), never under ``off``."""

    split = (ntpath if _windows(facts.path) else os.path).split
    found = list(_personal_folders(split(facts.path)[0]))
    if fold(facts.album) == fold(PERSONAL_ALBUM) or fold(facts.album_artist) == fold(
        PERSONAL_ALBUM
    ):
        found.append("tagged Personal Recordings")
    if fold(facts.genre) == fold(PERSONAL_GENRE):
        found.append("genre Personal")
    without_tags = untagged(facts)
    named = name_words == "always" or (name_words == "untagged_only" and without_tags)
    if not without_tags and not named:
        # 0.9.9: a tagged file's name says nothing here. Folding every name took most of a
        # whole library's check (190,000 files: 23 s of 26 s).
        return tuple(dict.fromkeys(found))
    stem = fold(file_stem(facts.path))
    title = fold(facts.title)
    if (_RECORDER_NAME.match(stem) or (title and _RECORDER_NAME.match(title))) and without_tags:
        found.append("a voice-recorder file name without readable tags")
    if named:
        for text in (stem, title):
            if text and _PERSONAL_WORDS.search(text):
                found.append(
                    "personal words in the name"
                    if name_words == "always"
                    else "personal words in the name of a file without readable tags"
                )
                break
    return tuple(dict.fromkeys(found))


def _name_class(text: str) -> str | None:
    for pattern, content_class in _NAME_CLASSES:
        if pattern.search(text):
            return content_class
    return None


def classify(
    facts: ContentFacts,
    *,
    personal_detection: bool = True,
    personal_name_words: PersonalNameWords = "untagged_only",
    generic_names: Collection[str] = (),
) -> Classification:
    """The content class of one file and the reasons, strongest first.

    Personal markers come first (privacy, ruling ct), then the groupings' own tags, a genre or
    release type naming a class, folder names, the file name's words, and the audio's
    test-signal shape and speech share; a short speech clip without a class is a sound bite.
    A file identified on a real release keeps ``real_release`` (its class is still named)."""

    reasons: list[str] = []
    too_short = (
        facts.duration_seconds is not None
        and facts.duration_seconds < TOO_SHORT_TO_FINGERPRINT_SECONDS
    )
    signal = facts.signal or SignalFacts()
    speech: bool | None = None
    if signal.speech_share is not None:
        speech = signal.speech_share >= SPEECH_SHARE
    personal = personal_markers(facts, name_words=personal_name_words) if personal_detection else ()

    def result(content_class: str) -> Classification:
        return Classification(
            content_class=content_class,
            reasons=tuple(dict.fromkeys(reasons)),
            personal=content_class == "personal",
            too_short_to_fingerprint=too_short,
            real_release=facts.real_release,
            speech=speech,
        )

    if personal:
        reasons.extend(personal)
        return result("personal")
    album_class = _ALBUM_CLASSES.get(fold(facts.album))
    if album_class is not None and (
        is_generic_source(facts.album_artist, generic_names)
        or fold(facts.album_artist) == fold(PERSONAL_ALBUM)
    ):
        reasons.append(f"album {facts.album!r}")
    types = {fold(value) for value in facts.release_secondary_types}
    if fold(facts.release_artist) == fold(NO_ARTIST) or fold(facts.artist) == fold(NO_ARTIST):
        reasons.append("credited to [no artist]")
        if "sound effect" in fold(facts.album) or fold(facts.genre) in {"sound effects", "sfx"}:
            return result("sound_effects")
    genre_class = _GENRE_CLASSES.get(fold(facts.genre))
    if types & _SPOKEN_TYPES:
        reasons.append("a spoken-word release type")
        if genre_class not in _COMEDY_CLASSES:
            return result("spoken_word")
    if signal.test_signal in {"tone", "sweep", "noise"}:
        reasons.append(f"a test signal ({signal.test_signal})")
        return result("test_signal")
    candidates: list[tuple[str, str]] = []
    if album_class is not None and f"album {facts.album!r}" in reasons:
        candidates.append((album_class, f"album {facts.album!r}"))
    if genre_class is not None:
        candidates.append((genre_class, f"genre {facts.genre!r}"))
    for segment in reversed(_segments(facts.path)):
        for pattern, content_class in _FOLDER_CLASSES:
            if pattern.match(segment):
                candidates.append((content_class, f"folder {segment!r}"))
                break
    name_text = " ".join(fold(value) for value in (file_stem(facts.path), facts.title) if value)
    name_class = _name_class(name_text)
    if name_class is not None:
        candidates.append((name_class, "the file name's words"))
    # The specific classes a name or folder gives win over the broad comedy ones.
    order = (
        "test_signal",
        "sound_effects",
        "commercial",
        "radio_promo",
        "tv_theme",
        "spoken_word",
        "radio_bit",
        "sound_bite",
        "clip",
    )
    chosen: str | None = None
    for wanted in order:
        for content_class, reason in candidates:
            if content_class == wanted:
                chosen = content_class
                reasons.append(reason)
                break
        if chosen is not None:
            break
    if chosen in _COMEDY_CLASSES or (chosen is None and speech):
        if (
            facts.duration_seconds is not None
            and facts.duration_seconds < SOUND_BITE_MAX_SECONDS
            and speech is not False
        ):
            reasons.append(f"{facts.duration_seconds:.1f} s of speech")
            return result("sound_bite")
        if chosen is None:
            reasons.append(f"speech share {signal.speech_share:.2f}")
            return result("clip")
    if chosen is not None:
        if chosen == "tv_theme" and speech:
            reasons.append("speech, not a theme")
            return result("clip")
        return result(chosen)
    if signal.speech_share is not None and signal.speech_share < MUSIC_SHARE:
        reasons.append(f"speech share {signal.speech_share:.2f}")
    return result("music")


# ---- sources ----------------------------------------------------------------------------------


def name_parts(path: str, title: str | None) -> tuple[str | None, str | None]:
    """The source and title an "Artist - Title" file name gives."""

    stem = file_stem(path)
    parts = _SEPARATOR.split(stem, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return None, (title or stem or None)


def source_of(
    facts: ContentFacts,
    *,
    clip_credit: ClipCredit = "show_or_film",
    generic_names: Collection[str] = (),
) -> str | None:
    """The source a clip is grouped by (ruling cu): the show, film, comedian, brand or station.

    ``show_or_film``: the source the file name gives ("Caddyshack - Cinderella Story") over the
    artist tag (an actor, "Bill Murray"), then the album artist, then the artist tag, then the
    folder; ``performer``: the artist tag first. Placeholders ("Comedy", "[unknown]", "????")
    name no source; None when nothing does (ruling cr then applies). ``generic_names``
    (folded, ``fold``): the user's container and intake folders, which name no source either
    (0.8.59; the product names none of a user's own folders)."""

    name_source, _title = name_parts(facts.path, facts.title)
    folder: str | None = None
    segments = PureWindowsPath(facts.path).parts[:-1] if facts.path else ()
    if segments:
        candidate = segments[-1]
        if not any(pattern.match(fold(candidate)) for pattern, _class in _FOLDER_CLASSES):
            folder = candidate
    order = (
        (name_source, facts.album_artist, facts.artist, folder)
        if clip_credit == "show_or_film"
        else (facts.artist, name_source, facts.album_artist, folder)
    )
    for named in order:
        if named and not is_generic_source(named, generic_names):
            return " ".join(named.split())
    return None


def clip_title(facts: ContentFacts) -> str | None:
    """The clip's title: the title tag, else the file name's title part."""

    if facts.title and not is_generic_source(facts.title):
        return facts.title
    _source, title = name_parts(facts.path, facts.title)
    return title


# ---- representative-cover keyword overrides ---------------------------------------------------

_PAIR_SEPARATOR: Final = re.compile(r"\s*=\s*")
MAX_KEYWORD_OVERRIDES: Final = 128


def keyword_overrides(value: str) -> tuple[tuple[str, str], ...]:
    """The (source, keywords) pairs of ``representative_cover_keyword_overrides``:
    "Budweiser = Budweiser neon sign; Caddyshack = golf course", separated by semicolons or new
    lines, each source once (1-200 characters a side), at most 128 pairs."""

    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in re.split(r"[;\n]", value or ""):
        entry = " ".join(raw.split())
        if not entry:
            continue
        parts = _PAIR_SEPARATOR.split(entry, maxsplit=1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(
                "A keyword override is 'source = keywords' (e.g. Budweiser = Budweiser neon "
                f"sign): {entry!r}."
            )
        source, keywords = (" ".join(part.split()) for part in parts)
        for text in (source, keywords):
            if len(text) > 200 or any(ord(character) < 32 for character in text):
                raise ValueError(f"A keyword override side is 1-200 characters: {text!r}.")
        key = fold(source)
        if key in seen:
            raise ValueError(f"The source {source!r} is named twice.")
        seen.add(key)
        pairs.append((source, keywords))
    if len(pairs) > MAX_KEYWORD_OVERRIDES:
        raise ValueError(f"At most {MAX_KEYWORD_OVERRIDES} keyword overrides may be named.")
    return tuple(pairs)


def keyword_overrides_text(pairs: Iterable[tuple[str, str]]) -> str:
    return "; ".join(f"{source} = {keywords}" for source, keywords in pairs)


def keywords_for(value: str, *names: str | None) -> str | None:
    """The override keywords for the first of ``names`` the setting lists, else None."""

    overrides = {fold(source): keywords for source, keywords in keyword_overrides(value)}
    for name in names:
        if name and fold(name) in overrides:
            return overrides[fold(name)]
    return None


# ---- groupings --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GroupingPolicy:
    """The settings of rulings (co)-(cu) a grouping plan follows."""

    shape: GroupingShape = "by_source_size"
    min_clips: int = 3
    date: GroupingDate = "source_first_year"
    comedy_genre: ComedyGenre = "comedy"
    unidentified_artist: UnidentifiedArtist = "unknown"
    no_artist_credit: NoArtistCredit = "label_or_series"
    personal: PersonalRecordings = "private_grouping"
    clip_credit: ClipCredit = "show_or_film"


@dataclass(frozen=True, slots=True)
class GroupingInput:
    """One classified file a grouping plan places."""

    path: str
    content_class: str
    title: str | None
    source: str | None
    current: Mapping[str, str | None] = field(default_factory=dict)
    # The key that tells distinct clips apart (copies share it): the folded title by default.
    clip_key: str | None = None
    # Ruling cp: the year the source first appeared (a film's release, a series' premiere).
    source_year: int | None = None
    # Ruling cs: the release's series and label for a "[no artist]" sound-effects release.
    release_series: str | None = None
    release_label: str | None = None
    real_release: bool = False


@dataclass(frozen=True, slots=True)
class GroupingRow:
    """The values a file takes, the fields it clears, or why it waits. ``rulings`` are the
    applied rules' internal identifiers; the document names the rules (``rules``, 0.8.36)."""

    path: str
    content_class: str
    values: Mapping[str, str]
    clear: tuple[str, ...] = ()
    hold_reason: str | None = None
    rulings: tuple[str, ...] = ()
    album_kind: Literal["own", "shared", "private", "release", "none"] = "none"
    notes: tuple[str, ...] = ()

    def document(self) -> dict[str, object]:
        return {
            "path": self.path,
            "content_class": self.content_class,
            "values": dict(self.values),
            "clear": list(self.clear),
            "hold_reason": self.hold_reason,
            "rules": [rule_name(ruling) for ruling in self.rulings],
            "album_kind": self.album_kind,
            "notes": list(self.notes),
        }


def genre_for(content_class: str, policy: GroupingPolicy) -> str | None:
    if content_class in _COMEDY_CLASSES:
        return COMEDY_GENRES[policy.comedy_genre]
    return CLASS_GENRES.get(content_class)


def own_album_title(source: str, content_class: str) -> str:
    kind = OWN_ALBUM_KINDS.get(content_class, "Clips")
    return f"{source} {ALBUM_DASH} {kind}"


def _date_fields(
    year: int | None, current_date: str | None, policy: GroupingPolicy
) -> tuple[dict[str, str], tuple[str, ...], str | None]:
    """Ruling cp: the date a grouping album sets, the date it clears, a note."""

    if policy.date == "keep_file_dates":
        return {}, (), None
    if policy.date == "source_first_year" and year is not None:
        return {"date": str(year)}, (), None
    if current_date:
        return {}, ("date",), "a stale date cleared (no date for this grouping)"
    return {}, (), None


def _family(content_class: str) -> str:
    """Classes counted together for a source's own album (a show's clips and bites)."""

    return "clip" if content_class in {"clip", "sound_bite"} else content_class


def plan_groupings(
    items: Sequence[GroupingInput], policy: GroupingPolicy
) -> tuple[GroupingRow, ...]:
    """The values rows rulings (co)-(cu) give ``items`` (see the module).

    A real release keeps its album ("real release first"; a "[no artist]" release takes its
    series or label, ruling cs); a personal recording goes to the private grouping (ct); an
    unidentified clip takes "[unknown]" on its class's shared album (cr); an identified source
    gets its own album or shares one by its distinct clips (co); dates follow (cp), genres (cq),
    track numbers count each album's distinct clips by artist then title (copies share one)."""

    counts = _clip_counts(items)
    rows = [_place(item, policy, counts) for item in items]
    return _numbered(rows, items)


def _clip_counts(items: Sequence[GroupingInput]) -> dict[tuple[str, str], set[str]]:
    counts: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in items:
        if (
            item.content_class in GROUPED_CLASSES
            and item.source
            and fold(item.source) != fold(UNKNOWN_ARTIST)
            and not item.real_release
            and item.content_class not in {"personal", "test_signal", "sound_effects"}
        ):
            key = item.clip_key or fold(item.title) or item.path
            counts[(fold(item.source), _family(item.content_class))].add(key)
    return counts


def own_album_sources(items: Sequence[GroupingInput], policy: GroupingPolicy) -> frozenset[str]:
    """The folded sources that get an album of their own under ruling (co)."""

    if policy.shape == "shared_albums":
        return frozenset()
    counts = _clip_counts(items)
    return frozenset(
        source
        for (source, _family_name), clips in counts.items()
        if policy.shape == "own_album_per_source" or len(clips) >= policy.min_clips
    )


def _place(
    item: GroupingInput,
    policy: GroupingPolicy,
    counts: Mapping[tuple[str, str], set[str]],
) -> GroupingRow:
    current = item.current
    current_date = current.get("date")
    content_class = item.content_class
    values: dict[str, str]
    clear: tuple[str, ...]
    if content_class == "personal":
        if policy.personal == "off":
            return GroupingRow(item.path, content_class, {}, notes=("personal detection off",))
        if policy.personal == "hold":
            return GroupingRow(
                item.path,
                content_class,
                {},
                hold_reason=("a personal recording: kept out of research"),
                rulings=("(ct)",),
                album_kind="private",
            )
        values = {
            "album": PERSONAL_ALBUM,
            "album_artist": PERSONAL_ALBUM,
            "artist": PERSONAL_ALBUM,
            "genre": PERSONAL_GENRE,
        }
        cleared: tuple[str, ...] = ("date",) if current_date else ()
        return GroupingRow(
            item.path,
            content_class,
            values,
            clear=cleared,
            rulings=("(ct)",),
            album_kind="private",
            notes=("give it a neutral title with no name",),
        )
    if content_class not in GROUPED_CLASSES:
        return GroupingRow(item.path, content_class, {}, notes=("not grouped",))
    genre = genre_for(content_class, policy)
    if item.real_release:
        values = {}
        rulings: list[str] = ["Real release"]
        if content_class == "sound_effects" and fold(current.get("album_artist")) in {
            fold(NO_ARTIST),
            "",
        }:
            credit = item.release_series or item.release_label
            if policy.no_artist_credit == "label_or_series" and credit:
                values.update({"artist": credit, "album_artist": credit})
                rulings.append("(cs)")
        if genre and fold(current.get("genre")) != fold(genre):
            values["genre"] = genre
            rulings.append("(cq)" if content_class in _COMEDY_CLASSES else "(cn)")
        return GroupingRow(
            item.path,
            content_class,
            values,
            rulings=tuple(rulings),
            album_kind="release",
            notes=("a track of a real release keeps it",),
        )
    title = item.title
    if content_class == "test_signal":
        values = {
            "album": SHARED_ALBUMS["test_signal"],
            "album_artist": VARIOUS_ARTISTS,
            "artist": SHARED_ALBUMS["test_signal"],
        }
        if genre:
            values["genre"] = genre
        date_values, clear, note = _date_fields(None, current_date, policy)
        values.update(date_values)
        return GroupingRow(
            item.path,
            content_class,
            values,
            clear=clear,
            rulings=("(cn)", "(cp)"),
            album_kind="shared",
            notes=tuple(filter(None, (note,))),
        )
    source = item.source
    if source is None or fold(source) == fold(UNKNOWN_ARTIST):
        if policy.unidentified_artist == "hold":
            return GroupingRow(
                item.path,
                content_class,
                {},
                hold_reason=("an unidentified clip: identify it by listening"),
                rulings=("(cr)",),
            )
        artist = UNKNOWN_ARTIST if policy.unidentified_artist == "unknown" else VARIOUS_ARTISTS
        values = {
            "album": SHARED_ALBUMS.get(content_class, "Comedy"),
            "album_artist": VARIOUS_ARTISTS,
            "artist": artist,
        }
        if genre:
            values["genre"] = genre
        date_values, clear, note = _date_fields(None, current_date, policy)
        values.update(date_values)
        return GroupingRow(
            item.path,
            content_class,
            values,
            clear=clear,
            rulings=("(cr)", "(cp)", "(cq)") if content_class in _COMEDY_CLASSES else ("(cr)",),
            album_kind="shared",
            notes=tuple(filter(None, (note,))),
        )
    distinct = len(counts.get((fold(source), _family(content_class)), ()))
    own = policy.shape == "own_album_per_source" or (
        policy.shape == "by_source_size" and distinct >= policy.min_clips
    )
    if content_class in {"sound_effects"}:
        own = False
    if own:
        values = {
            "album": own_album_title(source, content_class),
            "album_artist": source,
            "artist": source,
        }
        year = item.source_year
        kind: Literal["own", "shared"] = "own"
    else:
        values = {
            "album": SHARED_ALBUMS.get(content_class, "Comedy"),
            "album_artist": VARIOUS_ARTISTS,
            "artist": source,
        }
        year = None
        kind = "shared"
    if genre:
        values["genre"] = genre
    if title:
        values["title"] = title
    date_values, clear, note = _date_fields(year, current_date, policy)
    values.update(date_values)
    rulings = ["(co)", "(cu)", "(cp)"]
    if content_class in _COMEDY_CLASSES:
        rulings.append("(cq)")
    notes = [f"{distinct} distinct clip(s) of {source}"]
    if note:
        notes.append(note)
    if own and year is None and policy.date == "source_first_year":
        notes.append("the source's first year is not known: no date")
    return GroupingRow(
        item.path,
        content_class,
        values,
        clear=clear,
        rulings=tuple(rulings),
        album_kind=kind,
        notes=tuple(notes),
    )


def _numbered(rows: list[GroupingRow], items: Sequence[GroupingInput]) -> tuple[GroupingRow, ...]:
    """Track numbers 1..N per grouping album, by artist then title; copies share a number.
    Real releases, held rows and the private grouping keep theirs."""

    by_album: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        if (
            row.album_kind in {"own", "shared"}
            and row.hold_reason is None
            and "album" in row.values
        ):
            by_album[fold(row.values["album"])].append(index)
    numbered = list(rows)
    for indexes in by_album.values():
        keys: dict[tuple[str, str], list[int]] = defaultdict(list)
        for index in indexes:
            item = items[index]
            row = rows[index]
            clip = item.clip_key or fold(row.values.get("title") or item.title) or item.path
            keys[(fold(row.values.get("artist")), clip)].append(index)
        for number, key in enumerate(sorted(keys), start=1):
            for index in keys[key]:
                row = numbered[index]
                numbered[index] = replace(row, values={**row.values, "track": str(number)})
    return tuple(numbered)


def distinct_sources(rows: Iterable[GroupingRow]) -> dict[str, int]:
    """Rows per album (a summary for the audit)."""

    found: dict[str, int] = defaultdict(int)
    for row in rows:
        album = row.values.get("album")
        if album:
            found[album] += 1
    return dict(sorted(found.items()))


__all__ = [
    "ALBUM_DASH",
    "CLASS_GENRES",
    "COMEDY_GENRES",
    "CONTENT_CLASSES",
    "GROUPED_CLASSES",
    "NO_ARTIST",
    "OWN_ALBUM_KINDS",
    "PERSONAL_ALBUM",
    "PERSONAL_GENRE",
    "SHARED_ALBUMS",
    "SOUND_BITE_MAX_SECONDS",
    "TOO_SHORT_TO_FINGERPRINT_SECONDS",
    "UNKNOWN_ARTIST",
    "VARIOUS_ARTISTS",
    "Classification",
    "ContentFacts",
    "GroupingInput",
    "GroupingPolicy",
    "GroupingRow",
    "PersonalNameWords",
    "SignalFacts",
    "classify",
    "clip_title",
    "distinct_sources",
    "file_stem",
    "fold",
    "genre_for",
    "is_generic_source",
    "keyword_overrides",
    "keyword_overrides_text",
    "keywords_for",
    "name_parts",
    "own_album_sources",
    "own_album_title",
    "personal_markers",
    "plan_groupings",
    "source_of",
    "untagged",
]
