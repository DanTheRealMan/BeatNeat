"""Discogs release data as review-grade proof of a pre-1965 single, LP or 78 (0.7.79, roadmap 23).

Reviews held hundreds of tracks whose original release MusicBrainz lacks: a 1950s
single or 78, its B-side, or the act's first LP that collected it, while MusicBrainz lists only
compilations of decades later. Deep Research's Discogs catalog search (``catalog_search``) already
finds the masters whose releases carry the song, with their years, and the 0.7.11 tracklists of the
earliest album masters; this module reads that evidence as proof of the original release:

* a **single** (a 7-inch or a 78): a master credited to the file's act whose tracklist has two or
  three sides (A/B) naming the song, or whose title is "A / B" with one side naming the song, dated,
  not an EP, not an unofficial release (its main release's formats, when read), no later than
  ``DiscogsProofPolicy.last_year`` (1964; a 78 of any year with ``shellac_any_year``);
* an **LP**: an album master of the act whose own tracklist lists the song (at the file's length,
  within ``duration_tolerance_seconds``) and whose title is no compilation's; under the default
  ``albums="after_single"`` only when Discogs also proves the act's single of the song and the LP
  came no more than ``much_later_album_years`` (the singles rule's 5) after it, which is the singles
  rule (a single later collected on the act's album takes that album).

The result is a Review proposal of provider ``DISCOGS_PROOF_PROVIDER``: the single as the album
("A / B", its date, album artist the act) or the LP, with the Discogs evidence (master, main
release, formats, label, catalog number, sides, length). It is proposed only when MusicBrainz has
no release of the song as early (any dated proposal other than a catalog-only or file-name one at
or before the Discogs year), and it leads the Review queue. A later artist album MusicBrainz found
inside the singles window keeps the lead (the single only adds evidence to it).

Discogs-only proposals are Review-only by default (``route="review_only"``: the proposal says
"Human Review is mandatory; nothing is auto-applied", and Full Auto declines it with
``discogs_release_proof_review_only``). ``route="automatic"`` lets Full Auto write a single whose
proof is complete (``DISCOGS_COMPLETE_PROOF_MARKER``: format, label, catalog number, date, the
song's side and its length, the only single of its year, no album carrying it) through the normal
single-only rules. Unofficial releases, undated masters, EPs and reissues are never originals
(0.7.71's findings on real Discogs answers).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from difflib import SequenceMatcher
from typing import Literal

from beatneat.application.proposal_quality import artist_identity_similarity
from beatneat.application.release_policy import (
    CATALOG_ONLY_PROVIDER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    ORIGINAL_SINGLE_MARKER,
    PROMO_RELEASE_SKIPPED_MARKER,
    REPACKAGE_COMPILATION_MARKER,
    SINGLE_LATER_ALBUM_MARKER,
    SINGLE_TITLE_CLASH_MARKER,
    SINGLE_TITLE_CLASH_SUFFIX,
    looks_like_compilation_title,
)
from beatneat.domain.album_title import album_title_key, song_titles_match
from beatneat.domain.artist_credit import (
    FeaturedArtistJoinStyle,
    FeaturedArtistPolicy,
    artist_credit_for_policy,
    primary_artist_credit,
)
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.discogs_release import (
    DISCOGS_RELEASE_LOOKUP_ERRORS,
    DiscogsMasterFacts,
    DiscogsReleaseFacts,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

DISCOGS_PROOF_PROVIDER = "discogs-release-proof"
# Informational: Discogs proves the act's single of the song (its sides, year and, when read, its
# formats and label), the original release MusicBrainz lacks.
DISCOGS_SINGLE_PROOF_MARKER = "original single proven by Discogs release data v1"
# Informational: the act's LP master lists the song on its own tracklist (the single's later album).
DISCOGS_ALBUM_PROOF_MARKER = "original album proven by a Discogs tracklist v1"
# Moderate: the proposal rests on Discogs alone; Review confirms it (route review_only, or the proof
# lacks format, label, side or length).
DISCOGS_PROOF_REVIEW_MARKER = "Discogs-only release proposal; Review confirms it v1"
# Moderate: Discogs has more than one single of the song in its first year (another B-side, another
# country); the earliest is offered first and the others beside it.
DISCOGS_SAME_YEAR_SINGLES_MARKER = "several Discogs singles of the song in its first year v1"
# Moderate: an album master of the act, inside the singles window, may carry the song; its tracklist
# was not read, so the single may not be the song's album.
DISCOGS_LATER_ALBUM_UNVERIFIED_MARKER = "a Discogs album master may carry the song later v1"
# Informational: Discogs dates the same release (title and year) as this MusicBrainz proposal.
DISCOGS_CORROBORATION_MARKER = "Discogs release data corroborate this release v1"
# Informational (route automatic only): the main release's format, label, catalog number and date,
# the song's side and its length were all read and agree.
DISCOGS_COMPLETE_PROOF_MARKER = (
    "Discogs release data complete: format, label, date, side, length v1"
)
REVIEW_ONLY_SENTENCE = "Human Review is mandatory; nothing is auto-applied."

DiscogsProofMode = Literal["propose", "corroborate_only", "off"]
EntryKind = Literal["single", "ep", "album", "album_search", "unknown"]
DiscogsProofRoute = Literal["review_only", "automatic"]
DiscogsProofAlbums = Literal["after_single", "any_tracklist", "singles_only"]
DISCOGS_PROOF_MODES: tuple[DiscogsProofMode, ...] = ("propose", "corroborate_only", "off")
DISCOGS_PROOF_ROUTES: tuple[DiscogsProofRoute, ...] = ("review_only", "automatic")
DISCOGS_PROOF_ALBUMS: tuple[DiscogsProofAlbums, ...] = (
    "after_single",
    "any_tracklist",
    "singles_only",
)
# Providers whose dated proposals are releases of the song (a catalog-only album and a file-name
# fallback are not).
_RELEASE_PROVIDERS = frozenset(
    {"musicbrainz-deep-research", "acoustid+musicbrainz", "independent-original-album"}
)
_SIDE_POSITION = re.compile(r"^(?:[A-Z]{1,2}|[12])$")
_EP_POSITION = re.compile(r"^[A-D]\d{1,2}$")
_UNOFFICIAL = frozenset({"unofficial release"})
# 0.7.84 (ruling x): a promotional pressing ("Promo" among the format descriptions).
_PROMO = frozenset({"promo"})
# 0.7.84 (ruling z): an LP Discogs describes as a compilation, or one on a budget reissue label of
# the LP era (Mercury's Wing, RCA Camden, Columbia's Harmony, Pickwick, Crown ...), repackages
# the act's earlier releases: a compilation, never the song's album.
_COMPILATION_FORMAT = frozenset({"compilation"})
_BUDGET_LABELS = frozenset(
    {
        "wing",
        "camden",
        "rca camden",
        "harmony",
        "pickwick",
        "pickwick international",
        "crown",
        "design",
        "somerset",
        "tops",
        "hilltop",
        "allegro",
        "spin-o-rama",
        "premier",
        "guest star",
        "diplomat",
        "ace of hearts",
        "marble arch",
        "music for pleasure",
        "hallmark",
        "embassy",
        "coronet",
        "mount vernon",
        "alshire",
        "grand prix",
        "promenade",
    }
)
_LABEL_SUFFIX = re.compile(r"\s+(?:records?|record co\.?|recording co\.?|label)$", re.IGNORECASE)


def budget_label(name: str | None) -> bool:
    """A budget reissue label of the LP era (0.7.84, ruling z): "Wing Records", "RCA Camden"."""

    if not name:
        return False
    return _LABEL_SUFFIX.sub("", " ".join(name.split())).casefold() in _BUDGET_LABELS


_REISSUE = frozenset({"reissue", "repress", "remastered"})
_SHELLAC = frozenset({"shellac", "78 rpm"})
_EP = frozenset({"ep", "mini-album"})
_LP = frozenset({"lp", "album", "compilation"})
_SINGLE = frozenset({"single", '7"', "45 rpm", '10"', "maxi-single", "flexi-disc"})
# A Discogs side this much longer or shorter than the file (seconds, or a share of its length,
# whichever is larger) is another recording; nearer than that but beyond the tolerance, the
# length only fails to agree (78 transfers run a few per cent fast or slow).
_OTHER_RECORDING_SECONDS = 15.0
_OTHER_RECORDING_SHARE = 0.10
_NON_EXCLUDING_FLAGS = frozenset({"length_unconfirmed"})


@dataclass(frozen=True, slots=True)
class DiscogsProofPolicy:
    """The Discogs release-proof settings (``discogs_release_proof_*``, 0.7.79).

    ``mode``: propose Discogs releases (default), only add Discogs evidence to MusicBrainz's
    proposals, or ignore Discogs release data. ``last_year``: the latest year a Discogs single or
    LP is proof (pre-1965 by default). ``shellac_any_year``: a 78 (Shellac) is proof whatever its
    year. ``route``: Full Auto's (Review-only by default). ``requests``: Discogs master and release
    lookups one track may cost (0 reads only cached data). ``duration_tolerance_seconds``: the
    song's Discogs length against the file's. ``albums``: when an LP counts. ``alternatives``: the
    most Discogs proposals offered together.
    """

    mode: DiscogsProofMode = "propose"
    last_year: int = 1964
    shellac_any_year: bool = True
    route: DiscogsProofRoute = "review_only"
    requests: int = 2
    duration_tolerance_seconds: int = 3
    albums: DiscogsProofAlbums = "after_single"
    alternatives: int = 3
    # 0.7.84 (ruling x, ``album_choice_promo_release``): False (``commercial_only``, the default):
    # a release whose formats say "Promo" is no proof of the first release; True
    # (``any_official``): it counts like any release, as before 0.7.84. Not one of this policy's
    # research fields: the album-choice stamp carries it.
    promo_releases: bool = False
    # 0.7.84 (ruling z, ``album_choice_repackage_release``): True (``compilation``, the default):
    # an LP Discogs calls a compilation, or one on a budget reissue label, is a compilation; False
    # (``album``): it counts as an album, as before 0.7.84. Carried by the album-choice stamp.
    repackages_are_compilations: bool = True

    def __post_init__(self) -> None:
        if self.mode not in DISCOGS_PROOF_MODES:
            raise ValueError("Unknown Discogs release-proof mode.")
        if self.route not in DISCOGS_PROOF_ROUTES:
            raise ValueError("Unknown Discogs release-proof route.")
        if self.albums not in DISCOGS_PROOF_ALBUMS:
            raise ValueError("Unknown Discogs release-proof album rule.")
        if not 1900 <= self.last_year <= 2100:
            raise ValueError("The Discogs release-proof year is 1900 to 2100.")
        if not 0 <= self.requests <= 6:
            raise ValueError("Discogs release-proof lookups are 0 to 6 per track.")
        if not 1 <= self.duration_tolerance_seconds <= 15:
            raise ValueError("The Discogs release-proof length tolerance is 1 to 15 seconds.")
        if not 1 <= self.alternatives <= 5:
            raise ValueError("Discogs release-proof alternatives are 1 to 5.")

    def research_stamp(self) -> str:
        """A short stamp of the research fields that differ from the defaults; "" when none."""

        default = DiscogsProofPolicy()
        changed = sorted(
            (name, str(getattr(self, name)))
            for name in DISCOGS_PROOF_RESEARCH_FIELDS
            if getattr(self, name) != getattr(default, name)
        )
        if not changed:
            return ""
        return "dg" + hashlib.sha256(repr(changed).encode("utf-8")).hexdigest()[:8]


# The fields research reads (``route`` is Full Auto's).
DISCOGS_PROOF_RESEARCH_FIELDS = (
    "mode",
    "last_year",
    "shellac_any_year",
    "requests",
    "duration_tolerance_seconds",
    "albums",
    "alternatives",
)
DEFAULT_DISCOGS_PROOF_POLICY = DiscogsProofPolicy()


@dataclass(frozen=True, slots=True)
class DiscogsSongEntry:
    """What one Discogs master says about the song: its kind, sides, year and release data."""

    master_id: int
    title: str
    artist: str
    year: int | None
    kind: EntryKind
    sides: tuple[str, ...]
    song_title: str | None
    song_position: str | None
    song_duration_ms: int | None
    tracklist_source: Literal["release", "master", "catalog", "title", "none"]
    release: DiscogsReleaseFacts | None
    retrieved_at: datetime
    flags: tuple[str, ...] = ()

    @property
    def source_url(self) -> str:
        if self.release is not None:
            return self.release.source_url
        return f"https://www.discogs.com/master/{self.master_id}"

    @property
    def a_side(self) -> bool:
        return bool(
            self.song_position
            and (self.song_position.upper().startswith("A") or self.song_position == "1")
        )

    @property
    def date(self) -> str | None:
        released = None if self.release is None else self.release.released
        if released and self.year is not None and released.startswith(str(self.year)):
            return released
        return None if self.year is None else f"{self.year:04d}"

    @property
    def shellac(self) -> bool:
        return bool(self.release is not None and self.release.format_markers & _SHELLAC)


@dataclass(frozen=True, slots=True)
class DiscogsProof:
    """The chosen Discogs proof of the song's original release, and the alternatives."""

    entry: DiscogsSongEntry
    kind: Literal["single", "album"]
    single: DiscogsSongEntry | None
    alternatives: tuple[DiscogsSongEntry, ...]
    markers: tuple[str, ...]
    complete: bool


@dataclass(slots=True)
class DiscogsLookups:
    """Master and release facts research may read for this track, within the request budget."""

    master: Callable[[int, bool], DiscogsMasterFacts | None]
    release: Callable[[int, bool], DiscogsReleaseFacts | None]
    requests_left: int
    requested: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def cached_master(self, master_id: int) -> DiscogsMasterFacts | None:
        return _lookup(lambda: self.master(master_id, False), self.failures, f"master {master_id}")

    def read_master(self, master_id: int) -> DiscogsMasterFacts | None:
        cached = self.cached_master(master_id)
        if (cached is not None and cached.complete) or self.requests_left <= 0:
            return cached
        self.requests_left -= 1
        self.requested.append(f"master {master_id}")
        fetched = _lookup(
            lambda: self.master(master_id, True), self.failures, f"master {master_id}"
        )
        return fetched or cached

    def read_release(self, release_id: int) -> DiscogsReleaseFacts | None:
        label = f"release {release_id}"
        cached = _lookup(lambda: self.release(release_id, False), self.failures, label)
        if cached is not None or self.requests_left <= 0:
            return cached
        self.requests_left -= 1
        self.requested.append(label)
        return _lookup(lambda: self.release(release_id, True), self.failures, label)


def _lookup[T](read: Callable[[], T | None], failures: list[str], label: str) -> T | None:
    try:
        return read()
    except DISCOGS_RELEASE_LOOKUP_ERRORS:
        failures.append(label)
        return None


def discogs_song_entries(
    matches: Iterable[WikidataOriginalAlbumMatch],
    *,
    song: str,
    performer: str,
    local_seconds: float | None,
    policy: DiscogsProofPolicy,
    lookups: DiscogsLookups | None,
) -> tuple[DiscogsSongEntry, ...]:
    """Each Discogs master credited to ``performer`` that names ``song``, read and classified.

    ``matches`` are the Discogs catalog search's answers (``WikidataOriginalAlbumMatch`` rows of
    provider ``discogs``). Cached master facts (and the 0.7.11 tracklists) are read for every
    master; then, within the request budget, the earliest single's master and main release and
    the earliest LP's, which give the sides, formats, label and catalog number.
    """

    by_master: dict[int, list[WikidataOriginalAlbumMatch]] = {}
    for match in matches:
        if match.provider_key != "discogs":
            continue
        master_id = _master_id(match.album_entity_id)
        if master_id is None or not _credits_act(match.artist, performer):
            continue
        by_master.setdefault(master_id, []).append(match)
    if not by_master:
        return ()
    entries: dict[int, DiscogsSongEntry] = {}
    for master_id, rows in by_master.items():
        facts = None if lookups is None else lookups.cached_master(master_id)
        entries[master_id] = _song_entry(
            master_id, rows, facts, None, song=song, local_seconds=local_seconds, policy=policy
        )
    if lookups is not None:
        singles = sorted(
            (e for e in entries.values() if e.kind == "single" and e.year is not None),
            key=lambda e: (e.year or 9999, 0 if e.a_side else 1, e.master_id),
        )
        albums = sorted(
            (e for e in entries.values() if e.kind == "album" and e.year is not None),
            key=lambda e: (e.year or 9999, e.master_id),
        )
        for entry in [*singles[:1], *albums[:1]]:
            if lookups.requests_left <= 0:
                break
            master = lookups.read_master(entry.master_id)
            release = (
                None
                if master is None or master.main_release_id is None
                else lookups.read_release(master.main_release_id)
            )
            entries[entry.master_id] = _song_entry(
                entry.master_id,
                by_master[entry.master_id],
                master,
                release,
                song=song,
                local_seconds=local_seconds,
                policy=policy,
            )
    return tuple(sorted(entries.values(), key=lambda e: (e.year or 9999, e.master_id)))


def _song_entry(
    master_id: int,
    rows: Sequence[WikidataOriginalAlbumMatch],
    master: DiscogsMasterFacts | None,
    release: DiscogsReleaseFacts | None,
    *,
    song: str,
    local_seconds: float | None,
    policy: DiscogsProofPolicy,
) -> DiscogsSongEntry:
    first = rows[0]
    title = (
        (release.title if release is not None else None)
        or (master.title if master is not None else None)
        or first.album
    )
    year = (
        (master.year if master is not None and master.complete else None)
        or _year(first.release_date)
        or (release.year if release is not None else None)
    )
    tracks: tuple[tuple[str, str, int | None], ...] = ()
    source: Literal["release", "master", "catalog", "title", "none"] = "none"
    if release is not None and release.tracklist:
        tracks = tuple((t.position, t.title, t.duration_ms) for t in release.tracklist)
        source = "release"
    elif master is not None and master.tracklist:
        tracks = tuple((t.position, t.title, t.duration_ms) for t in master.tracklist)
        source = "master"
    verified = next((row for row in rows if row.collection_verified), None)
    song_track = next((track for track in tracks if _names_song(track[1], song)), None)
    flags: list[str] = []
    sides = tuple(part.strip() for part in re.split(r"\s+/\s+", title) if part.strip())
    if tracks:
        kind: EntryKind = _tracklist_kind(tracks)
        sides = tuple(track[1] for track in tracks) if kind == "single" else sides
    elif len(sides) >= 2 and any(_names_song(side, song) for side in sides):
        kind = "single"
        source = "title"
    elif (first.album_kind or "") == "single":
        kind = "single" if len(sides) <= 2 else "unknown"
        source = "title"
    elif verified is not None:
        kind = "album"
        source = "catalog"
    else:
        kind = "album_search"
    position = song_track[0] if song_track is not None else None
    duration = song_track[2] if song_track is not None else None
    song_title = song_track[1] if song_track is not None else None
    if song_track is None and source == "title":
        song_title = next((side for side in sides if _names_song(side, song)), None)
        if song_title is not None and len(sides) >= 2:
            position = "A" if album_title_key(song_title) == album_title_key(sides[0]) else "B"
    if source == "catalog" and verified is not None:
        position = verified.song_entity_id.rsplit("-", 1)[-1].upper() or None
        duration = verified.duration_ms
        song_title = song
    if tracks and song_track is None:
        # The master's own tracklist does not list the song: another release of it carries it.
        kind = "album_search" if kind == "album" else kind
        flags.append("song_not_on_tracklist")
    if release is not None:
        markers = release.format_markers
        if markers & _UNOFFICIAL:
            flags.append("unofficial")
        if markers & _PROMO and not policy.promo_releases:
            # 0.7.84 (ruling x): a promotional pressing never counts as the first release.
            flags.append("promo")
        if markers & _REISSUE:
            flags.append("reissue")
        if markers & _EP and kind != "album":
            kind = "ep"
        elif markers & _LP and kind == "single" and not markers & _SINGLE:
            kind = "album"
    if kind == "ep":
        flags.append("ep")
    if year is None:
        flags.append("undated")
    repackage = bool(
        kind in {"album", "album_search"}
        and policy.repackages_are_compilations
        and release is not None
        and (
            bool(release.format_markers & _COMPILATION_FORMAT)
            or any(budget_label(label.name) for label in release.labels)
        )
    )
    if kind in {"album", "album_search"} and (looks_like_compilation_title(title) or repackage):
        flags.append("compilation")
    if repackage:
        # 0.7.84 (ruling z): Discogs calls the LP a compilation, or it is a budget-label LP.
        flags.append("repackage")
    if duration is not None and local_seconds is not None:
        distance = abs(local_seconds - duration / 1000)
        if distance > max(_OTHER_RECORDING_SECONDS, local_seconds * _OTHER_RECORDING_SHARE):
            # Another recording of the song (a remake, an edit, a live take): no proof.
            flags.append("length_differs")
        elif distance > policy.duration_tolerance_seconds:
            # Old tracklists and 78 transfers differ by a few seconds: no length agreement.
            flags.append("length_unconfirmed")
    retrieved = max(
        value
        for value in (
            first.retrieved_at,
            None if master is None else master.retrieved_at,
            None if release is None else release.retrieved_at,
        )
        if value is not None
    )
    return DiscogsSongEntry(
        master_id=master_id,
        title=title,
        artist=first.artist,
        year=year,
        kind=kind,
        sides=sides,
        song_title=song_title,
        song_position=position,
        song_duration_ms=duration,
        tracklist_source=source,
        release=release,
        retrieved_at=retrieved,
        flags=tuple(flags),
    )


def choose_discogs_proof(
    entries: Sequence[DiscogsSongEntry],
    *,
    policy: DiscogsProofPolicy,
    much_later_album_years: int,
    single_later_album: Literal["later_album", "original_single"],
) -> DiscogsProof | None:
    """The original release Discogs proves, or None when it proves none (or contradicts itself).

    The earliest dated single naming the song (its A side first, then the master read in most
    detail); an LP of the act listing the song takes the single's place when it came no more
    than ``much_later_album_years`` after it (the singles rule, ``single_later_album``). An LP
    dated before every single means Discogs cannot order the song's releases: no proof, unless
    ``policy.albums`` is ``any_tracklist`` (the LP is then the original album).
    """

    usable = [
        entry
        for entry in entries
        if not set(entry.flags) - _NON_EXCLUDING_FLAGS and entry.year is not None
    ]
    singles = sorted(
        (entry for entry in usable if entry.kind == "single" and entry.song_title is not None),
        key=lambda entry: (
            entry.year or 9999,
            0 if entry.a_side else 1,
            _detail_rank(entry),
            entry.master_id,
        ),
    )
    albums = sorted(
        (entry for entry in usable if entry.kind == "album" and entry.song_position is not None),
        key=lambda entry: (entry.year or 9999, _detail_rank(entry), entry.master_id),
    )
    if policy.albums == "singles_only":
        albums = []
    unverified_albums = [
        entry
        for entry in entries
        if entry.kind == "album_search"
        and entry.year is not None
        and "compilation" not in entry.flags
        and "song_not_on_tracklist" not in entry.flags
    ]
    first_single = singles[0] if singles else None
    first_album = albums[0] if albums else None
    markers: list[str] = []
    if first_single is not None and not _within_last_year(first_single, policy):
        first_single = None
        singles = []
    if first_album is not None and not _within_last_year(first_album, policy):
        first_album = None
        albums = []
    if first_single is None:
        if first_album is None or policy.albums != "any_tracklist":
            return None
        return DiscogsProof(
            entry=first_album,
            kind="album",
            single=None,
            alternatives=tuple(albums[1 : policy.alternatives]),
            markers=(DISCOGS_ALBUM_PROOF_MARKER,),
            complete=False,
        )
    if first_single.year is None:
        return None  # undated singles were filtered above; never an undated proof
    if _released_earlier(entries, first_single):
        # Discogs itself dates the song earlier (an EP, an LP, a single at another length): the
        # earliest usable single is a later pressing, not the original.
        return None
    if first_album is not None and first_album.year is not None:
        if first_album.year < first_single.year:
            if policy.albums != "any_tracklist":
                return None  # an LP before every single: Discogs cannot order the releases
            return DiscogsProof(
                entry=first_album,
                kind="album",
                single=first_single,
                alternatives=(first_single,),
                markers=(DISCOGS_ALBUM_PROOF_MARKER,),
                complete=False,
            )
        if (
            single_later_album == "later_album"
            and first_album.year - first_single.year <= much_later_album_years
        ):
            later = (SINGLE_LATER_ALBUM_MARKER,) if first_album.year > first_single.year else ()
            return DiscogsProof(
                entry=first_album,
                kind="album",
                single=first_single,
                alternatives=(first_single,),
                markers=(DISCOGS_ALBUM_PROOF_MARKER, *later),
                complete=False,
            )
    same_year = [
        entry
        for entry in singles[1:]
        if entry.year == first_single.year
        and album_title_key(entry.title) != album_title_key(first_single.title)
    ]
    if same_year:
        markers.append(DISCOGS_SAME_YEAR_SINGLES_MARKER)
    if any(
        "promo" in entry.flags and entry.year is not None and entry.year <= first_single.year
        for entry in entries
    ):
        # 0.7.84 (ruling x): a promotional pressing of the song came first and did not count.
        markers.append(PROMO_RELEASE_SKIPPED_MARKER)
    if any(
        "repackage" in entry.flags
        and entry.year is not None
        and first_single.year <= entry.year <= first_single.year + much_later_album_years
        for entry in entries
    ):
        # 0.7.84 (ruling z): an LP within the singles window only repackaged earlier releases.
        markers.append(REPACKAGE_COMPILATION_MARKER)
    later_album_possible = any(
        entry.year is not None
        and first_single.year <= entry.year <= first_single.year + much_later_album_years
        for entry in unverified_albums
    )
    if later_album_possible and single_later_album == "later_album":
        markers.append(DISCOGS_LATER_ALBUM_UNVERIFIED_MARKER)
    proven_alone = not same_year and not later_album_possible and not albums
    if proven_alone:
        markers.append(ORIGINAL_SINGLE_MARKER)
    release = first_single.release
    complete = bool(
        proven_alone
        and release is not None
        and release.format_markers & (_SHELLAC | _SINGLE)
        and any(label.catalog_number for label in release.labels)
        and first_single.song_position is not None
        and first_single.song_duration_ms is not None
        and first_single.tracklist_source in {"release", "master"}
    )
    return DiscogsProof(
        entry=first_single,
        kind="single",
        single=first_single,
        alternatives=tuple(same_year[: policy.alternatives - 1]),
        markers=(DISCOGS_SINGLE_PROOF_MARKER, *markers),
        complete=complete,
    )


# A Discogs release of the song this many years before the chosen single means the single is a
# later pressing (the year of a master is its earliest release's; a first issue abroad or a
# December release can be a year early).
_EARLIER_RELEASE_YEARS = 1


def _released_earlier(entries: Sequence[DiscogsSongEntry], single: DiscogsSongEntry) -> bool:
    """Discogs dates the song by the act earlier than ``single``, on any release that names it
    (an EP, an LP whose tracklist lists it, a single at another length): ``single`` is no
    original. Unofficial and compilation releases do not count."""

    if single.year is None:
        return False
    return any(
        entry.year is not None
        and entry.year < single.year - _EARLIER_RELEASE_YEARS
        and entry.song_title is not None
        and entry.kind in {"single", "ep", "album"}
        and not {"unofficial", "promo", "compilation", "song_not_on_tracklist"} & set(entry.flags)
        for entry in entries
    )


def earliest_release_year(proposals: Iterable[CandidateProposal]) -> int | None:
    """The earliest year of a proposal that is a release of the song (not catalog-only, not a
    file-name fallback, not Discogs' own)."""

    years = [
        year
        for proposal in proposals
        if proposal.provider in _RELEASE_PROVIDERS
        and (year := _year(proposal.original_release_date or proposal.release_date)) is not None
    ]
    return min(years) if years else None


def later_artist_album(
    proposals: Iterable[CandidateProposal],
    *,
    single_year: int,
    much_later_album_years: int,
    flags: Sequence[str],
) -> CandidateProposal | None:
    """A MusicBrainz proposal that is the act's album inside the singles window after the Discogs
    single (it takes the song under the singles rule), or None."""

    for proposal in proposals:
        year = _year(proposal.original_release_date or proposal.release_date)
        folded = proposal.query_summary.casefold()
        if (
            proposal.provider in _RELEASE_PROVIDERS
            and proposal.album
            and year is not None
            and single_year <= year <= single_year + much_later_album_years
            and not looks_like_compilation_title(proposal.album)
            and " / " not in proposal.album
            and ORIGINAL_SINGLE_MARKER.casefold() not in folded
            and not any(flag.casefold() in folded for flag in flags)
        ):
            return proposal
    return None


def discogs_proof_proposals(
    proof: DiscogsProof,
    *,
    title: str,
    artist: str,
    local_seconds: float | None,
    policy: DiscogsProofPolicy,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
    act_album_titles: Iterable[str] = (),
    single_title_clash: Literal["single_suffix", "exact_title"] = "single_suffix",
    timestamp: datetime,
) -> tuple[CandidateProposal, ...]:
    """The Review proposals of a proof: the chosen release first, then its alternatives."""

    clash_keys = {album_title_key(value) for value in act_album_titles if value}
    entries = (proof.entry, *proof.alternatives)
    proposals: list[CandidateProposal] = []
    for index, entry in enumerate(entries):
        kind: Literal["single", "album"] = "album" if entry.kind == "album" else "single"
        markers = list(proof.markers) if index == 0 else []
        if index > 0:
            markers.append(
                DISCOGS_SINGLE_PROOF_MARKER if kind == "single" else DISCOGS_ALBUM_PROOF_MARKER
            )
            if kind == "single" and proof.kind == "single":
                markers.append(DISCOGS_SAME_YEAR_SINGLES_MARKER)
        album = entry.title
        if (
            kind == "single"
            and single_title_clash == "single_suffix"
            and album_title_key(album) in clash_keys
        ):
            album = f"{album}{SINGLE_TITLE_CLASH_SUFFIX}"
            markers.append(SINGLE_TITLE_CLASH_MARKER)
        complete = proof.complete and index == 0 and policy.route == "automatic"
        if complete:
            markers.append(DISCOGS_COMPLETE_PROOF_MARKER)
        else:
            markers.append(DISCOGS_PROOF_REVIEW_MARKER)
        proposals.append(
            _proposal(
                entry,
                kind=kind,
                album=album,
                title=title,
                artist=artist,
                local_seconds=local_seconds,
                markers=markers,
                review_only=not complete,
                featured_artist_policy=featured_artist_policy,
                featured_artist_join_style=featured_artist_join_style,
                tolerance=policy.duration_tolerance_seconds,
                rank=index + 1,
                timestamp=timestamp,
                single=proof.single if index == 0 and kind == "album" else None,
            )
        )
    return tuple(proposals)


def corroboration_evidence(
    entry: DiscogsSongEntry, proposal: CandidateProposal
) -> EvidenceItem | None:
    """Discogs evidence for a MusicBrainz proposal of the same release (title and year)."""

    year = _year(proposal.original_release_date or proposal.release_date)
    if (
        proposal.album is None
        or year is None
        or entry.year != year
        or album_title_key(entry.title) != album_title_key(proposal.album)
    ):
        return None
    return EvidenceItem(
        source="Discogs",
        kind="discogs_release_corroboration",
        supports=True,
        weight=0.6,
        summary=f"Discogs {_describe(entry)} dates the same release.",
        source_url=entry.source_url,
        retrieved_at=entry.retrieved_at,
    )


def _proposal(
    entry: DiscogsSongEntry,
    *,
    kind: Literal["single", "album"],
    album: str,
    title: str,
    artist: str,
    local_seconds: float | None,
    markers: Sequence[str],
    review_only: bool,
    featured_artist_policy: FeaturedArtistPolicy,
    featured_artist_join_style: FeaturedArtistJoinStyle,
    tolerance: int,
    rank: int,
    timestamp: datetime,
    single: DiscogsSongEntry | None,
) -> CandidateProposal:
    length_agrees = bool(
        entry.song_duration_ms is not None
        and local_seconds is not None
        and abs(local_seconds - entry.song_duration_ms / 1000) <= tolerance
    )
    release = entry.release
    release_read = bool(
        release is not None and release.format_markers and any(lab.name for lab in release.labels)
    )
    confidence = min(
        0.80,
        0.60
        + (0.06 if entry.song_position is not None else 0.0)
        + (0.06 if length_agrees else 0.0)
        + (0.06 if release_read else 0.0),
    )
    recording_confidence = min(0.90, 0.80 + (0.06 if length_agrees else 0.0))
    credited = artist_credit_for_policy(artist, featured_artist_policy, featured_artist_join_style)
    side_key = album_title_key(entry.song_title)
    file_key = album_title_key(title)
    if entry.song_title and side_key != file_key and file_key and side_key.startswith(file_key):
        # The file's short title of the song: the side's full title is the song's title.
        title = entry.song_title
    evidence = [
        EvidenceItem(
            source="Discogs",
            kind="discogs_release_proof",
            supports=True,
            weight=0.7 if kind == "single" else 0.65,
            summary=(
                f"Discogs {_describe(entry)}"
                + (f"; the song is side {entry.song_position}" if entry.song_position else "")
                + ". MusicBrainz has no release of the song as early, so this release is "
                "proposed from Discogs."
            ),
            source_url=entry.source_url,
            retrieved_at=entry.retrieved_at,
        )
    ]
    if single is not None:
        evidence.append(
            EvidenceItem(
                source="Discogs",
                kind="discogs_release_proof",
                supports=True,
                weight=0.6,
                summary=(
                    f"Discogs {_describe(single)} came first; the act's LP collected the song "
                    "afterwards, so the LP is the song's album (the singles rule)."
                ),
                source_url=single.source_url,
                retrieved_at=single.retrieved_at,
            )
        )
    if entry.song_duration_ms is not None and local_seconds is not None:
        evidence.append(
            EvidenceItem(
                source="Discogs",
                kind="duration_integrity",
                supports=length_agrees,
                weight=0.6,
                summary=(
                    f"Discogs lists the song at {entry.song_duration_ms / 1000:.0f} s; the file "
                    f"is {local_seconds:.1f} s."
                ),
                source_url=entry.source_url,
                retrieved_at=entry.retrieved_at,
            )
        )
    label = _label_text(release)
    edition = (
        f"Discogs {'78' if entry.shellac else 'single' if kind == 'single' else 'LP'}"
        + (f" · {label}" if label else "")
        + (" · Review required" if review_only else "")
    )
    summary = (
        f"Deep Research completed {ORIGINAL_ALBUM_VERIFICATION_MARKER}; "
        + "; ".join(dict.fromkeys(markers))
        + f": Discogs {_describe(entry)}"
        + (f", side {entry.song_position}" if entry.song_position else "")
        + (" at the file's length" if length_agrees else "")
        + "; MusicBrainz has no release of the song as early."
        + (f" {REVIEW_ONLY_SENTENCE}" if review_only else "")
    )
    return CandidateProposal(
        provider=DISCOGS_PROOF_PROVIDER,
        provider_recording_id=None,
        provider_release_id=(
            f"discogs-release-{release.release_id}"
            if release is not None
            else f"discogs-master-{entry.master_id}"
        ),
        title=title,
        artist=credited,
        album=album,
        release_group_id=None,
        release_date=entry.date,
        original_release_date=entry.date,
        edition=edition,
        source_url=entry.source_url,
        confidence_score=round(confidence, 3),
        recording_confidence_score=round(recording_confidence, 3),
        release_confidence_score=0.45,
        rank=rank,
        query_summary=summary,
        retrieved_at=max(timestamp, entry.retrieved_at),
        evidence=tuple(evidence),
        album_artist=primary_artist_credit(credited),
    )


def _describe(entry: DiscogsSongEntry) -> str:
    kind = {"single": "single", "album": "LP", "ep": "EP"}.get(entry.kind, "release")
    if entry.shellac:
        kind = "78"
    parts = [f'{kind} "{entry.title}" by {entry.artist}']
    if entry.date:
        parts.append(f"({entry.date})")
    label = _label_text(entry.release)
    if label:
        parts.append(f"on {label}")
    if entry.release is not None and entry.release.country:
        parts.append(entry.release.country)
    parts.append(f"(master {entry.master_id})")
    return " ".join(parts)


def _label_text(release: DiscogsReleaseFacts | None) -> str | None:
    if release is None or not release.labels:
        return None
    label = release.labels[0]
    return f"{label.name} {label.catalog_number}" if label.catalog_number else label.name


def _tracklist_kind(
    tracks: Sequence[tuple[str, str, int | None]],
) -> Literal["single", "ep", "album"]:
    positions = [position.strip().upper() for position, _title, _duration in tracks]
    if len(tracks) <= 3 and all(_SIDE_POSITION.match(value) for value in positions if value):
        return "single"
    if 3 <= len(tracks) <= 6 and all(_EP_POSITION.match(value) for value in positions if value):
        return "ep"
    if len(tracks) <= 3:
        return "single"
    return "album" if len(tracks) >= 7 else "ep"


def _names_song(candidate: str | None, song: str) -> bool:
    if not candidate or not song:
        return False
    if song_titles_match(candidate, song):
        return True
    left, right = album_title_key(candidate), album_title_key(song)
    if not left or not right:
        return False
    if SequenceMatcher(None, left, right).ratio() >= 0.9:
        return True
    # The file's short title of the song ("Black Denim Trousers" for "... And Motorcycle Boots").
    shorter, longer = sorted((left, right), key=len)
    return len(shorter) >= 12 and longer.startswith(shorter)


def _credits_act(credit: str | None, performer: str) -> bool:
    if not credit or not performer:
        return False
    return (
        max(
            artist_identity_similarity(credit, performer),
            artist_identity_similarity(
                primary_artist_credit(credit), primary_artist_credit(performer)
            ),
        )
        >= 0.85
    )


def _within_last_year(entry: DiscogsSongEntry, policy: DiscogsProofPolicy) -> bool:
    return bool(
        entry.year is not None
        and (entry.year <= policy.last_year or (policy.shellac_any_year and entry.shellac))
    )


def _detail_rank(entry: DiscogsSongEntry) -> int:
    return {"release": 0, "master": 1, "catalog": 2, "title": 3, "none": 4}[entry.tracklist_source]


def _master_id(value: str | None) -> int | None:
    text = (value or "").removeprefix("discogs-master-")
    return int(text) if text.isdecimal() and 0 < int(text) < 10**12 else None


def _year(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text[:4]) if len(text) >= 4 and text[:4].isdigit() else None


def with_discogs_markers(proposal: CandidateProposal, evidence: EvidenceItem) -> CandidateProposal:
    """``proposal`` with Discogs' corroborating evidence and its informational marker."""

    summary = proposal.query_summary
    if DISCOGS_CORROBORATION_MARKER not in summary:
        summary = f"{summary.rstrip()} {DISCOGS_CORROBORATION_MARKER}."
    return replace(proposal, query_summary=summary, evidence=(*proposal.evidence, evidence))


def discogs_only_proposal(proposal: object) -> bool:
    """Whether a saved or new proposal rests on Discogs release data alone (0.7.79)."""

    return getattr(proposal, "provider", None) == DISCOGS_PROOF_PROVIDER


def is_catalog_only(proposal: CandidateProposal) -> bool:
    return proposal.provider == CATALOG_ONLY_PROVIDER
