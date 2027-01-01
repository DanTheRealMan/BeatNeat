"""Read-only artist-name model: identities, canonical spellings and variants (0.7.46).

The model is built from four read-only sources:

- the library: every current inventory row's artist and album-artist spelling, outside the
  folders managed by hand, counted per field (:func:`read_library_spellings`);
- Plex: the configured music library's artist items with their agent guids (``plex://artist``);
- MusicBrainz: the artist a file's research identified (the current run's approved or best
  MusicBrainz recording; its first artist identity counts when its credited or canonical name is
  the file's spelling, :func:`read_research_evidence`) and the local alias graph
  (``provider_artist_aliases``, name -> unique artist id, :func:`read_alias_graph`);
- the artist-name authority: user overrides and recorded canonical spellings.

:func:`build_model` then groups the spellings into identities (``domain/artist_names``), chooses
each identity's canonical spelling and classifies every variant: ``auto`` (look-alikes, case,
typography, "The", "&"/"and", spacing; no research needed), ``featured`` (a featured or "with"
credit; album artist -> the primary act, track artist per the featured-artist setting),
``review`` (an alias, a typo or diacritics with proof, or an accompaniment credit), and the
identity states ``needs_decision`` and ``keep_separate``. Nothing here writes.

0.8.35 (part QB): every loop over the library's rows, the research candidates, the alias graph
and the identities calls ``gui_yield.pause_for_gui`` (in the desktop a worker builds the model
beside the window, and a busy GUI thread gets the interpreter lock: the build held it for up to
0.8 s at a time). The research evidence reads each chosen recording's result by its unique
index (a join with the wanted pairs) instead of a row-value ``IN`` list the planner answered
through the external-id index: 83,000 pairs in seconds instead of minutes on production.
"""

from __future__ import annotations

import json
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import (
    Callable,
    Collection,
    Container,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from os.path import dirname
from typing import Any, Final, Literal, cast

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import gui_yield
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.check_steps import CheckSteps
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.parallel_work import ordered_map
from beatneat.application.worker_reads import read_connection, slice_processes, worker_database
from beatneat.db.artist_name_repository import AuthorityEntry
from beatneat.db.compressed_text import sql_text
from beatneat.db.inventory_scope import library_sql
from beatneat.db.left_out_files import LeftOutFiles, left_out_files
from beatneat.domain.artist_alphabet import alphabet_before_plex
from beatneat.domain.artist_names import (
    NO_PREFERRED_SPELLINGS,
    STATUS_REASONS,
    ArtistField,
    CanonicalDecision,
    CanonicalPreference,
    ChosenSpelling,
    FeaturedCredit,
    MusicBrainzArtist,
    PlexArtistItem,
    PreferredSpellings,
    VariantClass,
    artist_spelling_key,
    choose_canonical,
    chosen_spelling,
    clean_spelling,
    featured_target,
    has_lookalikes,
    identity_id,
    is_multi_valued,
    loose_spelling_key,
    split_accompaniment,
    split_featured_credit,
    variant_kinds,
)

# 0.8.x (unreleased; part Z): a provider payload is text or compressed.
_PAYLOAD = sql_text("payload")
_RESULT_PAYLOAD = sql_text("result.payload")

FeaturedPolicy = Literal["primary_only", "include_featured"]
JoinStyle = Literal["feat.", "featuring", "ft."]

# The research candidates whose provider recording id is a MusicBrainz recording.
MUSICBRAINZ_CANDIDATE_PROVIDERS: Final = ("acoustid+musicbrainz", "musicbrainz-deep-research")
_UNUSABLE_STATES: Final = ("unavailable", "error")
_BATCH: Final = 500
# 0.9.10: a check says how far it is, and sees Cancel, after this many rows of one read.
_STEP_ROWS: Final = 500
# 0.9.11: the rows that one of several reads side by side takes at a time.
_LANE_ROWS: Final = 250
FIELDS: Final[tuple[ArtistField, ...]] = ("album_artist", "artist")

VARIANT_REASONS: Final[Mapping[str, str]] = {
    **STATUS_REASONS,
    "distinct_musicbrainz_artist": (
        "Research links the files of this spelling to another MusicBrainz artist than the "
        "identity's; it is kept apart."
    ),
    "featured_credit_is_own_artist": (
        "Plex or MusicBrainz lists this featured or guest credit as an artist of its own; it is "
        "kept apart."
    ),
    "accompaniment_is_own_artist": (
        "Plex or MusicBrainz lists this band or orchestra credit as an artist of its own; it is "
        "kept apart."
    ),
    "accompaniment_unproven": (
        "A band or orchestra credit ('& His Orchestra') can be its own act; nothing proves it "
        "is the leader. Review it."
    ),
    "musicbrainz_alias": (
        "MusicBrainz (research or the local alias graph) names this spelling as the same "
        "artist; an alias or a typo needs review."
    ),
    "diacritics_differ": (
        "The spellings differ only in diacritics, which is not auto-safe; review it."
    ),
}


# -- library ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LibraryRow:
    record_id: int
    path: str
    artist: str | None
    album_artist: str | None
    run_id: str | None


@dataclass(slots=True)
class LibrarySpellings:
    """Every artist and album-artist spelling of current inventory rows (manual lane excluded)."""

    rows: list[LibraryRow]
    counts: dict[ArtistField, Counter[str]]
    rows_by_value: dict[tuple[ArtistField, str], list[int]]
    manual_lane_rows: int = 0
    multi_valued: int = 0
    # 0.9.9: files that are not compared: the last scan could not read them, or a tag of theirs
    # names several artists.
    unread: int = 0
    multi_valued_files: int = 0
    # 0.9.10: files that the last scan could not reach, and those that are no longer there.
    left_out: LeftOutFiles = field(default_factory=LeftOutFiles)

    def paths_for(self, field_name: ArtistField, value: str) -> list[str]:
        return [self.rows[index].path for index in self.rows_by_value.get((field_name, value), [])]


def count_library_songs(session_factory: sessionmaker[Session]) -> int:
    """0.9.10: the songs :func:`read_library_spellings` goes through (a check's scale)."""

    with session_factory() as session:
        library, values = library_sql(session, intake=True)
        return int(
            session.scalar(
                text(f"SELECT count(*) FROM inventory_records WHERE {library}"),  # nosec B608
                values,
            )
            or 0
        )


def read_library_spellings(
    session_factory: sessionmaker[Session],
    *,
    intake_folders: Sequence[str],
    is_cancelled: Callable[[], bool] | None = None,
    steps: CheckSteps | None = None,
) -> LibrarySpellings:
    """One read of the inventory: every row's artist and album-artist spelling. A file that the
    last scan could not read or reach is counted; one that is gone is no part of the library."""

    with session_factory() as session:
        left_out = left_out_files(session)
        library, values = library_sql(session, intake=True)
        result = session.execute(
            text(f"{_LIBRARY_COLUMNS} WHERE {library}"),  # nosec B608 # bound values
            values,
        )

        def records() -> Iterator[LibraryRecord]:
            for number, row in enumerate(result):
                gui_yield.pause_for_gui()
                if is_cancelled is not None and number % 10_000 == 0 and is_cancelled():
                    break
                if steps is not None and number % _STEP_ROWS == 0:
                    steps.at(number, steps.songs)
                yield cast(LibraryRecord, tuple(row))

        library_rows = library_spellings(records(), intake_folders=intake_folders)
    library_rows.left_out = left_out
    return library_rows


# A row of the inventory: ID, path, artist, album artist, current research run, status.
LibraryRecord = tuple[int, str, str | None, str | None, str | None, str]
_LIBRARY_COLUMNS: Final = (
    "SELECT id, path, artist, album_artist, current_identification_run_id, status "
    "FROM inventory_records"
)


def read_library_records(
    session_factory: sessionmaker[Session],
    record_ids: Sequence[int],
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[LibraryRecord]:
    """The rows of these files that are part of the library (:func:`read_library_spellings`
    reads every one), several batches at once: on a cold start each row waits for the disk."""

    def read(batch: Sequence[int]) -> list[LibraryRecord]:
        with session_factory() as session:
            library, values = library_sql(session, intake=True)
            found = session.execute(
                text(
                    f"{_LIBRARY_COLUMNS} WHERE id IN "  # nosec B608 # bound values
                    f"(SELECT value FROM json_each(:record_ids)) AND {library}"
                ),
                {**values, "record_ids": json.dumps(list(batch))},
            )
            return [cast(LibraryRecord, tuple(row)) for row in found]

    ordered = sorted(set(record_ids))
    batches = [ordered[start : start + _LANE_ROWS] for start in range(0, len(ordered), _LANE_ROWS)]
    return [record for found in ordered_reads(read, batches, stop=is_cancelled) for record in found]


def library_spellings(
    records: Iterable[LibraryRecord],
    *,
    intake_folders: Sequence[str],
    values: Container[str] | None = None,
) -> LibrarySpellings:
    """The artist and album-artist spellings of ``records`` (only ``values``, when given: of the
    others not every file is there)."""

    rows: list[LibraryRow] = []
    counts: dict[ArtistField, Counter[str]] = {"artist": Counter(), "album_artist": Counter()}
    by_value: dict[tuple[ArtistField, str], list[int]] = defaultdict(list)
    manual = multi = multi_files = unread = 0

    @lru_cache(maxsize=1024)
    def in_intake(folder: str) -> bool:
        return is_manual_lane(folder, intake_folders)

    for record_id, path, artist, album_artist, run_id, status in records:
        if in_intake(dirname(str(path))):
            manual += 1
            continue
        if status == "error" or (status == "pending" and not (artist or album_artist)):
            unread += 1
            continue
        row = LibraryRow(
            record_id=int(record_id),
            path=str(path),
            artist=clean_spelling(artist) or None,
            album_artist=clean_spelling(album_artist) or None,
            run_id=None if run_id is None else str(run_id),
        )
        index = len(rows)
        rows.append(row)
        multi_files += is_multi_valued(row.artist) or is_multi_valued(row.album_artist)
        for field_name, value in (("artist", row.artist), ("album_artist", row.album_artist)):
            if not value:
                continue
            if is_multi_valued(value):
                multi += 1
                continue
            if values is not None and value not in values:
                continue
            counts[field_name][value] += 1  # type: ignore[index]
            by_value[(field_name, value)].append(index)  # type: ignore[index]
    return LibrarySpellings(
        rows=rows,
        counts=counts,
        rows_by_value=dict(by_value),
        manual_lane_rows=manual,
        multi_valued=multi,
        unread=unread,
        multi_valued_files=multi_files,
    )


# -- MusicBrainz --------------------------------------------------------------------------------


@dataclass(slots=True)
class ResearchEvidence:
    """MusicBrainz artist ids research gave the files of each artist spelling."""

    by_value: dict[str, Counter[str]] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    rows_with_research: int = 0
    rows_read: int = 0
    # 0.9.8: the artist research gave the files of a spelling it names another way ("Tikhiy
    # Lis" files research calls "Тихий Лис"): proof of who those files are, for artist names in
    # your own alphabet only.
    other: dict[str, Counter[str]] = field(default_factory=dict)
    # 0.9.8: the artist research gave each file (record ID), under any name.
    row_ids: dict[int, str] = field(default_factory=dict)
    # 0.9.11: MusicBrainz's name of a spelling's artist in the research of its own files, so the
    # answer about one artist doesn't depend on the files of the others.
    named: dict[str, dict[str, Counter[str]]] = field(default_factory=dict)

    def name_of(self, artist_id: str, spellings: Iterable[str]) -> str | None:
        """MusicBrainz's name of ``artist_id``: the one most files of ``spellings`` have, else
        the one most files of the library have."""

        own: Counter[str] = Counter()
        for value in spellings:
            own.update(self.named.get(value, {}).get(artist_id, {}))
        return most_common_name(own) or self.names.get(artist_id)


@gui_yield.pausing_sql_reads
def read_research_evidence(
    session_factory: sessionmaker[Session],
    rows: Sequence[LibraryRow],
    *,
    steps: CheckSteps | None = None,
) -> ResearchEvidence:
    """For each row with a current run, its research's MusicBrainz artist (when it agrees).

    The candidate is the run's applied or selected MusicBrainz recording, else its best-ranked
    one. Its first artist identity is evidence for the file's track-artist spelling only when its
    credited or canonical name has the same :func:`artist_spelling_key`: research and the tag
    then agree that this spelling is that MusicBrainz artist.
    """

    wanted = _with_research(rows)
    researched: dict[int, ResearchedArtist] = {}
    done = 0
    batches = [wanted[start : start + _BATCH] for start in range(0, len(wanted), _BATCH)]
    for batch, found in zip(
        batches, _researched_artists(session_factory, batches, len(wanted), steps), strict=False
    ):
        researched.update(found)
        done += len(batch)
        if steps is not None:
            steps.at(done, len(wanted))
    if steps is not None:
        steps.stop_if_cancelled()
    return research_evidence(rows, researched)


def _with_research(rows: Iterable[LibraryRow]) -> list[LibraryRow]:
    wanted: list[LibraryRow] = []
    for row in rows:
        gui_yield.pause_for_gui()
        if row.run_id and row.artist and not is_multi_valued(row.artist):
            wanted.append(row)
    return wanted


def read_researched_artists(
    session_factory: sessionmaker[Session],
    rows: Iterable[LibraryRow],
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[int, ResearchedArtist]:
    """What :func:`read_research_evidence` reads, for a few files (0.9.11)."""

    wanted = _with_research(rows)
    batches = [wanted[start : start + _LANE_ROWS] for start in range(0, len(wanted), _LANE_ROWS)]
    found: dict[int, ResearchedArtist] = {}
    steps = CheckSteps(is_cancelled=is_cancelled)
    for part in _researched_artists(session_factory, batches, len(wanted), steps):
        found.update(part)
    return found


def research_evidence(
    rows: Iterable[LibraryRow], researched: Mapping[int, ResearchedArtist]
) -> ResearchEvidence:
    """The evidence for ``rows`` from what their research chose (pure)."""

    evidence = ResearchEvidence()
    names: dict[str, Counter[str]] = defaultdict(Counter)
    for row in _with_research(rows):
        evidence.rows_read += 1
        identity = researched.get(row.record_id)
        if identity is None:
            continue
        artist_id, credited, canonical = identity
        value = str(row.artist)
        evidence.row_ids[row.record_id] = artist_id
        key = artist_spelling_key(value)
        if key and key in {artist_spelling_key(credited), artist_spelling_key(canonical)}:
            evidence.by_value.setdefault(value, Counter())[artist_id] += 1
            evidence.rows_with_research += 1
            if canonical:
                names[artist_id][canonical] += 1
                own = evidence.named.setdefault(value, {})
                own.setdefault(artist_id, Counter())[canonical] += 1
        elif key:
            evidence.other.setdefault(value, Counter())[artist_id] += 1
    for artist_id, counts in names.items():
        gui_yield.pause_for_gui()
        evidence.names[artist_id] = str(most_common_name(counts))
    return evidence


# The first artist of a file's research: MusicBrainz ID, credited name, MusicBrainz's name.
ResearchedArtist = tuple[str, str | None, str | None]


def _researched_artists(
    session_factory: sessionmaker[Session],
    batches: Sequence[Sequence[LibraryRow]],
    files: int,
    steps: CheckSteps | None,
) -> Iterator[dict[int, ResearchedArtist]]:
    """The answers of :func:`_research_of` for each batch, in order, several at once (0.9.11).

    The documents lie all over the database: on a cold start nearly all of the time is waiting
    for the disk (78,000 of them one after the other: two minutes). The whole library is read
    in worker processes, a few artists' files on threads of this one."""

    asked = [[(row.record_id, str(row.run_id)) for row in batch] for batch in batches]
    stop = None if steps is None else steps.is_cancelled
    database = worker_database(session_factory)
    processes = slice_processes(files)
    if database is not None and processes > 1:
        return ordered_map(
            partial(_research_in_worker, database),
            asked,
            processes=processes,
            chunk_size=1,
            pause=gui_yield.pause_for_gui,
            should_stop=stop,
        )
    return ordered_reads(
        partial(_research_here, session_factory),
        asked,
        thread_name_prefix="artist-research",
        stop=stop,
    )


def _research_in_worker(
    database: str, files: Sequence[tuple[int, str]]
) -> dict[int, ResearchedArtist]:
    with read_connection(database) as connection:
        return _research_of(connection.execute, files)


def _research_here(
    session_factory: sessionmaker[Session], files: Sequence[tuple[int, str]]
) -> dict[int, ResearchedArtist]:
    with session_factory() as session:
        return _research_of(
            lambda statement, values: session.execute(text(statement), values), files
        )


def _research_of(
    execute: Callable[[str, dict[str, str]], Iterable[Any]], files: Sequence[tuple[int, str]]
) -> dict[int, ResearchedArtist]:
    """The first artist of the recording that each file's current research chose: record ID ->
    (MusicBrainz artist ID, credited name, MusicBrainz's name). ``files``: (record ID, run)."""

    providers = ",".join(f"'{provider}'" for provider in MUSICBRAINZ_CANDIDATE_PROVIDERS)
    chosen: dict[int, tuple[tuple[int, int, int], str, str]] = {}
    found: dict[tuple[str, str], ResearchedArtist] = {}
    # CROSS JOIN: from the files to their candidates, never over every candidate.
    for record_id, run_id, recording_id, status, rank, number in execute(
        "SELECT c.inventory_record_id, c.identification_run_id, "  # nosec B608
        "c.provider_recording_id, c.status, c.rank, c.rowid FROM json_each(:files) AS file "
        "CROSS JOIN identification_candidates AS c "
        "ON c.inventory_record_id = json_extract(file.value, '$[0]') "
        "AND c.identification_run_id = json_extract(file.value, '$[1]') "
        "AND c.status IN ('applied', 'selected', 'proposed') "
        f"WHERE c.provider IN ({providers}) AND c.provider_recording_id IS NOT NULL",
        {"files": json.dumps(files)},
    ):
        priority = {"applied": 0, "selected": 1}.get(str(status), 2)
        order = (priority, int(rank or 0), int(number))
        current = chosen.get(int(record_id))
        if current is None or order < current[0]:
            chosen[int(record_id)] = (order, str(run_id), str(recording_id))
    pairs = sorted({(run, recording) for _order, run, recording in chosen.values()})
    # The chosen recordings' results, by the (run, provider, kind, external id) unique index;
    # SQLite extracts the first artist, so the large documents stay in the database.
    for run_id, external_id, extracted in execute(
        "SELECT run, recording, json_extract(document, "  # nosec B608
        "'$.artist_identities[0].artist_id', '$.artist_identities[0].credited_name', "
        "'$.artist_identities[0].canonical_name') FROM (SELECT "
        "json_extract(wanted.value, '$[0]') AS run, "
        "json_extract(wanted.value, '$[1]') AS recording, "
        f"{_RESULT_PAYLOAD} AS document FROM json_each(:pairs) AS wanted "
        "CROSS JOIN provider_results AS result "
        "ON result.identification_run_id = json_extract(wanted.value, '$[0]') "
        "AND result.provider = 'musicbrainz' AND result.result_kind = 'recording' "
        "AND result.external_id = json_extract(wanted.value, '$[1]')) "
        "WHERE json_valid(document)",
        {"pairs": json.dumps(pairs)},
    ):
        artist_id, credited, canonical = json.loads(extracted)
        if isinstance(artist_id, str) and artist_id.strip() and len(artist_id) <= 128:
            found[(str(run_id), str(external_id))] = (
                artist_id.strip(),
                credited if isinstance(credited, str) else None,
                canonical if isinstance(canonical, str) else None,
            )
    return {
        record_id: identity
        for record_id, (_order, run, recording) in chosen.items()
        if (identity := found.get((run, recording))) is not None
    }


def alias_graph_key(value: str) -> str:
    """The alias graph's normalized name (``identification_repository``'s alias key)."""

    normalized = (
        unicodedata.normalize("NFKC", value).casefold().replace("&", " and ").replace("+", " and ")
    )
    return "".join(character for character in normalized if character.isalnum())


@dataclass(slots=True)
class AliasGraph:
    """The local MusicBrainz alias graph: normalized name -> artist ids."""

    ids_by_alias: dict[str, frozenset[str]] = field(default_factory=dict)

    def unique_artist(self, name: str | None) -> str | None:
        ids = self.ids_by_alias.get(alias_graph_key(name or ""), frozenset())
        return next(iter(ids)) if len(ids) == 1 else None


def read_alias_graph(
    session_factory: sessionmaker[Session],
    names: Iterable[str] | None = None,
    *,
    steps: CheckSteps | None = None,
) -> AliasGraph:
    """Load the alias graph (only the given names' entries when ``names`` is given)."""

    found: dict[str, set[str]] = defaultdict(set)
    statement = (
        "SELECT provider_artist_id, normalized_alias FROM provider_artist_aliases "
        "WHERE provider = 'musicbrainz'"
    )
    values: dict[str, str] = {}
    if names is not None:
        # 0.9.11: these names only, by the index of the names (224,000 rows on production).
        wanted = sorted({alias_graph_key(name) for name in names} - {""})
        statement += " AND normalized_alias IN (SELECT value FROM json_each(:names))"
        values["names"] = json.dumps(wanted)
    with session_factory() as session:
        for number, (artist_id, normalized) in enumerate(session.execute(text(statement), values)):
            gui_yield.pause_for_gui()
            if steps is not None and number % _STEP_ROWS == 0:
                steps.stop_if_cancelled()
                steps.at(0)  # still going on; how many names there are isn't known
            found[str(normalized)].add(str(artist_id))
    ids_by_alias: dict[str, frozenset[str]] = {}
    for key, ids in found.items():
        gui_yield.pause_for_gui()  # 224,000 names on production
        ids_by_alias[key] = frozenset(ids)
    return AliasGraph(ids_by_alias=ids_by_alias)


# -- the model ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VariantPlan:
    """One exact spelling of one field and what a unification writes for it."""

    field: ArtistField
    value: str
    files: int
    target: str | None
    variant_class: VariantClass
    kinds: tuple[str, ...]
    identity_key: str
    reasons: tuple[str, ...] = ()
    proof: tuple[str, ...] = ()

    @property
    def changes(self) -> bool:
        return self.target is not None and self.target != self.value

    def document(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "value": self.value,
            "files": self.files,
            "target": self.target,
            "class": self.variant_class,
            "kinds": list(self.kinds),
            "reasons": list(self.reasons),
            "reason_messages": [VARIANT_REASONS.get(code, code) for code in self.reasons],
            "proof": list(self.proof),
            "lookalike": has_lookalikes(self.value),
        }


# 0.8.59: equally common names are ordered by the names themselves, never by the order the
# library was read in (a scan reads each folder in the order the disk lists it, and that order
# differs between computers).
_TIE_ARTICLES: Final = ("the ", "a ", "an ")


def tie_order(name: str) -> tuple[str, str]:
    """The order of names with equal counts: casefolded without a leading article, then exact.

    "Kingsmen" and "The Kingsmen" both sort as "kingsmen", and then "Kingsmen" comes first.
    """

    folded = name.casefold()
    for article in _TIE_ARTICLES:
        if folded.startswith(article) and len(folded) > len(article):
            return folded[len(article) :].lstrip(), name
    return folded, name


def most_common_name(counts: Mapping[str, int]) -> str | None:
    """The name with the highest count; among equal counts the first in :func:`tie_order`."""

    if not counts:
        return None
    return min(counts.items(), key=lambda item: (-item[1], *tie_order(item[0])))[0]


def _ranked_ids(counts: Mapping[str, int]) -> list[tuple[str, int]]:
    """Ids by count, highest first, and by id among equal counts (never by insertion order)."""

    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


@dataclass(slots=True)
class IdentityAnalysis:
    """One artist identity: its spellings, canonical spelling, variants and Plex items."""

    key: str
    decision: CanonicalDecision
    spellings: Counter[str]
    field_counts: dict[ArtistField, Counter[str]]
    variants: list[VariantPlan] = field(default_factory=list)
    plex_items: list[tuple[PlexArtistItem, str]] = field(default_factory=list)
    musicbrainz_ids: Counter[str] = field(default_factory=Counter)
    # Distinct files (not tag values) carrying a spelling of the identity, and those an
    # auto/featured/review unification changes (set by build_model).
    distinct_files: int = 0
    distinct_changes: dict[str, int] = field(default_factory=dict)
    # 0.9.8: for an artist written in another alphabet than yours, its name in your alphabet or
    # why it keeps its own (``application/artist_alphabet.describe_alphabet``); None otherwise.
    alphabet: dict[str, Any] | None = None
    # 0.9.10: the spelling your preferred spellings give the artist, the identity keys they name
    # as this artist, and whether you picked a spelling yourself.
    listed: str | None = None
    one_artist: tuple[str, ...] = ()
    own_pick: bool = False

    @property
    def identity_id(self) -> str:
        return identity_id(self.key)

    @property
    def classes(self) -> list[str]:
        values: set[str] = set()
        if self.decision.status != "ok":
            values.add(self.decision.status)
        values.update(variant.variant_class for variant in self.variants)
        order = ("auto", "featured", "review", "needs_decision", "keep_separate")
        return [value for value in order if value in values]

    @property
    def primary_class(self) -> str | None:
        if self.decision.status != "ok":
            return self.decision.status
        for value in ("review", "featured", "auto"):
            if any(variant.variant_class == value for variant in self.variants):
                return value
        return None

    @property
    def tag_value_count(self) -> int:
        """Artist and album-artist tag values of the identity's plain spellings."""

        return sum(self.spellings.values())

    def tag_values_to_change(self, classes: Iterable[str] | None = None) -> int:
        """Tag values a unification of these classes (default auto and featured) writes."""

        selected = set(classes) if classes is not None else {"auto", "featured"}
        return sum(
            variant.files
            for variant in self.variants
            if variant.changes and variant.variant_class in selected
        )

    @property
    def reportable(self) -> bool:
        if self.variants:
            return True
        duplicates = sum(role == "duplicate" for _item, role in self.plex_items)
        return duplicates > 0 or (self.decision.status != "ok" and len(self.spellings) > 1)

    @property
    def display_name(self) -> str:
        if self.decision.canonical:
            return self.decision.canonical
        name = most_common_name(self.spellings)
        if name is not None:
            return name
        if self.plex_items:
            return self.plex_items[0][0].title
        return self.key

    def document(self) -> dict[str, Any]:
        decision = self.decision
        # 0.9.10: an artist of the band's preferred spellings: that spelling, whether you picked
        # another one instead, and the artist's identities (a pick can be any of their names).
        pair: dict[str, Any] = {}
        if self.listed:
            pair.update(preferred_spelling=self.listed, own_pick=self.own_pick)
        if self.one_artist or self.listed:
            pair["one_artist"] = [identity_id(key) for key in self.one_artist]
        return {
            **pair,
            "identity_id": self.identity_id,
            "key": self.key,
            "name": self.display_name,
            **decision.document(),
            "status_messages": [
                {"code": code, "message": VARIANT_REASONS.get(code, code)}
                for code in decision.reasons
            ],
            "class": self.primary_class,
            "classes": self.classes,
            "files": self.distinct_files,
            "files_to_change": self.distinct_changes.get("executable", 0),
            "files_to_change_by_class": {
                value: count
                for value, count in self.distinct_changes.items()
                if value != "executable"
            },
            "tag_values": self.tag_value_count,
            "tag_values_to_change": self.tag_values_to_change(),
            "spellings": [
                {
                    "value": value,
                    "files": count,
                    "artist_files": self.field_counts["artist"].get(value, 0),
                    "album_artist_files": self.field_counts["album_artist"].get(value, 0),
                    "canonical": value == decision.canonical,
                    "lookalike": has_lookalikes(value),
                }
                for value, count in sorted(
                    self.spellings.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "variants": [variant.document() for variant in self.variants],
            "plex_artists": [{**item.document(), "role": role} for item, role in self.plex_items],
            "musicbrainz_evidence": [
                {"artist_id": mbid, "files": count}
                for mbid, count in _ranked_ids(self.musicbrainz_ids)
            ],
            **({"alphabet": self.alphabet} if self.alphabet is not None else {}),
        }


@dataclass(slots=True)
class ArtistNameModel:
    """The library's artist identities and, per (field, spelling), what a unification writes."""

    identities: dict[str, IdentityAnalysis]
    targets: dict[tuple[ArtistField, str], VariantPlan]
    review_targets: dict[tuple[ArtistField, str], VariantPlan]
    library: LibrarySpellings
    plex_items: tuple[PlexArtistItem, ...]
    preference: CanonicalPreference
    featured_policy: FeaturedPolicy
    join_style: JoinStyle
    built_at: float = field(default_factory=time.time)
    performance: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, Any] = field(default_factory=dict)
    # 0.7.90 (ruling af): the band's preferred spellings (``artist_name_preferred_spellings``).
    preferred: PreferredSpellings = NO_PREFERRED_SPELLINGS
    # 0.9.8: with artist names in your own alphabet off, the files a confirmed conversion wrote
    # whose original name goes back (record ID -> field -> plan); no other file is planned.
    restore: dict[int, dict[ArtistField, VariantPlan]] = field(default_factory=dict)
    # 0.9.9: the rows of ``restore`` by identity (``files_by_spelling`` reads them once).
    _restored_rows: dict[str, set[int]] | None = field(default=None, repr=False, compare=False)

    def restored_rows(self, key: str) -> set[int]:
        """The library rows whose original name, of the identity ``key``, goes back."""

        if self._restored_rows is None:
            found: dict[str, set[int]] = {}
            if self.restore:
                for index, row in enumerate(self.library.rows):
                    for plan in self.restore.get(row.record_id, {}).values():
                        found.setdefault(plan.identity_key, set()).add(index)
            self._restored_rows = found
        return self._restored_rows.get(key, set())

    def target_for(self, field_name: ArtistField, value: str | None) -> VariantPlan | None:
        clean = clean_spelling(value)
        if not clean:
            return None
        known = self.targets.get((field_name, clean))
        if known is not None:
            return known
        return self.plan_value(field_name, clean, files=0)

    def plan_value(self, field_name: ArtistField, value: str, *, files: int) -> VariantPlan | None:
        """The plan for a spelling the model did not count (a file read since the audit)."""

        if is_multi_valued(value):
            return None
        key = self.preferred.key(value)
        own = self.identities.get(key)
        credit = split_featured_credit(value)
        if credit is None or (own is not None and own.decision.plex_guid):
            if own is None or own.decision.canonical is None or own.decision.status != "ok":
                return None
            return _style_variant(own, field_name, value, files)
        primary = self.identities.get(self.preferred.key(credit.primary))
        if primary is None:
            return None
        return _featured_variant(
            primary,
            field_name,
            value,
            credit,
            files,
            policy=self.featured_policy,
            join_style=self.join_style,
            own_artist=False,
        )

    def review_target_for(
        self,
        field_name: ArtistField,
        value: str | None,
        keys: Collection[str] | None = None,
    ) -> VariantPlan | None:
        """What another artist that lists ``value`` as its alias or typo makes of it. 0.9.9: only
        an artist of ``keys`` counts, when they are given."""

        clean = clean_spelling(value)
        plan = self.review_targets.get((field_name, clean))
        if plan is None or keys is None or plan.identity_key in keys:
            return plan
        named = (self.identities.get(key) for key in keys)
        return next(
            (
                variant
                for identity in named
                if identity is not None
                for variant in identity.variants
                if variant.variant_class == "review"
                and (variant.field, variant.value) == (field_name, clean)
                and variant.target is not None
            ),
            None,
        )

    def files_by_spelling(
        self, identity: IdentityAnalysis, spellings: Iterable[str]
    ) -> dict[str, dict[str, int]]:
        """0.9.9: for each of ``spellings`` ("" stands for one that no file has yet) how many
        ``files`` have it, and how many a unification would change if the artist used it:
        ``to_change`` without the aliases, typos and accents, ``to_change_with_review`` with
        them. For the spelling in use ``to_change`` is the identity's own number."""

        found = self.library.rows_by_value
        own: dict[str, set[int]] = {}
        for field_name in FIELDS:
            for value in identity.field_counts[field_name]:
                own.setdefault(value, set()).update(found.get((field_name, value), ()))
        review: dict[str, set[int]] = {}
        credits: list[tuple[VariantPlan, FeaturedCredit]] = []
        for variant in identity.variants:
            if variant.variant_class == "review":
                review.setdefault(variant.value, set()).update(
                    found.get((variant.field, variant.value), ())
                )
            elif "featured_credit_is_own_artist" in variant.reasons:
                continue
            elif (credit := split_featured_credit(variant.value)) is not None:
                credits.append((variant, credit))
        # 0.9.8: the files whose original name goes back change whatever the spelling is.
        restored = self.restored_rows(identity.key)
        result: dict[str, dict[str, int]] = {}
        for spelling in spellings:
            changed = set(restored)
            for value, rows in own.items():
                if value != spelling:
                    changed |= rows
            for variant, credit in credits:
                target = featured_target(
                    credit,
                    spelling,
                    field_name=variant.field,
                    policy=self.featured_policy,
                    join_style=self.join_style,
                )
                if target != variant.value:
                    changed.update(found.get((variant.field, variant.value), ()))
            result[spelling] = {
                "files": len(own.get(spelling, ())),
                "to_change": len(changed),
                "to_change_with_review": len(
                    changed.union(*(rows for name, rows in review.items() if name != spelling))
                ),
            }
        return result

    def summary(self, identities: Iterable[IdentityAnalysis] | None = None) -> dict[str, Any]:
        selected = list(self.identities.values() if identities is None else identities)
        reportable = [identity for identity in selected if identity.reportable]
        class_identities: Counter[str] = Counter()
        class_values: Counter[str] = Counter()
        class_rows: dict[str, set[int]] = {}
        class_spellings: Counter[str] = Counter()
        kinds: Counter[str] = Counter()
        field_files: Counter[str] = Counter()
        sources: Counter[str] = Counter()
        for identity in reportable:
            gui_yield.pause_for_gui()
            for value in identity.classes:
                class_identities[value] += 1
            if identity.decision.source:
                sources[identity.decision.source] += 1
            for variant in identity.variants:
                class_spellings[variant.variant_class] += 1
                class_values[variant.variant_class] += variant.files
                class_rows.setdefault(variant.variant_class, set()).update(
                    self.library.rows_by_value.get((variant.field, variant.value), ())
                )
                if variant.changes and variant.variant_class in {"auto", "featured"}:
                    field_files[variant.field] += variant.files
                    kinds.update(variant.kinds)
        duplicates = sum(
            role == "duplicate" for identity in reportable for _item, role in identity.plex_items
        )
        return {
            "identities": len(selected),
            "reportable_identities": len(reportable),
            "class_identity_counts": dict(sorted(class_identities.items())),
            "class_spelling_counts": dict(sorted(class_spellings.items())),
            "class_file_counts": {name: len(rows) for name, rows in sorted(class_rows.items())},
            "class_tag_value_counts": dict(sorted(class_values.items())),
            "files_with_auto_or_featured_change": len(
                class_rows.get("auto", set()) | class_rows.get("featured", set())
            ),
            "auto_and_featured_tag_values_by_field": dict(sorted(field_files.items())),
            "auto_kind_counts": dict(sorted(kinds.items())),
            "canonical_source_counts": dict(sorted(sources.items())),
            "plex_duplicate_artist_items": duplicates,
        }


def _style_variant(
    identity: IdentityAnalysis, field_name: ArtistField, value: str, files: int
) -> VariantPlan | None:
    decision = identity.decision
    if decision.status != "ok" or decision.canonical is None:
        return VariantPlan(
            field=field_name,
            value=value,
            files=files,
            target=None,
            variant_class=decision.status if decision.status != "ok" else "needs_decision",
            kinds=(),
            identity_key=identity.key,
            reasons=decision.reasons,
        )
    if value == decision.canonical:
        return None
    try:
        kinds = variant_kinds(value, decision.canonical)
    except ValueError:
        if (
            artist_spelling_key(value) == identity.key
            or artist_spelling_key(decision.canonical) != identity.key
        ):
            return None
        # 0.7.90 (ruling af): a listed variant of the band's preferred spelling ("98 Degrees" for
        # "98°") is that identity's spelling, unified like any style variant. 0.9.8: a name in
        # another alphabet ("Тихий Лис" for "Tikhiy Lis") likewise.
        kinds = ("alphabet",) if decision.source == "alphabet" else ("preferred_spelling",)
    return VariantPlan(
        field=field_name,
        value=value,
        files=files,
        target=decision.canonical,
        variant_class="auto",
        kinds=kinds,
        identity_key=identity.key,
    )


def _featured_variant(
    primary: IdentityAnalysis,
    field_name: ArtistField,
    value: str,
    credit: FeaturedCredit,
    files: int,
    *,
    policy: FeaturedPolicy,
    join_style: JoinStyle,
    own_artist: bool,
) -> VariantPlan | None:
    decision = primary.decision
    if own_artist:
        return VariantPlan(
            field=field_name,
            value=value,
            files=files,
            target=None,
            variant_class="keep_separate",
            kinds=("featured",),
            identity_key=primary.key,
            reasons=("featured_credit_is_own_artist",),
        )
    if decision.status != "ok" or decision.canonical is None:
        return VariantPlan(
            field=field_name,
            value=value,
            files=files,
            target=None,
            variant_class=decision.status if decision.status != "ok" else "needs_decision",
            kinds=("featured",),
            identity_key=primary.key,
            reasons=decision.reasons,
        )
    target = featured_target(
        credit, decision.canonical, field_name=field_name, policy=policy, join_style=join_style
    )
    if target == value:
        return None
    return VariantPlan(
        field=field_name,
        value=value,
        files=files,
        target=target,
        variant_class="featured",
        kinds=("featured", credit.form),
        identity_key=primary.key,
    )


def plex_items_by_key(
    items: Sequence[PlexArtistItem],
) -> tuple[dict[str, list[PlexArtistItem]], dict[str, list[PlexArtistItem]]]:
    """Plex items by their own spelling key, and featured-credit items by their primary key."""

    own: dict[str, list[PlexArtistItem]] = defaultdict(list)
    featured: dict[str, list[PlexArtistItem]] = defaultdict(list)
    for item in items:
        gui_yield.pause_for_gui()
        key = artist_spelling_key(item.title)
        if key:
            own[key].append(item)
        credit = split_featured_credit(item.title)
        if credit is not None and item.agent_guid is None:
            primary = artist_spelling_key(credit.primary)
            if primary and primary != key:
                featured[primary].append(item)
    return own, featured


def build_model(
    *,
    library: LibrarySpellings,
    plex_items: Sequence[PlexArtistItem] = (),
    research: ResearchEvidence | None = None,
    aliases: AliasGraph | None = None,
    authority: Mapping[str, AuthorityEntry] | None = None,
    preference: CanonicalPreference = "plex",
    featured_policy: FeaturedPolicy = "primary_only",
    join_style: JoinStyle = "feat.",
    preferred: PreferredSpellings = NO_PREFERRED_SPELLINGS,
    blocked_pairs: frozenset[frozenset[str]] = frozenset(),
    steps: CheckSteps | None = None,
) -> ArtistNameModel:
    """Group the library's spellings into identities and plan every variant (pure).

    0.7.90 (ruling af, ``preferred``): a listed variant of a band's preferred spelling belongs to
    the preferred spelling's identity, whose canonical spelling is the preferred one (ahead of
    Plex, MusicBrainz and the majority; distinct MusicBrainz artists still keep identities
    apart), so a unification writes "98°" for every "98 Degrees". 0.9.10: unless you picked a
    spelling for that artist (``authority``): your pick decides the whole identity
    (``domain/artist_names.chosen_spelling``).
    """

    research = research or ResearchEvidence()
    aliases = aliases or AliasGraph()
    authority = authority or {}
    started = time.monotonic()
    if preferred.alphabet and not alphabet_before_plex():
        # 0.9.8 ("Plex first"): an artist Plex's agent matched keeps Plex's spelling; a name in
        # your alphabet applies only to the others.
        preferred = _alphabet_after_plex(preferred, plex_items)

    def picks(key: str) -> str | None:
        entry = authority.get(key)
        return None if entry is None else entry.own_pick

    # Only the Artist names model has checked the library and Plex for namesakes.
    # Keep both keys here so picking the original can also move the whole identity back.
    if preferred.alphabet:
        groups: dict[str, list[str]] = {}
        for key in sorted(preferred.alphabet):
            target = preferred.remap.get(key, key)
            if target != key:
                groups.setdefault(target, list(preferred.one_artist.get(target, (target,)))).append(
                    key
                )
        related = dict(preferred.one_artist)
        for group in groups.values():
            keys_of_artist = tuple(group)
            related.update(dict.fromkeys(group, keys_of_artist))
        preferred = replace(preferred, one_artist=related)
    listed = preferred
    preferred = preferred.with_picks(picks)
    plain: dict[str, Counter[str]] = defaultdict(Counter)
    plain_fields: dict[str, dict[ArtistField, Counter[str]]] = defaultdict(
        lambda: {"artist": Counter(), "album_artist": Counter()}
    )
    featured_values: list[tuple[ArtistField, str, int, FeaturedCredit]] = []
    own_items, featured_items = plex_items_by_key(plex_items)
    if preferred.remap:
        # 0.7.90 (ruling af): a Plex item titled as a listed variant joins the preferred identity.
        merged: dict[str, list[PlexArtistItem]] = defaultdict(list)
        for item_key, items in own_items.items():
            merged[preferred.remap.get(item_key, item_key)].extend(items)
        own_items = dict(merged)
    for field_name in FIELDS:
        for number, (value, count) in enumerate(library.counts[field_name].items()):
            gui_yield.pause_for_gui()
            if steps is not None and number % _STEP_ROWS == 0:
                steps.stop_if_cancelled()
            credit = split_featured_credit(value)
            key = preferred.key(value)
            plex_matched = any(item.agent_guid for item in own_items.get(key, []))
            if credit is not None and not plex_matched:
                featured_values.append((field_name, value, count, credit))
                continue
            if not key:
                continue
            plain[key][value] += count
            plain_fields[key][field_name][value] += count
    # The primary acts of featured credits are candidate spellings of their identity too (an act
    # the library names only in "X feat. Y" credits is still X).
    primaries: dict[str, Counter[str]] = defaultdict(Counter)
    for _field, _value, count, credit in featured_values:
        primary_key = preferred.key(credit.primary)
        if primary_key:
            primaries[primary_key][clean_spelling(credit.primary)] += count
    keys = set(plain) | set(primaries)
    keys |= {
        key
        for key, items in own_items.items()
        if split_featured_credit(items[0].title) is None or any(item.agent_guid for item in items)
    }
    keys.discard("")

    identities: dict[str, IdentityAnalysis] = {}
    for number, key in enumerate(sorted(keys)):
        gui_yield.pause_for_gui()
        if steps is not None and number % _STEP_ROWS == 0:
            steps.at(number, 2 * len(keys))
        spellings = plain.get(key, Counter())
        evidence: Counter[str] = Counter()
        for value in spellings:
            evidence.update(research.by_value.get(value, Counter()))
        chosen = chosen_spelling((key,), picks=picks, preferred=preferred)
        identities[key] = IdentityAnalysis(
            key=key,
            listed=None if key in listed.alphabet else listed.by_key.get(key),
            one_artist=listed.one_artist.get(key, ()),
            own_pick=chosen is not None and chosen.step == "own_pick",
            decision=_decide(
                key,
                spellings + primaries.get(key, Counter()),
                own_items.get(key, []),
                _musicbrainz_for(key, spellings, evidence, research, aliases, authority),
                authority.get(key),
                preference,
                chosen=chosen,
            ),
            spellings=Counter(spellings),
            field_counts=plain_fields.get(key, {"artist": Counter(), "album_artist": Counter()}),
            musicbrainz_ids=evidence,
        )
        if key in listed.alphabet and chosen and chosen.step == "own_pick":
            decision = identities[key].decision
            identities[key].decision = replace(
                decision,
                alternatives={**decision.alternatives, "alphabet": listed.by_key[key]},
            )
    # An identity MusicBrainz names differently is an alias of the identity that carries the
    # MusicBrainz name, when the library has one: its own spellings still unify among
    # themselves, and the alias itself goes to review (_relate_aliases).
    for key, identity in identities.items():
        gui_yield.pause_for_gui()
        decision = identity.decision
        if decision.reasons != ("musicbrainz_name_differs",):
            continue
        named = decision.alternatives.get("musicbrainz")
        if named and artist_spelling_key(named) in identities:
            identity.decision = _decide(
                key,
                identity.spellings + primaries.get(key, Counter()),
                own_items.get(key, []),
                [],
                authority.get(key),
                preference,
                chosen=chosen_spelling((key,), picks=picks, preferred=preferred),
            )

    targets: dict[tuple[ArtistField, str], VariantPlan] = {}
    review_targets: dict[tuple[ArtistField, str], VariantPlan] = {}
    for key, identity in identities.items():
        gui_yield.pause_for_gui()
        decision = identity.decision
        if decision.status != "ok" and len(identity.spellings) < 2:
            continue
        for field_name in FIELDS:
            for value, count in identity.field_counts[field_name].items():
                plan = _style_variant(identity, field_name, value, count)
                if plan is None:
                    continue
                spelling_ids = research.by_value.get(value, Counter())
                if (
                    plan.variant_class == "auto"
                    and decision.musicbrainz_id
                    and spelling_ids
                    and decision.musicbrainz_id not in spelling_ids
                ):
                    plan = VariantPlan(
                        field=field_name,
                        value=value,
                        files=count,
                        target=None,
                        variant_class="keep_separate",
                        kinds=plan.kinds,
                        identity_key=key,
                        reasons=("distinct_musicbrainz_artist",),
                    )
                identity.variants.append(plan)
                targets[(field_name, value)] = plan
    for field_name, value, count, credit in featured_values:
        gui_yield.pause_for_gui()
        primary = identities.get(preferred.key(credit.primary))
        if primary is None:
            continue
        own_mbid = aliases.unique_artist(value)
        own_artist = bool(own_mbid and own_mbid != primary.decision.musicbrainz_id)
        featured_plan = _featured_variant(
            primary,
            field_name,
            value,
            credit,
            count,
            policy=featured_policy,
            join_style=join_style,
            own_artist=own_artist,
        )
        if featured_plan is None:
            continue
        primary.variants.append(featured_plan)
        targets[(field_name, value)] = featured_plan

    relations: list[VariantPlan] = []
    if steps is not None:
        steps.at(6, 10)
    relations += _relate_accompaniments(identities, own_items, aliases)
    relations += _relate_aliases(identities, research, aliases)
    if steps is not None:
        steps.at(8, 10)
    relations += _relate_diacritics(identities)
    # One relation per (identity, field, spelling): proof (an alias) before diacritics before an
    # accompaniment; a spelling already planned in its identity keeps that plan too.
    rank = {"alias": 0, "diacritics": 1, "accompaniment": 2}
    kept: dict[tuple[str, ArtistField, str], VariantPlan] = {}
    for relation in relations:
        gui_yield.pause_for_gui()
        if (
            blocked_pairs
            and frozenset((relation.identity_key, preferred.key(relation.value))) in blocked_pairs
        ):
            # A graph alias is not proof about the files that blocked the lookup.
            continue
        slot = (relation.identity_key, relation.field, relation.value)
        current = kept.get(slot)
        if current is None or rank.get(relation.kinds[0], 9) < rank.get(current.kinds[0], 9):
            kept[slot] = relation
    # A reverse choice is valid only while the same review relation still exists.
    # Keep every change across identities in the explicitly requested review class.
    reversed_names: dict[str, VariantPlan] = {}
    for relation in kept.values():
        key = relation.identity_key
        if relation.variant_class == "review" and picks(key) == relation.value:
            reversed_names[key] = relation
    for key, choice in reversed_names.items():
        name = choice.value
        identity = identities[key]
        identity.decision = replace(identity.decision, canonical=name, source="user_override")
        identity.own_pick = True
        retained = []
        for variant in identity.variants:
            if variant.variant_class == "auto":
                targets.pop((variant.field, variant.value), None)
                continue
            if variant.variant_class == "featured" and (
                credit := split_featured_credit(variant.value)
            ):
                target = featured_target(
                    credit,
                    name,
                    field_name=variant.field,
                    policy=featured_policy,
                    join_style=join_style,
                )
                variant = replace(variant, target=target, variant_class="review")
                targets[(variant.field, variant.value)] = variant
            retained.append(variant)
        identity.variants = retained
        # The old canonical itself now needs a plan, even if all its files agreed.
        for value in identity.spellings:
            for field_name in FIELDS:
                files = identity.field_counts[field_name].get(value, 0)
                if files and (field_name, value) not in targets:
                    kept[(key, field_name, value)] = replace(
                        choice, field=field_name, value=value, files=files, target=name
                    )
    for relation in kept.values():
        gui_yield.pause_for_gui()
        if relation.variant_class == "review" and relation.identity_key in reversed_names:
            relation = replace(relation, target=reversed_names[relation.identity_key].value)
        identities[relation.identity_key].variants.append(relation)
        if relation.variant_class == "review" and relation.target is not None:
            review_targets.setdefault((relation.field, relation.value), relation)
    _attach_plex_items(identities, own_items, featured_items)
    _count_files(identities, library)
    for identity in identities.values():
        gui_yield.pause_for_gui()
        identity.variants.sort(key=lambda plan: (-plan.files, plan.field, plan.value))
    return ArtistNameModel(
        identities=identities,
        targets=targets,
        review_targets=review_targets,
        library=library,
        plex_items=tuple(plex_items),
        preference=preference,
        featured_policy=featured_policy,
        join_style=join_style,
        performance={"model_seconds": round(time.monotonic() - started, 3)},
        preferred=preferred,
    )


def _decide(
    key: str,
    spellings: Mapping[str, int],
    plex_items: Sequence[PlexArtistItem],
    musicbrainz: Sequence[MusicBrainzArtist],
    entry: AuthorityEntry | None,
    preference: CanonicalPreference,
    *,
    chosen: ChosenSpelling | None = None,
) -> CanonicalDecision:
    """The canonical decision; a recorded spelling (a confirmed unification) stays canonical.

    ``chosen`` is what the shared order gave (``domain/artist_names.chosen_spelling``: your own
    pick, the band's preferred spelling, the name in your alphabet) and wins over the rest. A
    name in your alphabet has the source ``alphabet`` and keeps the most common other spelling as
    the ``original`` alternative (0.9.8)."""

    decision = choose_canonical(
        key=key,
        spellings=spellings,
        plex_items=plex_items,
        musicbrainz=musicbrainz,
        override=None if chosen is None else chosen.name,
        preference=preference,
    )
    if (
        chosen is not None
        and chosen.step == "alphabet"
        and decision.source == "user_override"
        and decision.canonical
    ):
        others = {
            value: count
            for value, count in spellings.items()
            if artist_spelling_key(value) != artist_spelling_key(decision.canonical)
        }
        original = most_common_name(others)
        return replace(
            decision,
            source="alphabet",
            alternatives={**decision.alternatives, **({"original": original} if original else {})},
        )
    if (
        chosen is None
        and decision.status == "ok"
        and decision.canonical
        and entry is not None
        and not entry.is_override
        and artist_spelling_key(entry.canonical_name) == key
    ):
        alternatives = dict(decision.alternatives)
        if entry.canonical_name != decision.canonical:
            alternatives["computed"] = decision.canonical
        return CanonicalDecision(
            canonical=entry.canonical_name,
            source=entry.source,
            status="ok",
            alternatives=alternatives,
            plex_guid=decision.plex_guid,
            musicbrainz_id=decision.musicbrainz_id,
        )
    return decision


def _alphabet_after_plex(
    preferred: PreferredSpellings, plex_items: Sequence[PlexArtistItem]
) -> PreferredSpellings:
    """``preferred`` without the names in your alphabet of artists Plex's agent matched."""

    matched = {
        artist_spelling_key(item.title) for item in plex_items if item.agent_guid and item.title
    }
    drop = {key for key in preferred.alphabet if key in matched and key in preferred.remap}
    if not drop:
        return preferred
    return replace(
        preferred,
        by_key={key: value for key, value in preferred.by_key.items() if key not in drop},
        remap={key: value for key, value in preferred.remap.items() if key not in drop},
        alphabet=preferred.alphabet - drop,
        artist_ids={key: value for key, value in preferred.artist_ids.items() if key not in drop},
    )


def _musicbrainz_for(
    key: str,
    spellings: Mapping[str, int],
    evidence: Counter[str],
    research: ResearchEvidence,
    aliases: AliasGraph,
    authority: Mapping[str, AuthorityEntry],
) -> list[MusicBrainzArtist]:
    """The identity's MusicBrainz artist: research's (most files), else the alias graph's."""

    if evidence:
        ranked = _ranked_ids(evidence)
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            return [
                MusicBrainzArtist(mbid=mbid, name=research.name_of(mbid, spellings), files=count)
                for mbid, count in ranked
            ]
        mbid, count = ranked[0]
        return [MusicBrainzArtist(mbid=mbid, name=research.name_of(mbid, spellings), files=count)]
    found = {aliases.unique_artist(value) for value in spellings} - {None}
    recorded = authority.get(key)
    if not found and recorded is not None and recorded.musicbrainz_artist_id:
        found = {recorded.musicbrainz_artist_id}
    if len(found) == 1:
        mbid = str(next(iter(found)))
        return [
            MusicBrainzArtist(mbid=mbid, name=research.names.get(mbid), files=0, via="alias_graph")
        ]
    return []


def _relation(
    owner: IdentityAnalysis,
    source: IdentityAnalysis,
    value: str,
    *,
    distinct: bool,
    kind: str,
    reason_review: str,
    reason_distinct: str,
    proof: tuple[str, ...] = (),
) -> list[VariantPlan]:
    plans = []
    for field_name in FIELDS:
        files = source.field_counts[field_name].get(value, 0)
        if not files:
            continue
        plans.append(
            VariantPlan(
                field=field_name,
                value=value,
                files=files,
                target=None if distinct else owner.decision.canonical,
                variant_class="keep_separate" if distinct else "review",
                kinds=(kind,),
                identity_key=owner.key,
                reasons=(reason_distinct if distinct else reason_review,),
                proof=proof,
            )
        )
    return plans


def _relate_accompaniments(
    identities: dict[str, IdentityAnalysis],
    own_items: Mapping[str, list[PlexArtistItem]],
    aliases: AliasGraph,
) -> list[VariantPlan]:
    """Accompaniment spellings ("X & His Orchestra"), related to X for review (never auto)."""

    plans: list[VariantPlan] = []
    for key, identity in identities.items():
        gui_yield.pause_for_gui()
        for value in identity.spellings:
            split = split_accompaniment(value)
            if split is None:
                continue
            leader = identities.get(artist_spelling_key(split[0]))
            if leader is None or leader.key == key or leader.decision.canonical is None:
                continue
            own_mbid = aliases.unique_artist(value)
            distinct = any(item.agent_guid for item in own_items.get(key, [])) or bool(
                own_mbid and own_mbid != leader.decision.musicbrainz_id
            )
            plans += _relation(
                leader,
                identity,
                value,
                distinct=distinct,
                kind="accompaniment",
                reason_review="accompaniment_unproven",
                reason_distinct="accompaniment_is_own_artist",
            )
    return plans


def _relate_aliases(
    identities: dict[str, IdentityAnalysis], research: ResearchEvidence, aliases: AliasGraph
) -> list[VariantPlan]:
    """Spellings MusicBrainz proves to be another identity's artist (an alias or a typo).

    The owner of a MusicBrainz artist is the identity whose decision names it, or the identity
    that carries the artist's MusicBrainz name. Proof: research of the spelling's files (their
    recording's artist) or the local alias graph (the name belongs to exactly one artist).
    """

    owners: dict[str, list[IdentityAnalysis]] = defaultdict(list)
    for identity in identities.values():
        gui_yield.pause_for_gui()
        if identity.decision.musicbrainz_id and identity.decision.canonical:
            owners[identity.decision.musicbrainz_id].append(identity)
    for mbid, name in research.names.items():
        named = identities.get(artist_spelling_key(name))
        if named is not None and named.decision.canonical and named not in owners[mbid]:
            owners[mbid].append(named)
    plans: list[VariantPlan] = []
    for identity in identities.values():
        gui_yield.pause_for_gui()
        for value in identity.spellings:
            researched = research.by_value.get(value, Counter())
            ids = set(researched) or ({aliases.unique_artist(value)} - {None})
            for mbid in sorted(str(item) for item in ids):
                for owner in owners.get(mbid, []):
                    if owner.key == identity.key:
                        continue
                    if identity.decision.musicbrainz_id == mbid and (
                        owner.decision.plex_guid is None,
                        -owner.tag_value_count,
                    ) > (identity.decision.plex_guid is None, -identity.tag_value_count):
                        continue
                    proof = (
                        "research_musicbrainz_artist" if researched else "musicbrainz_alias_graph",
                        mbid,
                    )
                    plans += _relation(
                        owner,
                        identity,
                        value,
                        distinct=False,
                        kind="alias",
                        reason_review="musicbrainz_alias",
                        reason_distinct="musicbrainz_alias",
                        proof=proof,
                    )
    return plans


def _relate_diacritics(identities: dict[str, IdentityAnalysis]) -> list[VariantPlan]:
    """Identities that differ only in diacritics ("Beyonce" / "Beyoncé"): review."""

    loose: dict[str, list[IdentityAnalysis]] = defaultdict(list)
    for identity in identities.values():
        gui_yield.pause_for_gui()
        if identity.spellings:
            loose[loose_spelling_key(identity.key)].append(identity)
    plans: list[VariantPlan] = []
    for group in loose.values():
        gui_yield.pause_for_gui()
        if len(group) < 2:
            continue
        ranked = sorted(
            group,
            key=lambda item: (item.decision.plex_guid is None, -item.tag_value_count, item.key),
        )
        target = ranked[0]
        if not target.decision.canonical or target.decision.status != "ok":
            continue
        for other in ranked[1:]:
            distinct = bool(
                (other.decision.plex_guid and other.decision.plex_guid != target.decision.plex_guid)
                or (
                    other.decision.musicbrainz_id
                    and target.decision.musicbrainz_id
                    and other.decision.musicbrainz_id != target.decision.musicbrainz_id
                )
            )
            for value in other.spellings:
                plans += _relation(
                    target,
                    other,
                    value,
                    distinct=distinct,
                    kind="diacritics",
                    reason_review="diacritics_differ",
                    reason_distinct="distinct_musicbrainz_artist",
                )
    return plans


def _count_files(identities: Mapping[str, IdentityAnalysis], library: LibrarySpellings) -> None:
    """Distinct files per identity, and per class of change (tag values count twice)."""

    for identity in identities.values():
        gui_yield.pause_for_gui()
        rows: set[int] = set()
        for field_name in FIELDS:
            for value in identity.field_counts[field_name]:
                rows.update(library.rows_by_value.get((field_name, value), ()))
        changes: dict[str, set[int]] = {}
        for variant in identity.variants:
            found = library.rows_by_value.get((variant.field, variant.value), ())
            if variant.variant_class == "featured":
                rows.update(found)
            if variant.changes and variant.variant_class in {"auto", "featured", "review"}:
                changes.setdefault(variant.variant_class, set()).update(found)
        identity.distinct_files = len(rows)
        executable = changes.get("auto", set()) | changes.get("featured", set())
        identity.distinct_changes = {name: len(found) for name, found in changes.items()}
        if executable:
            identity.distinct_changes["executable"] = len(executable)


def canonical_plex_item(
    items: Sequence[PlexArtistItem], decision: CanonicalDecision
) -> PlexArtistItem | None:
    """The Plex artist item a unification merges into.

    The agent match with the identity's guid; else (an override chose among several matches)
    the one agent match titled exactly the canonical spelling; else the local item titled
    exactly that spelling. Lowest rating key first among equals.
    """

    def order(item: PlexArtistItem) -> tuple[int, int | str]:
        return (0, int(item.rating_key)) if item.rating_key.isdigit() else (1, item.rating_key)

    if decision.plex_guid:
        matched = [item for item in items if item.agent_guid == decision.plex_guid]
        if matched:
            return min(matched, key=order)
    if not decision.canonical:
        return None
    titled = [item for item in items if clean_spelling(item.title) == decision.canonical]
    agents = [item for item in titled if item.agent_guid]
    if len({item.agent_guid for item in agents}) == 1:
        return min(agents, key=order)
    local = [item for item in titled if item.agent_guid is None]
    return min(local, key=order) if local else None


def _attach_plex_items(
    identities: dict[str, IdentityAnalysis],
    own_items: Mapping[str, list[PlexArtistItem]],
    featured_items: Mapping[str, list[PlexArtistItem]],
) -> None:
    """Each identity's Plex items: the canonical one, duplicates (merge later) and distinct."""

    for key, identity in identities.items():
        gui_yield.pause_for_gui()
        decision = identity.decision
        items = [*own_items.get(key, []), *featured_items.get(key, [])]
        if not items:
            continue
        canonical_item = canonical_plex_item(items, decision)
        canonical_guid = decision.plex_guid or (
            canonical_item.agent_guid if canonical_item is not None else None
        )
        for item in items:
            if item is canonical_item:
                role = "canonical"
            elif item.agent_guid and item.agent_guid != canonical_guid:
                role = "distinct"
            elif decision.status != "ok":
                role = decision.status
            else:
                role = "duplicate"
            identity.plex_items.append((item, role))


def plan_file(
    model: ArtistNameModel,
    *,
    artist: str | None,
    album_artist: str | None,
    classes: Iterable[str],
    keys: Collection[str] | None = None,
) -> dict[ArtistField, VariantPlan]:
    """What a unification writes for one file's current artist fields (selected classes only).

    ``keys``: only these artists were named. An alias of an artist that was not named still takes
    its own artist's spelling (until 0.9.9 it was left out without a word)."""

    selected = set(classes)
    plans: dict[ArtistField, VariantPlan] = {}
    field_values: tuple[tuple[ArtistField, str | None], ...] = (
        ("artist", artist),
        ("album_artist", album_artist),
    )
    for field_name, value in field_values:
        # A review relation (an alias, a typo, diacritics) is planned only when asked for.
        plan = model.review_target_for(field_name, value, keys) if "review" in selected else None
        if plan is None:
            plan = model.target_for(field_name, value)
        if (
            plan is not None
            and plan.changes
            and plan.variant_class in selected
            and (keys is None or plan.identity_key in keys)
        ):
            plans[field_name] = plan
    return plans


__all__ = [
    "FIELDS",
    "MUSICBRAINZ_CANDIDATE_PROVIDERS",
    "VARIANT_REASONS",
    "AliasGraph",
    "ArtistNameModel",
    "IdentityAnalysis",
    "LibraryRecord",
    "LibraryRow",
    "LibrarySpellings",
    "ResearchEvidence",
    "ResearchedArtist",
    "VariantPlan",
    "alias_graph_key",
    "build_model",
    "canonical_plex_item",
    "count_library_songs",
    "library_spellings",
    "most_common_name",
    "plan_file",
    "plex_items_by_key",
    "read_alias_graph",
    "read_library_records",
    "read_library_spellings",
    "read_research_evidence",
    "read_researched_artists",
    "research_evidence",
    "tie_order",
]
