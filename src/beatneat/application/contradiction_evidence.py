"""The evidence of the approved-contradictions audit (0.7.96, part A).

A manual review of every item of ``library.approved_contradictions.audit`` on 0.7.94 found the
audit's remaining errors; this module reads what fixes them, read-only:

* **Release facts** (:class:`ReleaseFacts`, :class:`ReleaseFactsReader`): the MusicBrainz facts of
  a copy's album from the recording payload research stored (``provider_results``, MusicBrainz
  ``recording``): the release group's primary and secondary types and credit, its first plausible
  official date, the release-group title and the title printed on its original edition (ruling
  de), and whether the copy's recording joined the group only on a later edition (a bonus track).
  A copy whose own applied candidate names no MusicBrainz release (reviewer values, written
  twins, verified copies) takes the facts of another applied candidate of the same album by the
  same act (``source`` ``album``). Nothing is fetched; a cached release-group tracklist
  (``release-group-editions:v2:<id>``) refines the bonus-track test when research read one.
* **Plausible dates** (ruling df, :func:`group_dates`): promotional, placeholder ("YYYY-01-01"
  without a country or worldwide) and lone outlier dates never date an album.
* **Prints** (:func:`fingerprints`): the inventory print, else the file's current fingerprint,
  else its latest identification run's (a tag write resets the inventory print as stale; the
  audio is unchanged).
* **Pair identity** (:func:`pair_identity`): an aligned comparison of two copies, and for a copy
  4-6 s longer than its twin the lead-in/out tolerant segmented comparison (ruling cz).
* **Album rips** (:class:`FolderAlbums`, ruling cy).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.album_spelling import related_acts
from beatneat.application.release_policy import (
    ARTIST_SOUNDTRACK_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    COLLECTION_REMIX_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    DEBUT_SINGLES_COLLECTION_MARKER,
    EDITION_ONLY_RELEASE_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
    original_album_display_title,
    release_date_order,
)
from beatneat.db.compressed_text import sql_text
from beatneat.domain.album_title import album_title_key, base_album_title, song_title_keys
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    SEGMENT_MATCH_BIT_ERROR_RATE,
    Fingerprint,
    aligned_bit_error_rate,
    decompress_fingerprint,
    segmented_bit_error_rate,
    window_compare,
)
from beatneat.domain.curation_rules_0796 import (
    NON_ORIGINAL_STATUSES,
    date_parts,
    implausible_date_reason,
    is_album_rip,
    is_tape_rip_length,
    printed_title,
)
from beatneat.providers.musicbrainz import MusicBrainzRelease

# Research's marks of a release that is the act's own album although MusicBrainz types it a
# compilation or soundtrack (rulings e, i, ah, c, k, w, aa, bk, be, p).
ACT_ALBUM_MARKERS: Final = (
    ARTIST_SOUNDTRACK_MARKER,
    MIXED_CREDIT_SOUNDTRACK_MARKER,
    VA_SOUNDTRACK_LEAD_ACT_MARKER,
    HITS_COLLECTION_DEBUT_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    COLLECTION_REMIX_MARKER,
    DEBUT_BEST_OF_ALBUM_MARKER,
    DEBUT_SINGLES_COLLECTION_MARKER,
    SHOWCASE_GROUP_ALBUM_MARKER,
    EDITION_ONLY_RELEASE_MARKER,
)
# Research's marks of a track a later edition added (ruling a).
BONUS_TRACK_MARKERS: Final = (BONUS_EDITION_TRACK_MARKER, LATER_ALBUM_BONUS_TRACK_MARKER)
# A bonus track by dates alone: the recording's first edition in the group this many years after
# the group's first release.
BONUS_TRACK_YEARS: Final = 2
# The audit has no other source to contradict MusicBrainz, and by the dates alone a lone early
# edition looks like an original with only later reissues: the audit takes no lone outlier
# (ruling df's research test needs another source's contradiction); promotional and placeholder
# dates never count.
AUDIT_OUTLIER_DAYS: Final[int | None] = None
# Pair identity: a bit error above this is clearly another recording.
DIFFERENT_BIT_ERROR_RATE: Final = 0.25
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})
_COMPILATION_TYPES: Final = frozenset({"compilation", "dj-mix", "mixtape/street"})
_CHUNK: Final = 400

type FactsKind = Literal[
    "album", "ep", "single", "compilation", "va_soundtrack", "va_album", "other_soundtrack"
]
type PairClass = Literal["match", "near", "different", "none", "tape_rip"]


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _various(value: str | None) -> bool:
    return " ".join((value or "").split()).casefold() in _VARIOUS


def _year(value: str | None) -> int | None:
    parts = date_parts(value)
    return None if parts is None else parts[0]


@dataclass(frozen=True, slots=True)
class GroupDates:
    """The dates of one release group's editions carrying a recording (ruling df)."""

    first: str | None  # the group's first plausible date
    recording_first: str | None  # the recording's first plausible official edition in the group
    set_aside: str | None  # MusicBrainz's group date when it was implausible, else None
    reason: str | None  # why (promotion, placeholder, lone_outlier)


def group_dates(
    entries: Sequence[Mapping[str, Any]],
    group_first: str | None,
    *,
    outlier_days: int | None = AUDIT_OUTLIER_DAYS,
) -> GroupDates:
    """The plausible first dates of a release group from its stored edition entries (ruling df):
    an edition's date counts unless it is promotional, a placeholder or a lone outlier; the
    group's MusicBrainz first date is set aside when only an implausible edition gives it."""

    dated: list[tuple[str, str | None, str | None]] = []
    for entry in entries:
        value = _text(entry.get("date"))
        if value and date_parts(value) is not None:
            dated.append((value, _text(entry.get("status")), _text(entry.get("country"))))
    plausible: list[str] = []
    flagged: list[tuple[str, str]] = []
    for index, (value, status, country) in enumerate(dated):
        others = [
            other
            for position, (other, other_status, _country) in enumerate(dated)
            if position != index and (other_status or "official").casefold() == "official"
        ]
        reason = implausible_date_reason(
            value,
            status=status,
            country=country,
            raw_value=value,
            other_official_dates=others,
            outlier_days=outlier_days,
        )
        if reason is None:
            plausible.append(value)
        else:
            flagged.append((value, reason))
    recording_first = min(plausible, key=release_date_order) if plausible else None
    group = _text(group_first)
    if group and date_parts(group) is not None:
        year = _year(group)
        from_flagged = next(
            (reason for value, reason in flagged if _year(value) == year),
            None,
        )
        if from_flagged is not None and not any(_year(value) == year for value in plausible):
            return GroupDates(recording_first, recording_first, group, from_flagged)
        return GroupDates(group, recording_first, None, None)
    return GroupDates(recording_first, recording_first, None, None)


@dataclass(frozen=True, slots=True)
class ReleaseFacts:
    """MusicBrainz's facts of an approved copy's album (see the module)."""

    release_group_id: str | None
    group_title: str | None
    release_title: str | None
    primary_type: str | None
    secondary_types: tuple[str, ...]
    credit: str | None
    first_date: str | None
    recording_first_date: str | None
    original_title: str | None
    original_country: str | None
    bonus_edition: bool | None
    date_set_aside: str | None = None
    date_set_aside_reason: str | None = None
    release_date: str | None = None
    release_status: str | None = None
    release_country: str | None = None
    source: str = "copy"
    act_album_marked: bool = False
    bonus_basis: str | None = None
    # The song titles of the copy's own release's tracklist (a cached release-group tracklist),
    # for ruling dd's test whether two regional editions differ; None when not cached.
    edition_titles: frozenset[str] | None = None

    def kind(self, act: str | None) -> FactsKind:
        """The album's kind for ``act``: a Various Artists soundtrack or album, a compilation, a
        soundtrack credited to someone else, a single, an EP or an album."""

        kinds = {value.casefold() for value in self.secondary_types}
        primary = (self.primary_type or "").casefold()
        if _various(self.credit):
            return "va_soundtrack" if "soundtrack" in kinds else "va_album"
        if kinds & _COMPILATION_TYPES:
            return "compilation"
        if "soundtrack" in kinds:
            credit = self.credit or ""
            if credit and act and related_acts(credit, act):
                return "album"
            return "other_soundtrack" if credit else "va_soundtrack"
        if primary == "single":
            return "single"
        if primary == "ep":
            return "ep"
        return "album"

    @property
    def first_year(self) -> int | None:
        return _year(self.first_date)

    def document(self) -> dict[str, Any]:
        return {
            "release_group_id": self.release_group_id,
            "group_title": self.group_title,
            "original_title": self.original_title,
            "primary_type": self.primary_type,
            "secondary_types": list(self.secondary_types),
            "credit": self.credit,
            "first_date": self.first_date,
            "date_set_aside": self.date_set_aside,
            "date_set_aside_reason": self.date_set_aside_reason,
            "bonus_edition": self.bonus_edition,
            "source": self.source,
        }


def _release(entry: Mapping[str, Any]) -> MusicBrainzRelease:
    return MusicBrainzRelease(
        release_id=str(entry.get("release_id") or ""),
        title=str(entry.get("title") or ""),
        date=_text(entry.get("date")),
        country=_text(entry.get("country")),
        status=_text(entry.get("status")),
        release_group_id=_text(entry.get("release_group_id")),
        release_group_title=_text(entry.get("release_group_title")),
        release_group_first_release_date=_text(entry.get("release_group_first_release_date")),
        secondary_types=tuple(
            str(kind) for kind in entry.get("secondary_types") or () if isinstance(kind, str)
        ),
        primary_type=_text(entry.get("primary_type")),
        artist_credit=_text(entry.get("artist_credit")),
    )


def facts_from_payload(
    payload: Mapping[str, Any] | None,
    release_id: str | None,
    *,
    title: str | None = None,
    summary: str | None = None,
    editions: Sequence[Mapping[str, Any]] | None = None,
    source: str = "copy",
) -> ReleaseFacts | None:
    """The facts of ``release_id`` from a stored recording payload (None when the payload names
    no such release). ``editions`` (a cached release-group tracklist) refine the bonus test:
    a recording (or a title of the song) on an edition of the group's first year is on the
    original album."""

    if payload is None or not release_id:
        return None
    entries = [entry for entry in payload.get("releases") or () if isinstance(entry, Mapping)]
    entry = next(
        (item for item in entries if str(item.get("release_id") or "").casefold()
         == release_id.casefold()),
        None,
    )  # fmt: skip
    if entry is None:
        return None
    group_id = _text(entry.get("release_group_id"))
    group = [
        item for item in entries if group_id and _text(item.get("release_group_id")) == group_id
    ]
    if not group:
        group = [entry]
    # MusicBrainz gives every release of a group the same first date; the earliest any entry
    # names stands should two payloads of different ages disagree.
    firsts = [
        value
        for item in group
        if (value := _text(item.get("release_group_first_release_date"))) is not None
        and date_parts(value) is not None
    ]
    dates = group_dates(group, min(firsts, key=release_date_order) if firsts else None)
    # Ruling de: the title printed on the original edition (the earliest plausible official
    # edition, so a regional retitle follows the original country), look-alikes normalized, a
    # stylization in another script read through the release group's title.
    original = None
    candidates = [
        item
        for item in group
        if (_text(item.get("status")) or "official").casefold() not in NON_ORIGINAL_STATUSES
        and _text(item.get("date"))
        and (dates.recording_first is None or _text(item.get("date")) != dates.set_aside)
    ]
    plausible = [
        item for item in candidates if dates.recording_first is None
        or release_date_order(_text(item.get("date"))) >= release_date_order(dates.recording_first)
    ]  # fmt: skip
    if plausible:
        original = min(
            plausible,
            key=lambda item: (release_date_order(_text(item.get("date"))), str(item.get("title"))),
        )
    group_title = _text(entry.get("release_group_title"))
    original_title = None
    original_country = None
    if original is not None:
        shown = original_album_display_title(_release(original), source="release_title")
        original_title = printed_title(shown, group_title=group_title)
        original_country = _text(original.get("country"))
    elif group_title:
        original_title = printed_title(group_title)
    marks = summary or ""
    bonus: bool | None = None
    basis: str | None = None
    if any(marker in marks for marker in BONUS_TRACK_MARKERS):
        bonus, basis = True, "research"
    elif editions:
        on_original = _on_original_edition(editions, payload, title)
        if on_original is not None:
            bonus, basis = (not on_original), "tracklist"
    if bonus is None:
        first, recording_first = _year(dates.first), _year(dates.recording_first)
        if (
            first is not None
            and recording_first is not None
            and dates.set_aside is None
            and recording_first - first >= BONUS_TRACK_YEARS
        ):
            bonus, basis = True, "dates"
        elif first is not None and recording_first is not None:
            bonus, basis = False, "dates"
    edition_titles = None
    for edition in editions or ():
        if str(edition.get("release_id") or "").casefold() != release_id.casefold():
            continue
        tracks = edition.get("tracks")
        if isinstance(tracks, list):
            edition_titles = frozenset(
                key
                for track in tracks
                if isinstance(track, list) and len(track) >= 4
                for key in sorted(song_title_keys(str(track[3])))[:1]
            )
        break
    return ReleaseFacts(
        release_group_id=group_id,
        group_title=group_title,
        release_title=_text(entry.get("title")),
        primary_type=_text(entry.get("primary_type")),
        secondary_types=tuple(
            str(kind) for kind in entry.get("secondary_types") or () if isinstance(kind, str)
        ),
        credit=_text(entry.get("artist_credit")),
        first_date=dates.first,
        recording_first_date=dates.recording_first,
        original_title=original_title,
        original_country=original_country,
        bonus_edition=bonus,
        date_set_aside=dates.set_aside,
        date_set_aside_reason=dates.reason,
        release_date=_text(entry.get("date")),
        release_status=_text(entry.get("status")),
        release_country=_text(entry.get("country")),
        source=source,
        act_album_marked=any(marker in marks for marker in ACT_ALBUM_MARKERS),
        bonus_basis=basis,
        edition_titles=edition_titles,
    )


def _on_original_edition(
    editions: Sequence[Mapping[str, Any]], payload: Mapping[str, Any], title: str | None
) -> bool | None:
    """Whether the recording (or the song's title) is on an edition of the group's first year;
    None when the tracklist does not tell."""

    dated: list[tuple[int, Sequence[Any]]] = []
    for edition in editions:
        year = _year(_text(edition.get("date")))
        tracks = edition.get("tracks")
        if year is not None and isinstance(tracks, list) and tracks:
            dated.append((year, tracks))
    if not dated:
        return None
    first = min(year for year, _tracks in dated)
    recording = str(payload.get("recording_id") or "").casefold()
    songs = set(song_title_keys(title)) | set(song_title_keys(_text(payload.get("title"))))
    found_anywhere = False
    for year, tracks in dated:
        for track in tracks:
            if not isinstance(track, list) or len(track) < 5:
                continue
            same = (recording and str(track[4]).casefold() == recording) or bool(
                songs & set(song_title_keys(str(track[3])))
            )
            if not same:
                continue
            found_anywhere = True
            if year <= first:
                return True
    return False if found_anywhere else None


def saved_recording_releases(
    document: str, recording_id: str, release_id: str
) -> tuple[str, tuple[MusicBrainzRelease, ...]] | None:
    """Decode a complete set of release contexts from the matching saved recording."""
    payload = _payload(document)
    if not payload or payload.get("recording_id") != recording_id:
        return None
    artist = _text(payload.get("artist_credit"))
    entries = payload.get("releases")
    if not artist or not isinstance(entries, list) or not entries:
        return None
    releases = []
    for entry in entries:
        if (
            not isinstance(entry, Mapping)
            or not _text(entry.get("title"))
            or not _text(entry.get("release_id"))
            or not isinstance(entry.get("secondary_types") or [], list)
        ):
            return None
        releases.append(_release(entry))
    if _entry(payload, release_id) is None:
        return None
    return artist, tuple(releases)


def _payload(value: object) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        document = json.loads(value)
    except (TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


@dataclass(frozen=True, slots=True)
class CandidateRef:
    """The MusicBrainz identity of a copy's applied candidate."""

    release_id: str | None
    recording_id: str | None
    run_id: str | None
    summary: str | None = None


@dataclass(slots=True)
class ReleaseFactsReader:
    """Reads release facts for approved copies from stored payloads (see the module)."""

    session_factory: Any
    _payloads: dict[tuple[str, str | None], dict[str, Any] | None] = field(default_factory=dict)
    _editions: dict[str, list[Mapping[str, Any]] | None] = field(default_factory=dict)

    def _load_payloads(self, refs: Iterable[CandidateRef]) -> None:
        wanted = {
            ref.recording_id
            for ref in refs
            if ref.recording_id and (ref.recording_id, ref.run_id) not in self._payloads
        }
        if not wanted:
            return
        ordered = sorted(wanted)
        found: dict[str, list[tuple[str | None, object]]] = {}
        try:
            with self.session_factory() as session:
                for start in range(0, len(ordered), _CHUNK):
                    chunk = ordered[start : start + _CHUNK]
                    statement = text(
                        "SELECT external_id, identification_run_id, "
                        f"{sql_text('payload')} FROM provider_results "  # nosec B608 # fixed column expression
                        "WHERE provider = 'musicbrainz' AND result_kind = 'recording' "
                        "AND external_id IN :ids ORDER BY retrieved_at DESC"
                    ).bindparams(bindparam("ids", expanding=True))
                    for external, run, payload in session.execute(statement, {"ids": chunk}).all():
                        found.setdefault(str(external), []).append(
                            (None if run is None else str(run), payload)
                        )
        except SQLAlchemyError:
            found = {}
        for recording in ordered:
            rows = found.get(recording, [])
            latest = _payload(rows[0][1]) if rows else None
            self._payloads[(recording, None)] = latest
            for run, payload in rows:
                self._payloads.setdefault((recording, run), _payload(payload))

    def _payload_of(self, ref: CandidateRef) -> dict[str, Any] | None:
        if not ref.recording_id:
            return None
        own = self._payloads.get((ref.recording_id, ref.run_id))
        return own if own is not None else self._payloads.get((ref.recording_id, None))

    def _load_editions(self, groups: Iterable[str]) -> None:
        wanted = sorted({group for group in groups if group and group not in self._editions})
        if not wanted:
            return
        found: dict[str, list[Mapping[str, Any]] | None] = dict.fromkeys(wanted)
        try:
            with self.session_factory() as session:
                for start in range(0, len(wanted), _CHUNK):
                    chunk = wanted[start : start + _CHUNK]
                    keys = [f"release-group-editions:v2:{group}" for group in chunk]
                    statement = text(
                        f"SELECT cache_key, {sql_text('payload')} FROM provider_cache_entries "  # nosec B608 # fixed column expression
                        "WHERE provider = 'musicbrainz' AND cache_key IN :keys"
                    ).bindparams(bindparam("keys", expanding=True))
                    for key, payload in session.execute(statement, {"keys": keys}).all():
                        document = _payload(payload)
                        editions = None if document is None else document.get("editions")
                        group = str(key).rsplit(":", 1)[-1]
                        if isinstance(editions, list):
                            found[group] = [item for item in editions if isinstance(item, Mapping)]
        except SQLAlchemyError:
            pass
        self._editions.update(found)

    def copy_facts(
        self, refs: Mapping[int, CandidateRef], titles: Mapping[int, str] | None = None
    ) -> dict[int, ReleaseFacts]:
        """The facts of each copy's own applied MusicBrainz release, by inventory id."""

        self._load_payloads(refs.values())
        groups: dict[int, str] = {}
        for inventory_id, ref in refs.items():
            payload = self._payload_of(ref)
            entry = _entry(payload, ref.release_id)
            group = None if entry is None else _text(entry.get("release_group_id"))
            if group:
                groups[inventory_id] = group
        self._load_editions(groups.values())
        found: dict[int, ReleaseFacts] = {}
        for inventory_id, ref in refs.items():
            payload = self._payload_of(ref)
            facts = facts_from_payload(
                payload,
                ref.release_id,
                title=(titles or {}).get(inventory_id),
                summary=ref.summary,
                editions=self._editions.get(groups.get(inventory_id, "")),
            )
            if facts is not None:
                found[inventory_id] = facts
        return found

    def album_facts(self, wanted: Iterable[tuple[str, str]]) -> dict[tuple[str, str], ReleaseFacts]:
        """Album-level facts by ``(album title key, act)``: those of another applied MusicBrainz
        candidate of the same album by a related act (``source`` ``album``; no bonus test)."""

        keys = {(key, act) for key, act in wanted if key and act}
        if not keys:
            return {}
        by_key: dict[str, list[str]] = {}
        for key, act in keys:
            by_key.setdefault(key, []).append(act)
        statement = text(
            "SELECT c.album, COALESCE(NULLIF(c.album_artist, ''), c.artist), "
            "c.provider_release_id, c.provider_recording_id, c.identification_run_id, "
            "c.query_summary FROM identification_candidates c "
            "WHERE c.status = 'applied' AND c.album IS NOT NULL "
            "AND c.provider_release_id IS NOT NULL AND c.provider_recording_id IS NOT NULL "
            "ORDER BY c.retrieved_at DESC"
        )
        chosen: dict[tuple[str, str], CandidateRef] = {}
        try:
            with self.session_factory() as session:
                rows = session.execute(statement).all()
        except SQLAlchemyError:
            rows = []
        for album, act, release, recording, run, summary in rows:
            key = album_title_key(base_album_title(str(album or "")))
            for wanted_act in by_key.get(key, ()):
                pair = (key, wanted_act)
                if pair in chosen or not related_acts(str(act or ""), wanted_act):
                    continue
                chosen[pair] = CandidateRef(
                    release_id=None if release is None else str(release),
                    recording_id=None if recording is None else str(recording),
                    run_id=None if run is None else str(run),
                    summary=None if summary is None else str(summary),
                )
        self._load_payloads(chosen.values())
        found: dict[tuple[str, str], ReleaseFacts] = {}
        for pair, ref in chosen.items():
            facts = facts_from_payload(
                self._payload_of(ref), ref.release_id, summary=None, source="album"
            )
            if facts is not None:
                # The bonus test is the other candidate's own recording's: not this copy's.
                found[pair] = _without_bonus(facts)
        return found


def _without_bonus(facts: ReleaseFacts) -> ReleaseFacts:
    from dataclasses import replace

    return replace(facts, bonus_edition=None, bonus_basis=None, act_album_marked=False)


def _entry(payload: Mapping[str, Any] | None, release_id: str | None) -> Mapping[str, Any] | None:
    if payload is None or not release_id:
        return None
    for entry in payload.get("releases") or ():
        if isinstance(entry, Mapping) and str(entry.get("release_id") or "").casefold() == (
            release_id.casefold()
        ):
            return entry
    return None


# ---- prints ------------------------------------------------------------------------------------


def fingerprints(session_factory: Any, stored: Mapping[int, str | None]) -> dict[int, Fingerprint]:
    """The decompressed print of each copy: the inventory print, else the file's current
    fingerprint, else its latest identification run's."""

    prints: dict[int, Fingerprint] = {}
    missing: list[int] = []
    for inventory_id, payload in stored.items():
        decoded = decompress_fingerprint(payload) if payload else None
        if decoded is not None:
            prints[inventory_id] = decoded
        else:
            missing.append(inventory_id)
    if not missing:
        return prints
    try:
        with session_factory() as session:
            for start in range(0, len(missing), _CHUNK):
                chunk = missing[start : start + _CHUNK]
                current = text(
                    f"SELECT i.id, {sql_text('f.fingerprint_payload')} FROM inventory_records i "  # nosec B608 # fixed column expression
                    "JOIN fingerprints f ON f.id = i.current_fingerprint_id "
                    "WHERE i.id IN :ids"
                ).bindparams(bindparam("ids", expanding=True))
                latest = text(
                    f"SELECT r.inventory_record_id, {sql_text('f.fingerprint_payload')} "  # nosec B608 # fixed column expression
                    "FROM identification_runs r JOIN fingerprints f ON f.id = r.fingerprint_id "
                    "WHERE r.inventory_record_id IN :ids ORDER BY r.created_at DESC"
                ).bindparams(bindparam("ids", expanding=True))
                for statement in (current, latest):
                    for inventory_id, payload in session.execute(statement, {"ids": chunk}).all():
                        key = int(inventory_id)
                        if key in prints or not payload:
                            continue
                        decoded = decompress_fingerprint(str(payload))
                        if decoded is not None:
                            prints[key] = decoded
    except SQLAlchemyError:
        pass
    return prints


@dataclass(frozen=True, slots=True)
class PairIdentity:
    """How two copies compare: ``match`` (aligned bit error at most 0.15), ``near`` (at most
    0.25), ``different``, ``none`` (no comparable prints) or ``tape_rip`` (ruling cz: 4-6 s
    longer, the segmented comparison matches). ``window`` (0.7.97): the 15-second windows'
    class when they decided a pair the whole-file bit error could not."""

    kind: PairClass
    bit_error_rate: float | None = None
    segmented: float | None = None
    window: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "class": self.kind,
            "bit_error_rate": self.bit_error_rate,
            **({} if self.segmented is None else {"segmented_bit_error_rate": self.segmented}),
            **({} if self.window is None else {"window_class": self.window}),
        }


def pair_identity(
    left: Fingerprint | None,
    right: Fingerprint | None,
    *,
    left_seconds: float | None,
    right_seconds: float | None,
    alignment_seconds: float = 60.0,
    window: bool = False,
) -> PairIdentity:
    """Compare two copies' prints (see :class:`PairIdentity`).

    0.7.97 part A (``fingerprint_window_compare`` = ``on``, ``window``): a
    pair the aligned bit error leaves near or different is compared in 15-second windows
    (``chromaprint.window_compare``): every window matching at one shift is one recording
    (``match``), another mix of the same take stays ``near`` (Review), another recording or an
    edit (ruling cm: an edit is its own recording) is ``different``."""

    found = _pair_identity(
        left,
        right,
        left_seconds=left_seconds,
        right_seconds=right_seconds,
        alignment_seconds=alignment_seconds,
    )
    if not window or found.kind not in {"near", "different"} or left is None or right is None:
        return found
    windows = window_compare(left.items, right.items)
    if windows is None:
        return found
    kind: PairClass = {
        "same_recording": "match",
        "same_take_other_mix": "near",
    }.get(windows.kind, "different")  # type: ignore[assignment]
    return PairIdentity(kind, found.bit_error_rate, found.segmented, windows.kind)


def _pair_identity(
    left: Fingerprint | None,
    right: Fingerprint | None,
    *,
    left_seconds: float | None,
    right_seconds: float | None,
    alignment_seconds: float = 60.0,
) -> PairIdentity:
    if left is None or right is None or left.algorithm != right.algorithm:
        return PairIdentity("none")
    comparison = aligned_bit_error_rate(left.items, right.items, max_seconds=alignment_seconds)
    rate = None if comparison is None else comparison.bit_error_rate
    if comparison is not None and comparison.matches(MATCH_BIT_ERROR_RATE):
        return PairIdentity("match", rate)
    longer = is_tape_rip_length(left_seconds, right_seconds) or is_tape_rip_length(
        right_seconds, left_seconds
    )
    if longer:
        segmented = segmented_bit_error_rate(left.items, right.items)
        if segmented is not None and segmented <= SEGMENT_MATCH_BIT_ERROR_RATE:
            return PairIdentity("tape_rip", rate, segmented)
        if rate is None:
            return PairIdentity("none", None, segmented)
        return PairIdentity(
            "near" if rate <= DIFFERENT_BIT_ERROR_RATE else "different", rate, segmented
        )
    if rate is None:
        return PairIdentity("none")
    return PairIdentity("near" if rate <= DIFFERENT_BIT_ERROR_RATE else "different", rate)


# ---- album rips (ruling cy) --------------------------------------------------------------------


def folder_of(normalized_path: str) -> str:
    return normalized_path.replace("\\", "/").casefold().rsplit("/", 1)[0]


@dataclass(slots=True)
class FolderAlbums:
    """Each folder's (album, album artist) rows, read once for the folders asked about."""

    rows: dict[str, list[tuple[str | None, str | None]]] = field(default_factory=dict)

    @classmethod
    def read(cls, session_factory: Any, folders: Iterable[str]) -> FolderAlbums:
        wanted = set(folders)
        found: dict[str, list[tuple[str | None, str | None]]] = {folder: [] for folder in wanted}
        if not wanted:
            return cls(found)
        statement = text(
            "SELECT normalized_path, album, album_artist FROM inventory_records "
            "WHERE status NOT IN ('unavailable', 'missing', 'error')"
        )
        try:
            with session_factory() as session:
                for path, album, album_artist in session.execute(statement):
                    folder = folder_of(str(path))
                    if folder in found:
                        found[folder].append(
                            (
                                None if album is None else str(album),
                                None if album_artist is None else str(album_artist),
                            )
                        )
        except SQLAlchemyError:
            pass
        return cls(found)

    def is_rip(self, path: str, album: str | None, album_artist: str | None) -> bool:
        folder = self.rows.get(folder_of(path.replace("\\", "/")))
        return bool(folder) and is_album_rip(folder or [], album, album_artist)


__all__ = [
    "ACT_ALBUM_MARKERS",
    "BONUS_TRACK_MARKERS",
    "DIFFERENT_BIT_ERROR_RATE",
    "CandidateRef",
    "FolderAlbums",
    "GroupDates",
    "PairIdentity",
    "ReleaseFacts",
    "ReleaseFactsReader",
    "facts_from_payload",
    "fingerprints",
    "folder_of",
    "group_dates",
    "pair_identity",
]
