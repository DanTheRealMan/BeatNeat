"""Rules for Plex albums that list the same album more than once (0.7.44).

Plex's music scanner assumes one album per folder, so one album held in several folders (copies
from other collections, a disc per folder, a stray track in a compilation folder) becomes several
album containers under the same artist, even when every tag agrees. Tags that differ (album
artist, title spelling, year) split albums further. These rules are pure:

- which album titles name the same album (:func:`album_title_identity`): case, accents,
  dashes, quotes, apostrophes, punctuation and disc suffixes ("CD1", "Disc 2", "[Disc 1]") are
  not identity; edition words in a qualifier ("(Deluxe)", "[Mono]", "- Remastered 2009",
  "(Live)") are kept apart as editions;
- which album-artist names are one artist (:func:`artist_identity_key`);
- why Plex keeps a group apart (the causes), whether it is safe to consolidate or must stay
  separate (different agent releases, album artists that are not aliases, conflicting editions
  ...), and which container is the primary (:func:`decide_group`);
- the tag disagreements among the member files and the plan a later tag write would follow
  (:func:`tag_disagreements`).

The Plex reads, the file tags and the merge itself live in ``application/plex_album_duplicates``
and ``automation/plex_album_duplicate_operations``.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, cast

from beatneat.domain.album_title import album_title_key

GroupStatus = Literal["consolidate", "keep_separate"]
AgentIdentity = Literal[
    "one_agent_match",
    "agent_match_with_unmatched",
    "all_unmatched",
    "different_agent_matches",
]

# Guid prefixes of an online music-agent match (as ``application/plex_integration``): the Plex
# Music agent, MusicBrainz and the legacy Last.fm and Plex Music agents. ``local://`` and the
# "none" agents are not a match.
ONLINE_AGENT_GUID_PREFIXES: Final = (
    "plex://",
    "mbid://",
    "com.plexapp.agents.lastfm://",
    "com.plexapp.agents.plexmusic://",
)
VARIOUS_ARTIST_KEYS: Final = frozenset({"variousartists", "variousartist", "various", "va"})
PLACEHOLDER_TITLE_KEYS: Final = frozenset({"", "unknownalbum", "unknown", "untitled", "noalbum"})
# Plex's merge command accepts up to 255 duplicates per primary.
MAX_CONTAINERS_PER_GROUP: Final = 256
# Two known years further apart than this are a conflict unless the albums are proven equal.
YEAR_TOLERANCE: Final = 1

_SINGLE_QUOTES: Final = (0x2018, 0x2019, 0x201A, 0x201B, 0x2032, 0x02BC, 0xFF07, 0x0060, 0x00B4)
_DOUBLE_QUOTES: Final = (0x201C, 0x201D, 0x201E, 0xFF02)
_DASH_CODES: Final = (
    0x2010,
    0x2011,
    0x2012,
    0x2013,
    0x2014,
    0x2015,
    0x2212,
    0xFE58,
    0xFE63,
    0xFF0D,
)
_SPACES: Final = (0x00A0, 0x2007, 0x202F)
_PUNCTUATION: Final = str.maketrans(
    {chr(code): "'" for code in _SINGLE_QUOTES}
    | {chr(code): '"' for code in _DOUBLE_QUOTES}
    | {chr(code): "-" for code in _DASH_CODES}
    | {chr(code): " " for code in _SPACES}
)
_DASH: Final = "-" + "".join(chr(code) for code in _DASH_CODES)
_NUMBER_WORDS: Final = r"\d+|[ivx]+|one|two|three|four|five|six|seven|eight|nine|ten"
_DISC_CORE: Final = (
    r"(?:disc|disk|cd)\s*\.?\s*(?:" + _NUMBER_WORDS + r")\b(?:\s*(?:of|/)\s*(?:\d+|[ivx]+)\b)?"
)
_BRACKETED_DISC: Final = re.compile(r"[\(\[\{]\s*" + _DISC_CORE + r"\s*[\)\]\}]", re.IGNORECASE)
_TRAILING_DISC: Final = re.compile(
    r"(?:\s*[" + _DASH + r",:;/]\s*|\s+)" + _DISC_CORE + r"\s*\Z", re.IGNORECASE
)
_BRACKETED: Final = re.compile(r"[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")
_DASH_TAIL: Final = re.compile(r"\s+[" + _DASH + r"]\s+([^" + _DASH + r"]+?)\s*\Z")
# Canonical edition words. A qualifier that holds one of these names an edition; "edition" and
# "version" alone (no specific word) are the generic edition.
_EDITION_WORDS: Final[Mapping[str, str]] = {
    "deluxe": "deluxe",
    "live": "live",
    "mono": "mono",
    "monaural": "mono",
    "stereo": "stereo",
    "remaster": "remaster",
    "remastered": "remaster",
    "remasters": "remaster",
    "remastering": "remaster",
    "expanded": "expanded",
    "anniversary": "anniversary",
    "special": "special",
    "limited": "limited",
    "collector": "collector",
    "collectors": "collector",
    "acoustic": "acoustic",
    "unplugged": "unplugged",
    "instrumental": "instrumental",
    "instrumentals": "instrumental",
    "demo": "demo",
    "demos": "demo",
    "remix": "remix",
    "remixes": "remix",
    "remixed": "remix",
    "bonus": "bonus",
    "explicit": "explicit",
    "clean": "clean",
    "edited": "clean",
    "reissue": "reissue",
    "legacy": "legacy",
    "single": "single",
    "ep": "ep",
    "karaoke": "karaoke",
    "orchestral": "orchestral",
}
_GENERIC_EDITION_WORDS: Final = frozenset({"edition", "version"})
_WORD: Final = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True, slots=True)
class AlbumTitleIdentity:
    """How an album title groups: its key, its edition words and its disc suffix."""

    key: str
    editions: frozenset[str]
    disc_suffix: bool
    placeholder: bool
    spelling: str

    def document(self) -> dict[str, object]:
        return {
            "key": self.key,
            "editions": sorted(self.editions),
            "disc_suffix": self.disc_suffix,
            "placeholder": self.placeholder,
        }


def unify_punctuation(value: str) -> str:
    """NFKC, typographic dashes/quotes/apostrophes as ASCII and single spaces."""

    return " ".join(unicodedata.normalize("NFKC", value).translate(_PUNCTUATION).split())


def _edition_tokens(text: str) -> frozenset[str]:
    words = _WORD.findall(text.casefold().replace("'", ""))
    specific = {_EDITION_WORDS[word] for word in words if word in _EDITION_WORDS}
    if specific:
        return frozenset(specific)
    if any(word in _GENERIC_EDITION_WORDS for word in words):
        return frozenset({"edition"})
    return frozenset()


def album_title_identity(title: str | None) -> AlbumTitleIdentity:
    """The grouping identity of a Plex album title.

    "Revolver", "revolver", "Revolver (Disc 1)" and "Revolver CD2" share the key ``revolver``
    and no editions; "Revolver (Remastered)" shares the key with the edition ``remaster``;
    "Greatest Hits (1971-1975)" keeps its years (a qualifier without an edition word is part of
    the title). A leading "The", "&"/"and", accents and punctuation are not identity.
    """

    spelling = unify_punctuation(title or "")
    text = spelling
    disc = False
    stripped = _BRACKETED_DISC.sub(" ", text)
    if stripped != text:
        disc = True
        text = " ".join(stripped.split())
    while True:
        shorter = _TRAILING_DISC.sub("", text).strip(f" ,:;/{_DASH}")
        if shorter == text or not shorter:
            break
        disc = True
        text = shorter
    editions: set[str] = set()

    def edition_qualifier(match: re.Match[str]) -> str:
        tokens = _edition_tokens(match.group(1))
        if tokens:
            editions.update(tokens)
            return " "
        return match.group(0)

    text = " ".join(_BRACKETED.sub(edition_qualifier, text).split())
    tail = _DASH_TAIL.search(text)
    if tail is not None and len(tail.group(1).split()) <= 6:
        tokens = _edition_tokens(tail.group(1))
        if tokens and text[: tail.start()].strip():
            editions.update(tokens)
            text = text[: tail.start()].strip()
    key = album_title_key(text) or album_title_key(spelling)
    if not key:
        # A title of punctuation only still names one album.
        key = spelling.casefold()
    return AlbumTitleIdentity(
        key=key,
        editions=frozenset(editions),
        disc_suffix=disc,
        placeholder=key in PLACEHOLDER_TITLE_KEYS,
        spelling=spelling,
    )


def artist_identity_key(name: str | None) -> str:
    """Folded album-artist identity: "The Beatles", "Beatles, The" and "beatles" are one.

    Case, punctuation, spacing, typographic look-alikes, "&"/"+"/"and" and a leading (or
    trailing ", The") article are folded; every letter and digit must still agree, so "Dan
    O'Day" is not "Alan O'Day".
    """

    text = unify_punctuation(name or "").casefold()
    if not text:
        return ""
    if text.endswith(", the"):
        text = "the " + text[: -len(", the")]
    text = text.replace("&", " and ").replace("+", " and ")
    words = _WORD.findall(unicodedata.normalize("NFC", text).replace("'", ""))
    if not words:
        words = [character for character in text if character.isalnum()]
    if words and words[0] == "the" and len(words) > 1:
        words = words[1:]
    return "".join(words)


def agent_album_guid(guid: str | None) -> str | None:
    """The guid when it is an online agent match, else ``None`` (``local://`` ...)."""

    if not guid:
        return None
    clean = guid.strip()
    return clean if clean.casefold().startswith(ONLINE_AGENT_GUID_PREFIXES) else None


def is_various_artists(name: str | None) -> bool:
    return artist_identity_key(name) in VARIOUS_ARTIST_KEYS


def rating_key_order(value: str) -> tuple[int, int | str]:
    """Numeric rating keys first, smallest (oldest) first; anything else after, by text."""

    return (0, int(value)) if value.isdigit() else (1, value)


@dataclass(frozen=True, slots=True)
class TrackTags:
    """The album tags of one member file (from a current inventory row or the file)."""

    path: str
    album_artist: str | None
    album: str | None
    year: int | None
    musicbrainz_album_id: str | None = None
    musicbrainz_release_group_id: str | None = None
    source: Literal["inventory", "tags", "unknown"] = "inventory"
    musicbrainz_read: bool = False


@dataclass(frozen=True, slots=True)
class ContainerFacts:
    """One Plex album container and the tags of its member files."""

    rating_key: str
    title: str
    year: int | None
    guid: str | None
    track_count: int
    folders: tuple[str, ...]
    formats: tuple[str, ...] = ()
    tracks: tuple[TrackTags, ...] = ()

    @property
    def identity(self) -> AlbumTitleIdentity:
        return album_title_identity(self.title)

    @property
    def agent_guid(self) -> str | None:
        return agent_album_guid(self.guid)


@dataclass(frozen=True, slots=True)
class GroupDecision:
    """Why Plex keeps a group apart and whether (and how) it can be consolidated."""

    status: GroupStatus
    causes: tuple[str, ...]
    cause: str
    agent_identity: AgentIdentity
    keep_separate_reasons: tuple[str, ...]
    primary_rating_key: str | None
    duplicate_rating_keys: tuple[str, ...]
    folders_disjoint: bool
    proof: tuple[str, ...] = field(default=())

    def document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "cause": self.cause,
            "causes": list(self.causes),
            "agent_identity": self.agent_identity,
            "keep_separate_reasons": list(self.keep_separate_reasons),
            "primary_rating_key": self.primary_rating_key,
            "duplicate_rating_keys": list(self.duplicate_rating_keys),
            "folders_disjoint": self.folders_disjoint,
            "proof": list(self.proof),
        }


# The order in which causes name a group (the first that applies is ``cause``).
CAUSE_ORDER: Final = (
    "album_artist_tag_differs",
    "title_spelling_differs",
    "disc_suffix_differs",
    "edition_differs",
    "year_differs",
    "year_missing",
    "same_agent_match_folders_only",
    "folders_only_no_agent_match",
    "no_visible_difference",
)
KEEP_SEPARATE_REASONS: Final[Mapping[str, str]] = {
    "placeholder_title": "Plex's placeholder for tracks without an album; not one album.",
    "different_agent_releases": (
        "Plex matched the containers to different agent albums: different releases that share "
        "a title."
    ),
    "album_artist_conflict": (
        "Most files of one container name another album artist than most files of another "
        "(not an alias)."
    ),
    "edition_conflict": (
        "The titles name different editions (Deluxe, Live, Mono, Remaster ...) and no common "
        "agent match proves them one album."
    ),
    "release_group_conflict": (
        "The sampled files of the containers carry different MusicBrainz release groups and "
        "no common agent match covers them."
    ),
    "year_conflict_unproven": (
        "The years differ by more than a year and no common agent match or MusicBrainz release "
        "group proves the containers one album."
    ),
    "various_artists_unproven": (
        "A Various Artists title alone does not prove one compilation; no common agent match or "
        "MusicBrainz release group covers every container."
    ),
    "too_many_containers": "Plex merges at most 255 duplicates into one album.",
}


def _artist_clusters(
    names: Iterable[str], same_artist: Callable[[str, str], bool] | None
) -> dict[str, int]:
    """Each album-artist name -> its cluster (one artist: identity key or provider alias)."""

    representatives: list[str] = []
    cluster: dict[str, int] = {}
    for name in dict.fromkeys(name for name in names if name.strip()):
        key = artist_identity_key(name)
        for index, representative in enumerate(representatives):
            if (key and key == artist_identity_key(representative)) or (
                same_artist is not None and same_artist(representative, name)
            ):
                cluster[name] = index
                break
        else:
            cluster[name] = len(representatives)
            representatives.append(name)
    return cluster


def _dominant(values: Sequence[object]) -> object | None:
    """The value held by more than half of ``values`` (``None`` without a majority)."""

    if not values:
        return None
    value, count = Counter(values).most_common(1)[0]
    return value if count * 2 > len(values) else None


def container_album_artist(container: ContainerFacts, cluster: Mapping[str, int]) -> int | None:
    """The album-artist cluster most of a container's tagged files name (``None``: no majority).

    A stray file with another album artist (a track filed in the wrong folder) does not change
    what the container is; it is reported as a tag disagreement.
    """

    return cast(
        "int | None",
        _dominant(
            [cluster[track.album_artist] for track in container.tracks if track.album_artist]
        ),
    )


def container_release_group(container: ContainerFacts) -> str | None:
    """The MusicBrainz release group most of a container's sampled files carry."""

    return cast(
        "str | None",
        _dominant(
            [
                track.musicbrainz_release_group_id
                for track in container.tracks
                if track.musicbrainz_read and track.musicbrainz_release_group_id
            ]
        ),
    )


def _release_groups_conflict(
    containers: Sequence[ContainerFacts],
    release_groups: Sequence[str | None],
    shared_agent: str | None,
) -> bool:
    """Two containers name different MusicBrainz release groups, and nothing proves them one.

    Containers Plex matched to the group's one agent album are one album by that match: their
    release groups form one class (a remaster's release group beside the original's is a tag
    disagreement to harmonize, not a different album). Every other container is its own class.
    The group conflicts when two classes with known release groups share none.
    """

    proven: set[str] = set()
    classes: list[set[str]] = []
    for container, release_group in zip(containers, release_groups, strict=True):
        if shared_agent is not None and container.agent_guid == shared_agent:
            if release_group is not None:
                proven.add(release_group)
        elif release_group is not None:
            classes.append({release_group})
    if proven:
        classes.append(proven)
    return any(
        not (classes[left] & classes[right])
        for left in range(len(classes))
        for right in range(left + 1, len(classes))
    )


def choose_primary(containers: Sequence[ContainerFacts], agent_guid: str | None) -> str:
    """Agent-matched (the group's agent album) first, then most tracks, then oldest key."""

    return min(
        containers,
        key=lambda item: (
            0 if agent_guid is not None and item.agent_guid == agent_guid else 1,
            -item.track_count,
            rating_key_order(item.rating_key),
        ),
    ).rating_key


def one_folder_various_artists(containers: Sequence[ContainerFacts]) -> bool:
    """0.7.89: every container holds tracks of one common folder, and every track's file is
    tagged as a track of one Various Artists album (the album-artist tag a Various Artists name
    in any language, one album-title identity): the folder's own compilation that Plex split,
    proven one album by its tags and its folder. A container may also hold the same album's
    tracks of another folder (Plex filed both folders' compilation into one album)."""

    from beatneat.domain.various_artists import is_various_artists_name

    if any(not container.folders for container in containers):
        return False
    common = set(containers[0].folders)
    for container in containers[1:]:
        common &= set(container.folders)
    if not common:
        return False
    tracks = [track for container in containers for track in container.tracks]
    if not tracks or any(
        track.source == "unknown" or not is_various_artists_name(track.album_artist)
        for track in tracks
    ):
        return False
    titles = {album_title_identity(track.album).key for track in tracks}
    return len(titles) == 1 and "" not in titles


def decide_group(
    containers: Sequence[ContainerFacts],
    *,
    artist_title: str | None,
    same_artist: Callable[[str, str], bool] | None = None,
    various_artists_folder_proof: bool = False,
) -> GroupDecision:
    """Classify one group of two or more containers under one Plex artist.

    ``various_artists_folder_proof`` (0.7.89, ``plex_various_artists_tag_authority`` enforce):
    containers under a Various Artists item that hold one folder's tracks, every one tagged as
    the same Various Artists album (:func:`one_folder_various_artists`), are proven one album
    (proof ``one_folder_various_artists_tags``), and the Various Artists spellings of their tags
    are one album artist.
    """

    if len(containers) < 2:
        raise ValueError("A duplicate-album group needs at least two containers.")
    folder_proof = (
        various_artists_folder_proof
        and is_various_artists(artist_title)
        and one_folder_various_artists(containers)
    )
    if folder_proof:
        from beatneat.domain.various_artists import is_various_artists_name

        base_same = same_artist

        def same_or_various(left: str, right: str) -> bool:
            if is_various_artists_name(left) and is_various_artists_name(right):
                return True
            return base_same is not None and base_same(left, right)

        same_artist = same_or_various
    identities = [container.identity for container in containers]
    agent_guids = {container.agent_guid for container in containers} - {None}
    unmatched = sum(container.agent_guid is None for container in containers)
    agent_identity: AgentIdentity
    if len(agent_guids) > 1:
        agent_identity = "different_agent_matches"
    elif agent_guids and unmatched:
        agent_identity = "agent_match_with_unmatched"
    elif agent_guids:
        agent_identity = "one_agent_match"
    else:
        agent_identity = "all_unmatched"
    shared_agent = next(iter(agent_guids)) if len(agent_guids) == 1 else None
    all_agent_proven = shared_agent is not None and unmatched == 0

    tracks = [track for container in containers for track in container.tracks]
    container_release_groups = [container_release_group(container) for container in containers]
    release_groups = {value for value in container_release_groups if value is not None}
    all_release_group_proven = len(release_groups) == 1 and all(container_release_groups)
    proof: list[str] = []
    if all_agent_proven:
        proof.append("one_agent_match")
    if all_release_group_proven:
        proof.append("one_musicbrainz_release_group")
    if folder_proof:
        proof.append("one_folder_various_artists_tags")
    proven_equal = bool(proof)

    # Causes: why Plex keeps the containers apart.
    causes: list[str] = []
    album_artist_values = {_exact(track.album_artist) for track in tracks if track.album_artist}
    if len(album_artist_values) > 1:
        causes.append("album_artist_tag_differs")
    # Exact spelling (case, dashes, quotes, apostrophes) of the Plex titles and the files'
    # album tags, without disc suffixes and edition qualifiers.
    base_spellings = {
        _without_disc_and_edition(_exact(container.title)) for container in containers
    }
    base_spellings |= {
        _without_disc_and_edition(_exact(track.album)) for track in tracks if track.album
    }
    if len(base_spellings) > 1:
        causes.append("title_spelling_differs")
    if any(identity.disc_suffix for identity in identities):
        causes.append("disc_suffix_differs")
    editions = {identity.editions for identity in identities}
    if len(editions) > 1:
        causes.append("edition_differs")
    years = {container.year for container in containers if container.year}
    if len(years) > 1:
        causes.append("year_differs")
    if years and any(not container.year for container in containers):
        causes.append("year_missing")
    folder_sets = [set(container.folders) for container in containers]
    folders_disjoint = all(
        not (folder_sets[left] & folder_sets[right])
        for left in range(len(folder_sets))
        for right in range(left + 1, len(folder_sets))
    )
    if not causes:
        if not folders_disjoint:
            causes.append("no_visible_difference")
        elif agent_identity == "one_agent_match":
            causes.append("same_agent_match_folders_only")
        elif agent_identity == "all_unmatched":
            causes.append("folders_only_no_agent_match")
        else:
            causes.append(
                "same_agent_match_folders_only"
                if agent_identity == "agent_match_with_unmatched"
                else "no_visible_difference"
            )
    ordered_causes = tuple(cause for cause in CAUSE_ORDER if cause in causes)

    # Reasons to keep the group separate.
    reasons: list[str] = []
    if any(identity.placeholder for identity in identities):
        reasons.append("placeholder_title")
    if len(agent_guids) > 1:
        reasons.append("different_agent_releases")
    cluster = _artist_clusters(
        (track.album_artist for track in tracks if track.album_artist), same_artist
    )
    dominant_artists = {container_album_artist(container, cluster) for container in containers}
    if len(dominant_artists - {None}) > 1:
        reasons.append("album_artist_conflict")
    if len(editions) > 1 and not all_agent_proven:
        reasons.append("edition_conflict")
    if _release_groups_conflict(containers, container_release_groups, shared_agent):
        reasons.append("release_group_conflict")
    known_years = sorted(years)
    if (
        len(known_years) > 1
        and known_years[-1] - known_years[0] > YEAR_TOLERANCE
        and not proven_equal
    ):
        reasons.append("year_conflict_unproven")
    if is_various_artists(artist_title) and not proven_equal:
        reasons.append("various_artists_unproven")
    if len(containers) > MAX_CONTAINERS_PER_GROUP:
        reasons.append("too_many_containers")
    ordered_reasons = tuple(reason for reason in KEEP_SEPARATE_REASONS if reason in reasons)

    if ordered_reasons:
        return GroupDecision(
            status="keep_separate",
            causes=ordered_causes,
            cause=ordered_causes[0],
            agent_identity=agent_identity,
            keep_separate_reasons=ordered_reasons,
            primary_rating_key=None,
            duplicate_rating_keys=(),
            folders_disjoint=folders_disjoint,
            proof=tuple(proof),
        )
    primary = choose_primary(containers, shared_agent)
    duplicates = tuple(
        sorted(
            (container.rating_key for container in containers if container.rating_key != primary),
            key=rating_key_order,
        )
    )
    return GroupDecision(
        status="consolidate",
        causes=ordered_causes,
        cause=ordered_causes[0],
        agent_identity=agent_identity,
        keep_separate_reasons=(),
        primary_rating_key=primary,
        duplicate_rating_keys=duplicates,
        folders_disjoint=folders_disjoint,
        proof=tuple(proof),
    )


def _exact(value: str | None) -> str:
    """The spelling as written: NFC and single spaces only (dashes and quotes kept)."""

    return " ".join(unicodedata.normalize("NFC", value or "").split())


def _without_disc_and_edition(spelling: str) -> str:
    """The title text without disc suffixes and edition qualifiers, exact spelling kept."""

    text = " ".join(_BRACKETED_DISC.sub(" ", spelling).split())
    while True:
        shorter = _TRAILING_DISC.sub("", text).strip(f" ,:;/{_DASH}")
        if shorter == text or not shorter:
            break
        text = shorter

    def drop_edition(match: re.Match[str]) -> str:
        return " " if _edition_tokens(match.group(1)) else match.group(0)

    text = " ".join(_BRACKETED.sub(drop_edition, text).split())
    tail = _DASH_TAIL.search(text)
    if (
        tail is not None
        and len(tail.group(1).split()) <= 6
        and _edition_tokens(tail.group(1))
        and text[: tail.start()].strip()
    ):
        text = text[: tail.start()].strip()
    return text


# -- tag disagreements and the harmonization plan ----------------------------------------------

TAG_FIELDS: Final = (
    "album_artist",
    "album",
    "year",
    "musicbrainz_album_id",
    "musicbrainz_release_group_id",
)
MAX_PLAN_FILES: Final = 500


def _value(track: TrackTags, name: str) -> str | None:
    value = getattr(track, name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def tag_disagreements(
    containers: Sequence[ContainerFacts], *, primary_rating_key: str | None
) -> dict[str, object]:
    """Per tag field: the values among the member files and the files a later write would change.

    The target of a field is the most common value among the primary container's files (the
    group's most common value when the primary has none). MusicBrainz ids are compared only
    among files whose MusicBrainz tags were read (``musicbrainz_read``). Nothing is written.
    """

    fields: dict[str, object] = {}
    plan_files: list[dict[str, object]] = []
    plan_total = 0
    by_container = {container.rating_key: container for container in containers}
    primary = by_container.get(primary_rating_key or "")
    for name in TAG_FIELDS:
        musicbrainz = name.startswith("musicbrainz_")
        considered = [
            (container.rating_key, track)
            for container in containers
            for track in container.tracks
            if track.source != "unknown" and (not musicbrainz or track.musicbrainz_read)
        ]
        if not considered:
            continue
        counts: Counter[str] = Counter()
        missing = 0
        for _key, track in considered:
            value = _value(track, name)
            if value is None:
                missing += 1
            else:
                counts[value] += 1
        if len(counts) <= 1 and not (counts and missing):
            continue
        primary_counts: Counter[str] = Counter(
            value
            for track in (primary.tracks if primary is not None else ())
            if (not musicbrainz or track.musicbrainz_read)
            and (value := _value(track, name)) is not None
        )
        source = primary_counts or counts
        target = min(source.items(), key=lambda item: (-item[1], item[0]))[0] if source else None
        changes = [
            (key, track)
            for key, track in considered
            if target is not None and _value(track, name) != target
        ]
        plan_total += len(changes)
        for key, track in changes:
            if len(plan_files) < MAX_PLAN_FILES:
                plan_files.append(
                    {
                        "path": track.path,
                        "rating_key": key,
                        "field": name,
                        "current": _value(track, name),
                        "target": target,
                        "source": track.source,
                    }
                )
        fields[name] = {
            "values": [
                {"value": value, "count": count}
                for value, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
            ],
            "missing": missing,
            "files_considered": len(considered),
            "target": target,
            "files_to_change": len(changes),
        }
    unknown = sum(
        track.source == "unknown" for container in containers for track in container.tracks
    )
    return {
        "fields": fields,
        "disagreeing_fields": sorted(fields),
        "unknown_tag_files": unknown,
        "plan": {
            "write_media": False,
            "files": plan_files,
            "file_count": plan_total,
            "truncated": plan_total > len(plan_files),
            "note": (
                "A later tag write would set each listed field to its target value, so Plex "
                "groups the files as one album on its next scan. Nothing is written by this "
                "version."
            ),
        },
    }


__all__ = [
    "CAUSE_ORDER",
    "KEEP_SEPARATE_REASONS",
    "MAX_CONTAINERS_PER_GROUP",
    "AlbumTitleIdentity",
    "ContainerFacts",
    "GroupDecision",
    "TrackTags",
    "agent_album_guid",
    "album_title_identity",
    "artist_identity_key",
    "choose_primary",
    "decide_group",
    "is_various_artists",
    "rating_key_order",
    "tag_disagreements",
    "unify_punctuation",
]
