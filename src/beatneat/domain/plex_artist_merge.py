"""Duplicate Plex artist items merged into one (0.7.63): pure rules.

The Plex artist audit (0.7.62, ``domain/plex_artist_repair``) reports ``duplicate_items``: two or
more Plex artist items titled for one artist identity (example: the local "Alan O<U+2019>Day" item a
0.7.60 unmatch left beside the agent-matched "Alan O<U+2019>Day"). The artist-name unification
merges the duplicates of the identities it writes (``plex_artist_merges``); these rules plan the
same merge for any identity:

* **The group** of an identity is every item whose title spells it (``title_homes``: look-alikes,
  case, typography, "The", "&", spacing, an inverted "Last, First"), whatever its class.
* **Refused as a whole** when the artist-name authority has no canonical spelling
  (``identity_needs_decision``), the canonical spelling holds a look-alike, the identity is Various
  Artists, or an item's title resolves to another identity than the group's
  (``titles_name_other_artists``: the authority keeps the names apart, so their items are not
  one artist).
* **The agent-matched item's title** (0.7.65, ``plex_artist_merge_agent_match_canonical``,
  default on): when the authority has no canonical spelling, exactly one item of the group is
  agent-matched (a ``plex://`` or ``mbid://`` guid), it holds tracks of the identity and every
  other item's known tracks belong to the identity, that item's title is the canonical spelling
  (``canonical_source`` ``agent_matched_item``). The default canonical source is the Plex name
  (``artist_name_canonical_source=plex``); without this rule most duplicate groups were refused,
  such as "5th Dimension" beside the agent-matched "The 5th Dimension". Research that
  links the spellings to two MusicBrainz artists (``keep_separate``) is never overridden.
* **Two or more agent-matched spellings** (0.7.68, ``plex_artist_merge_multi_match_spelling``):
  many groups stayed refused because Plex matched two items of one artist under different
  spellings ("5th Dimension" and "The 5th Dimension").
  ``musicbrainz`` (default): the agent-matched item whose title matches the artist's MusicBrainz
  name (``IdentityRef.musicbrainz_name``, what the tool stores for these tracks; compared with
  :func:`folded_spelling`) gives the spelling (``canonical_source`` ``musicbrainz_name``);
  ``most_tracks``: the agent-matched item holding the most of the artist's tracks
  (``most_tracks``); ``review``: never. No agreeing title, no stored MusicBrainz name, tracks of
  several MusicBrainz artists (``IdentityRef.musicbrainz_ids`` and the tracks' alias-graph ids),
  a tie, or another artist's tracks in another item leave the group for review
  (``identity_needs_decision``, ``spelling_review``). The other agent-matched items the rule
  decided between then merge into the primary (``distinct_agent_match`` is not raised for them:
  the rule names them one artist).
* **The primary** (the item the others merge into, kept with its rating key, agent match, poster
  and biography): an agent-matched item before a local one, (0.7.68) the item whose spelling the
  two-or-more-agent-matches rule chose, the canonical title before another spelling, the
  identity's own agent match before another, then the lowest rating key. Plex's
  merge keeps the primary's metadata; when its title is not the canonical spelling, the merge
  then sets it (locked, ``plex_artist_repair_lock_titles``), as the repair's retitle does.
* **A duplicate merges** when it is not matched to another online artist (two different agent
  matches name two acts for Plex; ``distinct_agent_match``), holds only tracks of the identity
  (``holds_other_artists``: re-file them first with ``plex.artists.repair``), only inventory files
  (``unknown_tracks_present``) and, with ``plex_artist_merge_require_canonical_tags`` (default on),
  only tracks whose album-artist tag is the canonical spelling (``tags_still_differ``: Plex
  groups tracks by that tag and could split them off again; the unification writes the tags and
  merges).

A Plex merge has no undo in the tool: Plex Web's Split Apart creates new items rather than
restoring the merged ones. The journal keeps every merged item's rating key, title, guid and
track rating keys for a manual reversal. Nothing here reads or writes.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from beatneat.domain.artist_names import (
    clean_spelling,
    folded_spelling,
    has_lookalikes,
    repair_lookalikes,
)
from beatneat.domain.plex_artist_repair import (
    Classification,
    IdentityRef,
    ItemFacts,
    RepairStep,
    planned_sort_title,
    rating_key_order,
)

MAX_MERGE_ITEMS: Final = 256
MERGE_UNDO_NOTE: Final = (
    "A Plex artist merge is not undone by the tool: Plex restores no merged item (Split "
    "Apart in Plex Web creates new items). The Plex artist journal keeps every merged "
    "item's rating key, title, sort title, guid, field locks and track rating keys for a "
    "manual reversal."
)
# Plex's merge call (``PUT /library/metadata/{primary}/merge?ids=``) takes at most this many.
MAX_DUPLICATES_PER_MERGE: Final = 255

# 0.7.68: how a group whose items Plex matched to two or more online artists is spelled.
MultiMatchSpelling = Literal["musicbrainz", "most_tracks", "review"]
MULTI_MATCH_SPELLINGS: Final[tuple[MultiMatchSpelling, ...]] = (
    "musicbrainz",
    "most_tracks",
    "review",
)
# The ``canonical_source`` of a spelling the 0.7.68 rule chose.
MULTI_MATCH_SOURCES: Final[Mapping[str, str]] = {
    "musicbrainz": "musicbrainz_name",
    "most_tracks": "most_tracks",
}
SPELLING_REVIEW_MESSAGES: Final[Mapping[str, str]] = {
    "spelling_review_setting": (
        "Two or more of the artist's items are agent-matched under different spellings "
        "and Merge spelling, several matches leaves the spelling to a reviewer."
    ),
    "no_musicbrainz_name": (
        "Two or more items are agent-matched under different spellings and the tool stores no "
        "MusicBrainz name for the artist's tracks; left for review."
    ),
    "musicbrainz_agrees_with_none": (
        "The artist's MusicBrainz name matches none of the agent-matched items' titles; left "
        "for review."
    ),
    "musicbrainz_ambiguous": (
        "The artist's MusicBrainz name matches several agent-matched spellings that differ "
        "only in case or styling, none of them exactly; left for review."
    ),
    "several_musicbrainz_artists": (
        "The artist's tracks belong to several MusicBrainz artists; the items may be two acts. "
        "Left for review."
    ),
    "most_tracks_tie": (
        "Agent-matched items of different spellings hold the most of the artist's tracks "
        "equally; left for review."
    ),
    "no_tracks_of_the_artist": (
        "The item with the chosen spelling holds none of the artist's tracks; left for review."
    ),
    "other_artists_tracks": (
        "Another item of the group holds tracks of another artist; re-file them first "
        "(plex.artists.repair). Left for review."
    ),
}

MERGE_BLOCKER_MESSAGES: Final[Mapping[str, str]] = {
    "identity_needs_decision": (
        "The artist-name authority has no canonical spelling for this artist (several Plex "
        "matches the merge's spelling rule left for review, or MusicBrainz names it "
        "differently); set an artist-name override first."
    ),
    "canonical_has_lookalike": "A look-alike stand-in is never a canonical spelling.",
    "various_artists_container": "Various Artists items are never merged here.",
    "titles_name_other_artists": (
        "The items' titles name different artists for the artist-name authority (an override "
        "or the alias evidence keeps them apart); they are not merged."
    ),
    "no_duplicate": "Only one Plex item is titled for this artist; nothing to merge.",
    "nothing_to_merge": "No other item of this artist can be merged (see each item's reason).",
}
MERGE_REFUSAL_MESSAGES: Final[Mapping[str, str]] = {
    "distinct_agent_match": (
        "Plex's online agent matched this item to another online artist than the primary: for "
        "Plex they are two acts. Unmatch it first (or merge it in Plex Web after checking)."
    ),
    "holds_other_artists": (
        "The item also holds tracks of other artists; re-file them first "
        "(plex.artists.repair), then merge."
    ),
    "unknown_tracks_present": (
        "Plex lists tracks under the item that are not inventory files; their tags are unknown. "
        "Scan the library, then audit again."
    ),
    "tags_still_differ": (
        "Some of the item's tracks are files whose album artist is not the canonical "
        "spelling; Plex groups tracks by that tag and could split them off again. Unify "
        "the tags first (this also merges the items), or turn off the option to require "
        "canonical tags."
    ),
}
PRIMARY_REASONS: Final[Mapping[str, str]] = {
    "agent_canonical": "the online agent's match, titled the canonical spelling",
    "agent_identity_guid": "the artist's own online agent match (another spelling: retitled)",
    "agent": "the online agent's match (another spelling: retitled)",
    "local_canonical": "a local item titled the canonical spelling",
    "local": "the lowest rating key (another spelling: retitled)",
}


@dataclass(frozen=True, slots=True)
class MergeSettings:
    """The settings a merge plan follows."""

    require_canonical_tags: bool = True
    lock_titles: bool = True
    # 0.7.65: the only agent-matched item's title when the authority has no canonical spelling.
    agent_match_canonical: bool = True
    # 0.7.68: the spelling when two or more items are agent-matched under different spellings.
    multi_match_spelling: MultiMatchSpelling = "musicbrainz"

    def document(self) -> dict[str, object]:
        return {
            "plex_artist_merge_require_canonical_tags": self.require_canonical_tags,
            "plex_artist_repair_lock_titles": self.lock_titles,
            "plex_artist_merge_agent_match_canonical": self.agent_match_canonical,
            "plex_artist_merge_multi_match_spelling": self.multi_match_spelling,
        }


@dataclass(frozen=True, slots=True)
class MergeMember:
    """One Plex item of an identity's group, as a merge plan sees it.

    ``title_identity`` is the identity key the artist-name authority resolves the item's title
    to. ``title_locked``, ``title_sort`` and ``title_sort_read`` come from a fresh read
    (preview); an audit plans without them.
    """

    facts: ItemFacts
    classification: Classification
    title_identity: str | None
    title_locked: bool = False
    title_sort: str | None = None
    title_sort_read: bool = False

    @property
    def rating_key(self) -> str:
        return self.facts.rating_key


@dataclass(frozen=True, slots=True)
class MergePlan:
    """How one identity's duplicate Plex items merge, or why not."""

    identity: IdentityRef
    canonical: str | None
    members: tuple[str, ...]
    # 0.7.65: how the canonical spelling was chosen: the authority's own source ("plex",
    # "musicbrainz", "majority", "user_override"), "agent_matched_item" or (0.7.68)
    # "musicbrainz_name" / "most_tracks".
    canonical_source: str | None = None
    primary: str | None = None
    primary_reason: str | None = None
    duplicates: tuple[str, ...] = ()
    refused: tuple[dict[str, Any], ...] = ()
    blockers: tuple[str, ...] = ()
    retitle: RepairStep | None = None
    notes: tuple[str, ...] = ()
    # 0.7.68: why the two-or-more-agent-matches rule left the spelling for review.
    spelling_review: str | None = None

    @property
    def mergeable(self) -> bool:
        return bool(self.primary and self.duplicates) and not self.blockers

    def document(self) -> dict[str, Any]:
        return {
            "identity_id": f"k:{self.identity.key}",
            "canonical": self.canonical,
            "canonical_source": self.canonical_source,
            "member_rating_keys": list(self.members),
            "mergeable": self.mergeable,
            "primary_rating_key": self.primary,
            "primary_reason": self.primary_reason,
            "primary_reason_text": PRIMARY_REASONS.get(self.primary_reason or "", None),
            "duplicate_rating_keys": list(self.duplicates),
            "refused": list(self.refused),
            "blockers": [
                {"code": code, "message": MERGE_BLOCKER_MESSAGES.get(code, code)}
                for code in self.blockers
            ],
            "retitle": None if self.retitle is None else self.retitle.document(),
            "notes": list(self.notes),
            "spelling_review": None
            if self.spelling_review is None
            else {
                "code": self.spelling_review,
                "message": SPELLING_REVIEW_MESSAGES.get(self.spelling_review, self.spelling_review),
            },
        }


def canonical_of(identity: IdentityRef) -> str | None:
    """The authority's canonical spelling of the identity (never a majority guess here)."""

    if identity.status != "ok" or not identity.canonical:
        return None
    return repair_lookalikes(clean_spelling(identity.canonical))


def agent_matched_canonical(
    identity: IdentityRef, members: Sequence[MergeMember]
) -> tuple[str, str] | None:
    """The only agent-matched item's title as the canonical spelling (0.7.65), with its key.

    Only when the authority has none: exactly one member is agent-matched, it holds tracks of
    the identity, and every other member's known tracks belong to the identity (a member whose
    tracks are all unknown says nothing either way; it is refused as a duplicate later). Never
    for Various Artists or for spellings research links to two MusicBrainz artists.
    """

    if identity.generic or identity.status == "keep_separate" or canonical_of(identity):
        return None
    matched = [member for member in members if member.facts.agent_guid]
    if len(matched) != 1:
        return None
    chosen = matched[0]
    if not any(group.identity.key == identity.key for group in chosen.classification.groups):
        return None
    for member in members:
        if member is chosen:
            continue
        if any(group.identity.key != identity.key for group in member.classification.groups):
            return None
    title = repair_lookalikes(clean_spelling(chosen.facts.title))
    if not title:
        return None
    return title, chosen.rating_key


@dataclass(frozen=True, slots=True)
class SpellingChoice:
    """What the two-or-more-agent-matches rule (0.7.68) decided for a group.

    ``canonical`` and ``source`` when it chose a spelling (``rating_keys``: the items titled
    with it), else ``review`` (the reason). ``matched``: every agent-matched item it decided
    between; they merge into the primary although Plex matched them to different online
    artists.
    """

    canonical: str | None
    source: str | None
    matched: tuple[str, ...]
    rating_keys: tuple[str, ...] = ()
    review: str | None = None
    detail: str = ""


def _identity_track_count(member: MergeMember, key: str) -> int:
    return sum(group.count for group in member.classification.groups if group.identity.key == key)


def multi_match_canonical(
    identity: IdentityRef,
    members: Sequence[MergeMember],
    *,
    choice: MultiMatchSpelling,
) -> SpellingChoice | None:
    """The spelling of a group two or more of whose items are agent-matched (0.7.68).

    ``None`` when the rule does not apply: the authority has a canonical spelling, fewer than
    two items are agent-matched, the identity is Various Artists or research keeps the
    spellings apart (``keep_separate``). Otherwise the chosen spelling or why it is left for
    review (see the module docstring).
    """

    if identity.generic or identity.status == "keep_separate" or canonical_of(identity):
        return None
    matched = [member for member in members if member.facts.agent_guid]
    if len(matched) < 2:
        return None
    matched_keys = tuple(member.rating_key for member in matched)

    def review(code: str) -> SpellingChoice:
        return SpellingChoice(canonical=None, source=None, matched=matched_keys, review=code)

    if choice not in MULTI_MATCH_SOURCES:
        return review("spelling_review_setting")
    artist_ids = set(identity.musicbrainz_ids)
    for member in members:
        for group in member.classification.groups:
            if group.identity.key == identity.key:
                for track in group.tracks:
                    artist_ids.update(track.artist_ids)
    if len(artist_ids) > 1:
        return review("several_musicbrainz_artists")
    held = {member.rating_key: _identity_track_count(member, identity.key) for member in matched}
    titles = {
        member.rating_key: repair_lookalikes(clean_spelling(member.facts.title))
        for member in matched
    }
    detail: str
    if choice == "musicbrainz":
        name = identity.musicbrainz_name
        if not name or not clean_spelling(name):
            return review("no_musicbrainz_name")
        wanted = folded_spelling(name)
        agreeing = [
            member
            for member in matched
            if titles[member.rating_key] and folded_spelling(member.facts.title) == wanted
        ]
        if not agreeing:
            return review("musicbrainz_agrees_with_none")
        spellings = {titles[member.rating_key] for member in agreeing}
        if len(spellings) > 1:
            exact = repair_lookalikes(clean_spelling(name))
            if exact not in spellings:
                return review("musicbrainz_ambiguous")
            spellings = {exact}
        spelling = next(iter(spellings))
        chosen = [member for member in agreeing if titles[member.rating_key] == spelling]
        detail = f"MusicBrainz names the artist {clean_spelling(name)!r}"
    else:
        most = max(held.values())
        if most == 0:
            return review("no_tracks_of_the_artist")
        leaders = [member for member in matched if held[member.rating_key] == most]
        spellings = {titles[member.rating_key] for member in leaders}
        if len(spellings) > 1:
            return review("most_tracks_tie")
        spelling = next(iter(spellings))
        chosen = leaders
        detail = f"{spelling!r} holds the most of the artist's tracks ({most})"
    if not spelling:
        return review("musicbrainz_agrees_with_none")
    if not any(held[member.rating_key] for member in chosen):
        return review("no_tracks_of_the_artist")
    chosen_keys = {member.rating_key for member in chosen}
    for member in members:
        if member.rating_key in chosen_keys:
            continue
        if any(group.identity.key != identity.key for group in member.classification.groups):
            return review("other_artists_tracks")
    return SpellingChoice(
        canonical=spelling,
        source=MULTI_MATCH_SOURCES[choice],
        matched=matched_keys,
        rating_keys=tuple(sorted(chosen_keys, key=rating_key_order)),
        detail=detail,
    )


def _primary_order(
    member: MergeMember,
    canonical: str,
    identity_guid: str | None,
    chosen: frozenset[str] = frozenset(),
) -> tuple[int, int, int, int, tuple[int, int | str]]:
    facts = member.facts
    agent = facts.agent_guid
    return (
        0 if agent else 1,
        # 0.7.68: the item whose spelling the two-or-more-agent-matches rule chose.
        0 if member.rating_key in chosen else 1,
        0 if clean_spelling(facts.title) == canonical else 1,
        0 if agent is not None and agent == identity_guid else 1,
        rating_key_order(facts.rating_key),
    )


def _primary_reason(member: MergeMember, canonical: str, identity_guid: str | None) -> str:
    facts = member.facts
    titled = clean_spelling(facts.title) == canonical
    if facts.agent_guid:
        if titled:
            return "agent_canonical"
        return "agent_identity_guid" if facts.agent_guid == identity_guid else "agent"
    return "local_canonical" if titled else "local"


def _refusal(member: MergeMember, code: str, **detail: Any) -> dict[str, Any]:
    return {
        "rating_key": member.rating_key,
        "title": member.facts.title,
        "code": code,
        "message": MERGE_REFUSAL_MESSAGES.get(code, code),
        **detail,
    }


def _duplicate_refusal(
    member: MergeMember,
    identity: IdentityRef,
    canonical: str,
    primary_guid: str | None,
    settings: MergeSettings,
    *,
    decided_matches: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    facts = member.facts
    if (
        facts.agent_guid is not None
        and facts.agent_guid != primary_guid
        and member.rating_key not in decided_matches
    ):
        return _refusal(member, "distinct_agent_match", guid=facts.guid)
    if any(group.identity.key != identity.key for group in member.classification.groups):
        return _refusal(
            member,
            "holds_other_artists",
            other_identity_ids=sorted(
                f"k:{group.identity.key}"
                for group in member.classification.groups
                if group.identity.key != identity.key
            ),
        )
    if member.classification.unknown:
        return _refusal(member, "unknown_tracks_present", tracks=len(member.classification.unknown))
    if settings.require_canonical_tags:
        differing = sorted(
            {
                str(track.value)
                for track in facts.tracks
                if track.identity is not None and clean_spelling(track.value) != canonical
            }
        )
        if differing:
            return _refusal(member, "tags_still_differ", tag_spellings=differing[:10])
    return None


def plan_merge(
    identity: IdentityRef,
    members: Sequence[MergeMember],
    *,
    settings: MergeSettings,
) -> MergePlan:
    """The merge of one identity's Plex items (``members``: every item titled for it)."""

    ordered = sorted(members, key=lambda member: rating_key_order(member.rating_key))
    keys = tuple(member.rating_key for member in ordered)
    canonical = canonical_of(identity)
    canonical_source: str | None = identity.source if canonical is not None else None
    notes: list[str] = []
    spelling_review: str | None = None
    decided_matches: frozenset[str] = frozenset()
    chosen_items: frozenset[str] = frozenset()
    if canonical is None and settings.agent_match_canonical:
        adopted = agent_matched_canonical(identity, ordered)
        if adopted is not None:
            canonical, adopted_key = adopted
            canonical_source = "agent_matched_item"
            notes.append(
                f"The artist-name authority has no canonical spelling; the only "
                f"agent-matched item ({adopted_key}) is titled {canonical!r}, the Plex "
                f"name."
            )
    if canonical is None:
        chosen = multi_match_canonical(identity, ordered, choice=settings.multi_match_spelling)
        if chosen is not None and chosen.canonical is not None:
            canonical, canonical_source = chosen.canonical, chosen.source
            decided_matches = frozenset(chosen.matched)
            chosen_items = frozenset(chosen.rating_keys)
            notes.append(
                f"The artist-name authority has no canonical spelling: "
                f"{len(chosen.matched)} items ({', '.join(chosen.matched)}) are "
                f"agent-matched under different spellings. The Merge spelling, several matches "
                f"setting keeps {canonical!r} from {', '.join(chosen.rating_keys)} because "
                f"{chosen.detail}. The other agent-matched items merge into the primary."
            )
        elif chosen is not None:
            # Reported as the plan's ``spelling_review`` (code and message).
            spelling_review = chosen.review
    base = MergePlan(
        identity=identity,
        canonical=canonical,
        members=keys,
        canonical_source=canonical_source,
        spelling_review=spelling_review,
    )
    blockers: list[str] = []
    if identity.generic:
        blockers.append("various_artists_container")
    if canonical is None:
        blockers.append("identity_needs_decision")
    elif has_lookalikes(canonical):
        blockers.append("canonical_has_lookalike")
    if any(member.title_identity != identity.key for member in ordered):
        blockers.append("titles_name_other_artists")
    if len(ordered) < 2:
        blockers.append("no_duplicate")
    if blockers or canonical is None:
        return MergePlan(
            identity=identity,
            canonical=canonical,
            members=keys,
            canonical_source=canonical_source,
            blockers=tuple(blockers),
            notes=tuple(notes),
            spelling_review=spelling_review,
        )
    identity_guid = identity.plex_guid
    primary = min(
        ordered,
        key=lambda member: _primary_order(member, canonical, identity_guid, chosen_items),
    )
    primary_guid = primary.facts.agent_guid
    duplicates: list[str] = []
    refused: list[dict[str, Any]] = []
    for member in ordered:
        if member is primary:
            continue
        refusal = _duplicate_refusal(
            member, identity, canonical, primary_guid, settings, decided_matches=decided_matches
        )
        if refusal is None:
            duplicates.append(member.rating_key)
        else:
            refused.append(refusal)
    retitle: RepairStep | None = None
    if clean_spelling(primary.facts.title) != canonical and duplicates:
        if primary.title_locked:
            notes.append(
                "The primary's title is locked in Plex (not by this tool); it is left as it is."
            )
        else:
            retitle = RepairStep(
                "retitle",
                title=canonical,
                title_sort=planned_sort_title(
                    primary.title_sort,
                    canonical,
                    current_title=primary.facts.title if primary.title_sort_read else None,
                ),
                lock=settings.lock_titles,
            )
    if len(duplicates) > MAX_DUPLICATES_PER_MERGE:
        notes.append(
            f"Plex merges at most {MAX_DUPLICATES_PER_MERGE} items at once; the first "
            f"{MAX_DUPLICATES_PER_MERGE} are merged, merge again for the rest."
        )
        duplicates = duplicates[:MAX_DUPLICATES_PER_MERGE]
    return MergePlan(
        identity=base.identity,
        canonical=canonical,
        members=keys,
        canonical_source=canonical_source,
        primary=primary.rating_key,
        primary_reason=_primary_reason(primary, canonical, identity_guid),
        duplicates=tuple(duplicates),
        refused=tuple(refused),
        blockers=() if duplicates else ("nothing_to_merge",),
        retitle=retitle,
        notes=tuple(notes),
        spelling_review=base.spelling_review,
    )


@dataclass(slots=True)
class MergeCounts:
    """Counts of the merge plans of an audit."""

    groups: int = 0
    items: int = 0
    mergeable_groups: int = 0
    duplicates_to_merge: int = 0
    retitles: int = 0
    blockers: Counter[str] = field(default_factory=Counter)
    refusals: Counter[str] = field(default_factory=Counter)
    primary_reasons: Counter[str] = field(default_factory=Counter)
    # 0.7.65: how the canonical spelling of each mergeable group was chosen.
    canonical_sources: Counter[str] = field(default_factory=Counter)
    # 0.7.68: why the two-or-more-agent-matches rule left groups for review.
    spelling_reviews: Counter[str] = field(default_factory=Counter)

    def add(self, plan: MergePlan) -> None:
        self.groups += 1
        self.items += len(plan.members)
        if plan.mergeable:
            self.mergeable_groups += 1
            self.duplicates_to_merge += len(plan.duplicates)
            self.retitles += plan.retitle is not None
            self.primary_reasons[str(plan.primary_reason)] += 1
            self.canonical_sources[str(plan.canonical_source)] += 1
        for code in plan.blockers:
            self.blockers[code] += 1
        for entry in plan.refused:
            self.refusals[str(entry.get("code"))] += 1
        if plan.spelling_review is not None:
            self.spelling_reviews[plan.spelling_review] += 1

    def document(self) -> dict[str, Any]:
        return {
            "groups": self.groups,
            "items": self.items,
            "mergeable_groups": self.mergeable_groups,
            "duplicates_to_merge": self.duplicates_to_merge,
            "primary_retitles": self.retitles,
            "blocker_counts": dict(sorted(self.blockers.items())),
            "refusal_counts": dict(sorted(self.refusals.items())),
            "primary_reasons": dict(sorted(self.primary_reasons.items())),
            "canonical_sources": dict(sorted(self.canonical_sources.items())),
            "spelling_review_reasons": dict(sorted(self.spelling_reviews.items())),
        }


__all__ = [
    "MAX_DUPLICATES_PER_MERGE",
    "MAX_MERGE_ITEMS",
    "MERGE_BLOCKER_MESSAGES",
    "MERGE_REFUSAL_MESSAGES",
    "MERGE_UNDO_NOTE",
    "MULTI_MATCH_SOURCES",
    "MULTI_MATCH_SPELLINGS",
    "PRIMARY_REASONS",
    "SPELLING_REVIEW_MESSAGES",
    "MergeCounts",
    "MergeMember",
    "MergePlan",
    "MergeSettings",
    "MultiMatchSpelling",
    "SpellingChoice",
    "agent_matched_canonical",
    "canonical_of",
    "multi_match_canonical",
    "plan_merge",
]
