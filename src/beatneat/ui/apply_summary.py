"""The Apply Changes window's summary (0.8.65, "Summary first").

The one write confirmation (``ui/write_confirmation.py``) opens on a summary of what it will
write, built here from the confirmation's rows (no read, no file is opened):

* how many files change and how many changes there are in all;
* **Changes by kind**: the files each kind touches (Tags, Names and folders, Covers, Genres,
  Removals; a file can count in several kinds);
* **Fields changed most**: the changes per field, the top six and "N more fields";
* **Most changes**: the albums (or, one click away, the artists) with the most changes, the top
  five and "N other albums";
* **Needs care**: what follows the write (the playlists that follow a move, the covers replaced,
  the files that go to the Recycle Bin, Plex updated after writing);
* every change as a detail row for the paged list ("Show every change"), with its search text.

A row's kind, file and album come from the row itself when its caller sets them
(``ChangeRow.kind``, ``file`` and ``album``/``artist``: Review's ``apply_change_rows`` does);
otherwise from the field's name, which every caller takes from the same fixed list. Building
the summary of a 2,000-file Apply (about 6,000 rows) is a single pass; the window builds it off
its thread (``SummaryBuilder``).

**Writing time.** ``write_pace_seconds`` reads the pace of past applies from the file journal:
for each recent file Apply that committed cleanly, the time from its recorded intent
(``INTENT_RECORDED``) to its committed write (``COMMITTED``: the backup, the write and both
verifications; never the time a confirmation waited). The median of the latest 200 clean ones
(at least 5) is the seconds per file; with fewer there is no estimate, and the window says
nothing rather than guess (``estimate_text``). The clean ones are chosen before the 200 are
counted: 200 recent recovered writes don't hide the clean ones before them.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.ui import messages_review
from beatneat.ui import messages_tools_plex as plex_words

if TYPE_CHECKING:
    from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

ChangeKind = Literal[
    "tags", "names", "covers", "genres", "removals", "playlists", "companions", "other"
]
# The kinds the "Changes by kind" chart and the list's filters show, in the design's order.
CHART_KINDS: Final[tuple[ChangeKind, ...]] = ("tags", "genres", "names", "covers", "removals")
KIND_LABELS: Final[dict[str, str]] = {
    "tags": "Tags",
    "genres": "Genres",
    "names": "Names and folders",
    "covers": "Covers",
    "removals": "Removals",
    "playlists": "Playlists",
    "companions": "Names and folders",
    "other": "Other",
}
# The ranked lists' lengths (the design): six fields, five albums or artists.
TOP_FIELDS: Final = 6
TOP_GROUPS: Final = 5
# The pace of past applies: the last this many clean file Applies, at least ``PACE_MINIMUM``.
PACE_SAMPLES: Final = 200
PACE_MINIMUM: Final = 5
PACE_WINDOW: Final = timedelta(days=180)
_PLAYLIST_FIELD = re.compile(r"^Playlist (?P<name>.+), line \d+$")
_NAME_FIELDS: Final = frozenset({"File name", "Location", "Folder", "Path"})
_COMPANION_FIELDS: Final = frozenset({"Companion file", "Copy album image"})


def row_kind(row: ChangeRow, *, removal: bool = False) -> ChangeKind:
    """The kind of one change: the row's own when its caller set it, else from its field."""

    if row.kind in KIND_LABELS:
        return row.kind  # type: ignore[return-value]
    field = row.field.strip()
    if removal:
        return "removals"
    if not field:
        return "other"
    if field == "Genre" or field.startswith("Genre "):
        return "genres"
    if field in _NAME_FIELDS:
        return "names"
    if field in _COMPANION_FIELDS:
        return "companions"
    if field == "Cover" or field.startswith("Cover"):
        return "covers"
    if _PLAYLIST_FIELD.match(field):
        return "playlists"
    return "tags"


def track_files(rows: Iterable[ChangeRow]) -> dict[str, str | None]:
    """Each track label of the rows that name their file, with that file; None when the label
    names more than one file (two copies of a song share "Title · Artist").

    A row without its file (a repair row) counts under its track's file only when that file is
    the only one: an ambiguous label would credit the repair to the wrong copy."""

    files: dict[str, str | None] = {}
    for row in rows:
        if row.file:
            known = files.get(row.track, row.file)
            files[row.track] = row.file if known == row.file else None
    return files


def chart_kind(kind: ChangeKind) -> ChangeKind:
    """The chart row a kind counts under (a companion file moves with its track)."""

    return "names" if kind == "companions" else kind


@dataclass(frozen=True, slots=True)
class ChangeDetail:
    """One change of the paged list: its file, track, field, kind, now and after."""

    file: str
    track: str
    field: str
    kind: ChangeKind
    before: str | None
    after: str | None
    tooltip: str
    # Casefolded track, field, both values and the file (the list's search).
    search: str
    # The file, when another file shares the track's label (two copies of a song): the list
    # shows it under the label so the copies can be told apart. Empty otherwise.
    place: str = ""
    choice_id: str = ""


@dataclass(frozen=True, slots=True)
class Ranked:
    """One bar of a ranked chart or one line of Most changes."""

    key: str
    label: str
    count: int
    # Most changes: the files of the album or artist; its secondary words (the artist).
    files: int = 0
    secondary: str = ""


@dataclass(frozen=True, slots=True)
class Rest:
    """What a ranked list leaves out: how many entries, their files and their count."""

    entries: int = 0
    files: int = 0
    count: int = 0


@dataclass(frozen=True, slots=True)
class CareLine:
    """One line of Needs care: what follows the write."""

    kind: Literal["playlists", "plex", "removals", "covers"]
    title: str
    detail: str


@dataclass(frozen=True, slots=True)
class ApplySummary:
    """Everything the summary shows (see the module)."""

    files: int
    changes: int
    by_kind: tuple[Ranked, ...]
    by_field: tuple[Ranked, ...]
    more_fields: Rest
    albums: tuple[Ranked, ...]
    more_albums: Rest
    artists: tuple[Ranked, ...]
    more_artists: Rest
    care: tuple[CareLine, ...]
    details: tuple[ChangeDetail, ...]
    # The changes per kind (the list's filters), in CHART_KINDS order and then the others.
    kind_changes: tuple[tuple[str, int], ...]
    # Whether the rows have an album to group by (else Most changes groups by file).
    grouped_by_album: bool

    @property
    def single(self) -> bool:
        """One file: the charts step aside and the changes show directly."""

        return self.files <= 1


def build_summary(spec: WriteConfirmationSpec, *, plex_after_write: bool = False) -> ApplySummary:
    """The summary of one confirmation (one pass over its rows; see the module)."""

    removal = spec.kind == "remove"
    files: dict[str, None] = {}
    kind_files: dict[ChangeKind, set[str]] = defaultdict(set)
    kind_changes: Counter[str] = Counter()
    field_changes: Counter[str] = Counter()
    # An album is its title and its album artist: two albums called "Greatest Hits" by
    # different artists are two groups.
    album_changes: Counter[str] = Counter()
    album_files: dict[str, set[str]] = defaultdict(set)
    album_label: dict[str, str] = {}
    album_artist: dict[str, str] = {}
    artist_changes: Counter[str] = Counter()
    artist_files: dict[str, set[str]] = defaultdict(set)
    # A playlist is its path (the row's tooltip), its name only when the row has no path.
    playlist_names: dict[str, str] = {}
    playlist_files: set[str] = set()
    cover_files: set[str] = set()
    first_covers: set[str] = set()
    removal_files: set[str] = set()
    recycle = False
    details: list[ChangeDetail] = []
    grouped = False
    # A row without its file (a repair row) counts under the file its track's named rows have,
    # when its track names exactly one file (``track_files``).
    named = track_files(spec.rows)
    for row in spec.rows:
        kind = row_kind(row, removal=removal)
        file = row.file or named.get(row.track) or row.track
        if file:
            files.setdefault(file)
        counted = chart_kind(kind)
        if file:
            kind_files[counted].add(file)
        kind_changes[counted] += 1
        if row.field and kind not in {"other"}:
            label = "Playlist entries" if kind == "playlists" else row.field
            field_changes[label] += 1
        if kind == "playlists":
            match = _PLAYLIST_FIELD.match(row.field.strip())
            if match is not None:
                playlist_names.setdefault(row.tooltip or match.group("name"), match.group("name"))
            if file:
                playlist_files.add(file)
        elif kind == "covers" and file:
            cover_files.add(file)
            if row.before is None:
                first_covers.add(file)
        elif kind == "removals" and file:
            removal_files.add(file)
            recycle = recycle or "recycle bin" in f"{row.after} {row.tooltip}".casefold()
        album = row.album.strip()
        artist = row.artist.strip()
        if album:
            grouped = True
            key = f"{album}\x1f{artist}"
            album_changes[key] += 1
            if file:
                album_files[key].add(file)
            album_label[key] = album
            if artist:
                album_artist[key] = artist
        if artist:
            artist_changes[artist] += 1
            if file:
                artist_files[artist].add(file)
        details.append(
            ChangeDetail(
                file=file,
                track=row.track,
                field=row.field,
                kind=kind,
                before=row.before,
                after=row.after,
                tooltip=row.tooltip,
                choice_id=row.choice_id,
                search=" ".join(
                    part
                    for part in (row.track, row.field, row.before, row.after, row.tooltip, file)
                    if part
                ).casefold(),
                place=file if row.file and named.get(row.track, "") is None else "",
            )
        )
    file_count = len(files) or (1 if spec.rows else 0)
    by_kind = tuple(
        Ranked(kind, KIND_LABELS[kind], len(kind_files.get(kind, ()))) for kind in CHART_KINDS
    )
    by_kind = tuple(sorted(by_kind, key=lambda item: -item.count))
    ranked_fields = sorted(field_changes.items(), key=lambda item: (-item[1], item[0]))
    by_field = tuple(Ranked(name, name, count) for name, count in ranked_fields[:TOP_FIELDS])
    rest_fields = ranked_fields[TOP_FIELDS:]
    more_fields = Rest(len(rest_fields), 0, sum(count for _name, count in rest_fields))
    if grouped:
        albums, more_albums = _ranked_groups(
            album_changes, album_files, album_artist, labels=album_label
        )
    else:
        # No album to group by (a tool's rows): the files with the most changes.
        file_changes: Counter[str] = Counter(detail.file for detail in details if detail.file)
        file_sets = {key: {key} for key in file_changes}
        track_of = {detail.file: detail.track for detail in details}
        albums, more_albums = _ranked_groups(file_changes, file_sets, {}, labels=track_of)
    artists, more_artists = _ranked_groups(artist_changes, artist_files, {})
    care = _care(
        playlist_files=len(playlist_files),
        playlist_names=_playlist_words(playlist_names),
        covers=len(cover_files - first_covers),
        added=len(first_covers),
        removals=len(removal_files),
        recycle=recycle,
        plex=file_count if plex_after_write and spec.kind == "write" else 0,
    )
    ordered_kinds = [
        (KIND_LABELS[kind], kind_changes[kind]) for kind in CHART_KINDS if kind_changes[kind]
    ]
    ordered_kinds += [
        (KIND_LABELS[kind], count)
        for kind, count in kind_changes.items()
        if kind not in CHART_KINDS and count and kind != "companions"
    ]
    return ApplySummary(
        files=file_count,
        changes=len(spec.rows),
        by_kind=by_kind,
        by_field=by_field,
        more_fields=more_fields,
        albums=albums,
        more_albums=more_albums,
        artists=artists,
        more_artists=more_artists,
        care=care,
        details=tuple(details),
        kind_changes=tuple(ordered_kinds),
        grouped_by_album=grouped,
    )


def _ranked_groups(
    changes: Counter[str],
    files: dict[str, set[str]],
    secondary: dict[str, str],
    *,
    labels: dict[str, str] | None = None,
) -> tuple[tuple[Ranked, ...], Rest]:
    ranked = sorted(changes.items(), key=lambda item: (-item[1], item[0]))
    top = tuple(
        Ranked(
            key,
            (labels or {}).get(key, key),
            count,
            files=len(files.get(key, ())),
            secondary=secondary.get(key, ""),
        )
        for key, count in ranked[:TOP_GROUPS]
    )
    rest = ranked[TOP_GROUPS:]
    rest_files: set[str] = set()
    for key, _count in rest:
        rest_files |= files.get(key, set())
    return top, Rest(len(rest), len(rest_files), sum(count for _key, count in rest))


def _playlist_words(names: dict[str, str]) -> tuple[str, ...]:
    """One entry per playlist (path -> name): its name, or its path when another playlist of
    the batch has the same name."""

    seen = Counter(names.values())
    return tuple(name if seen[name] == 1 else path for path, name in names.items())


def _plural(count: int, word: str, plural: str | None = None) -> str:
    return f"{count:,} {word if count == 1 else (plural or word + 's')}"


def _care(
    *,
    playlist_files: int,
    playlist_names: tuple[str, ...],
    covers: int,
    added: int,
    removals: int,
    recycle: bool,
    plex: int,
) -> tuple[CareLine, ...]:
    lines: list[CareLine] = []
    if playlist_files:
        names = ", ".join(playlist_names[:3]) + ("…" if len(playlist_names) > 3 else "")
        lines.append(
            CareLine(
                "playlists",
                f"{_plural(playlist_files, 'moved file')} "
                f"{'is' if playlist_files == 1 else 'are'} in "
                f"{_plural(len(playlist_names), 'playlist')}",
                f"The playlists follow the move: {names}."
                if names
                else "The playlists follow the move.",
            )
        )
    if plex:
        lines.append(
            CareLine(
                "plex",
                f"Plex is asked to update {_plural(plex, 'item')} after writing",
                plex_words.PLEX_APPLY_LOCKS(),
            )
        )
    if removals:
        lines.append(
            CareLine(
                "removals",
                f"{_plural(removals, 'file')} "
                + ("go to the Recycle Bin" if recycle else "are removed"),
                "You can restore them from the Recycle Bin."
                if recycle
                else "Each is kept in recovery first, and Activity can restore it.",
            )
        )
    if added:
        lines.append(
            CareLine("covers", messages_review.COVER_ADDED(n=added), messages_review.COVER_EMPTY())
        )
    if covers:
        lines.append(
            CareLine(
                "covers",
                f"{_plural(covers, 'cover')} {'is' if covers == 1 else 'are'} replaced",
                "The old covers stay in each file's backup.",
            )
        )
    return tuple(lines)


# -- the writing time -------------------------------------------------------------------------


def duration_words(seconds: float) -> str:
    """'a few seconds', 'less than a minute', 'about 2 min', 'about 1 h 20 min'."""

    if seconds < 20:
        return "a few seconds"
    if seconds < 60:
        return "less than a minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"about {hours} h" if not rest else f"about {hours} h {rest} min"


def estimate_text(files: int, seconds_per_file: float | None) -> str:
    """How long writing ``files`` files should take at the recorded pace; "" without one."""

    if seconds_per_file is None or seconds_per_file <= 0 or files <= 0:
        return ""
    return duration_words(files * seconds_per_file)


# The file journal's events of an Apply (``db.models.FileTransactionEventModel``): its intent,
# its committed write, and the outcomes that mean it was not a clean write.
_STARTED: Final = "INTENT_RECORDED"
_WRITTEN: Final = "COMMITTED"
_TROUBLE: Final = frozenset(
    {
        "ABORTED",
        "ROLLED_BACK",
        "RECOVERY_REQUIRED",
        "RECOVERED_COMMITTED",
        "RECOVERED_NOT_PROMOTED",
    }
)


def write_pace_seconds(
    session_factory: Callable[[], Any], *, now: datetime | None = None
) -> float | None:
    """The median seconds per file of the latest clean file Applies (see the module); None
    with fewer than ``PACE_MINIMUM``. Reads the journal only; run it off the GUI thread.

    Only an operation that committed within ``PACE_WINDOW``, recorded its intent, and has no
    outcome of ``_TROUBLE`` is eligible; the latest ``PACE_SAMPLES`` eligible ones are taken,
    newest commit first (the journal's sequence breaks a tie of equal times). Before, the latest
    200 commits were taken first and the troubled ones removed after, so 200 recent recovered
    writes left no estimate however many clean ones came before."""

    from sqlalchemy import DateTime, bindparam, text

    since = (now or datetime.now(UTC)) - PACE_WINDOW
    eligible = (
        text("""
            SELECT committed.operation_id, intent.occurred_at AS started_at,
                   committed.occurred_at AS written_at
            FROM file_transaction_events AS committed INDEXED BY ix_file_event_occurred_sequence
            CROSS JOIN file_transaction_events AS intent INDEXED BY ix_file_event_operation_sequence
              ON intent.operation_id = committed.operation_id AND intent.event_type = :started
            WHERE committed.event_type = :written AND committed.transaction_kind = 'file_apply'
              AND committed.occurred_at >= :since
              AND NOT EXISTS (
                SELECT 1
                FROM file_transaction_events AS trouble INDEXED BY ix_file_event_operation_sequence
                WHERE trouble.operation_id = committed.operation_id
                  AND trouble.event_type IN :trouble
              )
            ORDER BY committed.occurred_at DESC, committed.sequence DESC
            """)
        .bindparams(
            bindparam("since", since, type_=DateTime(timezone=True)),
            bindparam("trouble", sorted(_TROUBLE), expanding=True),
            started=_STARTED,
            written=_WRITTEN,
        )
        .columns(started_at=DateTime(timezone=True), written_at=DateTime(timezone=True))
        .execution_options(yield_per=PACE_SAMPLES)
    )
    durations: list[float] = []
    seen: set[str] = set()
    with session_factory() as session:
        for operation, started, written in session.execute(eligible):
            if operation in seen or written < started:
                continue
            seen.add(operation)
            durations.append((written - started).total_seconds())
            if len(durations) == PACE_SAMPLES:
                break
    return _median_pace(durations)


def pace_from_events(events: Iterable[tuple[str, str, datetime]]) -> float | None:
    """The median seconds from intent to committed write over clean operations (pure; the
    same rule as ``write_pace_seconds``, for events already read)."""

    started: dict[str, datetime] = {}
    written: dict[str, datetime] = {}
    troubled: set[str] = set()
    for operation, event, when in events:
        if event in _TROUBLE:
            troubled.add(operation)
        elif event == _STARTED:
            started[operation] = min(when, started.get(operation, when))
        elif event == _WRITTEN:
            written[operation] = max(when, written.get(operation, when))
    return _median_pace(
        [
            (written[operation] - started[operation]).total_seconds()
            for operation in started.keys() & written.keys()
            if operation not in troubled and written[operation] >= started[operation]
        ]
    )


def _median_pace(durations: Sequence[float]) -> float | None:
    if len(durations) < PACE_MINIMUM:
        return None
    return float(statistics.median(durations))


def sampled_rows(rows: Sequence[ChangeRow]) -> bool:
    """Whether every row names a field of a track (rows a summary can count)."""

    return bool(rows) and all(row.field and (row.track or row.file) for row in rows)


__all__ = [
    "CHART_KINDS",
    "KIND_LABELS",
    "PACE_MINIMUM",
    "PACE_SAMPLES",
    "TOP_FIELDS",
    "TOP_GROUPS",
    "ApplySummary",
    "CareLine",
    "ChangeDetail",
    "ChangeKind",
    "Ranked",
    "Rest",
    "build_summary",
    "chart_kind",
    "duration_words",
    "estimate_text",
    "pace_from_events",
    "row_kind",
    "sampled_rows",
    "track_files",
    "write_pace_seconds",
]
