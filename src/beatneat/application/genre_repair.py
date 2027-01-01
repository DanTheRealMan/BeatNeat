"""The plan of ``library.genres.repair``: every current file whose genre is junk, missing or a
minority spelling, with its real genre and where it comes from (0.8.21;
rulings dm and dn). Read-only.

Which files (``genre_repair_scope``): a junk genre (``junk_genres``; reason ``junk``), no genre
or a value that names none such as "Unknown" (``missing``, unless the scope is ``junk_only``),
and, under ``genre_spelling`` = ``most_common``, a spelling that is not its genre's most common
one (``spelling``: the proposed value is the canonical spelling, no source is asked).

Where a junk or missing genre comes from, in ``genre_restore_sources`` order (this order by
default):

1. ``musicbrainz``: MusicBrainz's genre of the file's identified recording or release: the
   stored candidates' genre (the applied candidate first, then the approved decision's, then the
   current identification's candidates in rank order; only MusicBrainz-based providers, never a
   tool's copy of the file's own values), then the cached recording dossier's genres (the
   provider cache, no request), then, when a lookup is given (the MusicBrainz mirror), the
   recording's and its release group's genres from the mirror.
2. ``backups``: the earliest pre-write backup's genre: the tag before-state the journal recorded
   from the verified backup of the file's earliest write (the record's path history followed
   through renames and moves); when that write recorded none, the backup file the journal names,
   if it still exists, read (never written).
3. ``mirrors``: the copy at the file's earliest known path relative to its Library root under
   each folder of ``genre_restore_mirror_roots`` (for example a backup drive and a NAS share),
   read, never written.

Each value is normalised (``domain/genre_restore``): numeric ID3 genres named, junk removed,
"Unknown" and empty count as nothing, "Other" only when nothing else exists, canonical spelling.
A file no source can fill is listed as "No source" and left alone; a junk value with real parts
("Alternative Rock/BadMusic") keeps those parts when no source has anything
(``junk_removed``).
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol, cast

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_policy import cached_genre_counts, genre_policy
from beatneat.application.write_history_progress import history_row
from beatneat.db.compressed_text import journal_document_sql, sql_text
from beatneat.db.folded_text import folded_text
from beatneat.db.inventory_scope import library_sql
from beatneat.db.left_out_files import left_out_files
from beatneat.domain.genre import select_preferred_genre
from beatneat.domain.genre_policy import (
    GenreClassification,
    GenrePolicy,
    genre_key,
    placeholder_genre,
)
from beatneat.domain.genre_restore import (
    SPELLING_SOURCE,
    GenreChoice,
    MirrorRoot,
    SourceValue,
    choose_genre,
    mirror_paths,
    normalised_value,
    ordered_sources,
    parse_mirror_root,
)
from beatneat.domain.genre_values import genres_from_document, split_genre_values

# Providers whose candidates carry MusicBrainz's genres. Tools that copy a file's own values
# into a decision (artist names, credits, release IDs, duplicates, written twins, reviewers'
# values) are never a source: they are how a junk genre was carried.
_TOOL_PROVIDERS: Final = frozenset(
    {
        "manual-values",
        "artist-names",
        "release-ids",
        "credits",
        "duplicate-copies",
        "written-twin",
        "comment-frames",
        "genre-repair",
        "discogs-release-proof",
    }
)
JUNK_REMOVED: Final = "junk_removed"
_TARGETS_SQL: Final = (
    "SELECT id, path, size_bytes, modified_time_ns, genre, album, title, artist, genres "
    "FROM inventory_records WHERE status = 'ok'"
)
_BATCH: Final = 900
DEFAULT_WORKERS: Final = 4


def musicbrainz_provider(provider: str) -> bool:
    """Whether a candidate's provider carries MusicBrainz's genres."""

    if provider in _TOOL_PROVIDERS:
        return False
    folded = provider.casefold()
    return (
        "musicbrainz" in folded
        or "deep research" in folded
        or folded in {"catalog-original-album", "independent-original-album"}
    )


class MirrorLookup(Protocol):
    """MusicBrainz's genres from the configured mirror (``None``: not asked or no answer)."""

    def recording_genres(self, recording_id: str) -> tuple[str, ...] | None: ...

    def release_group_genres(self, release_group_id: str) -> tuple[str, ...] | None: ...


type GenreReader = Callable[[Path], str | None]


@dataclass(frozen=True, slots=True)
class RepairTarget:
    """One current file the repair covers."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    genre: str | None
    reason: str
    album: str | None = None
    title: str | None = None
    artist: str | None = None
    # What the shared classifier said (``GenrePolicy.classify_genres``).
    classification: GenreClassification | None = None
    # 0.8.36 part LM: every genre the file holds (``inventory_records.genres``; the first
    # genre split as a reader splits it when the row was read before 0.8.36).
    genres: tuple[str, ...] = ()


@dataclass(slots=True)
class PlanRow:
    """One file of the plan: what it carries, what it would carry and why."""

    target: RepairTarget
    proposed: str | None
    source: str
    evidence: dict[str, Any] = field(default_factory=dict)
    considered: list[dict[str, Any]] = field(default_factory=list)
    # Every genre the row would carry: one, or several (0.8.36 part LM: written as several
    # values under genre_values = multiple).
    values: list[str] = field(default_factory=list)
    # "refused": the rules would change a value's letters or digits (never written). Until
    # 0.8.36, "needs_several" held the rows that needed several genres.
    held: str | None = None
    # A junk or missing row written with its most applicable genre while its evidence names
    # more: ``choices`` are those other genres, which the pre-review may add (rule dp).
    more_genres_possible: bool = False
    choices: list[str] = field(default_factory=list)

    @property
    def fillable(self) -> bool:
        return self.proposed is not None and self.held is None

    def document(self, *, considered: bool = False) -> dict[str, Any]:
        document = {
            "record_id": self.target.record_id,
            "path": self.target.path,
            "size_bytes": self.target.size_bytes,
            "modified_time_ns": self.target.modified_time_ns,
            "current": self.target.genre,
            "current_genres": list(self.target.genres),
            "reason": self.target.reason,
            "proposed": self.proposed,
            "source": self.source,
            "evidence": self.evidence,
            "values": self.values or ([self.proposed] if self.proposed else []),
            "held": self.held,
            "more_genres_possible": self.more_genres_possible,
            "choices": list(self.choices),
        }
        if considered:
            document["considered"] = self.considered
        return document


@dataclass(slots=True)
class GenreRepairPlan:
    """The plan's rows, counts and timings."""

    rows: list[PlanRow]
    settings: dict[str, Any]
    timings: dict[str, float] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    stopped: bool = False

    def counts(self) -> dict[str, Any]:
        by_reason = Counter(row.target.reason for row in self.rows)
        by_source = Counter(row.source for row in self.rows)
        by_reason_source: dict[str, dict[str, int]] = {}
        for row in self.rows:
            bucket = by_reason_source.setdefault(row.target.reason, {})
            bucket[row.source] = bucket.get(row.source, 0) + 1
        fillable = sum(1 for row in self.rows if row.fillable)
        held = sum(1 for row in self.rows if row.held is not None)
        return {
            "files": len(self.rows),
            "fillable": fillable,
            "needs_several": sum(1 for row in self.rows if row.held == "needs_several"),
            "refused": sum(1 for row in self.rows if row.held == "refused"),
            # 0.8.37 part QX: lost genres of files whose first genre changed since (listed,
            # not proposed, under genre_loss_restore = collapsed).
            "replaced": sum(1 for row in self.rows if row.held == "replaced"),
            "more_genres_possible": sum(1 for row in self.rows if row.more_genres_possible),
            # 0.8.36 part LM: rows written with several genres.
            "several": sum(1 for row in self.rows if row.fillable and len(row.values) > 1),
            "no_source": len(self.rows) - fillable - held,
            "by_reason": dict(sorted(by_reason.items())),
            "by_source": dict(sorted(by_source.items())),
            "by_reason_source": by_reason_source,
            "proposed_genres": dict(
                Counter(row.proposed for row in self.rows if row.proposed).most_common(25)
            ),
        }

    def samples(self, per_source: int = 5) -> dict[str, list[dict[str, Any]]]:
        """A few rows of each source (the user's pre-review)."""

        found: dict[str, list[dict[str, Any]]] = {}
        for row in self.rows:
            bucket = found.setdefault(row.source, [])
            if len(bucket) < per_source:
                bucket.append(row.document())
        return found


def mirror_roots_of(settings: Any) -> tuple[MirrorRoot, ...]:
    return tuple(
        parse_mirror_root(line) for line in getattr(settings, "genre_restore_mirror_roots", ())
    )


def settings_snapshot(settings: Any, policy: GenrePolicy) -> dict[str, Any]:
    """What a plan depends on; a preview binds it and an execute refuses when it changed."""

    return {
        "junk_genres": sorted(policy.junk),
        "genre_spelling": policy.spelling,
        "genre_restore_sources": list(ordered_sources(settings.genre_restore_sources)),
        "genre_repair_scope": settings.genre_repair_scope,
        "genre_restore_mirror_roots": [root.text for root in mirror_roots_of(settings)],
        "genre_values": policy.values,
        "genre_descriptors": policy.descriptor_mode,
        "genre_descriptor_values": sorted(policy.descriptors),
        "genre_content_labels": sorted(policy.content_labels),
        "genre_merges": list(getattr(settings, "genre_merges", ())),
        # 0.8.37 part QX: which files with genres an older write lost are planned.
        "genre_loss_restore": getattr(settings, "genre_loss_restore", "off"),
        **(
            {"fill_missing_song_artists": True}
            if getattr(settings, "fill_missing_song_artists", False)
            else {}
        ),
    }


def unread_files(session: Session, paths: Sequence[str] | None = None) -> int:
    """0.9.9: how many files the last scan could not read: a check of their genres says nothing
    about them. A file that is gone from the library is no part of it."""

    statement = "SELECT count(*) FROM inventory_records WHERE status IN ('error', 'pending')"
    if paths is None:
        library, values = library_sql(session)
        return int(session.execute(text(f"{statement} AND {library}"), values).scalar_one())
    statement += " AND normalized_path IN (SELECT value FROM json_each(:keys))"
    keys = sorted({os.path.normcase(os.path.abspath(path)) for path in paths})
    return int(session.execute(text(statement), {"keys": json.dumps(keys)}).scalar_one())


class _ScanStopped(Exception):
    """The library check stopped before it could choose any sources."""


def select_targets(
    session: Session,
    policy: GenrePolicy,
    settings: Any,
    *,
    paths: Sequence[str] | None = None,
    stats: Counter[str] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[RepairTarget]:
    """The library's files the rules change (``GenrePolicy.classify``), by record id. ``stats``
    counts what was looked at and what was not (0.9.9), so a page says "nothing to repair" only
    when that is known."""

    include_missing = settings.genre_repair_scope == "junk_and_missing"
    rows: Iterable[Any]
    if paths is None:
        library, values = library_sql(session)
        total = int(
            session.execute(
                text(
                    f"SELECT count(*) FROM inventory_records WHERE status = 'ok' AND {library}"  # nosec B608
                ),
                values,
            ).scalar_one()
        )
        rows = session.execute(text(f"{_TARGETS_SQL} AND {library} ORDER BY id"), values)
    else:
        selected: list[Any] = []
        keys = sorted({os.path.normcase(os.path.abspath(path)) for path in paths})
        for start in range(0, len(keys), _BATCH):
            batch = keys[start : start + _BATCH]
            selected.extend(
                session.execute(
                    text(_TARGETS_SQL + " AND normalized_path IN :ids ORDER BY id").bindparams(
                        bindparam("ids", expanding=True)
                    ),
                    {"ids": list(batch)},
                )
            )
        rows, total = selected, len(selected)
    targets: list[RepairTarget] = []
    seen: Counter[str] = Counter() if stats is None else stats
    seen["examined"] = 0
    if progress is not None and total:
        progress(0, total, "checking genres")
    if is_cancelled is not None and is_cancelled():
        raise _ScanStopped
    seen["files_unread"] = unread_files(session, paths)
    seen.update(left_out_files(session, tracks=paths).document())
    seen["read_required"] = seen["missing_left_out"] = 0
    for record_id, path, size, mtime, genre, album, title, artist, document in rows:
        done = seen["examined"]
        if done and done % _BATCH == 0:
            if progress is not None:
                progress(done, total, "checking genres")
            if is_cancelled is not None and is_cancelled():
                raise _ScanStopped
        seen["examined"] += 1
        seen["read_required"] += document is None  # only its first genre is known
        value = None if genre is None else str(genre)
        genres = genres_from_document(document, value)
        album_text = None if album is None else str(album)
        title_text = None if title is None else str(title)
        # 0.8.36 part LM: a file with several genres is classified as a whole (a junk second
        # genre counts); one genre exactly as before.
        found = (
            policy.classify_genres(genres, album=album_text, title=title_text)
            if len(genres) > 1
            else policy.classify(value, album=album_text, title=title_text)
        )
        if found.changes and found.category == "missing" and not include_missing:
            seen["missing_left_out"] += 1
            continue
        if not found.changes:
            continue
        targets.append(
            RepairTarget(
                int(record_id),
                str(path),
                int(size),
                int(mtime),
                value,
                found.category,
                None if album is None else str(album),
                None if title is None else str(title),
                None if artist is None else str(artist),
                found,
                genres,
            )
        )
    if progress is not None and total:
        progress(seen["examined"], total, "checking genres")
    return targets


def artist_genre_counts(session: Session, policy: GenrePolicy) -> dict[str, dict[str, int]]:
    """Each artist's (case-folded) current genres by genre key, junk left out: the "most
    applicable" evidence when MusicBrainz says nothing."""

    found: dict[str, dict[str, int]] = {}
    library, values = library_sql(session)
    for artist, genre, count in session.execute(
        text(
            "SELECT mp3_cleaner_text_key(artist), genre, count(*) "  # nosec B608
            "FROM inventory_records "
            "WHERE status = 'ok' "
            f"AND artist IS NOT NULL AND genre IS NOT NULL AND {library} "
            "GROUP BY mp3_cleaner_text_key(artist), genre"
        ),
        values,
    ):
        for value in policy.parts(str(genre)):
            bucket = found.setdefault(str(artist), {})
            bucket[genre_key(value)] = bucket.get(genre_key(value), 0) + int(count)
    return found


# -- MusicBrainz ----------------------------------------------------------------------------------


@dataclass(slots=True)
class _Candidate:
    record_id: int
    provider: str
    status: str
    rank: int
    run_id: str | None
    genre: str | None
    recording_id: str | None
    release_id: str | None
    release_group_id: str | None
    album: str | None
    release_date: str | None
    candidate_id: str


def _candidates(session: Session, record_ids: Sequence[int]) -> dict[int, list[_Candidate]]:
    found: dict[int, list[_Candidate]] = {}
    for start in range(0, len(record_ids), _BATCH):
        batch = list(record_ids[start : start + _BATCH])
        for row in session.execute(
            text(
                "SELECT inventory_record_id, provider, status, rank, identification_run_id, "
                "genre, provider_recording_id, provider_release_id, release_group_id, album, "
                "COALESCE(original_release_date, release_date), id FROM identification_candidates "
                "WHERE inventory_record_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(batch)},
        ):
            provider = str(row[1])
            if not musicbrainz_provider(provider):
                continue
            found.setdefault(int(row[0]), []).append(
                _Candidate(
                    record_id=int(row[0]),
                    provider=provider,
                    status=str(row[2]),
                    rank=int(row[3]),
                    run_id=None if row[4] is None else str(row[4]),
                    genre=None if row[5] is None else str(row[5]),
                    recording_id=None if row[6] is None else str(row[6]),
                    release_id=None if row[7] is None else str(row[7]),
                    release_group_id=None if row[8] is None else str(row[8]),
                    album=None if row[9] is None else str(row[9]),
                    release_date=None if row[10] is None else str(row[10]),
                    candidate_id=str(row[11]),
                )
            )
    return found


def _decided_candidates(session: Session, record_ids: Sequence[int]) -> dict[int, str]:
    """Each record's latest approved decision's candidate id."""

    found: dict[int, str] = {}
    for start in range(0, len(record_ids), _BATCH):
        batch = list(record_ids[start : start + _BATCH])
        for record_id, candidate_id in session.execute(
            text(
                "SELECT inventory_record_id, candidate_id FROM review_decisions "
                "WHERE decision = 'approved' AND inventory_record_id IN :ids "
                "ORDER BY sequence"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(batch)},
        ):
            found[int(record_id)] = str(candidate_id)
    return found


def _current_runs(session: Session, record_ids: Sequence[int]) -> dict[int, str]:
    found: dict[int, str] = {}
    for start in range(0, len(record_ids), _BATCH):
        batch = list(record_ids[start : start + _BATCH])
        for record_id, run_id in session.execute(
            text(
                "SELECT id, current_identification_run_id FROM inventory_records "
                "WHERE id IN :ids AND current_identification_run_id IS NOT NULL"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(batch)},
        ):
            found[int(record_id)] = str(run_id)
    return found


def _ordered_candidates(
    candidates: list[_Candidate], decided: str | None, current_run: str | None
) -> list[_Candidate]:
    """The applied candidate, the decision's, then the current identification's by rank."""

    def priority(item: _Candidate) -> tuple[int, int]:
        if item.status == "rejected":
            return (9, item.rank)  # a reviewer said this is not the file's release
        if item.status == "applied":
            return (0, item.rank)
        if decided is not None and item.candidate_id == decided:
            return (1, item.rank)
        if current_run is not None and item.run_id == current_run:
            return (2, item.rank)
        return (9, item.rank)

    return [item for item in sorted(candidates, key=priority) if priority(item)[0] < 9]


def _cached_recording_genres(
    session: Session, recording_ids: Iterable[str]
) -> dict[str, tuple[str, ...]]:
    """The recording dossiers' genres the provider cache holds (no request)."""

    keys = sorted({f"recording:normalized-v7:{value.lower()}" for value in recording_ids if value})
    found: dict[str, tuple[str, ...]] = {}
    for start in range(0, len(keys), _BATCH):
        batch = keys[start : start + _BATCH]
        for key, payload in session.execute(
            text(
                f"SELECT cache_key, {sql_text('payload')} FROM provider_cache_entries "  # nosec B608 # fixed column expression
                "WHERE provider = "
                "'musicbrainz' AND cache_key IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(batch)},
        ):
            try:
                document = json.loads(str(payload))
            except ValueError:
                continue
            genres = document.get("genres") if isinstance(document, dict) else None
            names = tuple(
                str(item.get("name"))
                for item in (genres if isinstance(genres, list) else [])
                if isinstance(item, dict) and item.get("name")
            )
            if names:
                found[str(key).rsplit(":", 1)[-1]] = names
    return found


def _best_of(values: Iterable[str], policy: GenrePolicy) -> str | None:
    """Of a recording's or release group's several genres, the most specific one their own
    evidence supports (``domain.genre.select_preferred_genre``), as a usable value."""

    usable = tuple(value for value in values if normalised_value(value, policy) is not None)
    if not usable:
        return None
    if len(usable) == 1:
        return usable[0]
    selected = select_preferred_genre(recording_genres=usable).value
    return selected if selected is not None else usable[0]


class _MusicBrainzSource:
    """MusicBrainz's genre for each target (stored candidates, the cache, then the mirror)."""

    def __init__(
        self,
        session: Session,
        targets: Sequence[RepairTarget],
        policy: GenrePolicy,
        lookup: MirrorLookup | None,
    ) -> None:
        ids = [target.record_id for target in targets]
        self._policy = policy
        self._lookup = lookup
        self._candidates = _candidates(session, ids)
        self._decided = _decided_candidates(session, ids)
        self._runs = _current_runs(session, ids)
        recordings = {
            item.recording_id.lower()
            for items in self._candidates.values()
            for item in items
            if item.recording_id
        }
        self._cached = _cached_recording_genres(session, recordings)
        self.lookups = 0
        self._looked: dict[str, tuple[str, ...] | None] = {}

    def value(self, target: RepairTarget) -> SourceValue:
        ordered = _ordered_candidates(
            self._candidates.get(target.record_id, []),
            self._decided.get(target.record_id),
            self._runs.get(target.record_id),
        )
        for item in ordered:
            if item.genre and normalised_value(item.genre, self._policy) is not None:
                return SourceValue("musicbrainz", item.genre, _release_detail(item, "candidate"))
        for item in ordered:
            names = self._cached.get((item.recording_id or "").lower())
            chosen = None if names is None else _best_of(names, self._policy)
            if chosen is not None:
                detail = {**_release_detail(item, "recording"), "genres": list(names or ())}
                return SourceValue("musicbrainz", chosen, detail)
        if self._lookup is not None:
            for item in ordered[:1]:
                for kind, identifier, ask in (
                    ("recording", item.recording_id, self._lookup.recording_genres),
                    ("release_group", item.release_group_id, self._lookup.release_group_genres),
                ):
                    if not identifier:
                        continue
                    key = f"{kind}:{identifier.lower()}"
                    if key not in self._looked:
                        self.lookups += 1
                        self._looked[key] = ask(identifier)
                    names = self._looked[key]
                    chosen = None if names is None else _best_of(names, self._policy)
                    if chosen is not None:
                        detail = {
                            **_release_detail(item, f"mirror_{kind}"),
                            "genres": list(names or ()),
                        }
                        return SourceValue("musicbrainz", chosen, detail)
        return SourceValue("musicbrainz", None, {})

    def weights(self, target: RepairTarget) -> dict[str, int]:
        """MusicBrainz's support for each genre of a file (its candidates' and recordings'
        genres), by genre key, for "most applicable"."""

        found: dict[str, int] = {}
        ordered = _ordered_candidates(
            self._candidates.get(target.record_id, []),
            self._decided.get(target.record_id),
            self._runs.get(target.record_id),
        )
        for position, item in enumerate(ordered[:5]):
            for value in self._policy.parts(item.genre):
                found[genre_key(value)] = found.get(genre_key(value), 0) + max(1, 3 - position)
            for name in self._cached.get((item.recording_id or "").lower(), ()):
                for value in self._policy.parts(name):
                    found[genre_key(value)] = found.get(genre_key(value), 0) + 2
        return found


def _release_detail(item: _Candidate, kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "provider": item.provider,
        "release": item.album,
        "release_date": item.release_date,
        "release_id": item.release_id,
        "release_group_id": item.release_group_id,
        "recording_id": item.recording_id,
    }


# -- the journal's earliest backups ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EarliestWrite:
    """A file's first journaled write: its backup and the tags the backup held."""

    sequence: int
    occurred_at: str
    operation_id: str
    source: str
    backup: str | None
    before_genre: str | None
    has_before_state: bool
    # 0.8.37 part QX: every genre the before-state lists, in order, and the tag system it read
    # ("id3", "vorbis", "mp4", "apev2", "asf"): the genre-loss audit compares them with the
    # file's genres now (application/genre_loss).
    before_genres: tuple[str, ...] = ()
    tag_system: str | None = None


def before_state_genres(state: object) -> tuple[bool, tuple[str, ...]]:
    """(whether the before-state lists the genre field, every genre it lists in order).

    0.8.37 part QX: one item per stored value (a Vorbis comment, an MP4 or APEv2 value, an ASF
    attribute), each split as a reader splits a value (``domain/genre_values``)."""

    if not isinstance(state, dict):
        return False, ()
    listed = False
    values: list[str] = []
    for item in state.get("items", ()):
        if isinstance(item, list) and len(item) >= 3 and item[2] == "genre":
            listed = True
            values.extend(_stored_values(item[0], item[1]))
    return listed, split_genre_values(values)


def _stored_values(key: object, value: object) -> list[str]:
    """A genre item's canonical JSON value as its genre texts (an MP4 ``gnre`` atom's ID3v1
    number named)."""

    decoded: object = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = value
    if isinstance(decoded, dict):
        decoded = decoded.get("text", decoded.get("value"))
    items = decoded if isinstance(decoded, list) else [decoded]
    found: list[str] = []
    for part in items:
        if part is None or isinstance(part, bool):
            continue
        if isinstance(part, int) and str(key).endswith(":gnre"):
            found.append(_id3v1_name(part - 1) or str(part))
            continue
        text_value = str(part).strip()
        if text_value:
            found.append(text_value)
    return found


def _id3v1_name(number: int) -> str | None:
    from mutagen.id3 import TCON

    genres = cast(Any, TCON).GENRES
    return str(genres[number]) if 0 <= number < len(genres) else None


def _before_state_genre(state: object) -> tuple[bool, str | None]:
    """(whether the before-state lists the genre field, its value)."""

    if not isinstance(state, dict):
        return False, None
    for item in state.get("items", ()):
        if isinstance(item, list) and len(item) >= 3 and item[2] == "genre":
            return True, _stored_text(item[1])
    return False, None


def _stored_text(value: object) -> str | None:
    """A before-state item's canonical JSON value as one genre text ("a/b" for several)."""

    decoded: object = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = value
    if isinstance(decoded, dict):
        decoded = decoded.get("text", decoded.get("value"))
    if isinstance(decoded, list):
        parts = [str(part) for part in decoded if part is not None and str(part).strip()]
        return "/".join(parts) or None
    if decoded is None:
        return None
    return str(decoded).strip() or None


class JournalIndex:
    """Every file write's source, target and earliest before-state (one pass of the journal)."""

    def __init__(self) -> None:
        self.earliest: dict[str, EarliestWrite] = {}
        self.previous: dict[str, str] = {}
        self.events = 0
        # 0.8.37 part QX: the read stopped part way (Pause or Stop): the index is incomplete.
        self.stopped = False

    @classmethod
    def load(
        cls,
        session: Session,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> JournalIndex:
        index = cls()
        backups: dict[str, str] = {}
        where = (
            "FROM file_transaction_events WHERE transaction_kind = 'file_apply' AND event_type "
            "IN ('INTENT_RECORDED', 'PREPARED')"
        )
        total = (
            int(session.execute(text(f"SELECT count(*) {where}")).scalar_one())  # nosec B608 # fixed clause
            if progress is not None
            else 0
        )
        for operation_id, event_type, payload, occurred_at in session.execute(
            text(
                f"SELECT operation_id, event_type, {journal_document_sql()}, occurred_at "  # nosec B608 # fixed column expression
                + where
                + " ORDER BY sequence"
            )
        ):
            index.events += 1
            history_row()
            if index.events % 5000 == 0:
                if is_cancelled is not None and is_cancelled():
                    index.stopped = True
                    break
                if progress is not None:
                    progress(index.events, total, "Reading the write journal")
            try:
                document = json.loads(str(payload))
            except ValueError:
                continue
            source = document.get("source")
            if not isinstance(source, str) or not source:
                continue
            key = os.path.normcase(source)
            if event_type == "INTENT_RECORDED":
                backup = document.get("backup")
                if isinstance(backup, str) and backup:
                    backups[str(operation_id)] = backup
                continue
            target = document.get("target")
            if isinstance(target, str) and target:
                target_key = os.path.normcase(target)
                if target_key != key:
                    index.previous.setdefault(target_key, key)
            if key in index.earliest:
                continue
            state = document.get("tag_before_state")
            listed, genre = _before_state_genre(state)
            _listed, genres = before_state_genres(state)
            system = state.get("tag_system") if isinstance(state, dict) else None
            index.earliest[key] = EarliestWrite(
                sequence=index.events,
                occurred_at=str(occurred_at or ""),
                operation_id=str(operation_id),
                source=source,
                backup=document.get("backup") or backups.get(str(operation_id)),
                before_genre=genre,
                has_before_state=listed,
                before_genres=genres,
                tag_system=system if isinstance(system, str) else None,
            )
        if progress is not None and not index.stopped:
            progress(total, total, "Reading the write journal")
        return index

    def history(self, paths: Iterable[str]) -> list[str]:
        """``paths`` and every path a write moved them from, earliest last."""

        seen: list[str] = []
        for path in paths:
            key = os.path.normcase(path)
            hops = 0
            while key and key not in seen and hops < 64:
                seen.append(key)
                key = self.previous.get(key, "")
                hops += 1
        return seen

    def earliest_of(self, paths: Iterable[str]) -> EarliestWrite | None:
        found = [self.earliest[key] for key in self.history(paths) if key in self.earliest]
        return min(found, key=lambda item: item.sequence) if found else None


def former_paths(session: Session, record_ids: Sequence[int]) -> dict[int, list[str]]:
    """Each record's earlier paths (``inventory_path_history``), oldest first."""

    found: dict[int, list[str]] = {}
    try:
        for start in range(0, len(record_ids), _BATCH):
            batch = list(record_ids[start : start + _BATCH])
            for record_id, path in session.execute(
                text(
                    "SELECT inventory_record_id, path FROM inventory_path_history "
                    "WHERE inventory_record_id IN :ids ORDER BY sequence"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": list(batch)},
            ):
                found.setdefault(int(record_id), []).append(str(path))
    except Exception:  # a database before the path history (0.7.70)
        return {}
    return found


# -- the plan -------------------------------------------------------------------------------


def _read_genre(reader: GenreReader, path: Path) -> tuple[str, str | None]:
    """("found" | "missing" | "unreadable", genre)."""

    try:
        if not path.is_file():
            return "missing", None
    except OSError:
        return "missing", None
    try:
        return "found", reader(path)
    except Exception:
        return "unreadable", None


def default_genre_reader(path: Path) -> str | None:
    """A file's genre, read (never written): only its tag, not its audio (a mirror copy on a
    spinning disk or a share is read for this one value). Several values are joined with "/";
    ID3 numeric genres are named."""

    from mutagen import File as MutagenFile
    from mutagen.id3 import ID3, ID3NoHeaderError

    if path.suffix.lower() in {".mp3", ".mp2"}:
        try:
            tags = cast(Any, ID3)(path)
        except ID3NoHeaderError:
            return None
        frame = tags.get("TCON")
        if frame is None:
            return None
        names = [str(name).strip() for name in frame.genres if str(name).strip()]
        return "/".join(names) or None
    audio = MutagenFile(path, easy=True)
    if audio is None:
        raise OSError("not a readable audio file")
    values = (audio.tags or {}).get("genre") if audio.tags is not None else None
    names = [str(name).strip() for name in (values or []) if str(name).strip()]
    return "/".join(names) or None


def plan_genre_repair(
    session_factory: sessionmaker[Session],
    settings: Any,
    *,
    paths: Sequence[str] | None = None,
    lookup: MirrorLookup | None = None,
    reader: GenreReader = default_genre_reader,
    compare_sources: bool = False,
    workers: int = DEFAULT_WORKERS,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    loss_reader: Callable[[Path], tuple[str, ...]] | None = None,
    records_only: bool = False,
) -> GenreRepairPlan:
    """Plan the repair (read-only: database reads, file reads, mirror lookups when given).

    With records_only, use stored evidence without opening backup or mirror files or consulting
    the MusicBrainz mirror.

    0.8.37 part QX: under ``genre_loss_restore`` (not ``off``) and several genres per track,
    the files an older non-ID3 write took genres from (``application/genre_loss``) are planned
    too, reason ``lost`` (``loss_reader`` reads a backup file's genres; tests replace it)."""

    timings: dict[str, float] = {}
    started = time.perf_counter()
    stats: Counter[str] = Counter()
    losing = (
        getattr(settings, "genre_loss_restore", "off") != "off"
        and getattr(settings, "genre_values", "multiple") == "multiple"
    )
    with session_factory() as session:
        policy = genre_policy(session, settings)
        snapshot = settings_snapshot(settings, policy)
        try:
            targets = select_targets(
                session,
                policy,
                settings,
                paths=paths,
                stats=stats,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        except _ScanStopped:
            return GenreRepairPlan([], snapshot, stats=dict(stats), stopped=True)
        timings["targets"] = round(time.perf_counter() - started, 3)
        restoring = [
            target for target in targets if target.reason in {"junk", "missing", "descriptor"}
        ]
        sources = ordered_sources(settings.genre_restore_sources)
        mark = time.perf_counter()
        musicbrainz = (
            _MusicBrainzSource(session, restoring, policy, None if records_only else lookup)
            if "musicbrainz" in sources and restoring
            else None
        )
        timings["musicbrainz_read"] = round(time.perf_counter() - mark, 3)
        mark = time.perf_counter()
        needs_history = losing or (
            bool(restoring) and ("backups" in sources or "mirrors" in sources)
        )
        journal = (
            JournalIndex.load(session, is_cancelled=is_cancelled)
            if needs_history
            else JournalIndex()
        )
        history = former_paths(session, [target.record_id for target in restoring])
        artists = artist_genre_counts(session, policy)
        library = {
            genre_key(value): count
            for spelling, count in cached_genre_counts(session, policy.junk).items()
            for value in policy.parts(spelling)
        }
        timings["journal_read"] = round(time.perf_counter() - mark, 3)
        stats["journal_events"] = journal.events
    roots = () if records_only else mirror_roots_of(settings)
    rows: list[PlanRow] = []
    total = len(targets)
    stopped = False

    def earliest_path(target: RepairTarget) -> str:
        known = history.get(target.record_id, [])
        write = journal.earliest_of([target.path, *known])
        if write is not None:
            return write.source
        return known[0] if known else target.path

    def backup_value(target: RepairTarget) -> SourceValue:
        write = journal.earliest_of([target.path, *history.get(target.record_id, [])])
        if write is None:
            stats["backups_no_write"] += 1
            return SourceValue("backups", None, {})
        detail: dict[str, Any] = {
            "kind": "journal",
            "operation_id": write.operation_id,
            "backup": write.backup,
        }
        if write.has_before_state:
            stats["backups_before_state"] += 1
            return SourceValue("backups", write.before_genre, detail)
        if records_only:
            return SourceValue("backups", None, detail)
        if not write.backup:
            stats["backups_unnamed"] += 1
            return SourceValue("backups", None, detail)
        state, genre = _read_genre(reader, Path(write.backup))
        stats[f"backups_file_{state}"] += 1
        return SourceValue("backups", genre, {**detail, "kind": "backup_file", "read": state})

    def mirror_value(target: RepairTarget) -> SourceValue:
        if not roots:
            return SourceValue("mirrors", None, {})
        tried: list[str] = []
        for path in dict.fromkeys([earliest_path(target), target.path]):
            for root, mirror in mirror_paths(path, roots):
                if mirror in tried:
                    continue
                tried.append(mirror)
                state, genre = _read_genre(reader, Path(mirror))
                stats[f"mirrors_{state}"] += 1
                if state == "found" and normalised_value(genre, policy) is not None:
                    return SourceValue(
                        "mirrors",
                        genre,
                        {"kind": "mirror", "mirror": root.mirror_root, "path": mirror},
                    )
        return SourceValue("mirrors", None, {"kind": "mirror", "tried": len(tried)})

    readers: dict[str, Callable[[RepairTarget], SourceValue]] = {
        "backups": backup_value,
        "mirrors": mirror_value,
    }

    def chooser(target: RepairTarget) -> Callable[[tuple[str, ...]], str]:
        """The most applicable of several genres for one file: MusicBrainz's support for the
        recording and release first, then the artist's other files, then the library."""

        brainz = musicbrainz.weights(target) if musicbrainz is not None else {}
        artist = artists.get(folded_text(target.artist or ""), {})

        def choose(parts: tuple[str, ...]) -> str:
            return max(parts, key=lambda value: _support(value, brainz, artist, library))

        return choose

    def applicability(target: RepairTarget, parts: tuple[str, ...]) -> dict[str, Any]:
        brainz = musicbrainz.weights(target) if musicbrainz is not None else {}
        artist = artists.get(folded_text(target.artist or ""), {})
        ordered = sorted(
            parts, key=lambda value: _support(value, brainz, artist, library), reverse=True
        )
        basis = (
            "musicbrainz"
            if any(brainz.get(genre_key(value)) for value in parts)
            else "artist"
            if any(artist.get(genre_key(value)) for value in parts)
            else "library"
        )
        return {
            "kind": "most_applicable",
            "basis": basis,
            "order": ordered,
            "support": {
                value: {
                    "musicbrainz": brainz.get(genre_key(value), 0),
                    "artist_files": artist.get(genre_key(value), 0),
                    "library_files": library.get(genre_key(value), 0),
                }
                for value in parts
            },
        }

    def restored(target: RepairTarget, *, skip_descriptors: bool) -> GenreChoice:
        choose = chooser(target)
        values: list[SourceValue] = []
        for source in sources:
            if source == "musicbrainz":
                value = musicbrainz.value(target) if musicbrainz is not None else None
            else:
                value = readers[source](target)
            if value is None:
                continue
            if skip_descriptors and (
                policy.is_descriptor(value.raw) or policy.is_content_label(value.raw)
            ):
                value = SourceValue(value.source, None, {**dict(value.detail), "skipped": "label"})
            values.append(value)
            usable = normalised_value(value.raw, policy, choose)
            if not compare_sources and usable is not None and placeholder_genre(usable) != "other":
                break
        return choose_genre(values, policy, choose)

    def plan_one(target: RepairTarget) -> PlanRow:
        found = target.classification or policy.classify(
            target.genre, album=target.album, title=target.title
        )
        several = policy.values == "multiple"
        if target.reason in {"spelling", "merge"}:
            source = SPELLING_SOURCE if target.reason == "spelling" else "merge"
            return PlanRow(
                target,
                found.target,
                source,
                {"kind": source, "note": found.note},
                values=list(found.values),
            )
        if target.reason in {"list", "holiday"}:
            parts = found.values
            if found.target is not None and not found.needs_several:
                evidence: dict[str, Any] = {"kind": target.reason, "note": found.note}
                return PlanRow(target, found.target, "value", evidence, values=[found.target])
            ordered = applicability(target, parts)
            if found.needs_several:
                # 0.8.36 part LM: written as several genres (rule dp). A joined value's
                # genres go most applicable first; a file's separate genres keep its order.
                values = (
                    list(ordered["order"])
                    if target.reason == "list" and len(target.genres) <= 1
                    else list(parts)
                )
                return PlanRow(
                    target, values[0], "value", {**ordered, "note": found.note}, values=values
                )
            best = chooser(target)(parts)
            # One genre per track: the most applicable; the pre-review may pick another.
            return PlanRow(
                target,
                best,
                "value",
                {**ordered, "note": found.note},
                values=[best],
                choices=[value for value in parts if value != best],
            )
        if target.reason == "refused":
            # 0.8.23 (decade genres): the rules would change the value's letters or
            # digits; reported, never written.
            return PlanRow(
                target,
                None,
                "none",
                {"kind": "refused", "note": found.note},
                values=list(found.values),
                held="refused",
            )
        if target.reason == "descriptor":
            descriptor = found.values[0] if found.values else str(target.genre)
            choice = restored(target, skip_descriptors=True)
            if choice.value is None:
                if descriptor != target.genre:
                    # No style: the descriptor stays, in its most common spelling.
                    return PlanRow(
                        target,
                        descriptor,
                        SPELLING_SOURCE,
                        {"kind": "spelling", "note": "no style found; the most common spelling"},
                        list(choice.considered),
                        values=[descriptor],
                    )
                return PlanRow(
                    target, None, "none", {"note": "no style found"}, list(choice.considered)
                )
            if several and policy.descriptor_mode == "add_style":
                # Rule (dq): the descriptor keeps its place and the style is added beside it
                # (0.8.36 part LM: written as two genres).
                kept = [
                    value for value in found.values if genre_key(value) != genre_key(choice.value)
                ]
                values = [*(kept or [descriptor]), choice.value]
                return PlanRow(
                    target,
                    values[0],
                    choice.source,
                    {**dict(choice.detail), "style": choice.value},
                    list(choice.considered),
                    values=values,
                )
            return PlanRow(
                target,
                choice.value,
                choice.source,
                {**dict(choice.detail), "style": choice.value},
                list(choice.considered),
                values=[choice.value],
            )
        # junk or missing: the most applicable real genre; under multiple the file's own real
        # genres stay beside it (0.8.36 part LM), and the evidence's other genres are offered
        # in the pre-review (choices).
        choice = restored(target, skip_descriptors=False)
        kept_parts = list(found.values) if target.reason == "junk" else []
        if choice.value is None and target.reason == "junk" and kept_parts:
            if several:
                return PlanRow(
                    target,
                    kept_parts[0],
                    JUNK_REMOVED,
                    {"kind": JUNK_REMOVED, "parts": kept_parts},
                    list(choice.considered),
                    values=kept_parts,
                )
            best = kept_parts[0] if len(kept_parts) == 1 else chooser(target)(tuple(kept_parts))
            return PlanRow(
                target,
                best,
                JUNK_REMOVED,
                {"kind": JUNK_REMOVED, "parts": kept_parts},
                list(choice.considered),
                values=[best],
                more_genres_possible=len(kept_parts) > 1,
                choices=[value for value in kept_parts if value != best],
            )
        if choice.value is None:
            return PlanRow(
                target, None, choice.source, dict(choice.detail), list(choice.considered)
            )
        values = [choice.value]
        if several:
            values.extend(
                value for value in kept_parts if genre_key(value) != genre_key(choice.value)
            )
        offered = _evidence_genres(choice, policy)
        taken = {genre_key(value) for value in values}
        choices = [value for value in offered if genre_key(value) not in taken]
        return PlanRow(
            target,
            choice.value,
            choice.source,
            dict(choice.detail),
            list(choice.considered),
            values=values,
            more_genres_possible=bool(choices),
            choices=choices,
        )

    mark = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 16))) as pool:
        chunk = 256
        for start in range(0, total, chunk):
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            batch = targets[start : start + chunk]
            rows.extend(pool.map(plan_one, batch))
            if progress is not None:
                progress(min(start + chunk, total), total, "planning")
    timings["sources"] = round(time.perf_counter() - mark, 3)
    stats["not_reached"] = total - len(rows)
    if losing and not stopped and not journal.stopped:
        mark = time.perf_counter()
        stopped = _plan_lost_genres(
            session_factory,
            settings,
            rows,
            journal,
            stats,
            paths=paths,
            reader=(lambda _path: ()) if records_only else loss_reader,
            is_cancelled=is_cancelled,
        )
        timings["genre_loss"] = round(time.perf_counter() - mark, 3)
    stopped = stopped or journal.stopped
    timings["total"] = round(time.perf_counter() - started, 3)
    if musicbrainz is not None:
        stats["mirror_lookups"] = musicbrainz.lookups
    return GenreRepairPlan(
        rows=rows, settings=snapshot, timings=timings, stats=dict(stats), stopped=stopped
    )


LOST_REASON: Final = "lost"
# A lost row whose first genre changed since its earliest write, under genre_loss_restore =
# collapsed: listed, not proposed (a later write may have changed the genre on purpose).
REPLACED_HELD: Final = "replaced"


def _plan_lost_genres(
    session_factory: sessionmaker[Session],
    settings: Any,
    rows: list[PlanRow],
    journal: JournalIndex,
    stats: Counter[str],
    *,
    paths: Sequence[str] | None,
    reader: Callable[[Path], tuple[str, ...]] | None,
    is_cancelled: Callable[[], bool] | None,
) -> bool:
    """Add the genre-loss audit's files to the plan (0.8.37 part QX); True when it stopped.

    A file another rule already plans keeps that row: its lost genres join the row's choices,
    which the pre-review may add. Any other file gets a ``lost`` row whose values are the
    genres its earliest backup held, in their order, then the genres it holds now."""

    from beatneat.application import genre_loss

    report = genre_loss.find_genre_losses(
        session_factory,
        settings,
        journal=journal,
        paths=paths,
        reader=reader or genre_loss.default_backup_reader,
        is_cancelled=is_cancelled,
    )
    planned = {row.target.record_id: row for row in rows}
    every = getattr(settings, "genre_loss_restore", "collapsed") == "all"
    for loss in report.losses:
        existing = planned.get(loss.record_id)
        if existing is not None:
            if existing.held is None and existing.proposed is not None:
                taken = {genre_key(value) for value in [*existing.values, *existing.choices]}
                extra = [value for value in loss.lost if genre_key(value) not in taken]
                if extra:
                    existing.choices.extend(extra)
                    existing.more_genres_possible = True
                    stats["lost_offered_beside"] += 1
            continue
        values = list(loss.restored)
        target = RepairTarget(
            loss.record_id,
            loss.path,
            loss.size_bytes,
            loss.modified_time_ns,
            loss.current[0] if loss.current else None,
            LOST_REASON,
            genres=loss.current,
        )
        held = None if loss.kind == genre_loss.COLLAPSED or every else REPLACED_HELD
        rows.append(
            PlanRow(
                target,
                values[0],
                "backups",
                {
                    "kind": LOST_REASON,
                    "loss": loss.kind,
                    "lost": list(loss.lost),
                    "before": list(loss.before),
                    "origin": loss.origin,
                    "operation_id": loss.write.operation_id,
                    "occurred_at": loss.write.occurred_at,
                    "tag_system": loss.write.tag_system,
                    "backup": loss.write.backup,
                },
                values=values,
                held=held,
            )
        )
        stats[f"lost_{loss.kind}"] += 1
    for key in ("backup_not_read", "backup_unreadable", "no_before_image"):
        if report.stats.get(key):
            stats[f"lost_{key}"] = int(report.stats[key])
    return report.stopped


def _evidence_genres(choice: GenreChoice, policy: GenrePolicy) -> list[str]:
    """Every genre the chosen source's evidence names, normalised, in its order: the chosen
    value's parts, then the genres its detail lists (MusicBrainz's genres of the recording
    and release)."""

    found: list[str] = []
    keys: set[str] = set()
    genres = choice.detail.get("genres") if isinstance(choice.detail, Mapping) else None
    names = [*choice.parts, *(genres if isinstance(genres, list) else [])]
    for name in names:
        for value in policy.parts(str(name)):
            key = genre_key(value)
            if key not in keys:
                keys.add(key)
                found.append(value)
    return found


def _support(
    value: str,
    brainz: Mapping[str, int],
    artist: Mapping[str, int],
    library: Mapping[str, int],
) -> tuple[int, int, int, str]:
    key = genre_key(value)
    return (brainz.get(key, 0), artist.get(key, 0), library.get(key, 0), value)


def disagreements(plan: GenreRepairPlan, policy: GenrePolicy, top: int = 20) -> dict[str, Any]:
    """Where MusicBrainz and the earliest backup both have a genre and they differ (needs a plan
    made with ``compare_sources``)."""

    pairs: Counter[tuple[str, str]] = Counter()
    both = 0
    for row in plan.rows:
        values = {item["source"]: item.get("value") for item in row.considered}
        brainz, backup = values.get("musicbrainz"), values.get("backups")
        if brainz and backup:
            both += 1
            if genre_key(str(brainz)) != genre_key(str(backup)):
                pairs[(str(brainz), str(backup))] += 1
    return {
        "both": both,
        "disagree": sum(pairs.values()),
        "top": [
            {"musicbrainz": brainz, "backup": backup, "files": count}
            for (brainz, backup), count in pairs.most_common(top)
        ],
    }


def page(
    rows: Sequence[PlanRow] | Sequence[Mapping[str, Any]],
    *,
    reasons: Sequence[str] | None = None,
    sources: Sequence[str] | None = None,
    group: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    """One page of a plan's rows (documents), filtered by reason and source, or the rows of one
    ``group`` (``group_of``)."""

    documents = [row.document() if isinstance(row, PlanRow) else dict(row) for row in rows]
    selected = [
        item
        for item in documents
        if (not reasons or item["reason"] in reasons)
        and (not sources or item["source"] in sources)
        and (group is None or group_of(item) == group)
    ]
    return len(selected), selected[offset : offset + limit]


# 0.9.9: the group of the listed rows that no preview takes (no source, or held).
LEFT_ALONE: Final = "left_alone"
GROUP_EXAMPLES: Final = 3


def group_of(row: Mapping[str, Any]) -> str:
    """The group a person decides on: the row's reason, or ``LEFT_ALONE`` for a row that a
    preview leaves out (the same test as the preview's)."""

    writable = row.get("proposed") and not row.get("held")
    return str(row["reason"]) if writable else LEFT_ALONE


def groups(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """What each group holds (0.9.9, the desktop's group cards): its files, their bytes (what
    their backups need), its commonest changes and where the genres come from, also for each
    source alone (``by_source``). Rows left alone say why instead (``held``, or ``no_source``)."""

    found: dict[str, dict[str, Any]] = {}
    changes: dict[tuple[str, str], Counter[tuple[tuple[str, ...], tuple[str, ...]]]] = {}
    for row in rows:
        key = group_of(row)
        entry = found.setdefault(
            key, {"files": 0, "bytes": 0, "sources": {}, "by_source": {}, "held": {}}
        )
        size = int(row.get("size_bytes") or 0)
        entry["files"] += 1
        entry["bytes"] += size
        if key == LEFT_ALONE:
            why, where = str(row.get("held") or "no_source"), entry["held"]
        else:
            why, where = str(row["source"]), entry["sources"]
            current = tuple(map(str, row.get("current_genres") or ())) or (
                (str(row["current"]),) if row.get("current") else ()
            )
            changes.setdefault((key, why), Counter())[
                (current, tuple(map(str, row["values"])))
            ] += 1
            part = entry["by_source"].setdefault(why, {"files": 0, "bytes": 0})
            part["files"] += 1
            part["bytes"] += size
        where[why] = where.get(why, 0) + 1
    for key, entry in found.items():
        every: Counter[tuple[tuple[str, ...], tuple[str, ...]]] = Counter()
        for source, part in entry["by_source"].items():
            every.update(changes[key, source])
            part["examples"] = _examples(changes[key, source])
        entry["examples"] = _examples(every)
    return found


def _examples(
    changes: Counter[tuple[tuple[str, ...], tuple[str, ...]]],
) -> list[dict[str, Any]]:
    return [
        {"current": list(current), "values": list(values), "files": files}
        for (current, values), files in changes.most_common(GROUP_EXAMPLES)
    ]


__all__ = [
    "DEFAULT_WORKERS",
    "GROUP_EXAMPLES",
    "JUNK_REMOVED",
    "LEFT_ALONE",
    "EarliestWrite",
    "GenreRepairPlan",
    "JournalIndex",
    "MirrorLookup",
    "PlanRow",
    "RepairTarget",
    "default_genre_reader",
    "disagreements",
    "former_paths",
    "group_of",
    "groups",
    "mirror_roots_of",
    "musicbrainz_provider",
    "page",
    "plan_genre_repair",
    "select_targets",
    "settings_snapshot",
]
