"""The accuracy engine of Deep Research (0.7.79 part A; roadmap items 20, 21 and 22).

Research opens a few of a song's MusicBrainz recordings and ranks their releases under the
album-choice rules (docs/album-choice-rules.md). Reviews of its results found three gaps:

* **The earliest release (item 20).** The reviewer's album was usually in one recording search or
  among the fingerprint's recordings, but on a recording research never opened, so the tool's
  proposal often was not the song's earliest qualifying release.
* **Negative markers (item 21).** Proposals carrying evidence that their release is not the
  song's original (postdating the file's own compilation, a much later album, a catalog-only
  album, a bonus edition, a hits collection, a remake ...) were accepted about one time in eight,
  yet they led Review.
* **Version identity (item 22).** A live take, a remix, a re-recording or a version of another
  length took the album of the original version, and the reverse; and a file whose name names
  another song or act lost the recording its fingerprint and tags agree on.

The engine runs once per track, after research ranked its proposals. It reads every recording
of the song it can (the fingerprint's recordings and the search's matching hits, from the cache
first, then at most ``album_choice_earliest_release_lookups`` from MusicBrainz), keeps those of the
file's own version (``version_group``: the same song and act, the version kind, a length within
``album_choice_version_tolerance_seconds`` of the file's own recording, not a re-recording), and
ranks their releases with research's own album-choice rules. The earliest release that qualifies
leads when research's first proposal is flagged (item 21), is another version (item 22) or is
later (item 20); otherwise research's order stands. Every choice is a setting
(``AlbumChoicePolicy``); the defaults hold every changed lead for Review.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from beatneat.application import deep_research_service as research
from beatneat.application.identification_service import _duration_materially_conflicts
from beatneat.application.proposal_quality import (
    explicit_filename_identity,
    qualifier_version_words,
)
from beatneat.application.release_policy import (
    ACCURACY_ENGINE_POLICY_MARKER,
    CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
    CATALOG_DATE_CONFLICT_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    DATE_PRECISION_REDUCED_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    EARLIEST_QUALIFYING_RELEASE_MARKER,
    EARLIEST_QUALIFYING_RELEASE_NOTE,
    EDIT_ERA_UNPROVEN_MARKER,
    FINGERPRINT_IDENTITY_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    LIVE_SOURCE_MARKER,
    NEGATIVE_MARKER_ROUTED_MARKER,
    ORIGINAL_SINGLE_MARKER,
    OTHER_VERSION_MARKER,
    POSTDATES_SOURCE_MARKER,
    REMIX_SOURCE_MARKER,
    SIBLING_RECORDING_MAXIMUM_MS,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    VA_ORIGINAL_MARKER,
    AlbumChoicePolicy,
    looks_like_compilation_title,
    looks_like_soundtrack_title,
)
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

VersionKind = Literal[
    "studio", "live", "remix", "rerecording", "alternate", "acoustic", "instrumental", "language"
]
IdentitySource = Literal["tags", "file_name", "both"]
MemberSource = Literal["opened", "fingerprint", "search"]

# The research cue source of a recording the engine read (it is never a research hit).
EARLIEST_RELEASE_LEAD_SOURCE = "earliest-release resolver"
# A recording first released this many years apart from the file's own recording is another
# performance of the song (a re-recording, or the original of one), not a copy of it
# (``deep_research_service._RERECORDING_YEARS``).
RERECORDING_YEARS = 5
# AcoustID matches below this score are not the file's own recording.
MINIMUM_FINGERPRINT_SCORE = 0.5
# Version-word families (``proposal_quality.qualifier_version_words``) and the version they name.
# An edit, a single or radio version, a mono or stereo mix and a remaster are the studio take
# (edits take their parent album, ``album_choice_edit_album``).
_VERSION_FAMILIES: Mapping[str, VersionKind] = {
    "live": "live",
    "broadcast": "live",
    "session": "live",
    "mix": "remix",
    "extended": "remix",
    "redux": "remix",
    "rerecord": "rerecording",
    "demo": "alternate",
    "alternate": "alternate",
    "outtake": "alternate",
    "take": "alternate",
    "acoustic": "acoustic",
    "instrumental": "instrumental",
    "karaoke": "instrumental",
}
_LANGUAGE_VERSION = re.compile(
    r"[\(\[][^\)\]]*\b(?:spanish|english|german|french|italian|japanese|portuguese)\b"
    r"[^\)\]]*\bversion\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_UNPLUGGED = re.compile(r"[\(\[][^\)\]]*\bunplugged\b[^\)\]]*[\)\]]", re.IGNORECASE)
# Markers that send a leading proposal to the engine (item 21) beside 0.7.77's release flags: the
# album postdates the file's own release, collected the single much later, may follow the song's
# debut on the file's own compilation, an edit not released in the album's era, a catalog album
# older than the recording's albums, another version's album (a studio proposal for a live or
# remix file). Accepted 1-17% of the time in those reviews.
_ROUTING_MARKERS = (
    POSTDATES_SOURCE_MARKER,
    SINGLE_MUCH_LATER_ALBUM_MARKER,
    SOURCE_COMPILATION_DEBUT_MARKER,
    EDIT_ERA_UNPROVEN_MARKER,
    CATALOG_ALBUM_PREDATES_RECORDING_MARKER,
    "original-album reference duration differs",
    LIVE_SOURCE_MARKER,
    REMIX_SOURCE_MARKER,
    OTHER_VERSION_MARKER,
)
# Weaker marks about the date only (the catalogs reduce or contradict its precision; accepted
# about one time in three, as unmarked proposals): they rank a proposal below an unmarked one
# but never below one that carries a routing marker.
_DATE_MARKERS = (DATE_PRECISION_REDUCED_MARKER, CATALOG_DATE_CONFLICT_MARKER)
_RESEARCH_PROVIDERS = frozenset({"musicbrainz-deep-research"})
_RULING_CHOSEN_COLLECTIONS = (
    HITS_COLLECTION_DEBUT_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    # 0.7.90 (ruling aa): the act's debut LP under a best-of title.
    DEBUT_BEST_OF_ALBUM_MARKER,
)
# 0.7.90 (part B): a numbered chart or series volume ("Hits 5", "Now 12", "Smash Hits Vol. 3").
_NUMBERED_SERIES = re.compile(
    r"^(?:the\s+)?(?:smash\s+|greatest\s+|top\s+|big\s+)?(?:hits|now|hit\s+parade|chart\s+hits)"
    r"\s*(?:vol(?:ume)?\.?\s*)?\d{1,3}\b",
    re.IGNORECASE,
)


def title_version_kind(title: str | None) -> VersionKind:
    """The version a recording title's delimited qualifiers name; "studio" when none.

    "Centerfield [live]" is live, "Blue Monday '88 (12\\" mix)" a remix, "Let's Do It Again
    (Re-Recording)" a re-recording, "Layla (acoustic)" acoustic; "Soulshine (Radio Edit)",
    "(single version)", "(mono)" and "(2011 remaster)" are the studio take, and so is a dated
    "(1952 version)" (first-release years decide a re-recording). "Live and Let Die" is a song,
    not a version (only delimited qualifiers count).
    """

    text = title or ""
    if not text:
        return "studio"
    if _UNPLUGGED.search(text):
        return "acoustic"
    if _LANGUAGE_VERSION.search(text):
        return "language"
    words = qualifier_version_words(text)
    for family in ("live", "broadcast", "session", "rerecord", "mix", "extended", "redux"):
        if family in words:
            return _VERSION_FAMILIES[family]
    for family, kind in _VERSION_FAMILIES.items():
        if family in words:
            return kind
    return "studio"


def recording_version_kind(recording: MusicBrainzRecording) -> VersionKind:
    """The recording's version: its title, its disambiguation, or its releases' types.

    A recording MusicBrainz releases only on Live albums is a live take, only on Remix or DJ-mix
    albums a remix, whatever its title.
    """

    kind = title_version_kind(recording.title)
    if kind != "studio":
        return kind
    disambiguation = getattr(recording, "disambiguation", None)
    if isinstance(disambiguation, str) and disambiguation:
        kind = title_version_kind(f"({disambiguation})")
        if kind != "studio":
            return kind
    types = [
        {item.casefold() for item in release.secondary_types} for release in recording.releases
    ]
    if types and all("live" in item for item in types):
        return "live"
    if types and all(item & {"remix", "dj-mix"} for item in types):
        return "remix"
    return "studio"


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """The song and act the file's tags and its name name (either may be missing)."""

    tag_song: str | None
    tag_act: str | None
    name_song: str | None
    name_act: str | None

    @classmethod
    def of(cls, inventory: InventoryRecord) -> FileIdentity:
        named = explicit_filename_identity(inventory.path)
        tag_act = inventory.artist
        if research._normalize(tag_act) in research._GENERIC_ARTISTS:
            tag_act = None
        name_act, name_song = (None, None) if named is None else named
        if research._normalize(name_act) in research._GENERIC_ARTISTS:
            name_act = None
        return cls(inventory.title or None, tag_act or None, name_song or None, name_act or None)

    @property
    def names_conflict(self) -> bool:
        """The file name names another song or act than the tags."""

        if not (self.name_song and self.tag_song):
            return False
        if not _names_song(self.tag_song, self.name_song):
            return True
        return bool(
            self.name_act and self.tag_act and not _acts_agree(self.name_act, (self.tag_act,))
        )

    def hit_may_agree(self, title: str, credit: str) -> bool:
        """A search hit worth reading: it names the file's song (tags or name) and, when the
        file names an act, that act (before its recording's aliases are known)."""

        songs = [song for song in (self.tag_song, self.name_song) if song]
        if not any(_names_song(title, song) for song in songs):
            return False
        acts = [act for act in (self.tag_act, self.name_act) if act]
        if not acts:
            return True
        names = [credit, *(name for name in (research._primary_artist(credit),) if name)]
        return any(_acts_agree(act, names) for act in acts)

    def cue_for(self, source: IdentitySource) -> tuple[str | None, str | None]:
        """The (song, act) a recording admitted by ``source`` is compared with."""

        if source == "file_name":
            return self.name_song, self.name_act
        return self.tag_song or self.name_song, self.tag_act or self.name_act

    def agreement(self, recording: MusicBrainzRecording) -> IdentitySource | None:
        """Which identity of the file the recording carries: its tags', its name's, both or none.

        A side without an act (generic tags, a title-only name) agrees by its song alone only
        when the other side names no act either.
        """

        names = _recording_names(recording)
        unknown_act = self.tag_act is None and self.name_act is None
        tags = bool(
            self.tag_song
            and _names_song(recording.title, self.tag_song)
            and (
                (self.tag_act is not None and _acts_agree(self.tag_act, names))
                or (self.tag_act is None and unknown_act)
            )
        )
        name = bool(
            self.name_song
            and _names_song(recording.title, self.name_song)
            and (
                (self.name_act is not None and _acts_agree(self.name_act, names))
                or (self.name_act is None and unknown_act)
            )
        )
        if tags and name:
            return "both"
        if tags:
            return "tags"
        if name:
            return "file_name"
        return None


@dataclass(frozen=True, slots=True)
class PoolMember:
    """One recording of the song the engine considers, and why."""

    recording: MusicBrainzRecording
    source: MemberSource
    fingerprint_score: float | None
    identity: IdentitySource
    kind: VersionKind

    @property
    def named_by_fingerprint(self) -> bool:
        return self.fingerprint_score is not None


@dataclass(frozen=True, slots=True)
class VersionGroup:
    """The recordings of the file's own version (item 22), with the identity that admitted them."""

    members: tuple[PoolMember, ...]
    own: tuple[PoolMember, ...]
    file_kind: VersionKind
    identity: IdentitySource
    excluded: tuple[tuple[PoolMember, str], ...] = ()

    @property
    def recording_ids(self) -> frozenset[str]:
        return frozenset(member.recording.recording_id for member in self.members)

    @property
    def own_ids(self) -> frozenset[str]:
        return frozenset(member.recording.recording_id for member in self.own)

    @property
    def overrules_file_name(self) -> bool:
        """The group's identity is the tags', which the file name contradicts."""

        return self.identity == "tags"


def file_version_kind(inventory: InventoryRecord, own: Sequence[PoolMember] = ()) -> VersionKind:
    """The file's version: its title's or name's qualifiers, else what its own recordings are.

    A file titled plainly is the version every recording its fingerprint names is, when they all
    agree on one other than the studio take (an unlabelled live file the fingerprint knows only
    from a concert album).
    """

    named = explicit_filename_identity(inventory.path, preserve_variant=True)
    for title in (inventory.title, None if named is None else named[1]):
        kind = title_version_kind(title)
        if kind != "studio":
            return kind
    kinds = {member.kind for member in own}
    if len(kinds) == 1:
        (only,) = kinds
        return only
    return "studio"


def build_pool(
    inventory: InventoryRecord,
    candidates: Sequence[tuple[MusicBrainzRecording, MemberSource, float | None]],
) -> list[PoolMember]:
    """Every distinct recording that carries the file's song by the file's act (tags or name)."""

    identity = FileIdentity.of(inventory)
    pool: dict[str, PoolMember] = {}
    for recording, source, score in candidates:
        known = pool.get(recording.recording_id)
        if known is not None:
            if score is not None and (known.fingerprint_score or 0.0) < score:
                pool[recording.recording_id] = replace(known, fingerprint_score=score)
            continue
        agreement = identity.agreement(recording)
        if agreement is None:
            continue
        pool[recording.recording_id] = PoolMember(
            recording=recording,
            source=source,
            fingerprint_score=score,
            identity=agreement,
            kind=recording_version_kind(recording),
        )
    return list(pool.values())


def version_group(
    inventory: InventoryRecord,
    pool: Sequence[PoolMember],
    policy: AlbumChoicePolicy,
) -> VersionGroup | None:
    """The recordings of the file's own version (item 22), or None when none is known.

    The file's own recordings are those its fingerprint names (AcoustID score at least
    MINIMUM_FINGERPRINT_SCORE) whose length does not conflict with the file. The group adds the
    pool's other recordings of the same version kind whose length is within
    ``version_tolerance_seconds`` of the file's and that were not first released RERECORDING_YEARS
    or more apart from the own ones, unless they are the same take (a length within
    SIBLING_RECORDING_MAXIMUM_MS of an own recording) or the earlier original of own recordings
    that were all first released on compilations or soundtracks. Under ``edit_album=parent_album``
    a longer studio recording is the parent album version of an edit and stays. Under
    ``version_identity=research_order`` every recording of the song by the act is a member. A file
    name that names another song or act than the tags yields to the tags only under
    ``fingerprint_identity=over_file_name`` and only when the fingerprint names a recording the
    tags agree with.
    """

    local = research._local_duration(inventory)
    identity = FileIdentity.of(inventory)
    conflict = identity.names_conflict
    own_all = [
        member
        for member in pool
        if member.named_by_fingerprint
        and (member.fingerprint_score or 0.0) >= MINIMUM_FINGERPRINT_SCORE
        and not _duration_materially_conflicts(local, member.recording.duration_ms)
    ]
    side: IdentitySource
    if not conflict:
        side = "both"
    elif any(member.identity in {"file_name", "both"} for member in own_all) or not own_all:
        side = "file_name"
    elif policy.fingerprint_identity == "over_file_name":
        side = "tags"
    else:
        return None

    def admitted(member: PoolMember) -> bool:
        return side == "both" or member.identity in {side, "both"}

    own = [member for member in own_all if admitted(member)]
    file_kind = file_version_kind(inventory, own)
    reference = local if local is not None else _reference_seconds(own, local)
    own_lengths = [member.recording.duration_ms for member in own if member.recording.duration_ms]
    own_first = _first_year(member.recording for member in own)
    dated_own = [member for member in own if _first_year((member.recording,)) is not None]
    own_copies = bool(dated_own) and all(
        _first_released_on_collection(member.recording) for member in dated_own
    )
    # Under version_identity=research_order the group is every recording of the song by the act,
    # as research's own pool.
    versions = policy.version_identity == "own_recording"
    # An edit takes its song's parent album (album_choice_edit_album=parent_album): a
    # longer studio recording of the song can be the album version the file was edited from.
    parents = policy.edit_album == "parent_album" and file_kind == "studio"
    members: list[PoolMember] = []
    excluded: list[tuple[PoolMember, str]] = []
    for member in pool:
        if not admitted(member):
            continue
        if member in own or not versions:
            members.append(member)
            continue
        if not _kinds_compatible(file_kind, member.kind, policy):
            excluded.append((member, f"a {member.kind} version"))
            continue
        length = member.recording.duration_ms
        longer = bool(length and reference is not None and length / 1000 > reference)
        parent = parents and longer and member.kind == "studio"
        if not parent and _duration_materially_conflicts(local, length):
            excluded.append((member, "another length"))
            continue
        if (
            own
            and not parent
            and reference is not None
            and length
            and abs(length / 1000 - reference) > policy.version_tolerance_seconds
        ):
            excluded.append((member, "another length than the fingerprint's recording"))
            continue
        # A recording first released years apart from the file's own is a re-recording or the
        # original of one, unless it is the same take (a copy MusicBrainz files separately: the
        # same length within SIBLING_RECORDING_MAXIMUM_MS).
        first = _first_year((member.recording,))
        same_take = bool(
            length
            and any(abs(length - other) <= SIBLING_RECORDING_MAXIMUM_MS for other in own_lengths)
        )
        # The fingerprint often names only later compilation or soundtrack copies of a song
        # (The Wallflower on Back to the Future, 1985, for Etta James's 1955 single): an earlier
        # recording of the same length is then the original they copy, not another performance.
        original_of_copies = bool(
            own_copies and first is not None and own_first is not None and first < own_first
        )
        if (
            own_first is not None
            and first is not None
            and abs(first - own_first) >= RERECORDING_YEARS
            and not same_take
            and not original_of_copies
        ):
            excluded.append((member, "another performance (first released years apart)"))
            continue
        members.append(member)
    if not members:
        return None
    return VersionGroup(
        members=tuple(members),
        own=tuple(own),
        file_kind=file_kind,
        identity=side,
        excluded=tuple(excluded),
    )


def matches_of_version(
    matches: Sequence[WikidataOriginalAlbumMatch],
    inventory: InventoryRecord,
    group: VersionGroup,
    policy: AlbumChoicePolicy,
) -> tuple[WikidataOriginalAlbumMatch, ...]:
    """The catalog answers that can be the file's own version (item 22).

    A catalog track whose length is known and differs from the file's own recording by more than
    ``version_tolerance_seconds`` is another version (Wyclef Jean's 229 s "Bubblegoose" on "The
    Carnival" for the 172 s Chef Aid recording), so it neither proves an album of the song nor
    dates the song earlier. Without recordings the fingerprint names, every answer stays.
    """

    if not group.own or policy.version_identity != "own_recording":
        return tuple(matches)
    reference = _reference_seconds(group.own, research._local_duration(inventory))
    # An album only another version's recording is on (The Carnival carries the 229 s take, the
    # own recording is only on Chef Aid) is that version's, whatever the catalog's track length.
    own_groups, own_titles = _release_keys(member.recording for member in group.members)
    other_groups, other_titles = _release_keys(member.recording for member, _why in group.excluded)
    other_groups -= own_groups
    other_titles -= own_titles
    kept: list[WikidataOriginalAlbumMatch] = []
    for match in matches:
        if match.musicbrainz_release_group_id in other_groups or (
            album_title_key(base_album_title(match.album)) in other_titles
        ):
            continue
        if (
            reference is not None
            and match.duration_ms
            and abs(match.duration_ms / 1000 - reference) > policy.version_tolerance_seconds
        ):
            continue
        kept.append(match)
    return tuple(kept)


def _release_keys(recordings: Iterable[MusicBrainzRecording]) -> tuple[set[str], set[str]]:
    groups: set[str] = set()
    titles: set[str] = set()
    for recording in recordings:
        for release in recording.releases:
            if release.release_group_id:
                groups.add(release.release_group_id)
            for title in (release.title, release.release_group_title):
                if title:
                    titles.add(album_title_key(base_album_title(title)))
    titles.discard("")
    return groups, titles


def routing_severity(proposal: CandidateProposal) -> int:
    """4: 0.7.77's severe release flags; 3: its mild flags; 2: the routing markers of item 21
    (postdating, much later, the file's own compilation, another version ...); 1: a reduced or
    conflicting date only; 0: none."""

    # Typographic apostrophes and quotes fold first ("Now That's ..." with a curly apostrophe is the
    # chart series "Now That's What I Call Music").
    flagged = research._release_flag_severity(
        replace(proposal, album=_folded_title(proposal.album)) if proposal.album else proposal
    )
    if flagged:
        return flagged + 2
    summary = proposal.query_summary.casefold()
    if any(marker.casefold() in summary for marker in _ROUTING_MARKERS):
        return 2
    return 1 if any(marker.casefold() in summary for marker in _DATE_MARKERS) else 0


def review_leader(proposals: Sequence[CandidateProposal]) -> CandidateProposal | None:
    """The proposal Review shows first: the highest queue score among the visible ones."""

    visible = [
        proposal
        for proposal in proposals
        if (proposal.release_confidence_score or 0.0) >= research._REVIEW_VISIBLE_RELEASE_CONFIDENCE
    ]
    if visible:
        return max(visible, key=research._review_queue_score)
    return proposals[0] if proposals else None


@dataclass(frozen=True, slots=True)
class EngineDecision:
    """What the engine changed, for the research summary and the tests."""

    proposals: tuple[CandidateProposal, ...]
    reason: Literal[
        "unchanged", "no_group", "added", "routed", "other_version", "earlier", "confirmed"
    ]
    group: VersionGroup | None = None
    leader: CandidateProposal | None = None
    previous: CandidateProposal | None = None


def decide(
    inventory: InventoryRecord,
    proposals: tuple[CandidateProposal, ...],
    resolved: Sequence[CandidateProposal],
    group: VersionGroup,
    policy: AlbumChoicePolicy,
    *,
    opened: Mapping[str, MusicBrainzRecording],
    now: datetime,
    maximum: int,
) -> EngineDecision:
    """Lead with the earliest qualifying release of the file's own version when it should lead.

    ``resolved`` are research's proposals ranked over the version group alone. Its Review leader
    leads when research has no proposal (``added``), when research's leader carries a release
    flag or routing marker it does not (item 21, ``routed``), when research's leader is another
    version than the file's own recording (item 22, ``other_version``), or when it is clean and
    dated earlier than research's clean leader (item 20, ``earlier``).
    """

    # Only a MusicBrainz release of the group's recordings can lead; a catalog's album bridged to
    # a recording without its release (no release ID) is no proof of the version's release.
    own_resolved = [
        proposal
        for proposal in resolved
        if proposal.provider in _RESEARCH_PROVIDERS
        and (proposal.provider_recording_id or "") in group.recording_ids
        and proposal.provider_release_id
        and proposal.album
    ]
    candidate = review_leader(own_resolved)
    if (
        candidate is None
        or (candidate.release_confidence_score or 0.0) < research._REVIEW_VISIBLE_RELEASE_CONFIDENCE
        or _collection_titled(candidate)
    ):
        # A hits or series collection the rules did not choose never leads by the engine.
        return EngineDecision(proposals, "unchanged", group)
    releases = _releases_of(group, opened)
    candidate_compilation = compilation_release(candidate, releases)
    shown = review_leader(proposals)
    if shown is None:
        if policy.earliest_release != "earliest_qualifying" or (
            (VA_ORIGINAL_MARKER in candidate.query_summary or candidate_compilation)
            and not _names_file_album(inventory, candidate.album, candidate)
        ):
            # Research left the track without a proposal; a compilation other than the file's
            # own album (or of another year) is no better evidence of the song's first release
            # than the file's own album.
            return EngineDecision(proposals, "unchanged", group)
        return _lead("added", candidate, proposals, own_resolved, group, policy, None, now, maximum)
    if _same_release(shown, candidate):
        return EngineDecision(proposals, "confirmed", group, shown, shown)
    if candidate_compilation and _compilation_yields_to(candidate, shown, releases):
        # 0.7.90 (part B): a hits, budget, reissue or series compilation never replaces an
        # artist album or a single research leads with, whatever research's flags (examples:
        # The Very Best Of, Greatest Hits 1989 over Love Zone, Hits 5).
        return EngineDecision(proposals, "unchanged", group)
    mine = routing_severity(candidate)
    theirs = routing_severity(shown)
    other_version = _is_other_version(shown, group, opened, policy)
    routing = policy.negative_marker_routing
    if (
        routing != "flagged_only"
        and theirs > mine
        and (theirs >= 2 or routing == "including_date_marks")
    ):
        reason: Literal["routed", "other_version", "earlier"] = "routed"
    elif policy.version_identity == "own_recording" and other_version and mine <= theirs:
        reason = "other_version"
    elif (
        policy.earliest_release == "earliest_qualifying"
        and mine <= 1
        and theirs <= 1
        and _dated_earlier(candidate, shown)
        and _same_act(candidate, shown)
        and _release_class(candidate) <= _release_class(shown)
    ):
        reason = "earlier"
    else:
        return EngineDecision(proposals, "unchanged", group)
    return _lead(
        reason,
        candidate,
        proposals,
        own_resolved,
        group,
        policy,
        shown,
        now,
        maximum,
        other_version=other_version,
        releases=releases,
    )


def _releases_of(
    group: VersionGroup, opened: Mapping[str, MusicBrainzRecording]
) -> dict[str, MusicBrainzRelease]:
    """Every release of the recordings the engine read, by release ID."""

    recordings = [member.recording for member in group.members]
    recordings += [member.recording for member, _why in group.excluded]
    recordings += list(opened.values())
    found: dict[str, MusicBrainzRelease] = {}
    for recording in recordings:
        for release in recording.releases:
            found.setdefault(release.release_id, release)
    return found


def compilation_release(
    proposal: CandidateProposal, releases: Mapping[str, MusicBrainzRelease] | None = None
) -> bool:
    """Whether a proposal's release is a hits, career, budget, reissue or series compilation
    (0.7.90 part B): titled as one (a ruling's choice included: the engine never moves one
    over an artist album or a single), a numbered chart or series volume ("Hits 5"), or of
    MusicBrainz's Compilation type. A soundtrack is not one."""

    album = _folded_title(proposal.album) or ""
    if not album:
        return False
    release = None if releases is None else releases.get(proposal.provider_release_id or "")
    if release is not None and getattr(release, "artist_soundtrack", None) is not None:
        return False
    if not looks_like_soundtrack_title(album) and (
        looks_like_compilation_title(album, soundtrack_titles=False)
        or _NUMBERED_SERIES.search(album) is not None
    ):
        return True
    if release is None:
        return False
    kinds = {kind.casefold() for kind in release.secondary_types}
    if "compilation" in kinds:
        return True
    group_title = _folded_title(release.release_group_title) or ""
    return bool(group_title) and _NUMBERED_SERIES.search(group_title) is not None


def _compilation_yields_to(
    candidate: CandidateProposal,
    shown: CandidateProposal,
    releases: Mapping[str, MusicBrainzRelease],
) -> bool:
    """A compilation candidate stays below research's leader when that is an artist album or a
    single (a soundtrack original research leads with keeps the rules' order; a soundtrack is
    no compilation here)."""

    del candidate
    return not compilation_release(shown, releases) and _release_class(shown) in {0, 1}


def _lead(
    reason: Literal["added", "routed", "other_version", "earlier"],
    candidate: CandidateProposal,
    proposals: tuple[CandidateProposal, ...],
    resolved: Sequence[CandidateProposal],
    group: VersionGroup,
    policy: AlbumChoicePolicy,
    shown: CandidateProposal | None,
    now: datetime,
    maximum: int,
    *,
    other_version: bool = False,
    releases: Mapping[str, MusicBrainzRelease] | None = None,
) -> EngineDecision:
    summary = candidate.query_summary
    review = policy.earliest_release_lead == "review"
    summary = research._with_marker(
        summary, EARLIEST_QUALIFYING_RELEASE_MARKER if review else EARLIEST_QUALIFYING_RELEASE_NOTE
    )
    if reason == "routed" and review:
        summary = research._with_marker(summary, NEGATIVE_MARKER_ROUTED_MARKER)
    if group.overrules_file_name:
        summary = research._with_marker(summary, FINGERPRINT_IDENTITY_MARKER)
    leader = replace(
        candidate,
        query_summary=summary,
        evidence=(*candidate.evidence, _engine_evidence(reason, candidate, group, shown, now)),
    )
    result: list[CandidateProposal] = [leader]
    for proposal in proposals:
        if _same_release(proposal, candidate) and (
            proposal.provider_recording_id == candidate.provider_recording_id
        ):
            continue
        item = proposal
        if (
            (reason == "other_version" or other_version)
            and shown is not None
            and proposal.provider_recording_id == shown.provider_recording_id
            and OTHER_VERSION_MARKER not in item.query_summary
        ):
            item = replace(
                item, query_summary=research._with_marker(item.query_summary, OTHER_VERSION_MARKER)
            )
        if research._review_queue_score(item) >= research._review_queue_score(leader):
            item = research._demoted_below(item, leader, 0.0)
        result.append(item)
    for proposal in resolved:
        if proposal is candidate or any(
            _same_release(proposal, other)
            and proposal.provider_recording_id == other.provider_recording_id
            for other in result
        ):
            continue
        item = proposal
        if research._review_queue_score(item) >= research._review_queue_score(leader):
            item = research._demoted_below(item, leader, 0.0)
        result.append(item)
    if not compilation_release(leader, releases):
        # 0.7.90 (part B): below an artist album or a single, hits, budget, reissue and series
        # compilations follow every other release (the album-choice rules' order).
        tail = result[1:]
        result = [
            leader,
            *(item for item in tail if not compilation_release(item, releases)),
            *(item for item in tail if compilation_release(item, releases)),
        ]
    ranked = tuple(
        replace(proposal, rank=rank)
        for rank, proposal in enumerate(result[: max(maximum, 1)], start=1)
    )
    return EngineDecision(ranked, reason, group, leader, shown)


def decision_note(decision: EngineDecision) -> str | None:
    """One sentence for the research run's summary when the engine changed the lead."""

    leader = decision.leader
    if leader is None or decision.reason in {"unchanged", "no_group", "confirmed"}:
        return None
    date = leader.original_release_date or leader.release_date or "undated"
    why = {
        "added": "research had no proposal of the file's own recording",
        "routed": "research's first proposal carried a release flag",
        "other_version": "research's first proposal is another version than the file",
        "earlier": "it is earlier than research's first proposal",
    }[decision.reason]
    return (
        f"The accuracy engine moved {leader.album} ({date}) first: the earliest release "
        f"qualifying under the album-choice rules across the file's version ({why})."
    )


def with_engine_stamp(proposals: Sequence[CandidateProposal]) -> tuple[CandidateProposal, ...]:
    """Every Deep Research proposal carries the engine's capability stamp (resolver 31)."""

    return tuple(
        proposal
        if proposal.provider not in _RESEARCH_PROVIDERS
        or ACCURACY_ENGINE_POLICY_MARKER in proposal.query_summary
        else replace(
            proposal,
            query_summary=f"{proposal.query_summary.rstrip()} {ACCURACY_ENGINE_POLICY_MARKER}.",
        )
        for proposal in proposals
    )


def resolved_inventory(inventory: InventoryRecord, group: VersionGroup) -> InventoryRecord:
    """The file as the version group identifies it, for ranking the group's releases.

    When the tags overrule the file name (``VersionGroup.overrules_file_name``), research's
    file-name checks compare with the tags' artist and title, by a file name built from them; the
    source itself is never read or renamed.
    """

    if not group.overrules_file_name or not inventory.title or not inventory.artist:
        return inventory
    act = " ".join(inventory.artist.replace(" - ", " ").split())
    song = " ".join(inventory.title.replace(" - ", " ").split())
    name = f"{act} - {song}{inventory.path.suffix}"
    return replace(inventory, path=inventory.path.with_name(_safe_name(name)), filename=name)


# --- helpers -------------------------------------------------------------------------------------


def _folded_title(title: str | None) -> str | None:
    if not title:
        return title
    return title.translate(_TYPOGRAPHIC_QUOTES)


_TYPOGRAPHIC_QUOTES = str.maketrans(
    {chr(0x2018): "'", chr(0x2019): "'", chr(0x201C): '"', chr(0x201D): '"', chr(0x2033): '"'}
)


def _collection_titled(proposal: CandidateProposal) -> bool:
    """The proposal's album is titled as a hits, career or series collection (not a soundtrack),
    and no ruling chose it (c: a brand-new song's hits collection, k: a new recording's)."""

    album = _folded_title(proposal.album) or ""
    if not album or looks_like_soundtrack_title(album):
        return False
    if any(marker in proposal.query_summary for marker in _RULING_CHOSEN_COLLECTIONS):
        return False
    return looks_like_compilation_title(album, soundtrack_titles=False)


def own_original_year(group: VersionGroup) -> int | None:
    """The year the file's own recording (a recording its fingerprint names) was first released,
    or None: unknown, or first released only on compilations or soundtracks (a copy of a song first
    released elsewhere, so an earlier original may exist where MusicBrainz does not show it).

    0.7.79 (parts A and B): part B's Discogs release proof reads it, so a Discogs release years
    before the file's own recording is not taken for that recording's original (item 22).
    """

    dated = [member for member in group.own if _first_year((member.recording,)) is not None]
    if not dated or all(_first_released_on_collection(member.recording) for member in dated):
        return None
    return _first_year(member.recording for member in dated)


def _first_released_on_collection(recording: MusicBrainzRecording) -> bool:
    """The recording's earliest official release is a compilation or soundtrack (a copy of a
    song first released elsewhere, as far as its own releases show)."""

    dated = [
        release
        for release in recording.releases
        if (release.status or "Official").casefold() == "official"
        and (release.release_group_first_release_date or release.date)
    ]
    if not dated:
        return False
    first = min(dated, key=lambda item: item.release_group_first_release_date or item.date or "")
    kinds = {kind.casefold() for kind in first.secondary_types}
    return bool(kinds & {"compilation", "soundtrack"})


def _names_file_album(
    inventory: InventoryRecord, album: str | None, proposal: CandidateProposal | None = None
) -> bool:
    own = album_title_key(base_album_title(inventory.album or ""))
    if not (own and album and album_title_key(base_album_title(album)) == own):
        return False
    if proposal is None:
        return True
    tagged = research._year_prefix(inventory.date) or getattr(inventory, "year", None)
    year = research._year_prefix(proposal.original_release_date or proposal.release_date)
    return tagged is None or year is None or tagged == year


def _release_class(proposal: CandidateProposal) -> int:
    """0: an artist album; 1: a single or EP; 2: a soundtrack or compilation original. The
    album-choice rules prefer an artist album to an earlier single or soundtrack debut, so an
    earlier release of a later class is no earlier qualifying release."""

    summary = proposal.query_summary
    if VA_ORIGINAL_MARKER in summary:
        return 2
    if ORIGINAL_SINGLE_MARKER in summary or research._single_like_proposal(proposal):
        return 1
    return 0


def _safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', " ", name).strip() or "track.mp3"


def _names_song(title: str | None, song: str | None) -> bool:
    if not title or not song:
        return False
    return research._titles_name_same_song(
        research._without_variant(title), research._without_variant(song)
    )


def _recording_names(recording: MusicBrainzRecording) -> tuple[str, ...]:
    """The names of the recording's primary act: its credit without a featured guest, the first
    credited act of a joint credit, and the first artist identity's MusicBrainz names (a featured
    guest's identity never makes the recording the guest's: "Pentatonix feat. Whitney Houston")."""

    credit = recording.artist_credit
    primary = research._primary_artist(credit) or credit
    names: list[str] = [primary]
    lead = research._lead_credited_artist(primary)
    if lead and lead not in names:
        names.append(lead)
    for identity in recording.artist_identities[:1]:
        for name in (identity.credited_name, identity.canonical_name, *identity.aliases):
            if name and name not in names:
                names.append(name)
    return tuple(names)


def _acts_agree(act: str, names: Sequence[str]) -> bool:
    forms = {
        form
        for form in (act, research._primary_artist(act), research._lead_credited_artist(act))
        if form
    }
    return any(research._artist_similarity(form, name) >= 0.85 for form in forms for name in names)


def _kinds_compatible(file_kind: VersionKind, kind: VersionKind, policy: AlbumChoicePolicy) -> bool:
    del policy
    return file_kind == kind


def _reference_seconds(own: Sequence[PoolMember], local: float | None) -> float | None:
    lengths = [
        member.recording.duration_ms / 1000 for member in own if member.recording.duration_ms
    ]
    if lengths:
        return float(statistics.median(lengths))
    return local


def _first_year(recordings: Iterable[MusicBrainzRecording]) -> int | None:
    years = [
        year
        for recording in recordings
        if (year := research._recording_first_year(recording)) is not None
    ]
    return min(years) if years else None


def _is_other_version(
    proposal: CandidateProposal,
    group: VersionGroup,
    opened: Mapping[str, MusicBrainzRecording],
    policy: AlbumChoicePolicy,
) -> bool:
    """Research's leader is a recording of another version than the file's own (item 22)."""

    if proposal.provider not in _RESEARCH_PROVIDERS or not group.own:
        return False
    recording_id = proposal.provider_recording_id or ""
    if not recording_id or recording_id in group.recording_ids:
        return False
    if any(member.recording.recording_id == recording_id for member, _why in group.excluded):
        return True
    recording = opened.get(recording_id)
    if recording is None:
        return False
    if not _kinds_compatible(group.file_kind, recording_version_kind(recording), policy):
        return True
    own_first = _first_year(member.recording for member in group.own)
    first = _first_year((recording,))
    return bool(
        own_first is not None and first is not None and abs(first - own_first) >= RERECORDING_YEARS
    )


def _same_release(left: CandidateProposal, right: CandidateProposal) -> bool:
    if left.release_group_id and left.release_group_id == right.release_group_id:
        return True
    return bool(
        left.album
        and right.album
        and research._normalize(left.album) == research._normalize(right.album)
        and research._year_prefix(left.original_release_date or left.release_date)
        == research._year_prefix(right.original_release_date or right.release_date)
    )


def _same_act(left: CandidateProposal, right: CandidateProposal) -> bool:
    return (
        research._artist_similarity(
            research._primary_artist(left.artist), research._primary_artist(right.artist)
        )
        >= 0.85
    )


def _dated_earlier(candidate: CandidateProposal, other: CandidateProposal) -> bool:
    mine = research._date_parts(candidate.original_release_date or candidate.release_date)
    theirs = research._date_parts(other.original_release_date or other.release_date)
    if mine is None or theirs is None:
        return False
    shared = min(len(mine), len(theirs))
    return mine[:shared] < theirs[:shared]


def _engine_evidence(
    reason: str,
    leader: CandidateProposal,
    group: VersionGroup,
    previous: CandidateProposal | None,
    now: datetime,
) -> EvidenceItem:
    own = len(group.own)
    others = len(group.members) - own
    why = {
        "added": "research had no proposal of the file's own recording",
        "routed": "research's first proposal carried a release flag",
        "other_version": "research's first proposal is another version than the file's recording",
        "earlier": "research's first proposal is later than this release",
    }.get(reason, reason)
    before = (
        ""
        if previous is None
        else f" Research's first proposal was {previous.album or 'no album'}"
        f" ({previous.original_release_date or previous.release_date or 'undated'})."
    )
    identity = (
        " The fingerprint and the tags decide the identity over the file name."
        if group.overrules_file_name
        else ""
    )
    return EvidenceItem(
        source="Accuracy engine",
        kind="earliest_qualifying_release",
        supports=True,
        weight=0.5,
        summary=(
            "Earliest release qualifying under the album-choice rules across "
            f"{len(group.members)} recording(s) of the file's {group.file_kind} version ({own} "
            f"named by its fingerprint, {others} matching from search): {leader.album}"
            f" ({leader.original_release_date or leader.release_date or 'undated'}), recording "
            f"{leader.provider_recording_id}; {why}.{before}{identity}"
        )[:1000],
        source_url=(
            None
            if not leader.provider_recording_id
            else f"https://musicbrainz.org/recording/{leader.provider_recording_id}"
        ),
        retrieved_at=now,
    )


__all__ = [
    "EARLIEST_RELEASE_LEAD_SOURCE",
    "EngineDecision",
    "FileIdentity",
    "PoolMember",
    "VersionGroup",
    "build_pool",
    "decide",
    "file_version_kind",
    "matches_of_version",
    "recording_version_kind",
    "resolved_inventory",
    "review_leader",
    "routing_severity",
    "title_version_kind",
    "version_group",
    "with_engine_stamp",
]
