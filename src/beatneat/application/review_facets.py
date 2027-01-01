"""Review's filters rail (0.8.58): its facets and their counts.

0.8.62 (T0913): moved here from ``ui/review_facets.py`` (which re-exports it) so the desktop and
Review in a browser share one UI-free projection.

The rail filters the proposal list by **saved queues** (Strong and ready, Needs a look, Albums
that disagree), **issues** (a damaged source, a file an older version of the integrity audit
checked (0.8.64), another copy, low confidence, a hold you recorded), **what changes** (album,
title, artist, the file name or folder, the cover, genre, date and the credits) and the
**evidence** behind a proposal (the fingerprint, MusicBrainz, Discogs and the other kinds of
evidence). Filters combine: AND across groups, OR within a group. Every count follows the other
filters, the state segment and the search box.

How it stays fast at 300,000 rows:

* each row's **facet mask** (:func:`row_facet_mask`) is worked out with its cells, off the GUI
  thread (``review_queue_index``): one bit per facet the row itself decides, and the confidence
  it shows (a whole percent) in bits 32-39;
* :func:`facets_of` turns an index's masks into **one bit set per facet**: a Python integer
  whose bit ``n`` is row ``n``, built with C-level passes (``bytes(map(...))``, ``translate``,
  ``int(..., 2)``), plus the facets that depend on other rows (another copy, albums that
  disagree). The workers that make an index warm it (``warm_facets``);
* a filter or a count is then a few ``&``, ``|`` and ``int.bit_count`` on those integers, and
  the visible rows one ``compress`` over the result (:func:`sources_of`): milliseconds on the GUI
  thread. Nothing here reads the database: the holds you recorded come as a bit set made from
  the inventory record ids a queue read found (:func:`bits_at`).

Plain names only: the labels and tooltips are what the rail shows; the keys
(``"issue:damaged"``) are internal.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import compress
from typing import Final, Protocol

from beatneat.application.evidence_confidence import (
    KNOWN_PROPOSAL_PROVIDERS,
    provider_evidence_kinds,
)
from beatneat.application.metadata_comparison import review_values_differ
from beatneat.application.review_rows import REVIEW_FIELD_LABELS, review_field_pairs
from beatneat.application.review_warnings import approval_warnings
from beatneat.domain.identification import ReviewQueueItem


@dataclass(frozen=True, slots=True)
class Facet:
    """One rail entry: its key (``group:name``), its label and what it means."""

    key: str
    label: str
    tooltip: str


@dataclass(frozen=True, slots=True)
class FacetGroup:
    """One rail section; ``always``: the entries shown even when no proposal has them."""

    key: str
    label: str
    facets: tuple[Facet, ...]
    always: frozenset[str] = frozenset()


QUEUES: Final = FacetGroup(
    "queue",
    "Saved queues",
    (
        Facet(
            "queue:strong",
            "Strong and ready",
            "Confident proposals with something to write and no issue: the quick approvals.",
        ),
        Facet(
            "queue:look",
            "Needs a look",
            "Proposals below your confidence threshold, damaged sources, proposals that need a "
            "recheck and songs proposed for another file too.",
        ),
        Facet(
            "queue:albums",
            "Albums that disagree",
            "Tracks of one album folder whose proposals name different albums. Review as album "
            "decides them together.",
        ),
    ),
    frozenset({"queue:strong", "queue:look", "queue:albums"}),
)
ISSUES: Final = FacetGroup(
    "issue",
    "Issues",
    (
        Facet(
            "issue:damaged",
            "Damaged source",
            "The file failed its audio check. It is never approved with others or written "
            "automatically.",
        ),
        Facet(
            "issue:warning",
            "Check before approving",
            "These proposals need a decision of their own.",
        ),
        # 0.8.64: counted apart from Damaged source (shown when a proposal has it).
        Facet(
            "issue:outdated",
            "Checked by an older version",
            "An older version of the integrity check read the file. Today's check judges "
            "some files differently, so its saved result is not trusted and never counted as "
            "damage: check it again (Home > Check again, or Tools > Audio files > "
            "Integrity check).",
        ),
        Facet(
            "issue:copy",
            "Another copy exists",
            "Another file in Review is proposed as the same song on the same album.",
        ),
        Facet(
            "issue:low",
            "Low confidence",
            "The confidence shown is below your threshold (Settings > Identification and "
            "research).",
        ),
        Facet(
            "issue:held",
            "Held by you",
            "A hold you recorded keeps the track waiting until you revoke it.",
        ),
        Facet(
            "issue:letters",
            "Garbled letters",
            "Saved research proves how to repair the letters in at least one unlocked field.",
        ),
    ),
    frozenset({"issue:damaged", "issue:copy", "issue:low", "issue:held"}),
)
CHANGES: Final = FacetGroup(
    "change",
    "What changes",
    (
        Facet("change:album", "Album", "The proposal changes the album."),
        Facet("change:title", "Title", "The proposal changes the title."),
        Facet("change:artist", "Artist", "The proposal changes the artist."),
        Facet(
            "change:path",
            "File name or folder",
            "Apply renames the file or moves it to its album folder (your naming settings).",
        ),
        Facet(
            "change:cover",
            "Cover",
            "The file has no cover yet: the proposal's cover can be added.",
        ),
        Facet("change:genre", "Genre", "The proposal changes the genre."),
        Facet("change:date", "Date", "The proposal changes the album date."),
        Facet("change:composer", "Composer", "The proposal changes the composer."),
        Facet("change:producer", "Producer", "The proposal changes the producer."),
        Facet("change:publisher", "Publisher", "The proposal changes the publisher."),
        Facet("change:album_artist", "Album artist", "The proposal changes the album artist."),
        Facet("change:track", "Track", "The proposal changes the track number or total."),
        Facet("change:disc", "Disc", "The proposal changes the disc number or total."),
    ),
    frozenset(
        {
            "change:album",
            "change:title",
            "change:artist",
            "change:path",
            "change:cover",
            "change:genre",
            "change:date",
        }
    ),
)
# The kinds of evidence (``application.evidence_confidence.KINDS``) in the rail's order.
EVIDENCE: Final = FacetGroup(
    "evidence",
    "Evidence",
    (
        Facet("evidence:fingerprint", "Fingerprint", "The file's audio fingerprint matches."),
        Facet("evidence:musicbrainz", "MusicBrainz", "MusicBrainz supports the proposal."),
        Facet("evidence:discogs", "Discogs", "Discogs supports the proposal."),
        Facet("evidence:store", "Apple store", "A store (Apple) supports the proposal."),
        Facet("evidence:wikidata", "Wikidata", "Wikidata supports the proposal."),
        Facet("evidence:length", "File length", "The file's length matches the release's."),
        Facet("evidence:file", "File tags and name", "The file's own tags and name support it."),
        Facet("evidence:lyrics", "Lyrics", "The words sung in the file match."),
        Facet(
            "evidence:archive",
            "Live Music Archive",
            "The Live Music Archive's show supports the proposal.",
        ),
        Facet("evidence:backup", "Backup copy", "The backup copy's tags support the proposal."),
        Facet(
            "evidence:sequence",
            "Folder track lengths",
            "The folder's track lengths match the release's.",
        ),
        Facet(
            "evidence:decisions",
            "Your earlier decisions",
            "A decision you made for another copy supports the proposal.",
        ),
    ),
    frozenset({"evidence:fingerprint", "evidence:musicbrainz", "evidence:discogs"}),
)
GROUPS: Final[tuple[FacetGroup, ...]] = (QUEUES, ISSUES, CHANGES, EVIDENCE)
FACETS: Final[dict[str, Facet]] = {facet.key: facet for group in GROUPS for facet in group.facets}

# The state segment's keys (``all``: no segment chosen). Kept tracks have left the queue: their
# list is its own page (``ui/review_kept_view.py``).
STATES: Final[tuple[str, ...]] = ("decide", "approved", "applied", "kept", "skipped")

# -- each row's mask -----------------------------------------------------------------------------

_EVIDENCE_KINDS: Final[tuple[str, ...]] = tuple(
    facet.key.removeprefix("evidence:") for facet in EVIDENCE.facets
)
_EVIDENCE_LABELS: Final[dict[str, str]] = {
    facet.key.removeprefix("evidence:"): facet.label for facet in EVIDENCE.facets
}

BITS: Final[dict[str, int]] = {
    "change:title": 0,
    "change:artist": 1,
    "change:album": 2,
    "change:date": 3,
    "change:genre": 4,
    "change:composer": 5,
    "change:producer": 6,
    "change:publisher": 7,
    "change:path": 8,
    "change:cover": 9,
    **{f"evidence:{kind}": 10 + position for position, kind in enumerate(_EVIDENCE_KINDS)},
    "issue:damaged": 22,
    # Not rail entries: what the saved queues are made of.
    "attention": 23,
    "writes": 24,
    # 0.8.64: the file's saved audit is from an older version (domain/audit_currency).
    "issue:outdated": 25,
    "change:album_artist": 26,
    "change:track": 27,
    "change:disc": 28,
    "issue:warning": 29,
    "undone": 30,
    "matching": 31,
}
_CHANGE_BITS: Final = sum(1 << bit for key, bit in BITS.items() if key.startswith("change:"))
_PATH_BIT: Final = 1 << BITS["change:path"]
_PERCENT_SHIFT: Final = 32
NO_PERCENT: Final = 255


def _evidence_kinds(item: ReviewQueueItem) -> Iterable[str]:
    """The kinds of evidence that support the proposal: its stored evidence confidence's
    ``supports`` (read as text, without parsing: a kind's name appears there quoted), else the
    kinds its provider stands for."""

    document = item.evidence_confidence_json
    if document:
        start = document.find('"supports"')
        if start >= 0:
            end = document.find("}", start)
            section = document[start : end if end > 0 else len(document)]
            return [kind for kind in _EVIDENCE_KINDS if f'"{kind}"' in section]
    return provider_evidence_kinds(item.provider)


def changed_field_bits(item: ReviewQueueItem) -> int:
    """Compare the current and proposed values once for the flags and the Changes facets."""

    mask = (1 << BITS["change:date"]) if item.date_choices else 0
    for name, before, after in review_field_pairs(item):
        if review_values_differ(before, after):
            mask |= 1 << BITS[f"change:{name}"]
    return mask


def row_facet_mask(
    item: ReviewQueueItem,
    *,
    path_kind: str,
    attention: bool,
    shown: float | None,
    has_changes: bool | None = None,
    metadata_fields: int | None = None,
) -> int:
    """One row's facet mask: the fields its proposal changes, whether Apply renames or moves it
    (``path_kind``), whether its file lacks a cover, the kinds of evidence behind it, a damaged
    source, a recheck (``attention``), whether it writes anything, and the confidence shown."""

    fields = changed_field_bits(item) if metadata_fields is None else metadata_fields
    mask = fields
    if path_kind != "none":
        mask |= _PATH_BIT
    if item.matching_proposal:
        mask |= 1 << BITS["matching"]
    if item.current_artwork_count == 0 or item.saved_cover:
        mask |= 1 << BITS["change:cover"]
    if item.provider in KNOWN_PROPOSAL_PROVIDERS:
        for kind in _evidence_kinds(item):
            mask |= 1 << BITS[f"evidence:{kind}"]
    else:
        shown = None
    if item.damaged_source:
        mask |= 1 << BITS["issue:damaged"]
    if item.integrity_outdated:
        mask |= 1 << BITS["issue:outdated"]
    if approval_warnings(item):
        mask |= 1 << BITS["issue:warning"]
        attention = True
    if item.apply_undone:
        mask |= 1 << BITS["undone"]
        attention = True
    if attention:
        mask |= 1 << BITS["attention"]
    metadata = bool(fields) if has_changes is None else has_changes
    if metadata or path_kind != "none":
        mask |= 1 << BITS["writes"]
    percent = NO_PERCENT if shown is None else max(0, min(100, int(shown * 100 + 1e-9)))
    return mask | (percent << _PERCENT_SHIFT)


def with_path_kind(mask: int, path_kind: str, has_changes: bool) -> int:
    """``mask`` for another path change kind (a naming setting saved: ``redrawn_for``)."""

    mask &= ~(_PATH_BIT | 1 << BITS["writes"])
    if path_kind != "none":
        mask |= _PATH_BIT
    if has_changes or path_kind != "none":
        mask |= 1 << BITS["writes"]
    return mask


_CHANGE_TEXTS: dict[tuple[int, str], str] = {}


def changes_text(mask: int, path_kind: str) -> str:
    """The Changes column: "Title · Artist · Album · Folder · Cover" (remembered per mask)."""

    key = (mask & _CHANGE_BITS, path_kind)
    text = _CHANGE_TEXTS.get(key)
    if text is None:
        words = [
            label
            for name, label in REVIEW_FIELD_LABELS.items()
            if mask & 1 << BITS[f"change:{name}"]
        ]
        if mask & _PATH_BIT:
            words.append(
                "File name"
                if path_kind == "rename"
                else "Folder"
                if path_kind == "move"
                else "Path"
            )
        if mask & 1 << BITS["change:cover"]:
            words.append("Cover")
        text = " · ".join(words) if words else "No changes"
        _CHANGE_TEXTS[key] = text
    return text


_EVIDENCE_TEXTS: dict[int, str] = {}
_EVIDENCE_BITS: Final = sum(1 << bit for key, bit in BITS.items() if key.startswith("evidence:"))


def evidence_text(mask: int) -> str:
    """The Evidence column: "Fingerprint · MusicBrainz" (remembered per mask)."""

    key = mask & _EVIDENCE_BITS
    text = _EVIDENCE_TEXTS.get(key)
    if text is None:
        words = [
            _EVIDENCE_LABELS[kind]
            for kind in _EVIDENCE_KINDS
            if key & 1 << BITS[f"evidence:{kind}"]
        ]
        text = " · ".join(words) if words else "—"
        _EVIDENCE_TEXTS[key] = text
    return text


def mask_percent(mask: int) -> int | None:
    """The whole percent of confidence a mask records (None: the row shows none)."""

    percent = (mask >> _PERCENT_SHIFT) & 0xFF
    return None if percent == NO_PERCENT else percent


# -- bit sets ------------------------------------------------------------------------------------

_TO_ASCII: Final = bytes.maketrans(b"\x00\x01", b"01")
_FROM_ASCII: Final = bytes.maketrans(b"01", b"\x00\x01")


def bits_of(flags: bytes | bytearray) -> int:
    """A bit set from one 0/1 byte per row (bit ``n`` is row ``n``): linear, in C."""

    if not flags:
        return 0
    return int(bytes(flags[::-1]).translate(_TO_ASCII), 2)


def sources_of(bits: int) -> list[int]:
    """The rows (ascending: queue order) whose bit is set."""

    if bits <= 0:
        return []
    flags = format(bits, "b").encode()[::-1].translate(_FROM_ASCII)
    return list(compress(range(len(flags)), flags))


def bits_at(positions: Iterable[int], rows: int) -> int:
    """A bit set of ``positions`` (each below ``rows``)."""

    flags = bytearray(rows)
    for position in positions:
        if 0 <= position < rows:
            flags[position] = 1
    return bits_of(flags)


def _low_table(threshold_percent: int) -> bytes:
    """``translate`` table: a percent below the threshold (or none) is 1."""

    return bytes(
        1 if value < threshold_percent or value == NO_PERCENT else 0 for value in range(256)
    )


@dataclass(slots=True)
class ReviewFacets:
    """One index's facet bit sets (see the module); ``rows`` is its row count."""

    rows: int
    bits: dict[str, int]
    percents: bytes
    states: dict[str, int]
    _low: dict[int, int] = field(default_factory=dict)

    @property
    def everything(self) -> int:
        return (1 << self.rows) - 1

    def low_bits(self, threshold_percent: int) -> int:
        """The rows whose confidence is below ``threshold_percent`` (or that show none)."""

        found = self._low.get(threshold_percent)
        if found is None:
            found = bits_of(self.percents.translate(_low_table(threshold_percent)))
            self._low[threshold_percent] = found
        return found


def facets_of(
    masks: Sequence[int],
    items: Sequence[ReviewQueueItem],
    *,
    folders: Sequence[str],
    decide: Sequence[bool],
    awaits_apply: Sequence[bool],
    applied: Sequence[bool],
    yield_gil: Callable[[], None] | None = None,
) -> ReviewFacets:
    """The bit sets of the rows (see the module): each static facet's from the masks, another
    copy (the same artist, title and album proposed for another file) and albums that disagree
    (one folder's tracks of one current album whose proposals name more than one album)."""

    pause = yield_gil or (lambda: None)
    rows = len(masks)
    bits: dict[str, int] = {}
    for key, bit in BITS.items():
        pause()
        bits[key] = bits_of(bytes(map(bool, map((1 << bit).__and__, masks))))
    pause()
    percents = bytes(map((0xFF).__and__, map(_PERCENT_SHIFT.__rrshift__, masks)))
    songs: dict[tuple[str, str, str], list[int]] = {}
    albums: dict[tuple[str, str], tuple[str, list[int]]] = {}
    disagree: list[int] = []
    for position, item in enumerate(items):
        if position % 1_024 == 0:
            pause()
        proposed_album = (item.proposed_album or "").casefold()
        song = (
            (item.proposed_artist or "").casefold(),
            (item.proposed_title or "").casefold(),
            proposed_album,
        )
        found = songs.get(song)
        if found is None:
            songs[song] = [position]
        else:
            found.append(position)
        group = (folders[position], (item.current_album or "").casefold())
        known = albums.get(group)
        if known is None:
            albums[group] = (proposed_album, [position])
        else:
            first, members = known
            members.append(position)
            if first != proposed_album and first != "\x00":
                albums[group] = ("\x00", members)  # they disagree
    copies = [position for members in songs.values() if len(members) > 1 for position in members]
    for first, members in albums.values():
        if first == "\x00":
            disagree.extend(members)
    pause()
    bits["issue:copy"] = bits_at(copies, rows)
    bits["queue:albums"] = bits_at(disagree, rows)
    pause()
    states = {
        "decide": bits_of(bytes(map(bool, decide))),
        "approved": bits_of(bytes(map(bool, awaits_apply))),
        "applied": bits_of(bytes(map(bool, applied))),
    }
    return ReviewFacets(rows, bits, percents, states)


def patched_facets(
    facets: ReviewFacets,
    changes: Mapping[int, int],
    *,
    decide: Sequence[bool],
    awaits_apply: Sequence[bool],
    applied: Sequence[bool],
) -> ReviewFacets:
    """``facets`` with the rows at ``changes``' positions drawn with their new masks and states
    (an approval shown in place: the same rows, the same paths). The facets that depend on other
    rows keep their bits: an approval changes no proposal (the next whole read draws them
    again)."""

    bits = dict(facets.bits)
    percents = bytearray(facets.percents)
    states = dict(facets.states)
    for position, mask in changes.items():
        if not 0 <= position < facets.rows:
            continue
        flag = 1 << position
        for key, bit in BITS.items():
            if bool(mask >> bit & 1) != bool(bits[key] & flag):
                bits[key] ^= flag
        percents[position] = (mask >> _PERCENT_SHIFT) & 0xFF
        for key, values in (("decide", decide), ("approved", awaits_apply), ("applied", applied)):
            if position < len(values) and bool(values[position]) != bool(states[key] & flag):
                states[key] ^= flag
    return ReviewFacets(facets.rows, bits, bytes(percents), states)


class FacetIndex(Protocol):
    """An index that works out its facets (the desktop's ``ReviewQueueIndex``)."""

    def facets(self, *, yield_gil: Callable[[], None] | None = None) -> ReviewFacets: ...


def warm_facets(index: FacetIndex, *, yield_gil: Callable[[], None] | None = None) -> ReviewFacets:
    """The index's facets, worked out now (a worker calls it before the index is shown)."""

    return index.facets(yield_gil=yield_gil)


# -- filtering and counting ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReviewQuery:
    """What the list shows: a state (``all``: none chosen), the rail's facets, the search terms."""

    state: str = "all"
    facets: frozenset[str] = frozenset()
    terms: tuple[str, ...] = ()

    @property
    def filtered(self) -> bool:
        return self.state != "all" or bool(self.facets) or bool(self.terms)


@dataclass(frozen=True, slots=True)
class ReviewDynamic:
    """The bit sets a query needs beyond the index's: the confidence threshold (a whole
    percent), the rows held by you, the rows you skipped, the rows the search terms match
    (None: no terms)."""

    threshold_percent: int = 85
    held: int = 0
    skipped: int = 0
    search: int | None = None
    # Desktop reads this alongside the queue. Browser and playlist indexes carry their own.
    letters: int | None = None


def facet_bits(facets: ReviewFacets, key: str, dynamic: ReviewDynamic) -> int:
    """The rows of one rail entry."""

    if key == "issue:low":
        return facets.low_bits(dynamic.threshold_percent)
    if key == "issue:held":
        return dynamic.held
    if key == "issue:letters" and dynamic.letters is not None:
        return dynamic.letters
    if key == "queue:strong":
        low = facets.low_bits(dynamic.threshold_percent)
        issues = (
            low
            | facets.bits["issue:damaged"]
            | facets.bits["attention"]
            | facets.bits["issue:copy"]
            | dynamic.held
        )
        return facets.bits["writes"] & ~issues & facets.everything
    if key == "queue:look":
        return (
            facets.low_bits(dynamic.threshold_percent)
            | facets.bits["issue:damaged"]
            | facets.bits["attention"]
            | facets.bits["issue:copy"]
        )
    return facets.bits.get(key, 0)


def state_bits(facets: ReviewFacets, state: str, dynamic: ReviewDynamic) -> int:
    """The rows of one state segment (``all``: every row; ``kept``: none, they left Review)."""

    if state == "all":
        return facets.everything
    if state in {"skipped", "decide"}:
        # Skip belongs to the earlier decision, never to the result of Undo.
        skipped = dynamic.skipped & ~facets.bits.get("undone", 0)
        return facets.states["decide"] & (skipped if state == "skipped" else ~skipped)
    if state == "approved":
        # Approved includes decisions with no pending writes. Apply still uses awaits_apply.
        return facets.everything & ~(
            facets.states["decide"] | facets.states["applied"] | facets.bits.get("matching", 0)
        )
    return facets.states.get(state, 0)


def _group_bits(
    facets: ReviewFacets, active: Iterable[str], dynamic: ReviewDynamic
) -> dict[str, int]:
    """Each group with active entries: the OR of their rows."""

    groups: dict[str, int] = {}
    for key in active:
        # The spelling proof always narrows the result, including with other Issues.
        group = "letters" if key == "issue:letters" else key.partition(":")[0]
        groups[group] = groups.get(group, 0) | facet_bits(facets, key, dynamic)
    return groups


def query_bits(facets: ReviewFacets, query: ReviewQuery, dynamic: ReviewDynamic) -> int:
    """The rows ``query`` shows (AND across groups, OR within one)."""

    bits = state_bits(facets, query.state, dynamic)
    if dynamic.search is not None:
        bits &= dynamic.search
    for group in _group_bits(facets, query.facets, dynamic).values():
        bits &= group
    return bits


def counts_for(facets: ReviewFacets, query: ReviewQuery, dynamic: ReviewDynamic) -> dict[str, int]:
    """Every rail entry's and state segment's count under the other filters: an entry counts
    the rows it would show with its own group's choice replaced by it; a state counts the rows
    the rail and the search leave in it. ``"shown"`` is the rows the query shows."""

    everything = facets.everything
    search = everything if dynamic.search is None else dynamic.search
    groups = _group_bits(facets, query.facets, dynamic)
    state = state_bits(facets, query.state, dynamic) & search
    all_groups = everything
    for chosen in groups.values():
        all_groups &= chosen
    counts: dict[str, int] = {"shown": (state & all_groups).bit_count()}
    for rail_group in GROUPS:
        base = state
        for name, members in groups.items():
            if name != rail_group.key:
                base &= members
        for facet in rail_group.facets:
            scope = state & all_groups if facet.key == "issue:letters" else base
            counts[facet.key] = (facet_bits(facets, facet.key, dynamic) & scope).bit_count()
    rail = search & all_groups
    for key in STATES:
        counts[f"state:{key}"] = (state_bits(facets, key, dynamic) & rail).bit_count()
    counts["state:all"] = rail.bit_count()
    return counts


def totals_for(facets: ReviewFacets, dynamic: ReviewDynamic, state: str = "all") -> dict[str, int]:
    """Each rail entry's count over the whole list of ``state``, without the other filters and
    the search (whether the rail shows the entry)."""

    rows = state_bits(facets, state, dynamic)
    return {
        facet.key: (facet_bits(facets, facet.key, dynamic) & rows).bit_count()
        for group in GROUPS
        for facet in group.facets
    }


def describe_facets(keys: Iterable[str]) -> tuple[tuple[str, str], ...]:
    """The active entries as (key, label), in the rail's order (the chip row)."""

    wanted = set(keys)
    return tuple(
        (facet.key, facet.label)
        for group in GROUPS
        for facet in group.facets
        if facet.key in wanted
    )


def valid_facets(keys: Iterable[str]) -> frozenset[str]:
    return frozenset(key for key in keys if key in FACETS)


def counts_text(counts: Mapping[str, int], key: str) -> str:
    return f"{max(0, int(counts.get(key, 0))):,}"


__all__ = [
    "BITS",
    "CHANGES",
    "EVIDENCE",
    "FACETS",
    "GROUPS",
    "ISSUES",
    "NO_PERCENT",
    "QUEUES",
    "STATES",
    "Facet",
    "FacetGroup",
    "FacetIndex",
    "ReviewDynamic",
    "ReviewFacets",
    "ReviewQuery",
    "bits_at",
    "bits_of",
    "changed_field_bits",
    "changes_text",
    "counts_for",
    "counts_text",
    "describe_facets",
    "evidence_text",
    "facet_bits",
    "facets_of",
    "mask_percent",
    "patched_facets",
    "query_bits",
    "row_facet_mask",
    "sources_of",
    "state_bits",
    "totals_for",
    "valid_facets",
    "warm_facets",
    "with_path_kind",
]
