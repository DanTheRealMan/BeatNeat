"""Performer and composer credits, modelled separately (0.7.79, roadmap 24).

Reviews held dozens of tracks whose artist tag (TPE1) names the song's composer
or songwriter ("Frank Churchill - Dumbo: Baby Mine", "John Kander - Cell Block Tango", "Alan
Menken - I Won't Say") and classical recordings credited to the composer ("Johann Strauss II -
Roses From the South"). Research searched MusicBrainz for the composer's recordings, found none or
someone else's, and dropped the recordings the file's own fingerprint named, because their credit
(the performer: Cliff Edwards, Catherine Zeta-Jones, Susan Egan, an orchestra and its conductor)
did not agree with the tag.

This module reads the two credits apart:

* **The artist tag names the composer** (``artist_tag_composer_cue``) when the file's composer tag
  (TCOM) names the artist, when MusicBrainz's work relationships (read only when cached, or with
  ``work_lookups="fetch"``) credit the artist as the work's composer, lyricist or writer, or when
  the artist is a classical composer (``CLASSICAL_COMPOSERS`` plus the setting's own names).
* **The performer** (``performer_from_recordings``) is the artist credit of the recordings the
  file's AcoustID fingerprint names whose title is the song's (a film or show prefix such as
  "Dumbo: " and a "(Film, 1941)" suffix ignored) and whose length agrees with the file. None of
  them may be credited to the tagged artist (then the tag is the performer: a singer-songwriter),
  and one performer must stand out (two performances of a symphony at the file's length leave it
  unresolved).
* **The proposal** of that performer's recording takes the performer as its artist (for classical
  recordings by ``classical_artist``: the performer, the composer, or "composer; performer"), the
  tagged artist moves to the composer field (``composer_field``), and the album artist stays the
  album rules' (rulings f, h and l decide cast albums and soundtracks; ``featured_artist_policy``
  keeps only the primary act).

Credit-model proposals are Review-only by default (``route="review_only"``): they carry
``COMPOSER_CREDIT_MARKER`` and "Human Review is mandatory; nothing is auto-applied". With
``route="automatic"`` Full Auto may write the performer when the fingerprint names that
performer's recording and no other performer fits.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from beatneat.application.proposal_quality import artist_identity_similarity
from beatneat.domain.album_title import album_title_key, song_titles_match
from beatneat.domain.artist_credit import (
    FeaturedArtistJoinStyle,
    FeaturedArtistPolicy,
    artist_credit_for_policy,
)
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.name_lists import split_names

# Moderate (route review_only): the file's artist tag names the song's composer, and the recording
# the file's fingerprint names credits its performer, who is proposed as the artist.
COMPOSER_CREDIT_MARKER = (
    "artist tag names the composer; the fingerprint's recording names the performer v1"
)
# Informational: a classical recording, its artist written by the classical-artist convention.
CLASSICAL_CREDIT_MARKER = "classical recording credited by the classical-artist convention v1"
# Moderate: the proposal credits the song's composer (the file's tagged artist) as its performer
# while the file's fingerprint names other performers, or a classical composer while the
# convention writes the performer.
COMPOSER_AS_PERFORMER_MARKER = "proposal credits the song's composer as its performer v1"
# Research cue source of a performer's recording the fingerprint names (credit model).
PERFORMER_LEAD_SOURCE = "AcoustID fingerprint performer of a composer-credited file"
REVIEW_ONLY_SENTENCE = "Human Review is mandatory; nothing is auto-applied."

CreditModelMode = Literal["propose_performer", "report_only", "off"]
ClassicalArtistConvention = Literal["performer", "composer", "composer_performer"]
ComposerFieldChoice = Literal["move_artist", "keep_current"]
CreditModelRoute = Literal["review_only", "automatic"]
WorkLookupChoice = Literal["cached_only", "fetch", "off"]
CREDIT_MODEL_MODES: tuple[CreditModelMode, ...] = ("propose_performer", "report_only", "off")
CLASSICAL_ARTIST_CONVENTIONS: tuple[ClassicalArtistConvention, ...] = (
    "performer",
    "composer",
    "composer_performer",
)
COMPOSER_FIELD_CHOICES: tuple[ComposerFieldChoice, ...] = ("move_artist", "keep_current")
CREDIT_MODEL_ROUTES: tuple[CreditModelRoute, ...] = ("review_only", "automatic")
WORK_LOOKUP_CHOICES: tuple[WorkLookupChoice, ...] = ("cached_only", "fetch", "off")
CueKind = Literal["composer_tag", "work_credit", "classical"]


@dataclass(frozen=True, slots=True)
class CreditModelPolicy:
    """The credit-model settings (``credit_model_*``, 0.7.79)."""

    mode: CreditModelMode = "propose_performer"
    classical_artist: ClassicalArtistConvention = "performer"
    composer_field: ComposerFieldChoice = "move_artist"
    route: CreditModelRoute = "review_only"
    work_lookups: WorkLookupChoice = "cached_only"
    duration_tolerance_seconds: int = 3
    composer_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.mode not in CREDIT_MODEL_MODES:
            raise ValueError("Unknown credit-model mode.")
        if self.classical_artist not in CLASSICAL_ARTIST_CONVENTIONS:
            raise ValueError("Unknown classical-artist convention.")
        if self.composer_field not in COMPOSER_FIELD_CHOICES:
            raise ValueError("Unknown composer-field choice.")
        if self.route not in CREDIT_MODEL_ROUTES:
            raise ValueError("Unknown credit-model route.")
        if self.work_lookups not in WORK_LOOKUP_CHOICES:
            raise ValueError("Unknown work-relationship lookup choice.")
        if not 1 <= self.duration_tolerance_seconds <= 15:
            raise ValueError("The credit-model length tolerance is 1 to 15 seconds.")
        if len(self.composer_names) > 64:
            raise ValueError("At most 64 extra composer names.")

    def research_stamp(self) -> str:
        """A short stamp of the research fields that differ from the defaults; "" when none."""

        default = CreditModelPolicy()
        changed = sorted(
            (name, str(getattr(self, name)))
            for name in CREDIT_MODEL_RESEARCH_FIELDS
            if getattr(self, name) != getattr(default, name)
        )
        if not changed:
            return ""
        return "cm" + hashlib.sha256(repr(changed).encode("utf-8")).hexdigest()[:8]


CREDIT_MODEL_RESEARCH_FIELDS = (
    "mode",
    "classical_artist",
    "composer_field",
    "work_lookups",
    "duration_tolerance_seconds",
    "composer_names",
)
DEFAULT_CREDIT_MODEL_POLICY = CreditModelPolicy()

# Classical composers, as tags credit them (full names; the surname alone matches too). A
# performer-composer (Kreisler, Rachmaninoff) is handled by the fingerprint: a recording credited
# to the composer himself keeps the tag.
CLASSICAL_COMPOSERS: tuple[str, ...] = (
    "Isaac Albeniz",
    "Tomaso Albinoni",
    "Gregorio Allegri",
    "Thomas Arne",
    "Carl Philipp Emanuel Bach",
    "Johann Christian Bach",
    "Johann Sebastian Bach",
    "Samuel Barber",
    "Bela Bartok",
    "Ludwig van Beethoven",
    "Vincenzo Bellini",
    "Alban Berg",
    "Hector Berlioz",
    "Georges Bizet",
    "Luigi Boccherini",
    "Alexander Borodin",
    "Johannes Brahms",
    "Benjamin Britten",
    "Max Bruch",
    "Anton Bruckner",
    "Ferruccio Busoni",
    "William Byrd",
    "Joseph Canteloube",
    "Emmanuel Chabrier",
    "Marc-Antoine Charpentier",
    "Frederic Chopin",
    "Muzio Clementi",
    "Aaron Copland",
    "Arcangelo Corelli",
    "Francois Couperin",
    "Carl Czerny",
    "Claude Debussy",
    "Leo Delibes",
    "Frederick Delius",
    "Gaetano Donizetti",
    "John Dowland",
    "Paul Dukas",
    "Maurice Durufle",
    "Antonin Dvorak",
    "Edward Elgar",
    "Manuel de Falla",
    "Gabriel Faure",
    "John Field",
    "Cesar Franck",
    "Girolamo Frescobaldi",
    "Andrea Gabrieli",
    "Giovanni Gabrieli",
    "George Gershwin",
    "Carlo Gesualdo",
    "Alberto Ginastera",
    "Alexander Glazunov",
    "Mikhail Glinka",
    "Christoph Willibald Gluck",
    "Charles Gounod",
    "Enrique Granados",
    "Edvard Grieg",
    "George Frideric Handel",
    "Joseph Haydn",
    "Michael Haydn",
    "Paul Hindemith",
    "Gustav Holst",
    "Arthur Honegger",
    "Johann Nepomuk Hummel",
    "Engelbert Humperdinck",
    "Charles Ives",
    "Leos Janacek",
    "Aram Khachaturian",
    "Zoltan Kodaly",
    "Erich Wolfgang Korngold",
    "Franz Lehar",
    "Ruggero Leoncavallo",
    "Franz Liszt",
    "Jean-Baptiste Lully",
    "Gustav Mahler",
    "Pietro Mascagni",
    "Jules Massenet",
    "Felix Mendelssohn",
    "Olivier Messiaen",
    "Giacomo Meyerbeer",
    "Claudio Monteverdi",
    "Wolfgang Amadeus Mozart",
    "Leopold Mozart",
    "Modest Mussorgsky",
    "Carl Nielsen",
    "Jacques Offenbach",
    "Carl Orff",
    "Johann Pachelbel",
    "Niccolo Paganini",
    "Giovanni Pierluigi da Palestrina",
    "Arvo Part",
    "Giovanni Battista Pergolesi",
    "Amilcare Ponchielli",
    "Francis Poulenc",
    "Sergei Prokofiev",
    "Giacomo Puccini",
    "Henry Purcell",
    "Sergei Rachmaninoff",
    "Jean-Philippe Rameau",
    "Maurice Ravel",
    "Ottorino Respighi",
    "Nikolai Rimsky-Korsakov",
    "Joaquin Rodrigo",
    "Gioachino Rossini",
    "Camille Saint-Saens",
    "Pablo de Sarasate",
    "Erik Satie",
    "Alessandro Scarlatti",
    "Domenico Scarlatti",
    "Arnold Schoenberg",
    "Franz Schubert",
    "Clara Schumann",
    "Robert Schumann",
    "Alexander Scriabin",
    "Dmitri Shostakovich",
    "Jean Sibelius",
    "Bedrich Smetana",
    "Johann Strauss",
    "Johann Strauss I",
    "Johann Strauss II",
    "Josef Strauss",
    "Richard Strauss",
    "Igor Stravinsky",
    "Arthur Sullivan",
    "Franz von Suppe",
    "Thomas Tallis",
    "Pyotr Ilyich Tchaikovsky",
    "Georg Philipp Telemann",
    "Ralph Vaughan Williams",
    "Giuseppe Verdi",
    "Tomas Luis de Victoria",
    "Heitor Villa-Lobos",
    "Antonio Vivaldi",
    "Richard Wagner",
    "Emile Waldteufel",
    "Carl Maria von Weber",
    "Anton Webern",
    "Charles-Marie Widor",
    "Hugo Wolf",
)
_GENERIC_CREDITS = frozenset(
    {
        "",
        "unknown",
        "unknown artist",
        "anonymous",
        "traditional",
        "various",
        "various artist",
        "various artists",
        "disney",
        "walt disney",
        "original cast",
        "cast",
        "soundtrack",
    }
)
_NAME_SPLIT = re.compile(r"\s*(?:/|;|,|&|\+|\band\b|\bwith\b)\s*", re.IGNORECASE)
# "Dumbo: Baby Mine", "Snow White And The Seven Dwarfs: I'm Wishing" (U+2236 RATIO in many tags).
_RATIO = chr(0x2236)
_WORK_PREFIX = re.compile(rf"^(?P<work>[^:{_RATIO}]{{2,80}})\s*[:{_RATIO}]\s+(?P<song>.+)$")
# "(Pinocchio, 1940)", "(The Aristocats, 1970)", "(Hercules, 1997)".
_FILM_SUFFIX = re.compile(r"\s*\((?P<work>[^()]{2,80}),\s*(?:19|20)\d{2}\)\s*$")


@dataclass(frozen=True, slots=True)
class ComposerCue:
    """Why the file's artist tag is read as the song's composer."""

    kind: CueKind
    composer: str
    classical: bool

    def describe(self) -> str:
        return {
            "composer_tag": f'the file\'s composer tag names "{self.composer}"',
            "work_credit": f'MusicBrainz credits "{self.composer}" as the work\'s composer',
            "classical": f'"{self.composer}" is a classical composer',
        }[self.kind]


@dataclass(frozen=True, slots=True)
class RecordingCredit:
    """A recording the file's fingerprint names: its credit, title and length."""

    recording_id: str
    title: str
    artist_credit: str
    duration_ms: int | None
    score: float = 1.0


@dataclass(frozen=True, slots=True)
class PerformerChoice:
    """The performer the fingerprint's recordings name, and its recordings."""

    performer: str
    recording_ids: tuple[str, ...]
    others: tuple[str, ...]
    cue: ComposerCue
    duration_seconds: float | None


def fold_name(value: str | None) -> str:
    """Case, accent and punctuation-free form of a name ("Antonín Dvořák" -> "antonin dvorak")."""

    text = unicodedata.normalize("NFKD", (value or "").casefold())
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.replace("ø", "o").replace("ß", "ss").replace("'", "")
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def credited_names(value: str | None) -> tuple[str, ...]:
    """The names of a credit or composer tag: "Al Hoffman/Jerry Livingston/Mack David"."""

    return tuple(part.strip() for part in _NAME_SPLIT.split(value or "") if part and part.strip())


def classical_composer(name: str | None, extra: Iterable[str] = ()) -> str | None:
    """The classical composer ``name`` names (a full name or a surname), or None."""

    folded = fold_name(name)
    if not folded or folded in _GENERIC_CREDITS:
        return None
    tokens = folded.split()
    for composer in (*CLASSICAL_COMPOSERS, *extra):
        full = fold_name(composer)
        if not full:
            continue
        full_tokens = full.split()
        surname = full_tokens[-1] if full_tokens[-1] not in {"i", "ii", "iii"} else full_tokens[-2]
        if folded in (full, surname):
            return composer
        if surname in tokens and set(tokens) <= set(full_tokens) | {"i", "ii", "iii"}:
            return composer
    return None


def _names_same_person(left: str | None, right: str | None) -> bool:
    first, second = fold_name(left), fold_name(right)
    if not first or not second:
        return False
    if first == second:
        return True
    # "Johann Strauss" and "Johann Strauss II"; "Mack Davic" (a typo) and "Mack David".
    first_tokens, second_tokens = set(first.split()), set(second.split())
    ordinals = {"i", "ii", "iii", "jr", "sr"}
    if first_tokens - ordinals == second_tokens - ordinals:
        return True
    return artist_identity_similarity(left, right) >= 0.9


def artist_tag_composer_cue(
    artist: str | None,
    composer_tag: str | None,
    *,
    policy: CreditModelPolicy,
    work_composers: Iterable[str] = (),
) -> ComposerCue | None:
    """Why the file's artist tag reads as the song's composer, or None (it names a performer).

    Every name of the artist tag ("Mack David, Jerry Livingston & Al Hoffman", "Frank Churchill &
    Larry Morey") must be one of the file's composers (TCOM), one MusicBrainz credits as the
    work's composer, lyricist or writer, or a classical composer.
    """

    names = credited_names(artist)
    if not names or fold_name(artist) in _GENERIC_CREDITS:
        return None
    tagged = credited_names(composer_tag)
    works = tuple(work_composers)
    classical = [classical_composer(name, policy.composer_names) for name in names]
    if all(classical):
        return ComposerCue("classical", names[0] if len(names) == 1 else str(artist), True)
    if tagged and all(any(_names_same_person(name, other) for other in tagged) for name in names):
        return ComposerCue("composer_tag", str(artist).strip(), any(classical))
    if works and all(any(_names_same_person(name, other) for other in works) for name in names):
        return ComposerCue("work_credit", str(artist).strip(), any(classical))
    extra = [fold_name(value) for value in policy.composer_names]
    if extra and all(fold_name(name) in extra for name in names):
        return ComposerCue("composer_tag", str(artist).strip(), False)
    return None


def credited_song_title(title: str | None) -> str:
    """The song's own title, without a work prefix or a "(Film, Year)" suffix.

    "Dumbo: Baby Mine" -> "Baby Mine"; "I've Got No Strings (Pinocchio, 1940)" -> "I've Got No
    Strings"; "Beauty And The Beast: The Broadway Musical: Home" -> "Home".
    """

    text = " ".join((title or "").split())
    text = _FILM_SUFFIX.sub("", text).strip() or text
    while True:
        found = _WORK_PREFIX.match(text)
        if found is None or not found.group("song").strip():
            return text
        text = found.group("song").strip()


def names_song(recording_title: str | None, file_title: str | None) -> bool:
    """A recording's title names the file's song, prefixes and suffixes ignored."""

    if not recording_title or not file_title:
        return False
    candidates = {file_title, credited_song_title(file_title)}
    recordings = {recording_title, credited_song_title(recording_title)}
    for left in recordings:
        for right in candidates:
            if song_titles_match(left, right):
                return True
            key_left, key_right = album_title_key(left), album_title_key(right)
            if key_left and key_left == key_right:
                return True
    return False


def performer_from_recordings(
    recordings: Sequence[RecordingCredit],
    *,
    artist: str | None,
    title: str | None,
    local_seconds: float | None,
    cue: ComposerCue,
    policy: CreditModelPolicy,
) -> PerformerChoice | None:
    """The one performer the fingerprint's recordings of the song name, or None.

    A recording counts when its title names the file's song, its credit is no generic one
    ("[unknown]", "[Disney]", Various Artists) and its length is within the tolerance of the
    file's (when both are known). Any counting recording credited to the tagged artist keeps the
    tag (the composer performs it). Of several performers, the one whose recording comes closest
    to the file's length is chosen only when no other performer's recording is within the
    tolerance.
    """

    fitting: list[tuple[RecordingCredit, float | None]] = []
    for recording in recordings:
        distance = _counting_distance(recording, title, local_seconds, policy)
        if distance is False:
            continue
        if _credits_tagged_artist(recording, artist):
            return None
        fitting.append((recording, distance))
    if not fitting:
        return None
    groups: dict[str, list[tuple[RecordingCredit, float | None]]] = {}
    for recording, distance in fitting:
        groups.setdefault(_performer_key(recording.artist_credit), []).append((recording, distance))
    ranked = sorted(
        groups.values(),
        key=lambda items: (
            min((d for _r, d in items if d is not None), default=99.0),
            -max(r.score for r, _d in items),
        ),
    )
    best = ranked[0]
    if len(ranked) > 1:
        best_distance = min((d for _r, d in best if d is not None), default=None)
        runner_up = min((d for _r, d in ranked[1] if d is not None), default=None)
        # Two performers at the file's length (or lengths unknown): the fingerprint cannot tell.
        if best_distance is None or runner_up is None or runner_up - best_distance < 2.0:
            return None
    credit = max(best, key=lambda item: (item[0].score, -(item[1] or 0.0)))[0].artist_credit
    return PerformerChoice(
        performer=" ".join(credit.split()),
        recording_ids=tuple(recording.recording_id for recording, _d in best),
        others=tuple(" ".join(items[0][0].artist_credit.split()) for items in ranked[1:]),
        cue=cue,
        duration_seconds=local_seconds,
    )


def tagged_artist_performs(
    recordings: Sequence[RecordingCredit],
    *,
    artist: str | None,
    title: str | None,
    local_seconds: float | None,
    policy: CreditModelPolicy,
) -> bool:
    """Whether one of the fingerprint's recordings that count (the song, no generic credit, the
    file's length within the tolerance) is credited to the tagged artist: the composer performs
    the song (a singer-songwriter), so the tag stays (0.7.79)."""

    return any(
        _counting_distance(recording, title, local_seconds, policy) is not False
        and _credits_tagged_artist(recording, artist)
        for recording in recordings
    )


def _counting_distance(
    recording: RecordingCredit,
    title: str | None,
    local_seconds: float | None,
    policy: CreditModelPolicy,
) -> float | Literal[False] | None:
    """The recording's length distance from the file's when it counts for the credit model
    (None: a length unknown), or False when it does not count."""

    credit = " ".join(recording.artist_credit.split())
    if fold_name(credit).strip("[] ") in _GENERIC_CREDITS or credit.startswith("["):
        return False
    if not names_song(recording.title, title):
        return False
    distance = (
        None
        if recording.duration_ms is None or local_seconds is None
        else abs(local_seconds - recording.duration_ms / 1000)
    )
    if distance is not None and distance > policy.duration_tolerance_seconds:
        return False
    return distance


def _credits_tagged_artist(recording: RecordingCredit, artist: str | None) -> bool:
    credit = " ".join(recording.artist_credit.split())
    return any(_names_same_person(name, artist) for name in credited_names(credit)) or (
        artist_identity_similarity(credit, artist) >= 0.85
    )


def _performer_key(credit: str) -> str:
    """One key per performer: "Cliff Edwards and Dickie Jones" and "Cliff Edwards & Dickie
    Jones" are one."""

    return " ".join(sorted(fold_name(name) for name in credited_names(credit)))


def written_artist(
    performer: str,
    *,
    cue: ComposerCue,
    policy: CreditModelPolicy,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> str:
    """The artist a credit-model proposal writes, by the classical-artist convention."""

    credited = artist_credit_for_policy(
        performer, featured_artist_policy, featured_artist_join_style
    )
    if not cue.classical or policy.classical_artist == "performer":
        return credited
    if policy.classical_artist == "composer":
        return cue.composer
    return f"{cue.composer}; {credited}"


def written_composer(
    current_composer: str | None, cue: ComposerCue, policy: CreditModelPolicy
) -> str | None:
    """The composer field a credit-model proposal writes: the tagged artist joins the file's
    composers (``move_artist``), or the file's composer field stays (``keep_current``)."""

    current = " ".join((current_composer or "").split())
    if policy.composer_field == "keep_current":
        return current or None
    if not current:
        return cue.composer
    if all(
        any(_names_same_person(name, other) for other in credited_names(current))
        for name in credited_names(cue.composer)
    ):
        return current
    return f"{current}/{cue.composer}"[:500]


def with_performer_credit(
    proposal: CandidateProposal,
    choice: PerformerChoice,
    *,
    current_composer: str | None,
    policy: CreditModelPolicy,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
) -> CandidateProposal:
    """A proposal of the performer's recording, credited by the credit model."""

    artist = written_artist(
        proposal.artist if proposal.artist.strip() else choice.performer,
        cue=choice.cue,
        policy=policy,
        featured_artist_policy=featured_artist_policy,
        featured_artist_join_style=featured_artist_join_style,
    )
    markers = [COMPOSER_CREDIT_MARKER]
    if choice.cue.classical:
        markers.append(CLASSICAL_CREDIT_MARKER)
    review_only = policy.route == "review_only"
    summary = proposal.query_summary.rstrip()
    for marker in markers:
        if marker not in summary:
            summary = f"{summary} {marker}."
    if review_only and REVIEW_ONLY_SENTENCE not in summary:
        summary = f"{summary} {REVIEW_ONLY_SENTENCE}"
    evidence = EvidenceItem(
        source="MusicBrainz",
        kind="performer_credit",
        supports=True,
        weight=0.7,
        summary=(
            f"{choice.cue.describe().capitalize()}, so the artist tag names the song's composer. "
            f'The recording the file\'s fingerprint names credits "{choice.performer}", '
            f'proposed as the artist ("{artist}"); "{choice.cue.composer}" goes to the composer '
            "field."
            + (
                f" Other performers the fingerprint names: {', '.join(choice.others)}."
                if choice.others
                else ""
            )
        ),
        source_url=proposal.source_url,
        retrieved_at=proposal.retrieved_at,
    )
    composer = written_composer(current_composer, choice.cue, policy)
    return replace(
        proposal,
        artist=artist,
        composer=composer if composer else proposal.composer,
        query_summary=summary,
        evidence=(*proposal.evidence, evidence),
    )


def with_composer_as_performer(
    proposal: CandidateProposal, cue: ComposerCue, reason: str
) -> CandidateProposal:
    """A proposal that credits the song's composer as its performer, held for Review."""

    summary = proposal.query_summary.rstrip()
    if COMPOSER_AS_PERFORMER_MARKER not in summary:
        summary = f"{summary} {COMPOSER_AS_PERFORMER_MARKER}: {reason}."
    if REVIEW_ONLY_SENTENCE not in summary:
        summary = f"{summary} {REVIEW_ONLY_SENTENCE}"
    return replace(proposal, query_summary=summary)


def credits_composer(proposal: CandidateProposal, cue: ComposerCue) -> bool:
    """The proposal's artist is the tagged composer."""

    return any(
        _names_same_person(name, other)
        for name in credited_names(proposal.artist)
        for other in credited_names(cue.composer)
    )


def credit_model_proposal(proposal: object) -> bool:
    """Whether a saved or new proposal was credited by the credit model (0.7.79)."""

    return COMPOSER_CREDIT_MARKER in (getattr(proposal, "query_summary", None) or "")


def parse_composer_names(value: str) -> tuple[str, ...]:
    """The setting's extra composer names (``name_lists``), each once."""

    names: list[str] = []
    for part in split_names(value):
        name = " ".join(part.split())
        if name and fold_name(name) not in {fold_name(other) for other in names}:
            names.append(name)
    return tuple(names)
