"""Approved copies that contradict a later decision (0.7.91, rule (ay)).

Rule (ay): approved copies on the wrong album, edition or spelling are rewritten in a follow-up
batch when a new decision shows them wrong. Reviews find such copies again and again: "Always" under
the hits collection Cross Road, "Roll Over Beethoven" under a VA soundtrack, "The Real Slim Shady"
under an album that does not carry it, "Bad Boys" under a 1990 German edition, "Teach Your Children"
credited to CSN instead of CSNY, approved copies of one album written under two album-artist
spellings.

``library.approved_contradictions.audit`` (read-only) reads every approved copy: a file whose
applied proposal BeatNeat wrote, or whose tags a reviewer kept as "Verified correct as is".
Copies of the same song (title and act) are one recording when they share the MusicBrainz
recording id or their stored Chromaprint fingerprints match (bit error rate at most 0.15). In each
recording the copy decided last is the decision; every older copy whose album, edition (the
date's year) or album-artist spelling differs from it is listed with the rewrite: the decision's
album, album artist and date, its own title and artist kept. Copies research flagged for reopening
(ruling bi: an approved copy on a Various Artists compilation that proves no original release) are
listed too.

``library.approved_contradictions.rewrite.preview`` binds the rewrites of the named copies (or all
of them) to their current files; ``.rewrite.execute`` (setting ``approved_copy_contradictions``
``rewrite_follow_up``; ``report_only`` refuses) records each rewrite as a reviewer approval of
values (``review.approve_values``, an evidence note naming the deciding copy) and writes it
through the normal Apply path (``review.apply.preview`` and ``.execute``: backup, staged copy,
verification, journal), the file name and folder kept. A refused or changed file is skipped and
reported; nothing else is written.

0.7.93 (some proposals moved an approved artist-album copy onto a later Various Artists hits
compilation, because the copy decided last had itself been kept or written on that compilation:
Rufus "Tell Me Something Good" from Rags to Rufus onto Pure Funk, *NSYNC "I Want You Back" onto Hit
Explosion '97 Volume 2, Busta Rhymes "Pass the Courvoisier" onto Best Of Black '02, Run-D.M.C. "It's
Tricky" onto Can't Hardly Wait, The Cars "Just What I Needed" onto Classic Rock: 1978-1979). The
audit and its rewrite preview follow the album-choice rules:

* every copy's album has a role (:func:`album_role`): ``compilation`` (a hits, budget or reissue
  compilation by the existing detectors: a Various Artists album with a hits/series title or
  research's later-hits-compilation marker, a compilation or series title such as "Greatest
  Hits" or "Best Of", or a Various Artists album that is no original release: dated after an
  artist copy of the recording), ``va_original`` (a Various Artists soundtrack or compilation
  research took as the song's original, or dated no later than every artist copy), ``single``
  (titled as the song, or a store's "- Single") or ``artist_album``;
* a copy on a ``compilation`` is never the authority for another copy;
* among the other copies the rules choose (:func:`ruled_album`): the first artist album (a
  single before it only under ``album_choice_single_later_album`` = ``original_single`` or a
  much later album under ``album_choice_single_much_later_album`` = ``keep_single``; an album
  before its single per ``album_choice_album_before_single``; a Various Artists original only
  under ``album_choice_va_original_later_album`` = ``keep_va_original``), never simply the copy
  decided last; two candidates the rules cannot order (the same year, a missing date) make each
  differing copy an item with ``needs_review`` true, ``candidates`` (both or all) and no
  proposal;
* a copy on an artist album or single is never proposed onto a compilation (or a Various
  Artists original): such an item is ``needs_review`` (``review_reason``
  ``artist_album_to_compilation``);
* an edition (the same album in two years) takes the earliest year under the default date rules
  (``album_choice_reissue_only_catalog_date`` = ``original_lp_year`` and
  ``album_choice_later_main_edition_date`` = ``original_album_date``), else it needs review;
* a spelling-only difference (``album_spelling``, ``album_artist_spelling``) resolves to the
  Library's majority spelling of the album (the album artist: the artist-name authority's
  canonical spelling, a Plex name when Plex decided it, else the Library's majority), never to a
  minority spelling: the deciding copy itself is listed when it carries the minority spelling,
  and a tie proposes no spelling;
* each item names ``decided_by_path`` (and ``decided_by.role``, ``authority``) for the reviewer.

0.7.94 part B, the audit's second fix (under 0.7.93 the audit's spellings followed the Library's raw
majority, The Go-Go's -> "Go-Go's", "Beauty and the Beat" -> "Beauty And The Beat", "Billy Vaughn"
-> "Billy Vaughn and His Orchestra" against rule (bn); some items were still proposed onto Various
Artists, "Relax" onto "Maximum Joy"). Under ``approved_contradictions_spelling`` = ``authority``
(default; ``library_majority`` is 0.7.93):

* an artist or album-artist spelling follows :class:`ArtistSpellingAuthority`: ruling bn's plain
  name first names the act (``album_artist_accompaniment_credit`` = ``plain_name``), then your own
  pick (a user override of the artist-name authority), the preferred spellings
  (``artist_name_preferred_spellings``, rule (af): ahead of Plex), the name in your alphabet, the
  authority's recorded canonical spelling (a Plex name when Plex decided it), else bn's plain
  name itself; the Library's majority is no artist authority;
* an album title follows the release's own title (:class:`ReleaseTitles`: the album of the
  applied MusicBrainz research candidates of the album's copies, named by the 0.7.91
  release-title rule ``album_title_source``), the Library's majority only breaking a tie among
  equally authoritative titles, so a case-only majority never outranks it;
* a spelling-only difference without an authority is not proposed (``spelling_without_authority``
  counts them); an item moving a copy to another album carries the authoritative title and album
  artist, and where no authority spells the album artist the copy keeps its own (spelled by its
  own authority or bn), never an ``album_artist_spelling`` ride-along;
* each item names the authority of its spellings (``spelling_basis``: field -> ``name_authority``,
  ``preferred_spelling``, ``plain_name``, ``release_title``, ``library_majority_tie_break``; under
  ``library_majority`` ``library_majority`` or ``name_authority``); the deciding copy listed for
  its own spelling has ``basis`` ``spelling_authority``.

Under ``approved_contradictions_va_authority`` = ``proven_original`` (default; ``dated_original``
is 0.7.93) a Various Artists copy is a ``va_original`` only with research's VA-original marker or
when it is dated no later than every dated copy of the recording on the act's own album or single
(another album than its own, or the act's single titled as the song) and at least one such copy
exists; any other is a ``compilation`` and never decides, so no item is proposed onto a Various
Artists album without a proven original. :func:`album_role` and :func:`_roles` default to
``proven_original``; ``_roles`` also reads the setting from an optional ``settings`` object.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import move_warnings
from beatneat.application.album_spelling import LibraryAlbumSpellings, related_acts
from beatneat.application.artist_alphabet import AuthorityKeys
from beatneat.application.artist_alphabet import preferred_spellings as alphabet_preferred
from beatneat.application.contradiction_evidence import (
    CandidateRef,
    FolderAlbums,
    PairIdentity,
    ReleaseFacts,
    ReleaseFactsReader,
    fingerprints,
    folder_of,
    pair_identity,
)
from beatneat.application.credit_spelling import LibraryArtistSpellings, plain_album_artist
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import configured_worker_processes, ordered_map
from beatneat.application.release_policy import (
    HITS_COMPILATION_LEAD_MARKER,
    VA_ORIGINAL_MARKER,
    VERIFIED_AS_IS_REASON,
    looks_like_compilation_title,
)
from beatneat.application.rule_conflicts import rule_conflict_document
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore
from beatneat.db.compressed_text import inventory_fingerprint_sql
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.artist_names import (
    NO_PREFERRED_SPELLINGS,
    ChosenSpelling,
    PreferredSpellings,
    artist_spelling_key,
    chosen_spelling,
    clean_spelling,
    repair_lookalikes,
)
from beatneat.domain.automatic_album_guards import single_release
from beatneat.domain.chromaprint import decompress_fingerprint, fingerprint_bit_error_rate
from beatneat.domain.curation_rules import preferred_spellings
from beatneat.domain.curation_rules_0792 import (
    is_hits_compilation_title,
    is_placeholder_album,
    is_placeholder_date,
    without_placeholder_album,
    without_placeholder_date,
)
from beatneat.domain.curation_rules_0796 import (
    date_precision,
    dates_agree,
    is_tape_rip_length,
    more_precise,
)
from beatneat.domain.duplicate_copies import compilation_series
from beatneat.domain.joint_credit_ids import joint_acts
from beatneat.domain.spelling_splits import is_billing_form

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

_MAXIMUM_PATHS: Final = 5000
# 0.8.37 (part SC, migration 0097): the partial index of the evidence that reopens an approved
# copy (ruling bi), named by the reopen flags' read.
REOPEN_EVIDENCE_INDEX: Final = "ix_candidate_evidence_reopen"
# The evidence is the outer loop (CROSS JOIN fixes SQLite's join order): a walk of the tiny
# index, each row's candidate and file found by key. Joined the other way round, as statistics
# without a row for the new index planned it, every proposed candidate was read instead.
REOPEN_FLAGS_SQL: Final = (
    "SELECT e.summary, i.path FROM candidate_evidence e "
    f"INDEXED BY {REOPEN_EVIDENCE_INDEX} "  # nosec B608 # a fixed index name
    "CROSS JOIN identification_candidates c CROSS JOIN inventory_records i "
    "WHERE c.id = e.candidate_id AND i.id = c.inventory_record_id "
    "AND e.kind = 'va_library_copy_reopen' AND c.status IN ('proposed', 'approved')"
)
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})
REASONS: Final = ("album", "edition", "album_artist", "album_artist_spelling", "album_spelling")
# 0.7.92: ``library.approved_placeholders.audit``'s reasons.
PLACEHOLDER_REASONS: Final = (
    "empty_album",
    "placeholder_album",
    "missing_album_artist",
    "placeholder_date",
)


@dataclass(frozen=True, slots=True)
class _Copy:
    inventory_id: int
    path: str
    title: str
    artist: str
    album: str | None
    album_artist: str | None
    date: str | None
    duration: float | None
    fingerprint: str | None
    recording_id: str | None
    decided_at: datetime
    kind: str  # "written" or "verified"
    # 0.7.93: the applied candidate's research summary (its markers: a Various Artists original,
    # a later hits compilation); None for a verified copy.
    summary: str | None = None
    # 0.7.95: the review decision's monotonic sequence, which orders two
    # decisions of one second (two approvals of one file can share a timestamp; the audit used
    # to take the earlier); 0 without a review decision.
    sequence: int = 0
    # 0.7.96 part A: the applied candidate's MusicBrainz release, identification run
    # and provider (None for a verified copy), and the release facts the audit read for it.
    release_id: str | None = None
    run_id: str | None = None
    provider: str | None = None
    facts: ReleaseFacts | None = None

    @property
    def order(self) -> tuple[datetime, int, int]:
        """The order of decisions: the time, then the monotonic sequence, then the file."""

        return (self.decided_at, self.sequence, self.inventory_id)


# 0.7.93: the role of a copy's album in the album-choice rules (see the module).
# 0.7.96 part A: bonus_edition, the act's album carrying the song only on a later
# edition (release facts).
ROLES: Final = ("artist_album", "single", "va_original", "compilation", "bonus_edition")
# Why a contradiction is listed for review instead of proposed.
REVIEW_REASONS: Final = (
    "conflicting_decisions",
    "artist_album_to_compilation",
    "edition_conflict",
    # 0.7.96 part A: the copy and its deciding copy do not match directly by an
    # aligned fingerprint (approved_contradictions_identity = aligned_pair).
    "recording_unconfirmed",
    # Ruling cy: the copy sits in a complete album rip (approved_copy_album_rips =
    # leave_intact).
    "album_rip",
    # Ruling cz: a copy 4-6 s longer without a fingerprint match, held
    # (approved_longer_copy_no_fingerprint = hold) or with another likely recording.
    "longer_copy_unconfirmed",
)
# 0.7.94 part B: the research providers whose applied candidates name a MusicBrainz
# release, their album being the release's own title (the 0.7.91 rule ``album_title_source``).
RELEASE_TITLE_PROVIDERS: Final = (
    "musicbrainz",
    "acoustid+musicbrainz",
    "musicbrainz-deep-research",
)
# Which authority gave a proposed spelling (an item's ``spelling_basis``, per field).
SPELLING_BASES: Final = (
    "name_authority",
    "preferred_spelling",
    "plain_name",
    "release_title",
    "library_majority_tie_break",
    "library_majority",
    # 0.7.96 part A (approved_contradictions_evidence = release_facts): the title
    # printed on the release group's original edition (ruling de), or the release group's title.
    "original_edition_title",
    "release_group_title",
)


def _folded(value: str | None) -> str:
    text_value = unicodedata.normalize("NFKD", (value or "").casefold())
    letters = "".join(
        character if character.isalnum() else " "
        for character in text_value
        if not unicodedata.combining(character)
    )
    words = letters.replace(" and ", " ").split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def _song_key(copy: _Copy) -> tuple[str, str]:
    title = copy.title.split("(")[0].split("[")[0]
    artist = copy.artist
    for separator in (" feat.", " feat ", " featuring ", " ft. ", " with ", " & ", " and "):
        index = artist.casefold().find(separator)
        if index > 0:
            artist = artist[:index]
            break
    return _folded(title), _folded(artist)


def _same_audio(left: _Copy, right: _Copy, *, prints: dict[int, Any]) -> bool:
    if left.recording_id and right.recording_id and left.recording_id == right.recording_id:
        return True
    first, second = prints.get(left.inventory_id), prints.get(right.inventory_id)
    if first is None or second is None or first.algorithm != second.algorithm:
        return False
    if (
        left.duration is not None
        and right.duration is not None
        and abs(left.duration - right.duration) > 10.0
    ):
        return False
    comparison = fingerprint_bit_error_rate(first.items, second.items)
    return comparison is not None and comparison.matches()


def _year(value: str | None) -> str | None:
    return value[:4] if value and value[:4].isdigit() else None


def _reasons(copy: _Copy, decision: _Copy) -> list[str]:
    reasons: list[str] = []
    copy_key = album_title_key(base_album_title(copy.album or ""))
    decision_key = album_title_key(base_album_title(decision.album or ""))
    if decision_key and copy_key != decision_key:
        reasons.append("album")
    elif decision.album and copy.album != decision.album:
        reasons.append("album_spelling")
    if decision_key and copy_key == decision_key:
        decided, own = _year(decision.date), _year(copy.date)
        if decided and own and decided != own:
            reasons.append("edition")
    own_artist = " ".join((copy.album_artist or "").split())
    decided_artist = " ".join((decision.album_artist or "").split())
    if decided_artist and own_artist != decided_artist:
        reasons.append(
            "album_artist_spelling"
            if related_acts(own_artist, decided_artist)
            and not (own_artist.casefold() in _VARIOUS) ^ (decided_artist.casefold() in _VARIOUS)
            and not _joint_credit_against_one_act(own_artist, decided_artist)
            else "album_artist"
        )
    return reasons


def _joint_credit_against_one_act(first: str, second: str) -> bool:
    """One album artist joins two or more acts and the other names one (0.8.37, limitation
    AUD-5): "Diana Ross & The Supremes and The Temptations" against "The Temptations" is another
    album artist (ruling cj: a joint album's album artist is the joint credit), not a spelling of
    it, although one name's words are all within the other's."""

    return bool(joint_acts(first)) != bool(joint_acts(second))


def _folder_key(path: str) -> str:
    """The folder of a path as :class:`FolderAlbums` keys it (normalized, case-folded)."""

    return folder_of(str(path).replace("\\", "/"))


def _various(album_artist: str | None) -> bool:
    return " ".join((album_artist or "").split()).casefold() in _VARIOUS


def _is_single_album(album: str, title: str) -> bool:
    if single_release(album=album):
        return True
    song = album_title_key(base_album_title(title.split("(")[0].split("[")[0]))
    return bool(song) and album_title_key(base_album_title(album)) == song


def _compilation_title(album: str, *, various: bool) -> bool:
    """A hits, budget or reissue compilation's title (the existing detectors): a recognized DJ /
    promo / chart series, a compilation title ("Greatest Hits", "Best Of", "Collection"), and for
    a Various Artists album also the hits titles ("Pure 80's", "Smash Hits", "Classic
    Rock")."""

    if compilation_series(album) is not None or looks_like_compilation_title(
        album, soundtrack_titles=False
    ):
        return True
    return various and is_hits_compilation_title(album)


def album_role(
    copy: _Copy,
    artist_years: Sequence[int] = (),
    *,
    va_authority: str = "proven_original",
    facts: ReleaseFacts | None = None,
) -> str:
    """The role of an approved copy's album (0.7.93): ``compilation``, ``va_original``,
    ``single``, ``artist_album`` or (0.7.96) ``bonus_edition`` (see the module). ``artist_years``
    are the known years of the recording's copies on an act's own album or single: a Various
    Artists album dated after one of them is a later compilation, never the song's original.

    ``va_authority`` (0.7.94 part B, ``approved_contradictions_va_authority``): under
    ``proven_original`` (the setting's default, also here) a dated Various Artists album without
    research's VA-original marker is an original only when ``artist_years`` holds at least one
    year (:func:`_roles` leaves out copies of the same album under the act's name);
    ``dated_original`` (0.7.93) also without any.

    0.7.96 part A: with release facts (``facts``, else the copy's own; the setting
    ``approved_contradictions_evidence`` = ``release_facts``) the role comes from MusicBrainz's
    release group, not the tags: a compilation tagged with the act (Maximum Joy, a twofer, a Rhino
    digital EP) is a compilation, a Various Artists soundtrack tagged with the act (Saturday Night
    Fever with Yvonne Elliman) a Various Artists release, an album titled as the song (Al Green's
    Let's Stay Together) an album, and a track a later edition added (McCartney II's bonus
    tracks, Aaliyah's "Try Again") a ``bonus_edition``, which counts only where nothing else does
    (ruling a)."""

    album = copy.album or ""
    summary = (copy.summary or "").casefold()
    various = _various(copy.album_artist)
    if HITS_COMPILATION_LEAD_MARKER.casefold() in summary:
        return "compilation"
    known = facts if facts is not None else copy.facts
    if known is not None:
        return _facts_role(copy, known, artist_years, va_authority)
    if _compilation_title(album, various=various):
        return "compilation"
    if various:
        if VA_ORIGINAL_MARKER.casefold() in summary:
            return "va_original"
        year = _year(copy.date)
        proven = bool(artist_years) or va_authority != "proven_original"
        if year is not None and proven and all(int(year) <= other for other in artist_years):
            return "va_original"
        return "compilation"
    if _is_single_album(album, copy.title):
        return "single"
    return "artist_album"


def _facts_role(
    copy: _Copy, facts: ReleaseFacts, artist_years: Sequence[int], va_authority: str
) -> str:
    """0.7.96: a copy's role from its release facts (:func:`album_role`)."""

    summary = (copy.summary or "").casefold()
    if facts.act_album_marked:
        return "artist_album"
    kind = facts.kind(copy.artist)
    if kind == "compilation":
        return "compilation"
    if kind in {"va_soundtrack", "va_album", "other_soundtrack"}:
        if VA_ORIGINAL_MARKER.casefold() in summary:
            return "va_original"
        year = facts.first_year
        if year is None:
            tag_year = _year(copy.date)
            year = None if tag_year is None else int(tag_year)
        proven = bool(artist_years) or va_authority != "proven_original"
        if year is not None and proven and all(year <= other for other in artist_years):
            return "va_original"
        return "compilation"
    if kind == "single":
        return "single"
    if facts.bonus_edition:
        return "bonus_edition"
    return "artist_album"


def order_year(copy: _Copy) -> int | None:
    """The year that orders a copy's album among the recording's albums (0.7.96): the release
    group's first plausible date with release facts (a bonus edition's: the year the recording
    joined it), else the copy's own date. A copy's own date may be the single's written on its
    album (Let's Stay Together) or an impossible one (Built for Speed 1974-01-01); the facts are
    MusicBrainz's."""

    facts = copy.facts
    if facts is not None:
        value = facts.recording_first_date if facts.bonus_edition else facts.first_date
        found = _year(value)
        if found is not None:
            return int(found)
    own = _year(copy.date)
    return None if own is None else int(own)


def _is_artist_copy(copy: _Copy) -> bool:
    """A copy on the act's own album or single (the Various Artists original test)."""

    if not copy.album:
        return False
    if copy.facts is not None:
        return copy.facts.act_album_marked or copy.facts.kind(copy.artist) in {
            "album",
            "ep",
            "single",
        }
    return not _various(copy.album_artist) and not _compilation_title(copy.album, various=False)


def _is_single_copy(copy: _Copy) -> bool:
    if copy.facts is not None:
        return copy.facts.kind(copy.artist) == "single"
    return _is_single_album(copy.album or "", copy.title)


def _roles(
    component: Sequence[_Copy],
    va_authority: str | None = None,
    *,
    settings: Any = None,
    keys: Mapping[int, str] | None = None,
) -> dict[int, str]:
    """Each copy's role (:func:`album_role`). ``va_authority`` (0.7.94 part B): the explicit
    value, else ``settings.approved_contradictions_va_authority`` when the settings object has
    it, else ``proven_original`` (the setting's default). ``keys`` (0.7.96): each copy's album
    key (the release group's when known), else the album title's."""

    authority = va_authority or str(
        getattr(settings, "approved_contradictions_va_authority", "proven_original")
    )

    def key_of(copy: _Copy) -> str:
        return (keys or {}).get(copy.inventory_id) or _album_key(copy)

    artist_copies = [
        (key_of(copy), year, _is_single_copy(copy))
        for copy in component
        if _is_artist_copy(copy) and (year := order_year(copy)) is not None
    ]
    roles: dict[int, str] = {}
    for copy in component:
        own = key_of(copy)
        # 0.7.94 part B: a copy of the same album under the act's name proves nothing about it
        # (the act's single titled as the song, like the soundtrack named for it, still does).
        years = [
            year
            for key, year, single in artist_copies
            if authority != "proven_original" or key != own or single
        ]
        roles[copy.inventory_id] = album_role(copy, years, va_authority=authority)
    return roles


def _album_key(copy: _Copy) -> str:
    return album_title_key(base_album_title(copy.album or ""))


def ruled_album(
    eligible: Sequence[_Copy],
    roles: dict[int, str],
    settings: UserSettings,
    *,
    keys: Mapping[int, str] | None = None,
) -> tuple[str | None, str]:
    """The album (its key) the album-choice rules support among ``eligible`` (copies that may
    decide: an album, no compilation), and why; ``(None, reason)`` when the rules cannot order
    them (the same year, a missing date, ``review``). ``keys`` (0.7.96): each copy's album key
    (the release group's when known); the years are :func:`order_year`'s. A ``bonus_edition``
    decides only where no album, single or Various Artists original does (rulings a and p; ruling
    db's ``reissue_album`` lets it count over a Various Artists original)."""

    def key_of(copy: _Copy) -> str:
        return (keys or {}).get(copy.inventory_id) or _album_key(copy)

    groups: dict[str, list[_Copy]] = {}
    for copy in eligible:
        groups.setdefault(key_of(copy), []).append(copy)
    if len(groups) == 1:
        return next(iter(groups)), "only_album"

    def first_year(key: str) -> int | None:
        years = [year for copy in groups[key] if (year := order_year(copy)) is not None]
        return min(years) if years else None

    def role_of(key: str) -> str:
        found = {roles.get(copy.inventory_id, "artist_album") for copy in groups[key]}
        for role in ("artist_album", "single", "va_original", "bonus_edition"):
            if role in found:
                return role
        return "artist_album"

    years: dict[str, int] = {}
    for key in groups:
        year = first_year(key)
        if year is None:
            return None, "undated_decision"
        years[key] = year

    def earliest(choices: Sequence[str]) -> str | None:
        ordered = sorted(choices, key=lambda key: years[key])
        if not ordered or (len(ordered) > 1 and years[ordered[0]] == years[ordered[1]]):
            return None
        return ordered[0]

    albums = [key for key in groups if role_of(key) == "artist_album"]
    singles = [key for key in groups if role_of(key) == "single"]
    originals = [key for key in groups if role_of(key) == "va_original"]
    bonus = [key for key in groups if role_of(key) == "bonus_edition"]
    review_bonus = getattr(settings, "album_choice_bonus_track_album", "not_counted") == "review"
    if bonus and getattr(settings, "album_choice_reissue_soundtrack_song", "soundtrack") == (
        "reissue_album"
    ):
        # Ruling db's alternative: the album that added the song on a reissue counts as the
        # act's album (dated by its own release facts).
        albums.extend(bonus)
        bonus = []
    winner: str | None
    why: str
    if albums:
        winner = earliest(albums)
        if winner is None:
            return None, "same_year_albums"
        why = "first_artist_album"
        album_year = years[winner]
        other_singles = [key for key in singles if years[key] != album_year]
        single = earliest(other_singles) if other_singles else None
        if other_singles and single is None:
            return None, "same_year_singles"
        if single is not None:
            single_year = years[single]
            if single_year < album_year:
                # A single later collected on the act's album takes the album (later_album),
                # unless the album came much later and keep_single, or original_single.
                if settings.album_choice_single_later_album == "original_single" or (
                    album_year - single_year > settings.album_choice_much_later_album_years
                    and settings.album_choice_single_much_later_album == "keep_single"
                ):
                    winner, why = single, "single_before_much_later_album"
            elif settings.album_choice_album_before_single == "single":
                winner, why = single, "single_after_album"
            elif settings.album_choice_album_before_single == "review":
                return None, "album_before_single_review"
    elif singles:
        winner = earliest(singles)
        if winner is None:
            return None, "same_year_singles"
        why = "first_single"
    elif originals:
        if bonus and review_bonus:
            return None, "bonus_edition_review"
        winner = earliest(originals)
        if winner is None:
            return None, "same_year_originals"
        return winner, "va_original"
    else:
        if review_bonus:
            return None, "bonus_edition_review"
        winner = earliest(bonus)
        if winner is None:
            return None, "same_year_editions"
        return winner, "edition_only"
    if originals and settings.album_choice_va_original_later_album == "keep_va_original":
        original = earliest(originals)
        if original is not None and years[original] < years[winner]:
            return original, "va_original_kept"
    return winner, why


def _album_date(
    copies: Sequence[_Copy], decision: _Copy, settings: UserSettings
) -> tuple[_Copy, bool]:
    """The copy of the album whose date the others take (the earliest year under the default
    date rules; the decision when the years agree) and whether the rules decide it.

    0.7.96 part A: with release facts the album's first plausible date decides
    which copies' dates count (a copy dated by a promotional, placeholder or outlier entry, or
    with the single's date, does not: Van Halen's 1984 is not 1983); among the copies of that
    year the most precise date wins (ruling at: a precise date is never cut to a bare year); with
    no copy of that year the facts' own date is the album's. Without facts, the most precise of
    the copies of the chosen year."""

    facts = next((copy.facts for copy in copies if copy.facts is not None), None)
    reference = None if facts is None else facts.first_date
    reference_year = _year(reference)
    if reference_year is not None:
        dated = [copy for copy in copies if _year(copy.date) == reference_year]
        if dated:
            return _most_precise(dated, decision), True
        return replace(decision, date=reference), True
    years = sorted({year for copy in copies if (year := _year(copy.date)) is not None})
    if len(years) <= 1:
        if decision.date or not any(copy.date for copy in copies):
            dated = [copy for copy in copies if copy.date and dates_agree(copy.date, decision.date)]
            return (_most_precise(dated, decision) if dated else decision), True
        dated_copy = max(
            (copy for copy in copies if copy.date),
            key=lambda copy: copy.order,
        )
        return dated_copy, True
    if (
        settings.album_choice_reissue_only_catalog_date != "original_lp_year"
        or settings.album_choice_later_main_edition_date != "original_album_date"
    ):
        return decision, False
    if _year(decision.date) == years[0]:
        dated = [copy for copy in copies if copy.date and dates_agree(copy.date, decision.date)]
        return (_most_precise(dated, decision) if dated else decision), True
    return max(
        (copy for copy in copies if _year(copy.date) == years[0]),
        key=lambda copy: (len(copy.date or ""), *copy.order),
    ), True


def _most_precise(copies: Sequence[_Copy], decision: _Copy) -> _Copy:
    """The copy with the most precise date among ``copies`` that agree with each other (the
    decision on a tie of precision, then the copy decided last)."""

    best = max(
        copies,
        key=lambda copy: (date_precision(copy.date), copy is decision, *copy.order),
    )
    if all(dates_agree(copy.date, best.date) for copy in copies if copy.date):
        return best
    return decision if decision in copies else best


def _majority(counts: dict[str, int]) -> str | None:
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    if not ranked or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def _authority_entries(session_factory: Any) -> tuple[Any, ...]:
    try:
        return ArtistNameAuthorityStore(session_factory).entries()
    except Exception:  # an older database or a read failure: no recorded authority
        return ()


@dataclass(slots=True)
class ReleaseTitles:
    """The album titles of the applied MusicBrainz research candidates (0.7.94 part B): each is
    a release's own title as research named it (the 0.7.91 release-title rule,
    ``album_title_source``), the authority of an album title's spelling. A rewrite recorded as a
    reviewer's values (``manual-values``) and other non-MusicBrainz candidates never count."""

    rows: tuple[tuple[str, str, int], ...] = ()  # (title, act, candidates)
    _indices: dict[str, dict[str, list[tuple[str, str]]]] = field(default_factory=dict)

    @classmethod
    def read(cls, session_factory: Any) -> ReleaseTitles:
        statement = text(
            "SELECT c.album, COALESCE(NULLIF(c.album_artist, ''), c.artist), COUNT(*) "
            "FROM identification_candidates c "
            "WHERE c.status = 'applied' AND c.album IS NOT NULL "
            "AND c.provider IN (:first, :second, :third) GROUP BY 1, 2"
        )
        first, second, third = RELEASE_TITLE_PROVIDERS
        try:
            with session_factory() as session:
                found = session.execute(
                    statement, {"first": first, "second": second, "third": third}
                ).all()
        except SQLAlchemyError:
            found = []
        rows: list[tuple[str, str, int]] = []
        for album, act, count in found:
            # 0.7.96 (ruling de): look-alike characters normalized (a U+2236 ratio sign is a colon).
            title = repair_lookalikes(
                clean_spelling(without_placeholder_album(None if album is None else str(album)))
            )
            if title:
                rows.append((title, clean_spelling(str(act or "")), int(count)))
        return cls(rows=tuple(rows))

    def _index(self, fold: Callable[[str], str]) -> dict[str, list[tuple[str, str]]]:
        name = getattr(fold, "__qualname__", repr(fold))
        index = self._indices.get(name)
        if index is None:
            index = {}
            for title, act, _count in self.rows:
                key = fold(title)
                if key:
                    index.setdefault(key, []).append((title, act))
            self._indices[name] = index
        return index

    def credits(self, albums: Iterable[str | None], album_artist: str | None) -> set[str]:
        """0.7.95 (ruling cg): the release credits (the applied MusicBrainz candidates' album
        artist, else artist) of the album named ``albums`` whose act is ``album_artist`` in any
        spelling of it."""

        if not clean_spelling(album_artist):
            return set()
        index = self._index(album_title_key)
        keys = {album_title_key(album) for album in albums if album} - {""}
        return {
            act
            for key in keys
            for _title, act in index.get(key, ())
            if act and related_acts(act, album_artist)
        }

    def titles(
        self,
        albums: Iterable[str | None],
        album_artist: str | None,
        *,
        fold: Callable[[str], str] = album_title_key,
    ) -> set[str]:
        """The release titles of the album named ``albums`` (``fold`` keys: the exact title's
        album key by default) whose act is ``album_artist`` in any spelling of it."""

        if not clean_spelling(album_artist):
            return set()
        index = self._index(fold)
        keys = {fold(album) for album in albums if album} - {""}
        return {
            title
            for key in keys
            for title, act in index.get(key, ())
            if act and related_acts(act, album_artist)
        }


def authoritative_title(
    titles: Iterable[str],
    library: LibraryAlbumSpellings,
    album_artist: str | None,
    *,
    majority: bool = True,
) -> tuple[str | None, str]:
    """The album title among equally authoritative ``titles`` (0.7.94 part B): the only one
    (``release_title``), else the one most Library copies of the album use
    (``library_majority_tie_break``), else none (``release_title_tie``). ``majority`` False
    (0.7.96, release facts on): two release titles without the release group's to decide leave
    no authority (``release_title_tie``): a spelling is never proposed from the Library's raw
    majority (many raw-majority spelling proposals went against the release group)."""

    distinct = sorted(set(titles))
    if len(distinct) == 1:
        return distinct[0], "release_title"
    if not majority:
        return None, "release_title_tie"
    counts: dict[str, int] = {}
    for title in distinct:
        peers = library.by_key.get(album_title_key(title), Counter())
        counts[title] = sum(
            count
            for (spelled, artist), count in peers.items()
            if spelled == title and (not album_artist or related_acts(artist, album_artist))
        )
    best = _majority({title: count for title, count in counts.items() if count > 0})
    if best is None:
        return None, "release_title_tie"
    return best, "library_majority_tie_break"


@dataclass(frozen=True, slots=True)
class ArtistSpellingAuthority:
    """How an artist or album artist is spelled (0.7.94 part B, the authority order of
    ``approved_contradictions_spelling`` = ``authority``).

    Ruling bn's plain name names the act of an album artist first (the orchestra or
    accompaniment credit dropped, ``album_artist_accompaniment_credit`` = ``plain_name``); that
    act is then spelled by the order every place shares (``domain/artist_names.chosen_spelling``:
    your own pick, the preferred spelling, the name in your alphabet), the authority's recorded
    canonical spelling (a Plex name when Plex decided it), else bn's plain name itself. The
    Library's majority is no authority: without one :meth:`spelling` gives ``(None, None)``.

    0.9.10: your own pick comes first again; from 0.7.95 to 0.9.9 the preferred spelling did.
    ``conflicts`` records ruling af winning over bn's plain name."""

    overrides: Mapping[str, str] = field(default_factory=dict)
    recorded: Mapping[str, str] = field(default_factory=dict)
    preferred: PreferredSpellings = NO_PREFERRED_SPELLINGS
    known: LibraryArtistSpellings | None = None
    plain_name: bool = True

    @classmethod
    def read(cls, session_factory: Any, settings: UserSettings) -> ArtistSpellingAuthority:
        overrides: dict[str, str] = {}
        recorded: dict[str, str] = {}
        plex_keys: set[str] = set()
        for entry in _authority_entries(session_factory):
            target = overrides if entry.source == "user_override" else recorded
            target[entry.spelling_key] = entry.canonical_name
            if entry.source == "plex":
                plex_keys.add(entry.spelling_key)
        plain_name = settings.album_artist_accompaniment_credit == "plain_name"
        known: LibraryArtistSpellings | None = None
        if plain_name:
            try:
                known = LibraryArtistSpellings.read(session_factory)
            except (SQLAlchemyError, OSError, ValueError):
                known = None
        return cls(
            overrides=overrides,
            recorded=recorded,
            # 0.9.8: and below the band's list the names in your alphabet, so neither audit
            # proposes an artist's old spelling back after a conversion.
            preferred=alphabet_preferred(
                session_factory,
                settings,
                PreferredSpellings.of(
                    preferred_spellings(settings.artist_name_preferred_spellings)
                ),
                authority=lambda: AuthorityKeys(frozenset(overrides), frozenset(plex_keys)),
            ),
            known=known,
            plain_name=plain_name,
        )

    def plain_name_conflict(self, value: str | None) -> dict[str, Any] | None:
        """0.7.95: ruling af's preferred spelling and bn's plain name disagree on
        this album artist (the plain name is the Plex spelling the preferred spelling replaces:
        "98 Degrees" against "98°"); the record of af winning, else None."""

        clean = clean_spelling(value)
        if not clean or not self.plain_name or _various(clean):
            return None
        stripped = clean_spelling(plain_album_artist(clean, spellings=self.known))
        if not stripped or stripped == clean:
            return None
        chosen = self._chosen(stripped)
        if chosen is None or chosen.step == "own_pick" or chosen.name == stripped:
            return None
        return rule_conflict_document(
            rules=("(af)", "(bn)"),
            winner="(af)",
            summary=(
                f'the plain name "{stripped}" for "{clean}" (Orchestra in the album artist) is '
                f'spelled by the preferred spelling "{chosen.name}" (Band\'s preferred spellings '
                "wins over the plain Plex name)"
            ),
        )

    def _chosen(self, name: str) -> ChosenSpelling | None:
        return chosen_spelling(
            (artist_spelling_key(name),), picks=self.overrides.get, preferred=self.preferred
        )

    def spelling(
        self, value: str | None, *, album_artist: bool = True
    ) -> tuple[str | None, str | None]:
        """``(spelling, basis)``: basis ``name_authority``, ``preferred_spelling`` or
        ``plain_name``; ``(None, None)`` without an authority. Ruling bn applies to an album
        artist only."""

        clean = clean_spelling(value)
        if not clean:
            return None, None
        name, plain = clean, False
        if album_artist and self.plain_name and not _various(clean):
            stripped = clean_spelling(plain_album_artist(clean, spellings=self.known))
            if stripped and stripped != clean:
                name, plain = stripped, True
        chosen = self._chosen(name)
        if chosen is not None:
            own = chosen.step == "own_pick"
            return chosen.name, "name_authority" if own else "preferred_spelling"
        recorded = self.recorded.get(artist_spelling_key(name))
        if recorded:
            return recorded, "name_authority"
        if plain:
            return name, "plain_name"
        return None, None


@dataclass(slots=True)
class _Spellings:
    """The Library's album spellings and the artist-name authority, read once per audit; 0.7.94
    part B adds the release titles and the artist authority order."""

    library: LibraryAlbumSpellings
    authority: dict[str, str]
    releases: ReleaseTitles = field(default_factory=ReleaseTitles)
    names: ArtistSpellingAuthority = field(default_factory=ArtistSpellingAuthority)

    def release_title(
        self, albums: Iterable[str | None], album_artist: str | None, *, majority: bool = True
    ) -> tuple[str | None, str | None]:
        """The authoritative title of the album its copies name ``albums`` (0.7.94 part B);
        ``majority`` False (0.7.96): no Library-majority tie-break."""

        titles = self.releases.titles(albums, album_artist)
        if not titles:
            return None, None
        title, basis = authoritative_title(titles, self.library, album_artist, majority=majority)
        return (title, basis) if title is not None else (None, None)

    def album_spelling(self, album: str, album_artist: str | None) -> tuple[str | None, str | None]:
        """The Library's majority album title and album artist of this album (None for no clear
        majority)."""

        peers = self.library.peers(album, album_artist, excluding=(None, None))
        key = album_title_key(album)
        titles: dict[str, int] = {}
        artists: dict[str, int] = {}
        for (title, peer_artist), count in peers.items():
            if album_title_key(title) == key:
                titles[title] = titles.get(title, 0) + count
            if peer_artist and album_artist and related_acts(peer_artist, album_artist):
                artists[peer_artist] = artists.get(peer_artist, 0) + count
        return _majority(titles), _majority(artists)

    def canonical_artist(self, album_artist: str | None) -> str | None:
        if not album_artist:
            return None
        return self.authority.get(artist_spelling_key(album_artist))


class ApprovedContradictionOperations:
    """``library.approved_contradictions.*`` (0.7.91, ruling ay)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self.last_release_billing_kept: set[str] = set()
        self.last_linked_recording_ids: list[dict[str, Any]] = []
        # 0.7.96: what the last scan kept from the items (different recordings, regional twins,
        # album rips, tape rips, release facts read).
        self.last_counts: Counter[str] = Counter()

    # -- the audit ---------------------------------------------------------------------------

    def _copies(self) -> list[_Copy]:
        written = text(
            "SELECT i.id, i.path, i.title, i.artist, i.album, i.album_artist, i.date, "
            f"i.duration_seconds, {inventory_fingerprint_sql('i')}, c.provider_recording_id, "  # nosec B608 # fixed column expression
            "MAX(COALESCE(d.decided_at, c.retrieved_at)), c.query_summary, "
            "MAX(COALESCE(d.sequence, 0)), c.provider_release_id, c.identification_run_id, "
            "c.provider "
            "FROM identification_candidates c "
            "JOIN inventory_records i ON i.id = c.inventory_record_id "
            "LEFT JOIN review_decisions d ON d.candidate_id = c.id "
            "WHERE c.status = 'applied' AND i.status NOT IN ('unavailable', 'missing', 'error') "
            "AND i.title IS NOT NULL AND i.artist IS NOT NULL "
            "GROUP BY c.id"
        )
        verified = text(
            "SELECT i.id, i.path, i.title, i.artist, i.album, i.album_artist, i.date, "
            f"i.duration_seconds, {inventory_fingerprint_sql('i')}, NULL, MAX(d.decided_at), "  # nosec B608 # fixed column expression
            "NULL, "
            "MAX(d.sequence), NULL, NULL, NULL "
            "FROM review_decisions d JOIN inventory_records i ON i.id = d.inventory_record_id "
            "WHERE d.decision = 'kept_unresolved' AND substr(d.reason, 1, :length) = :reason "
            "AND i.status NOT IN ('unavailable', 'missing', 'error') "
            "AND i.title IS NOT NULL AND i.artist IS NOT NULL "
            "GROUP BY i.id"
        )
        found: dict[int, _Copy] = {}
        with self._service.session_factory() as session:
            rows = [(row, "written") for row in session.execute(written).all()] + [
                (row, "verified")
                for row in session.execute(
                    verified,
                    {"length": len(VERIFIED_AS_IS_REASON), "reason": VERIFIED_AS_IS_REASON},
                ).all()
            ]
        for row, kind in rows:
            decided = row[10]
            if isinstance(decided, str):
                try:
                    decided = datetime.fromisoformat(decided)
                except ValueError:
                    decided = None
            if not isinstance(decided, datetime):
                decided = datetime(1970, 1, 1, tzinfo=UTC)
            if decided.tzinfo is None:
                decided = decided.replace(tzinfo=UTC)
            copy = _Copy(
                inventory_id=int(row[0]),
                path=str(row[1]),
                title=str(row[2]),
                artist=str(row[3]),
                # 0.7.92: a placeholder album ("[Standalone
                # Recordings]", empty) or date (1970-01-01) is a missing value: never a decision
                # and never a contradiction (``library.approved_placeholders.audit`` lists them).
                album=without_placeholder_album(None if row[4] is None else str(row[4])),
                album_artist=None if row[5] is None else str(row[5]),
                date=without_placeholder_date(None if row[6] is None else str(row[6])),
                duration=None if row[7] is None else float(row[7]),
                fingerprint=None if row[8] is None else str(row[8]),
                recording_id=None if row[9] is None else str(row[9]),
                decided_at=decided,
                kind=kind,
                summary=None if row[11] is None else str(row[11]),
                sequence=int(row[12] or 0) if len(row) > 12 else 0,
                release_id=None if len(row) <= 13 or row[13] is None else str(row[13]),
                run_id=None if len(row) <= 14 or row[14] is None else str(row[14]),
                provider=None if len(row) <= 15 or row[15] is None else str(row[15]),
            )
            existing = found.get(copy.inventory_id)
            if existing is None or copy.order > existing.order:
                found[copy.inventory_id] = copy
        return list(found.values())

    def _reopen_flags(self) -> dict[str, str]:
        """Approved copies research flagged for reopening (ruling bi): path -> the flagging
        file.

        0.8.37 (part SC, migration 0097): through the partial index of that one evidence kind,
        named (:data:`REOPEN_FLAGS_SQL`; about a minute on production's copy before: every
        proposed candidate's evidence was walked for it)."""

        statement = text(REOPEN_FLAGS_SQL)
        with self._service.session_factory() as session:
            rows = session.execute(statement).all()
        flags: dict[str, str] = {}
        for summary, flagging in rows:
            value = str(summary or "")
            if value.startswith("Reopen: "):
                flags.setdefault(value.removeprefix("Reopen: ").strip(), str(flagging))
        return flags

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        limit: int = 500,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.approved_contradictions.audit`` (read-only, see the module)."""

        if not 1 <= limit <= _MAXIMUM_PATHS or offset < 0:
            raise ValueError(f"limit is 1-{_MAXIMUM_PATHS} and offset is 0 or more.")
        settings = self._service._settings()
        items, unresolved = self._scan(is_cancelled=is_cancelled, progress=progress)
        counts_kept = dict(self.last_counts)
        wanted = None if paths is None else {str(Path(item)).casefold() for item in paths}
        if wanted is not None:
            items = [item for item in items if item["path"].casefold() in wanted]
        counts: dict[str, int] = {reason: 0 for reason in (*REASONS, "reopen")}
        review_counts: dict[str, int] = dict.fromkeys(REVIEW_REASONS, 0)
        for item in items:
            for reason in item["reasons"]:
                counts[reason] = counts.get(reason, 0) + 1
            if item.get("needs_review"):
                why = str(item.get("review_reason") or "conflicting_decisions")
                review_counts[why] = review_counts.get(why, 0) + 1
        page = items[offset : offset + limit]
        # 0.7.97 part A: files whose written approval
        # another approval of the file superseded within approval_conflict_seconds.
        from beatneat.application.approval_conflicts import superseded_approvals

        superseded = superseded_approvals(
            self._service.session_factory,
            seconds=int(getattr(settings, "approval_conflict_seconds", 5)),
        )
        return {
            "items": page,
            "count": len(items),
            "superseded_approvals": superseded,
            "superseded_approval_count": len(superseded),
            "counts": counts,
            # 0.7.93: items the album-choice rules cannot decide (listed, never proposed).
            "needs_review_count": sum(review_counts.values()),
            "needs_review_counts": review_counts,
            "proposed_count": sum(bool(item["proposed"]) for item in items),
            # 0.7.94 part B: copies whose spelling-only difference no authority decides (not
            # listed, never proposed; the whole Library, not only the named paths).
            "spelling_without_authority": unresolved,
            # 0.7.95 (ruling cg): copies whose shorter billing of the act (the
            # release's own) is kept rather than respelled to the act's longer name.
            "release_billing_kept": len(getattr(self, "last_release_billing_kept", ())),
            "release_billing": settings.artist_name_release_billing,
            "spelling_authority": settings.approved_contradictions_spelling,
            "va_authority": settings.approved_contradictions_va_authority,
            # 0.7.96 part A: what the release facts, the direct pair identity and
            # the rulings cy, cz and dd kept from the items (the whole Library).
            "evidence": settings.approved_contradictions_evidence,
            "identity": settings.approved_contradictions_identity,
            "album_rips_setting": settings.approved_copy_album_rips,
            "regional_twins_setting": settings.approved_regional_twins,
            "different_recordings": counts_kept.get("different_recordings", 0),
            # 0.7.97 part A: one recording, two MusicBrainz ids (report).
            "linked_recording_ids": list(getattr(self, "last_linked_recording_ids", []))[:200],
            "recording_unconfirmed": counts_kept.get("recording_unconfirmed", 0),
            "regional_twins_kept": counts_kept.get("regional_twins_kept", 0),
            "album_rips": counts_kept.get("album_rips", 0),
            "tape_rips": counts_kept.get("tape_rips", 0),
            "release_facts": {
                "copies": counts_kept.get("release_facts_copy", 0),
                "albums": counts_kept.get("release_facts_album", 0),
            },
            "truncated": offset + limit < len(items),
            "setting": settings.approved_copy_contradictions,
            "next_step": (
                {
                    "operation": "library.approved_contradictions.rewrite.preview",
                    "arguments": {"paths": [item["path"] for item in page if item["proposed"]]},
                }
                if any(item["proposed"] for item in page)
                else None
            ),
            "media_changed": False,
        }

    def _contradictions(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> list[dict[str, Any]]:
        return self._scan(is_cancelled=is_cancelled, progress=progress)[0]

    def _scan(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """The items and the number of copies whose spelling-only difference no authority
        decides (0.7.94 part B). 0.7.96 part A: the copies' release facts
        (``approved_contradictions_evidence``), the direct pair identity
        (``approved_contradictions_identity``) and the album rips (``approved_copy_album_rips``);
        :attr:`last_counts` holds the counts of what they kept from the items."""

        # 0.8.36 (part RC): the reopen flags' read (a minute on production: every proposed
        # candidate's evidence is walked for one kind) runs beside the copies' read, on its own
        # connection.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="reopen-flags") as side:
            reopen = side.submit(self._reopen_flags)
            copies = self._copies()
            flagged_later = reopen.result()
        by_song: dict[tuple[str, str], list[_Copy]] = {}
        for copy in copies:
            key = _song_key(copy)
            if key[0] and key[1]:
                by_song.setdefault(key, []).append(copy)
        groups = [group for group in by_song.values() if len(group) >= 2]
        items: list[dict[str, Any]] = []
        flagged = flagged_later
        settings = self._service._settings()
        spellings = self._spellings(settings) if groups else None
        unresolved: set[str] = set()
        # 0.7.95 (ruling cg): copies whose shorter billing of the act stays.
        billing_kept: set[str] = set()
        self.last_release_billing_kept = billing_kept
        counters: Counter[str] = Counter()
        self.last_counts = counters
        # 0.7.97 part A: one recording under two
        # MusicBrainz recording ids (its copies' prints match: "Hey Kids", bcaa2e57 on the UK CD1
        # and Get Born, b1a65b7a on the European CD); reported only.
        linked: list[dict[str, Any]] = []
        self.last_linked_recording_ids = linked
        if groups and settings.approved_contradictions_evidence == "release_facts":
            groups = self._with_facts(groups, counters)
        aligned = settings.approved_contradictions_identity == "aligned_pair"
        prints: dict[int, Any] = {}
        if groups and aligned:
            prints = fingerprints(
                self._service.session_factory,
                {copy.inventory_id: copy.fingerprint for group in groups for copy in group},
            )
        alignment = float(getattr(settings, "fingerprint_alignment_max_seconds", 60))
        # 0.7.97 part A: undecided pairs compared in 15-second windows.
        windowed = getattr(settings, "fingerprint_window_compare", "off") == "on"
        compared: dict[tuple[int, int], PairIdentity] = {}
        # 0.8.36 (part RC): every pair of every group compared in worker processes, both ways (a
        # comparison is not symmetric); a pair keeps the way it is first asked for, as before.
        ahead = (
            _pair_identities_in_workers(groups, prints, alignment=alignment, window=windowed)
            if groups and aligned
            else {}
        )

        def identity(left: _Copy, right: _Copy) -> PairIdentity:
            pair = (
                min(left.inventory_id, right.inventory_id),
                max(left.inventory_id, right.inventory_id),
            )
            found = compared.get(pair)
            if found is None:
                found = ahead.pop((left.inventory_id, right.inventory_id), None)
                if found is None:
                    found = pair_identity(
                        prints.get(left.inventory_id),
                        prints.get(right.inventory_id),
                        left_seconds=left.duration,
                        right_seconds=right.duration,
                        alignment_seconds=alignment,
                        window=windowed,
                    )
                compared[pair] = found
            return found

        tape_writeable = settings.approved_longer_copy_no_fingerprint == "writeable"
        for index, group in enumerate(groups, start=1):
            if is_cancelled is not None and is_cancelled():
                break
            if progress is not None and index % 200 == 0:
                progress(index, len(groups), "approved copies compared")
            if spellings is None:
                continue
            if aligned:
                for recording in _recordings(group, identity, tape_writeable=tape_writeable):
                    if len(recording.copies) < 2:
                        continue
                    strong = [
                        copy
                        for copy in recording.copies
                        if copy.inventory_id not in recording.weak and copy.recording_id
                    ]
                    ids = sorted({str(copy.recording_id) for copy in strong})
                    if len(ids) > 1 and len(linked) < 200:
                        linked.append(
                            {
                                "recording_ids": ids,
                                "paths": [copy.path for copy in strong][:12],
                                "basis": "fingerprints",
                            }
                        )
                    items.extend(
                        _component_items(
                            recording.copies,
                            settings,
                            spellings,
                            flagged,
                            unresolved=unresolved,
                            billing_kept=billing_kept,
                            identity=identity,
                            recording=recording,
                            counters=counters,
                        )
                    )
                counters["different_recordings"] += sum(
                    1
                    for position, left in enumerate(group)
                    for right in group[position + 1 :]
                    if identity(left, right).kind == "different"
                )
                continue
            legacy = {
                copy.inventory_id: decompressed
                for copy in group
                if copy.fingerprint
                and (decompressed := decompress_fingerprint(copy.fingerprint)) is not None
            }
            for component in _components(group, partial(_same_audio, prints=legacy)):
                if len(component) < 2:
                    continue
                items.extend(
                    _component_items(
                        component,
                        settings,
                        spellings,
                        flagged,
                        unresolved=unresolved,
                        billing_kept=billing_kept,
                        counters=counters,
                    )
                )
        listed = {item["path"] for item in items}
        by_path = {copy.path: copy for copy in copies}
        # 0.7.93: one item per path (a copy of two components keeps its first).
        unique: dict[str, dict[str, Any]] = {}
        for item in items:
            unique.setdefault(item["path"], item)
        items = self._with_album_rips(list(unique.values()), by_path, settings, counters)
        for path, flagging in sorted(flagged.items()):
            if path in listed or path not in by_path:
                continue
            copy = by_path[path]
            items.append(
                {
                    "path": copy.path,
                    "kind": copy.kind,
                    "reasons": ["reopen"],
                    "current": _values(copy),
                    "proposed": None,
                    "decided_by": None,
                    "decided_by_path": None,
                    "needs_review": False,
                    "basis": None,
                    "spelling_basis": {},
                    "reopen_flagged_by": flagging,
                    "note": (
                        "Research flagged this approved copy on a Various Artists "
                        "compilation for reopening. It proves no original release. Run "
                        "Deep Research for the copy again and decide in Review."
                    ),
                }
            )
        items.sort(key=lambda item: item["path"].casefold())
        return items, len(unresolved - set(unique))

    def _with_facts(self, groups: list[list[_Copy]], counters: Counter[str]) -> list[list[_Copy]]:
        """0.7.96: the copies of ``groups`` with their release facts: their own applied
        MusicBrainz release's, else another applied candidate's of the same album by the same
        act (``approved_contradictions_evidence`` = ``release_facts``)."""

        reader = ReleaseFactsReader(self._service.session_factory)
        refs = {
            copy.inventory_id: CandidateRef(
                release_id=copy.release_id,
                recording_id=copy.recording_id,
                run_id=copy.run_id,
                summary=copy.summary,
            )
            for group in groups
            for copy in group
            if copy.release_id and copy.recording_id
        }
        titles = {copy.inventory_id: copy.title for group in groups for copy in group}
        own = reader.copy_facts(refs, titles) if refs else {}
        wanted = {
            (_album_key(copy), clean_spelling(copy.album_artist or copy.artist))
            for group in groups
            for copy in group
            if copy.inventory_id not in own and copy.album
        }
        album = reader.album_facts(wanted) if wanted else {}
        updated: list[list[_Copy]] = []
        for group in groups:
            members: list[_Copy] = []
            for copy in group:
                facts = own.get(copy.inventory_id)
                if facts is None and copy.album:
                    facts = album.get(
                        (_album_key(copy), clean_spelling(copy.album_artist or copy.artist))
                    )
                if facts is not None:
                    counters["release_facts_" + facts.source] += 1
                    copy = replace(copy, facts=facts)
                members.append(copy)
            updated.append(members)
        return updated

    def _with_album_rips(
        self,
        items: list[dict[str, Any]],
        by_path: Mapping[str, _Copy],
        settings: UserSettings,
        counters: Counter[str],
    ) -> list[dict[str, Any]]:
        """Ruling cy: a listed copy inside a complete album rip is marked ``album_rip``; under
        ``approved_copy_album_rips`` = ``leave_intact`` its proposal is withdrawn and it is listed
        for review only."""

        if not items:
            return items
        folders = FolderAlbums.read(
            self._service.session_factory,
            {_folder_key(item["path"]) for item in items},
        )
        leave = settings.approved_copy_album_rips == "leave_intact"
        result: list[dict[str, Any]] = []
        for item in items:
            copy = by_path.get(item["path"])
            if copy is None or not folders.is_rip(copy.path, copy.album, copy.album_artist):
                result.append(item)
                continue
            counters["album_rips"] += 1
            marked = {**item, "album_rip": True}
            if leave and marked.get("proposed"):
                decided = marked.get("decided_by")
                marked.update(
                    {
                        "proposed": None,
                        "needs_review": True,
                        "review_reason": "album_rip",
                        "candidates": [decided] if decided else [],
                        "spelling_basis": {},
                        "note": _REVIEW_NOTES["album_rip"],
                    }
                )
            result.append(marked)
        return result

    def _spellings(self, settings: UserSettings) -> _Spellings:
        """The Library's album spellings and the artist-name authority (0.7.93), read once;
        under ``approved_contradictions_spelling`` = ``authority`` (0.7.94 part B) also the
        release titles and the artist authority order."""

        factory = self._service.session_factory
        library = LibraryAlbumSpellings.read(factory)
        entries = _authority_entries(factory)
        spellings = _Spellings(
            library=library,
            authority={entry.spelling_key: entry.canonical_name for entry in entries},
        )
        if settings.approved_contradictions_spelling == "authority":
            spellings.releases = ReleaseTitles.read(factory)
            spellings.names = ArtistSpellingAuthority.read(factory, settings)
        return spellings

    # -- placeholder values (0.7.92) ------------------------------------------------------------

    def placeholder_audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        limit: int = 500,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.approved_placeholders.audit`` (0.7.92;
        read-only): approved copies (an applied proposal BeatNeat wrote, or tags a reviewer
        kept as Verified correct as is) that carry a placeholder: an empty album or a placeholder
        album ("[Standalone Recordings]", "[non-album tracks]"; ``empty_album``,
        ``placeholder_album``), the placeholder date 1970-01-01 (``placeholder_date``), or no
        album artist beside such an album (``missing_album_artist``). Matching, the library
        fingerprint check and the contradictions audit treat these values as missing; the list
        names the copies to research again (``library.deep_research``) and decide in Review."""

        if not 1 <= limit <= _MAXIMUM_PATHS or offset < 0:
            raise ValueError(f"limit is 1-{_MAXIMUM_PATHS} and offset is 0 or more.")
        written = text(
            "SELECT i.id, i.path, i.title, i.artist, i.album, i.album_artist, i.date "
            "FROM identification_candidates c "
            "JOIN inventory_records i ON i.id = c.inventory_record_id "
            "WHERE c.status = 'applied' AND i.status NOT IN ('unavailable', 'missing', 'error') "
            "GROUP BY i.id"
        )
        verified = text(
            "SELECT i.id, i.path, i.title, i.artist, i.album, i.album_artist, i.date "
            "FROM review_decisions d JOIN inventory_records i ON i.id = d.inventory_record_id "
            "WHERE d.decision = 'kept_unresolved' AND substr(d.reason, 1, :length) = :reason "
            "AND i.status NOT IN ('unavailable', 'missing', 'error') GROUP BY i.id"
        )
        with self._service.session_factory() as session:
            rows = [(row, "written") for row in session.execute(written).all()] + [
                (row, "verified")
                for row in session.execute(
                    verified,
                    {"length": len(VERIFIED_AS_IS_REASON), "reason": VERIFIED_AS_IS_REASON},
                ).all()
            ]
        found: dict[int, dict[str, Any]] = {}
        for index, (row, kind) in enumerate(rows, start=1):
            if is_cancelled is not None and is_cancelled():
                break
            if progress is not None and index % 1000 == 0:
                progress(index, len(rows), "approved copies read")
            album = None if row[4] is None else str(row[4])
            album_artist = None if row[5] is None else str(row[5])
            date = None if row[6] is None else str(row[6])
            reasons: list[str] = []
            if is_placeholder_album(album):
                reasons.append("placeholder_album" if (album or "").strip() else "empty_album")
                if not (album_artist or "").strip():
                    reasons.append("missing_album_artist")
            if is_placeholder_date(date):
                reasons.append("placeholder_date")
            if not reasons or int(row[0]) in found:
                continue
            found[int(row[0])] = {
                "path": str(row[1]),
                "kind": kind,
                "reasons": reasons,
                "current": {
                    "title": None if row[2] is None else str(row[2]),
                    "artist": None if row[3] is None else str(row[3]),
                    "album": album,
                    "album_artist": album_artist,
                    "date": date,
                },
            }
        items = sorted(found.values(), key=lambda item: str(item["path"]).casefold())
        if paths is not None:
            wanted = {str(Path(item)).casefold() for item in paths}
            items = [item for item in items if str(item["path"]).casefold() in wanted]
        counts: dict[str, int] = {reason: 0 for reason in PLACEHOLDER_REASONS}
        for item in items:
            for reason in item["reasons"]:
                counts[reason] += 1
        page = items[offset : offset + limit]
        return {
            "items": page,
            "count": len(items),
            "counts": counts,
            "truncated": offset + limit < len(items),
            "next_step": (
                {
                    "operation": "library.deep_research",
                    "arguments": {"paths": [item["path"] for item in page]},
                }
                if page
                else None
            ),
            "media_changed": False,
        }

    # -- the rewrite --------------------------------------------------------------------------

    def preview_rewrite(
        self, *, paths: Sequence[Path] | None = None, limit: int = 500
    ) -> dict[str, Any]:
        """``library.approved_contradictions.rewrite.preview`` (read-only): the rewrites of the
        named copies (or every listed one, up to ``limit``) bound to their current files."""

        if paths is not None and not 1 <= len(paths) <= _MAXIMUM_PATHS:
            raise ValueError(f"Name between 1 and {_MAXIMUM_PATHS} paths.")
        if not 1 <= limit <= _MAXIMUM_PATHS:
            raise ValueError(f"limit is 1-{_MAXIMUM_PATHS}.")
        items = [item for item in self._contradictions() if item["proposed"]]
        if paths is not None:
            wanted = {normalize_path(path) for path in paths}
            items = [item for item in items if normalize_path(item["path"]) in wanted]
        items = items[:limit]
        bound: list[dict[str, Any]] = []
        missing: list[str] = []
        for item in items:
            try:
                stat = Path(item["path"]).stat()
            except OSError:
                missing.append(item["path"])
                continue
            bound.append({**item, "size_bytes": stat.st_size, "modified_time_ns": stat.st_mtime_ns})
        settings = self._service._settings()
        setting = settings.approved_copy_contradictions
        return {
            "items": bound,
            **(
                move_warnings.preview_rewrites(settings, bound)
                if setting == "rewrite_follow_up"
                else {}
            ),
            "count": len(bound),
            "unavailable": missing,
            "setting": setting,
            "executable": setting == "rewrite_follow_up" and bool(bound),
            "confirmation_id": _confirmation(bound, setting) if bound else None,
            "media_changed": False,
            "guidance": (
                "Each rewrite records the reviewer's approved values and applies them "
                "with the file name and folder kept. Confirm this preview for the same "
                "files to write the changes."
            ),
        }

    def execute_rewrite(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        limit: int = 500,
        synchronize_plex: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.approved_contradictions.rewrite.execute``: the preview again (any change
        refuses), then each rewrite through ``review.approve_values`` and the Apply path."""

        if self._service._settings().approved_copy_contradictions != "rewrite_follow_up":
            raise ValueError(
                "The current setting reports contradictions. Select the follow-up rewrite "
                "option to preview and write them."
            )
        preview = self.preview_rewrite(paths=paths, limit=limit)
        if not preview["items"] or preview["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The confirmation does not match the current rewrite preview; preview again."
            )
        written: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        total = len(preview["items"])
        for index, item in enumerate(preview["items"], start=1):
            if is_cancelled is not None and is_cancelled():
                skipped.append({"path": item["path"], "reason": "cancelled"})
                continue
            if progress is not None:
                progress(index - 1, total, Path(item["path"]).name)
            written_item, refusal = self._rewrite_one(item, synchronize_plex=synchronize_plex)
            if written_item is not None:
                written.append(written_item)
            else:
                skipped.append({"path": item["path"], "reason": refusal})
        return {
            "written": written,
            "skipped": skipped,
            "counts": {"written": len(written), "skipped": len(skipped), "total": total},
            "media_changed": bool(written),
        }

    def _rewrite_one(
        self, item: dict[str, Any], *, synchronize_plex: bool
    ) -> tuple[dict[str, Any] | None, str]:
        source = Path(item["path"])
        proposed = item["proposed"]
        decided = item["decided_by"] or {}
        spelled = item.get("spelling_basis") or {}
        note = (
            "Approved copies a later decision contradicts: an approved copy of the same "
            "recording "
            f'({item["basis"]}) was decided later as "{decided.get("album")}" '
            f"({decided.get('path')}); this copy is rewritten to match "
            f"({', '.join(item['reasons'])})."
            + (
                # 0.7.94 part B: the authority of each spelling.
                " Spelling authority: "
                + ", ".join(f"{name} {basis}" for name, basis in sorted(spelled.items()))
                + "."
                if spelled
                else ""
            )
        )[:1000]
        written, refusal = write_reviewed_values(
            self._service,
            source,
            {
                "album": proposed["album"],
                "album_artist": proposed["album_artist"],
                "date": proposed["date"],
            },
            note=note,
            synchronize_plex=synchronize_plex,
        )
        if written is None:
            return None, refusal
        return {**written, "values": proposed}, ""


def write_reviewed_values(
    service: AutomationService,
    source: Path,
    values: dict[str, str | None],
    *,
    note: str,
    synchronize_plex: bool,
    expected: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Record ``values`` as a reviewer approval of values (``review.approve_values``, the file
    name kept) and write them through the normal Apply path (backup, staged copy, verification,
    journal; ``keep_current`` paths). Returns the written receipt, or None and why it was not
    written. ``expected`` (0.7.93): field -> the value the write must carry; a plan whose
    write-time convergence (the Library's album-artist spelling) would write another value is
    refused (``write_converges_elsewhere``) before anything is written."""

    try:
        approval = service.approve_values(
            source,
            _individual_review=False,
            evidence_note=note[:1000],
            artist=values.get("artist"),
            album=values.get("album"),
            album_artist=values.get("album_artist"),
            date=values.get("date"),
            lock_filename=True,
        )
        candidate_id = str(approval["candidate_id"])
        # 0.8.61: this rewrite keeps its own gates for damaged files.
        preview = service.preview_review_apply(
            source,
            candidate_id,
            lock_filename=True,
            path_update_mode="keep_current",
            damage_handling="as_is",
        )
        if not preview.get("writable", True):
            return None, "write_refused"
        if expected:
            managed = (preview.get("manifest") or {}).get("managed_values") or {}
            if any(
                " ".join(str(managed.get(field) or "").split()) != " ".join(value.split())
                for field, value in expected.items()
            ):
                return None, "write_converges_elsewhere"
        result = service.execute_review_apply(
            source,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            lock_filename=True,
            path_update_mode="keep_current",
            synchronize_plex=synchronize_plex,
            damage_handling="as_is",
        )
    except (OSError, RuntimeError, ValueError) as error:
        return None, f"{type(error).__name__}: {error}"[:300]
    return (
        {
            "path": str(source),
            "values": values,
            "candidate_id": candidate_id,
            "operation_id": result.get("operation_id"),
            "target_path": result.get("target_path"),
        },
        "",
    )


def _values(copy: _Copy) -> dict[str, Any]:
    return {
        "title": copy.title,
        "artist": copy.artist,
        "album": copy.album,
        "album_artist": copy.album_artist,
        "date": copy.date,
    }


def _decided_by(decision: _Copy, roles: dict[int, str]) -> dict[str, Any]:
    return {
        "path": decision.path,
        "kind": decision.kind,
        "decided_at": decision.decided_at.isoformat(),
        "album": decision.album,
        "album_artist": decision.album_artist,
        "date": decision.date,
        "role": roles.get(decision.inventory_id),
    }


def _item(
    copy: _Copy,
    decision: _Copy,
    reasons: list[str],
    basis: str,
    reopen: str | None,
    *,
    target: _Copy | None = None,
    roles: dict[int, str] | None = None,
    authority: str | None = None,
    spelling_basis: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A proposed rewrite of ``copy`` to ``target`` (the deciding copy's album, album artist and
    date in the rules' date and the authoritative spelling; ``decision`` itself by default)."""

    goal = decision if target is None else target
    known = roles or {}
    return {
        "path": copy.path,
        "kind": copy.kind,
        "reasons": [*reasons, *(["reopen"] if reopen else [])],
        "current": _values(copy),
        "proposed": {
            "album": goal.album,
            # 0.7.92: a missing (or placeholder) value of the decision keeps the copy's own.
            "album_artist": goal.album_artist or copy.album_artist,
            # 0.7.96 (ruling at): a copy's more precise date that agrees with the album's is
            # kept, never cut to a bare year (reviews found many such proposals).
            "date": (copy.date if more_precise(copy.date, goal.date) else (goal.date or copy.date)),
        },
        "decided_by": _decided_by(decision, known),
        # 0.7.93: where the reviewer looks first.
        "decided_by_path": decision.path,
        "role": known.get(copy.inventory_id),
        "authority": authority,
        "needs_review": False,
        "basis": basis,
        # 0.7.94 part B: field -> the authority of its proposed spelling.
        "spelling_basis": dict(spelling_basis or {}),
        "reopen_flagged_by": reopen,
        "note": None,
    }


_REVIEW_NOTES: Final = {
    "conflicting_decisions": (
        "Approved copies of this recording were decided on different albums the album-choice "
        "rules cannot order ({why}); decide the album in Review (candidates)."
    ),
    "artist_album_to_compilation": (
        "The deciding copy is on a compilation or Various Artists release; a copy on the act's "
        "own album or single is never moved onto one. Check the candidates in Review."
    ),
    "edition_conflict": (
        "The copies of this album carry different years and the date settings do not take the "
        "original album's year; decide the date in Review."
    ),
    "recording_unconfirmed": (
        "This copy and the deciding copy do not match directly by an aligned fingerprint (no "
        "chain through a third copy or a shared MusicBrainz recording id counts); listen or "
        "compare the recordings before deciding the album in Review."
    ),
    "album_rip": (
        "This copy belongs to a complete album rip. Your Approved copies in album rips "
        "setting keeps the rip intact. Review it if the whole rip should change."
    ),
    "longer_copy_unconfirmed": (
        "This copy runs 4 to 6 s longer than the deciding copy and its fingerprint "
        "matches no copy. It may be a radio or tape rip. The Longer tape rips setting or "
        "an already approved recording sends it to Review."
    ),
}


def _review_item(
    copy: _Copy,
    decision: _Copy,
    reasons: list[str],
    basis: str,
    reopen: str | None,
    *,
    roles: dict[int, str],
    candidates: Sequence[_Copy],
    review_reason: str,
    why: str,
) -> dict[str, Any]:
    """A contradiction listed for review (0.7.93): no proposal, both (all) candidates."""

    seen: set[tuple[str, str, str]] = set()
    options: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda item: item.order):
        key = (_album_key(candidate), candidate.album_artist or "", _year(candidate.date) or "")
        if key in seen:
            continue
        seen.add(key)
        options.append(_decided_by(candidate, roles))
    return {
        "path": copy.path,
        "kind": copy.kind,
        "reasons": [*reasons, *(["reopen"] if reopen else [])],
        "current": _values(copy),
        "proposed": None,
        "decided_by": _decided_by(decision, roles),
        "decided_by_path": decision.path,
        "role": roles.get(copy.inventory_id),
        "authority": None,
        "needs_review": True,
        "review_reason": review_reason,
        "candidates": options,
        "basis": basis,
        "spelling_basis": {},
        "reopen_flagged_by": reopen,
        "note": _REVIEW_NOTES[review_reason].format(why=why.replace("_", " ")),
    }


def _basis(copy: _Copy, decision: _Copy, *, authority: bool = False) -> str:
    if copy.inventory_id == decision.inventory_id:
        if (copy.date or None) != (decision.date or None):
            # 0.7.96: the deciding copy's own date contradicts its album's release facts (the
            # single's date written on the album, a misdated entry).
            return "release_facts"
        # 0.7.94 part B: under the spelling authority the deciding copy is listed for its own
        # spelling against the authority's, never the Library's majority.
        return "spelling_authority" if authority else "library_spelling"
    return (
        "recording_id"
        if copy.recording_id and copy.recording_id == decision.recording_id
        else "fingerprint"
    )


def _target(
    decision: _Copy, deciding: Sequence[_Copy], settings: UserSettings, spellings: _Spellings
) -> tuple[_Copy, dict[str, bool], dict[str, str | None]]:
    """The album, album artist and date the other copies take, whether each spelling-only
    difference has an authority, and the authority of each field's spelling."""

    album, album_artist = decision.album, decision.album_artist
    if settings.approved_contradictions_spelling != "authority":
        # 0.7.93: the Library's majority (the album artist: the artist-name authority first).
        spelled_album, spelled_artist = spellings.album_spelling(album or "", album_artist)
        canonical = spellings.canonical_artist(album_artist)
        target = replace(
            decision,
            album=spelled_album or album,
            album_artist=canonical or spelled_artist or album_artist,
        )
        known = {
            "album_spelling": spelled_album is not None,
            "album_artist_spelling": canonical is not None or spelled_artist is not None,
        }
        bases: dict[str, str | None] = {
            "album": "library_majority" if spelled_album is not None else None,
            "album_artist": (
                "name_authority"
                if canonical
                else "library_majority"
                if spelled_artist is not None
                else None
            ),
        }
        return target, known, bases
    # 0.7.96 part A (approved_contradictions_evidence = release_facts): the title
    # printed on the release group's original edition (ruling de; the release group's title
    # without one), never one release's spelling ("Born To Do It") or the Library's majority.
    evidence = settings.approved_contradictions_evidence == "release_facts"
    facts = decision.facts or next((copy.facts for copy in deciding if copy.facts), None)
    title: str | None = None
    album_basis: str | None = None
    if evidence and facts is not None:
        if settings.album_title_original_edition == "printed_original_edition":
            if facts.original_title:
                title, album_basis = facts.original_title, "original_edition_title"
            elif facts.group_title:
                title, album_basis = repair_lookalikes(facts.group_title), "release_group_title"
        elif facts.release_title:
            title, album_basis = repair_lookalikes(facts.release_title), "release_title"
        if (
            title is not None
            and album_title_key(base_album_title(title))
            != album_title_key(base_album_title(album or ""))
            and settings.approved_regional_twins != "original_edition"
        ):
            # A regional or retitled edition's own title stays (rulings ad and dd): the
            # original edition's title only spells the album, it never renames it.
            title, album_basis = None, None
    if title is None:
        # 0.7.94 part B: the release's own title (the decision's album first, then the
        # spellings the album's other deciding copies use); 0.7.96: with release facts on, the
        # Library's majority never breaks a tie (no library_majority_tie_break).
        title, album_basis = spellings.release_title([album], album_artist, majority=not evidence)
    if title is None:
        title, album_basis = spellings.release_title(
            [copy.album for copy in deciding if copy.inventory_id != decision.inventory_id],
            album_artist,
            majority=not evidence,
        )
    name, artist_basis = spellings.names.spelling(album_artist)
    target = replace(decision, album=title or album, album_artist=name or album_artist)
    known = {"album_spelling": title is not None, "album_artist_spelling": name is not None}
    return target, known, {"album": album_basis, "album_artist": artist_basis}


def _authority_reasons(
    copy: _Copy,
    target: _Copy,
    known: dict[str, bool],
    spellings: _Spellings,
) -> tuple[list[str], _Copy, dict[str, str], bool]:
    """0.7.94 part B: the reasons of ``copy`` under the spelling authority, the values it takes,
    the authority of a spelling of its own, and whether a spelling-only difference went without
    an authority. A spelling never rides along with an album change: where no authority spells
    the album artist, the copy keeps its own (spelled by its own authority or ruling bn)."""

    reasons = _reasons(copy, target)
    goal = target
    own_basis: dict[str, str] = {}
    unresolved = False
    if "album_spelling" in reasons and not known["album_spelling"]:
        reasons.remove("album_spelling")
        unresolved = True
    if "album_artist_spelling" in reasons and not known["album_artist_spelling"]:
        reasons.remove("album_artist_spelling")
        own, basis = spellings.names.spelling(copy.album_artist)
        if own is not None and basis is not None and own != clean_spelling(copy.album_artist):
            reasons.append("album_artist_spelling")
            own_basis["album_artist"] = basis
            goal = replace(target, album_artist=own)
        else:
            unresolved = True
            goal = replace(target, album_artist=copy.album_artist)
    return reasons, goal, own_basis, unresolved


def release_billing_kept(
    copy: _Copy, goal: _Copy, settings: UserSettings, spellings: _Spellings
) -> dict[str, Any] | None:
    """0.7.95 (ruling cg; ``artist_name_release_billing`` ``release_credit``): the
    copy's album artist bills the act by a shorter name than the one the audit would write
    ("Nilsson" for "Harry Nilsson": the act's surname; a first name only when a release of the
    album credits the act so). The copy keeps its billing; the record of cg winning, else None."""

    if settings.artist_name_release_billing != "release_credit":
        return None
    own = clean_spelling(copy.album_artist)
    other = clean_spelling(goal.album_artist)
    if not own or not other or own == other or _various(own) or _various(other):
        return None
    credited = own in spellings.releases.credits([copy.album, goal.album], own)
    if not is_billing_form(own, other, credited_as=credited):
        return None
    return rule_conflict_document(
        rules=("(cg)", "Plex name"),
        winner="(cg)",
        summary=(
            f'"{own}" bills the act of "{other}" by a shorter name'
            + (" as the release credits it" if credited else "")
            + "; the release's own billing stays (Act billed shorter than Plex)"
        ),
    )


def _spelling_basis(
    reasons: Sequence[str],
    bases: dict[str, str | None],
    own: dict[str, str],
) -> dict[str, str]:
    """An item's ``spelling_basis``: the authority of each proposed field's spelling."""

    found: dict[str, str] = {}
    album = bases.get("album")
    if album and ("album" in reasons or "album_spelling" in reasons):
        found["album"] = album
    artist = own.get("album_artist") or bases.get("album_artist")
    if artist and ("album_artist" in reasons or "album_artist_spelling" in reasons):
        found["album_artist"] = artist
    return found


@dataclass(slots=True)
class _Recording:
    """One recording's approved copies under ``approved_contradictions_identity`` =
    ``aligned_pair`` (0.7.96): ``weak`` copies are linked to it only by a near fingerprint or a
    shared recording id without comparable prints (never deciding, never proposed); ``tape``
    copies are 4-6 s longer without a fingerprint match (ruling cz)."""

    copies: list[_Copy]
    weak: set[int] = field(default_factory=set)
    tape: set[int] = field(default_factory=set)


# 0.8.36 (part RC): fewer pairs than this are compared in the caller's process.
MINIMUM_WORKER_PAIRS: Final = 200

# One group's copies as a worker compares them: (inventory id, print, playing time).
type _GroupPrints = list[tuple[int, Any, float | None]]


def _group_pair_identities(
    members: _GroupPrints, *, alignment: float, window: bool
) -> list[tuple[tuple[int, int], PairIdentity]]:
    """In a worker: ``pair_identity`` of every ordered pair of one group's copies."""

    found: list[tuple[tuple[int, int], PairIdentity]] = []
    for left_id, left_print, left_seconds in members:
        for right_id, right_print, right_seconds in members:
            if left_id == right_id:
                continue
            found.append(
                (
                    (left_id, right_id),
                    pair_identity(
                        left_print,
                        right_print,
                        left_seconds=left_seconds,
                        right_seconds=right_seconds,
                        alignment_seconds=alignment,
                        window=window,
                    ),
                )
            )
    return found


def _pair_identities_in_workers(
    groups: Sequence[Sequence[_Copy]],
    prints: Mapping[int, Any],
    *,
    alignment: float,
    window: bool,
    processes: int | None = None,
) -> dict[tuple[int, int], PairIdentity]:
    """Each ordered pair's identity of every group, worked in worker processes (empty: too few
    pairs, or one process; the scan then compares them itself as before)."""

    pairs = sum(len(group) * (len(group) - 1) for group in groups)
    count = configured_worker_processes() if processes is None else processes
    if count <= 1 or pairs < MINIMUM_WORKER_PAIRS:
        return {}
    tasks: list[_GroupPrints] = [
        [(copy.inventory_id, prints.get(copy.inventory_id), copy.duration) for copy in group]
        for group in groups
    ]
    found: dict[tuple[int, int], PairIdentity] = {}
    for identities in ordered_map(
        partial(_group_pair_identities, alignment=alignment, window=window),
        tasks,
        processes=count,
        minimum_items=2,
        pause=pause_for_gui,
    ):
        found.update(identities)
    return found


def _recordings(
    group: Sequence[_Copy],
    identity: Callable[[_Copy, _Copy], PairIdentity],
    *,
    tape_writeable: bool,
) -> list[_Recording]:
    """The recordings of one song's approved copies (0.7.96, no transitive chains): a copy joins
    a recording only when it matches one of its copies directly and is clearly another
    recording than none of them; a near or print-less copy sharing a recording id joins as weak;
    a copy 4-6 s longer than a copy of the song's only recording joins as a tape rip (ruling cz:
    writeable, or weak under ``hold``)."""

    ordered = sorted(group, key=lambda copy: (copy.facts is None, *copy.order))
    recordings: list[_Recording] = []
    for copy in ordered:
        placed = False
        for recording in recordings:
            kinds = [identity(copy, member).kind for member in recording.copies]
            if "different" in kinds:
                continue
            if any(kind in {"match", "tape_rip"} for kind in kinds):
                recording.copies.append(copy)
                placed = True
                break
        if placed:
            continue
        for recording in recordings:
            kinds = [identity(copy, member).kind for member in recording.copies]
            if "different" in kinds:
                continue
            shared_id = any(
                kind == "none" and copy.recording_id and copy.recording_id == member.recording_id
                for kind, member in zip(kinds, recording.copies, strict=True)
            )
            if "near" in kinds or shared_id:
                recording.copies.append(copy)
                recording.weak.add(copy.inventory_id)
                placed = True
                break
        if not placed:
            recordings.append(_Recording([copy]))
    if len(recordings) == 2:
        # Ruling cz: a lone copy 4-6 s longer than a copy of the song's only other recording.
        for lone, other in (recordings, recordings[::-1]):
            if len(lone.copies) != 1:
                continue
            copy = lone.copies[0]
            if any(is_tape_rip_length(copy.duration, member.duration) for member in other.copies):
                other.copies.append(copy)
                (other.tape if tape_writeable else other.weak).add(copy.inventory_id)
                return [other]
    return recordings


def _album_keys(component: Sequence[_Copy]) -> dict[int, str]:
    """Each copy's album key (0.7.96): its release group's when its facts name one, else the
    release group a copy of the same album title (by a related act) names, else the title's."""

    by_title: dict[str, set[str]] = {}
    for copy in component:
        if copy.facts is not None and copy.facts.release_group_id:
            by_title.setdefault(_album_key(copy), set()).add(copy.facts.release_group_id)
    keys: dict[int, str] = {}
    for copy in component:
        if copy.facts is not None and copy.facts.release_group_id:
            keys[copy.inventory_id] = "rg:" + copy.facts.release_group_id
            continue
        groups = by_title.get(_album_key(copy), set())
        keys[copy.inventory_id] = (
            "rg:" + next(iter(groups)) if len(groups) == 1 else _album_key(copy)
        )
    return keys


def regional_twin(copy: _Copy, decision: _Copy, roles: Mapping[int, str]) -> str | None:
    """Whether two approved copies of one recording sit on regional editions of one album
    (ruling dd): ``same_group`` (one release group, two titles: Moving Waves / Focus II),
    ``other_group`` (two release groups of the act's albums a year apart from two countries:
    Club Classics Vol. One / Keep On Movin'), else None. Needs both copies' release facts."""

    if copy.facts is None or decision.facts is None:
        return None
    if roles.get(copy.inventory_id) != "artist_album" or roles.get(decision.inventory_id) != (
        "artist_album"
    ):
        return None
    if _album_key(copy) == _album_key(decision):
        return None
    if not related_acts(copy.album_artist or copy.artist, decision.album_artist or decision.artist):
        return None
    left, right = copy.facts, decision.facts
    if left.release_group_id and left.release_group_id == right.release_group_id:
        return "same_group"
    first, second = left.first_year, right.first_year
    countries = (left.original_country, right.original_country)
    if (
        first is not None
        and second is not None
        and abs(first - second) <= 1
        and all(countries)
        and countries[0] != countries[1]
    ):
        return "other_group"
    return None


def editions_differ(copy: _Copy, decision: _Copy) -> bool | None:
    """Whether two regional editions carry different tracklists (ruling dd); None when a cached
    tracklist of either is missing."""

    left = None if copy.facts is None else copy.facts.edition_titles
    right = None if decision.facts is None else decision.facts.edition_titles
    if not left or not right:
        return None
    return left != right


def _component_items(
    component: Sequence[_Copy],
    settings: UserSettings,
    spellings: _Spellings,
    flagged: dict[str, str],
    *,
    unresolved: set[str] | None = None,
    billing_kept: set[str] | None = None,
    identity: Callable[[_Copy, _Copy], PairIdentity] | None = None,
    recording: _Recording | None = None,
    counters: Counter[str] | None = None,
) -> list[dict[str, Any]]:
    """The contradictions of one recording's approved copies (0.7.93; 0.7.94 part B: the
    spelling and Various Artists authorities; 0.7.96 part A: release facts, direct pair identity,
    regional twins and tape rips; see the module)."""

    tally: Counter[str] = counters if counters is not None else Counter()
    weak = set() if recording is None else recording.weak
    tape = set() if recording is None else recording.tape
    keys = _album_keys(component)
    roles = _roles(component, settings=settings, keys=keys)
    eligible = [
        copy
        for copy in component
        if copy.album
        and roles[copy.inventory_id] != "compilation"
        and copy.inventory_id not in tape
    ]
    if not eligible:
        return []  # only compilations: no authority
    latest = max(eligible, key=lambda copy: copy.order)
    key, why = ruled_album(eligible, roles, settings, keys=keys)
    twins_kept = settings.approved_regional_twins != "original_edition"
    if key is None and why == "same_year_albums" and twins_kept:
        # Ruling dd: two regional editions of the same year are no conflict; the latest
        # decision's edition decides and its twin is kept.
        others = [
            copy
            for copy in eligible
            if keys[copy.inventory_id] != keys[latest.inventory_id]
            and roles[copy.inventory_id] == "artist_album"
        ]
        if others and all(regional_twin(copy, latest, roles) for copy in others):
            key, why = keys[latest.inventory_id], "regional_twins"
    items: list[dict[str, Any]] = []
    if key is None:
        # The rules cannot order the candidates: each copy off the latest decision is listed
        # for review with every candidate.
        for copy in component:
            if copy is latest:
                continue
            reasons = _reasons(copy, latest)
            if not reasons:
                continue
            items.append(
                _review_item(
                    copy,
                    latest,
                    reasons,
                    _basis(copy, latest),
                    flagged.get(copy.path),
                    roles=roles,
                    candidates=eligible,
                    review_reason="conflicting_decisions",
                    why=why,
                )
            )
        return items
    deciding = [copy for copy in eligible if keys[copy.inventory_id] == key]
    latest_of_album = max(deciding, key=lambda copy: copy.order)
    # The copy whose date the album takes decides (the album's other copies agree on the album).
    decision, dated = _album_date(deciding, latest_of_album, settings)
    target, known, bases = _target(decision, deciding, settings, spellings)
    authority = settings.approved_contradictions_spelling == "authority"
    decision_role = roles[decision.inventory_id]
    for copy in component:
        own: dict[str, str] = {}
        goal = target
        copy_bases = bases
        if authority:
            reasons, goal, own, spelled_out = _authority_reasons(copy, target, known, spellings)
            if spelled_out and not reasons and unresolved is not None:
                unresolved.add(copy.path)
        else:
            # 0.7.93: a spelling-only difference never resolves to a minority spelling: without
            # a majority (a tie) the spelling is not proposed.
            reasons = _reasons(copy, target)
            reasons = [
                reason
                for reason in reasons
                if reason not in known or known[reason] or "album" in reasons
            ]
        conflicts: list[dict[str, Any]] = []
        if "album_artist_spelling" in reasons:
            # 0.7.95 (ruling cg): a shorter billing of the act is no spelling to rewrite.
            kept = release_billing_kept(copy, goal, settings, spellings)
            if kept is not None:
                reasons.remove("album_artist_spelling")
                goal = replace(goal, album_artist=copy.album_artist)
                if billing_kept is not None:
                    billing_kept.add(copy.path)
                if reasons:
                    conflicts.append(kept)
        if not reasons:
            continue
        if "album" in reasons and twins_kept:
            twin = regional_twin(copy, decision, roles)
            if twin is not None:
                differ = editions_differ(copy, decision)
                if (
                    settings.approved_regional_twins == "keep_written"
                    or twin == "other_group"
                    or differ is not False
                ):
                    # Ruling dd: editions that differ (another release group, another
                    # tracklist, or not known to be the same) are both kept as written.
                    tally["regional_twins_kept"] += 1
                    continue
                # The same edition under another country's title follows the original edition.
                original = None if decision.facts is None else decision.facts.original_title
                if original:
                    goal = replace(goal, album=original)
                    copy_bases = {**bases, "album": "original_edition_title"}
        if authority and "album_artist_spelling" in reasons:
            # 0.7.95: ruling af's preferred spelling won over bn's plain name.
            plain = spellings.names.plain_name_conflict(copy.album_artist)
            if plain is not None and settings.rule_conflict_evidence == "record":
                conflicts.append(plain)
        if settings.rule_conflict_evidence != "record":
            conflicts = []
        basis = _basis(copy, decision, authority=authority)
        reopen = flagged.get(copy.path)
        same = copy.inventory_id == decision.inventory_id
        pair = None if identity is None or same else identity(copy, decision)
        if copy.inventory_id in tape and not same:
            basis = "tape_rip_length"
            tally["tape_rips"] += 1
        elif pair is not None and pair.kind == "tape_rip":
            basis = "tape_rip_fingerprint"
            tally["tape_rips"] += 1
        elif pair is not None and (pair.kind != "match" or copy.inventory_id in weak):
            longer = is_tape_rip_length(copy.duration, decision.duration)
            item = _review_item(
                copy,
                decision,
                reasons,
                basis,
                reopen,
                roles=roles,
                candidates=[decision, copy],
                review_reason="longer_copy_unconfirmed" if longer else "recording_unconfirmed",
                why=why,
            )
            item["identity"] = pair.document()
            items.append(item)
            tally["recording_unconfirmed"] += 1
            continue
        if (
            "album" in reasons
            and roles[copy.inventory_id] in {"artist_album", "single"}
            and decision_role in {"va_original", "compilation"}
        ):
            items.append(
                _review_item(
                    copy,
                    decision,
                    reasons,
                    basis,
                    reopen,
                    roles=roles,
                    candidates=[decision, copy],
                    review_reason="artist_album_to_compilation",
                    why=why,
                )
            )
            continue
        if "edition" in reasons and not dated:
            items.append(
                _review_item(
                    copy,
                    decision,
                    reasons,
                    basis,
                    reopen,
                    roles=roles,
                    candidates=deciding,
                    review_reason="edition_conflict",
                    why=why,
                )
            )
            continue
        item = _item(
            copy,
            decision,
            reasons,
            basis,
            reopen,
            target=goal,
            roles=roles,
            authority=why,
            spelling_basis=_spelling_basis(reasons, copy_bases, own),
        )
        if conflicts:
            item["rule_conflicts"] = conflicts
        if pair is not None:
            item["identity"] = pair.document()
        if copy.facts is not None or decision.facts is not None:
            item["release_facts"] = {
                "copy": None if copy.facts is None else copy.facts.document(),
                "decision": None if decision.facts is None else decision.facts.document(),
            }
        items.append(item)
    return items


def _components(
    copies: Sequence[_Copy], same: Callable[[_Copy, _Copy], bool]
) -> Iterable[list[_Copy]]:
    """The groups of copies linked by ``same`` (union-find)."""

    parent = list(range(len(copies)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left in range(len(copies)):
        for right in range(left + 1, len(copies)):
            if root(left) != root(right) and same(copies[left], copies[right]):
                parent[root(right)] = root(left)
    grouped: dict[int, list[_Copy]] = {}
    for index, copy in enumerate(copies):
        grouped.setdefault(root(index), []).append(copy)
    return grouped.values()


def _confirmation(items: Sequence[dict[str, Any]], setting: str) -> str:
    bound = [
        {
            "path": item["path"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "proposed": item["proposed"],
        }
        for item in items
    ]
    payload = json.dumps({"items": bound, "setting": setting}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "REASONS",
    "RELEASE_TITLE_PROVIDERS",
    "SPELLING_BASES",
    "ApprovedContradictionOperations",
    "ArtistSpellingAuthority",
    "ReleaseTitles",
    "authoritative_title",
    "write_reviewed_values",
]
