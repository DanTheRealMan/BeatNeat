"""Tools > Tags and names > Missing albums (0.8.61): the three read-only steps' adapter.

* **Choose what to check**: the artist (filled when the tool opens from a track or an album in
  Library), the release types, the years and official releases only or all; Show the albums you
  have too lists the owned release groups beside the missing ones.
* **Run** calls ``library.missing_albums.report`` off the GUI thread: the discography is read
  page by page with its percentage and time left. Pause and Stop end it between pages, and so
  does a MusicBrainz that does not answer (the reason is in the Results tab). Continue runs the
  same report again with the filters of its first run: the pages already read come from the
  cache (or this session's memory while the database is read-only), then it reads on, and the
  whole list so far replaces the listed one (``continue_replaces``), sorted by type again.
* **Results** lists the release groups by type, each with why it is missing or how your Library
  has it, a batch of rows per event-loop turn (``fill_in_batches``). More > Export as CSV… saves
  the listed report of a run that read the whole discography, with its own filters, and reads
  nothing again; a stopped run is never exported. When several MusicBrainz artists have the
  name, the results list them and More > Use this artist runs the report for the selected one.

Nothing is written but the CSV file you choose: no tag, file or Library record.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.missing_albums import RELEASE_TYPES, TYPE_LABELS, TYPE_PRESETS
from beatneat.messages import Catalog, current_catalog, load_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_run import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    RowText,
    ToolAction,
    ToolFilter,
    ToolOption,
    ToolRow,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec

USE_ARTIST: Final = "use_artist"
EXPORT_CSV: Final = "export_csv"
_YEARS: Final = re.compile(r"^\s*(\d{4})?\s*(?:(-|to)\s*(\d{4})?)?\s*$")
TYPE_FILTERS: Final[tuple[tuple[str, str], ...]] = (
    (words.TOOL_META_TYPES_SETTINGS.text, ""),
    (words.TOOL_META_TYPES_TWO.text, "albums_and_eps"),
    (words.TOOL_META_TYPES_ALBUM.text, "albums"),
    (words.TOOL_META_TYPES_FOUR.text, "albums_eps_live_compilations"),
    (words.TOOL_META_TYPES_ALL.text, "all"),
    *((f"{TYPE_LABELS[kind]} only", kind) for kind in RELEASE_TYPES if kind != "album"),
)
RELEASE_FILTERS: Final[tuple[tuple[str, str], ...]] = (
    (words.TOOL_META_RELEASES_SETTINGS.text, ""),
    (words.TOOL_META_RELEASES_OFFICIAL.text, "official"),
    (words.TOOL_META_RELEASES_ALL.text, "all"),
)
_MATCHED: Final = {
    "release_group": words.TOOL_META_MATCHED,
    "title": words.TOOL_META_BY_TITLE,
}
_RELEASE_LABELS: Final = {
    "album": words.TOOL_META_GROUP_ALBUM,
    "ep": words.TOOL_META_GROUP_EP,
    "single": words.TOOL_META_GROUP_SINGLE,
    "live": words.TOOL_META_GROUP_LIVE,
    "compilation": words.TOOL_META_GROUP_COMPILATION,
    "other": words.TOOL_META_GROUP_OTHER,
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entries(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun if count == 1 else noun + 's'}"


def parse_years(text: str) -> tuple[int | None, int | None]:
    """ "1990-1999", "1990-", "-1999" or "1994" as a year range; empty: no range."""

    match = _YEARS.match((text or "").replace("\N{EN DASH}", "-"))
    if match is None:
        raise ValueError(words.TOOL_META_YEARS_ERROR.text)
    first, dash, last = match.group(1), match.group(2), match.group(3)
    start = int(first) if first else None
    end = int(last) if last else (start if dash is None else None)
    return start, end


def report_arguments(query: Mapping[str, Any], chosen: Mapping[str, str]) -> dict[str, Any]:
    """The operation's arguments for the page's filters (``chosen``: artist key -> the
    MusicBrainz artist picked with Use this artist)."""

    artist = " ".join(str(query.get("artist") or "").split())
    if not artist:
        raise ValueError(words.TOOL_META_ARTIST_ERROR.text)
    year_from, year_to = parse_years(str(query.get("years") or ""))
    arguments: dict[str, Any] = {"artist": artist, "include_owned": bool(query.get("owned"))}
    kinds = str(query.get("types") or "")
    if kinds in TYPE_PRESETS:
        arguments["types"] = list(TYPE_PRESETS[kinds])
    elif kinds in RELEASE_TYPES:
        arguments["types"] = [kinds]
    releases = str(query.get("releases") or "")
    if releases:
        arguments["official_only"] = releases == "official"
    if year_from is not None:
        arguments["year_from"] = year_from
    if year_to is not None:
        arguments["year_to"] = year_to
    picked = chosen.get(artist_spelling_key(artist))
    if picked:
        arguments["artist_id"] = picked
    return arguments


def _is_candidate(row: ToolRow) -> bool:
    return _mapping(row.payload).get("kind") == "candidate"


def _release_text(item: Mapping[str, Any], catalog: Catalog) -> RowText:
    """The audit keeps English rows. Format only their labels for the viewer."""
    kind = str(item.get("release_type") or "other")
    label = _RELEASE_LABELS.get(kind)
    matched_by = str(item.get("matched_by") or "")
    match = _MATCHED.get(matched_by, words.TOOL_META_YES)
    albums = ", ".join(str(value) for value in item.get("library_albums") or ())
    if matched_by == "release_group":
        why = catalog.render(words.TOOL_META_MATCHED_WHY, albums=albums)
    elif matched_by == "title":
        why = catalog.render(words.TOOL_META_TITLE_WHY, albums=albums)
    elif item.get("same_title_albums"):
        same = ", ".join(str(value) for value in item["same_title_albums"])
        why = catalog.render(words.TOOL_META_SAME_WHY, albums=same)
    else:
        why = catalog.render(words.TOOL_META_MISSING_WHY)
    cells = (
        str(item.get("title") or ""),
        catalog.render(label) if label else TYPE_LABELS.get(kind, kind),
        str(item.get("first_release_date") or catalog.render(words.TOOL_META_UNDATED)),
        catalog.render(match if item.get("in_library") else words.TOOL_META_MISSING),
    )
    return cells, why, str(item.get("musicbrainz_url") or "")


def _candidate_text(row: ToolRow) -> RowText:
    return (
        (row.cells[0], words.FIELD_ARTIST(), *row.cells[2:]),
        words.TOOL_META_CHOOSE_WHY(),
        row.tooltip,
    )


def _choose_csv_path(artist: str) -> Path | None:
    """Ask where to save the export (on the GUI thread)."""

    from PySide6.QtWidgets import QApplication, QFileDialog

    safe = re.sub(r'[<>:"/\\|?*]+', " ", artist).strip() or "Artist"
    name, _filter = QFileDialog.getSaveFileName(
        QApplication.activeWindow(),
        words.TOOL_META_SAVE_TITLE(),
        f"Missing albums - {safe}.csv",
        words.TOOL_META_SAVE_FILTER(),
    )
    return Path(name) if name else None


def write_csv(target: Path, text: str) -> None:
    """The export beside the file first, then put in place: never part of a file. UTF-8 with a
    byte-order mark, as the Library export, so a spreadsheet reads accented titles; the partial
    file of a write that failed is removed."""

    partial = target.with_name(target.name + ".partial")
    try:
        partial.write_text(text, encoding="utf-8-sig", newline="")
        partial.replace(target)
    except OSError:
        partial.unlink(missing_ok=True)
        raise


class MissingAlbumsTool:
    """The report's part of the three read-only steps (see the module)."""

    key = "missing_albums"
    name = "Missing albums"
    description = words.TOOL_META_ALBUM_INTRO.text
    help_topic = "tool-missing-albums"
    columns = (
        words.FIELD_ALBUM.text,
        words.TOOL_META_ALBUM_TYPE.text,
        words.TOOL_META_ALBUM_DATE.text,
        words.TOOL_META_ALBUM_HELD.text,
    )
    why_column = words.TOOL_ADAPTER_WHY.text
    noun = "release group"
    # 0.9.8: the progress counts release groups (it said "items").
    progress_unit = "release groups"
    cancellable = True
    resumable = True
    takes_query = True
    has_full_tool = False
    writes = False
    # A Continue returns the whole report so far; a long report fills in batches.
    continue_replaces = True
    fill_in_batches = True
    filters = (
        ToolFilter(
            "artist",
            words.FIELD_ARTIST.text,
            placeholder=words.TOOL_META_ARTIST_HINT.text,
            tooltip=words.TOOL_META_ARTIST_TIP.text,
        ),
        ToolFilter(
            "years",
            words.TOOL_META_YEARS.text,
            placeholder=words.TOOL_META_YEARS_HINT.text,
            tooltip=words.TOOL_META_YEARS_TIP.text,
        ),
        ToolFilter(
            "types",
            words.TOOL_META_TYPES.text,
            kind="choice",
            tooltip=words.TOOL_META_TYPES_TIP.text,
            choices=TYPE_FILTERS,
        ),
        ToolFilter(
            "releases",
            words.TOOL_META_RELEASES.text,
            kind="choice",
            tooltip=words.TOOL_META_RELEASES_TIP.text,
            choices=RELEASE_FILTERS,
        ),
    )
    options = (
        ToolOption(
            "owned",
            words.TOOL_META_OWNED.text,
            words.TOOL_META_OWNED_TIP.text,
        ),
    )
    actions = (
        ToolAction(
            USE_ARTIST,
            words.TOOL_META_USE.text,
            words.TOOL_META_USE_TIP.text,
            progress_text=words.TOOL_META_USE_PROGRESS.text,
            needs_row=True,
            applies=_is_candidate,
            reads_only=True,
        ),
        ToolAction(
            EXPORT_CSV,
            words.TOOL_META_EXPORT.text,
            words.TOOL_META_EXPORT_TIP.text,
            progress_text=words.TOOL_META_EXPORT_PROGRESS.text,
            reads_only=True,
        ),
    )

    def __init__(self, choose_path: Callable[[str], Path | None] = _choose_csv_path) -> None:
        self._choose_path = choose_path
        self._chosen: dict[str, str] = {}
        self._export_to: Path | None = None
        self._export_artist = ""
        # The arguments of the run a Continue goes on with, and the last complete report.
        self._run: dict[str, Any] | None = None
        self._complete: Mapping[str, Any] | None = None

    # Run -------------------------------------------------------------------------------------

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        # A Continue (``offset`` past the first page) goes on with the first run's filters,
        # whatever the boxes say now; the report is read again from its first page, the pages
        # already read coming from the cache, and the whole list replaces the listed one.
        changed = False
        if offset == 0 or self._run is None:
            self._run = report_arguments(query or {}, self._chosen)
        else:
            # 0.9.8: the results say so when the filters shown are not the ones it goes on with.
            try:
                changed = report_arguments(query or {}, self._chosen) != self._run
            except ValueError:
                changed = True
        arguments = dict(self._run)
        self._complete = None
        self._export_artist = str(arguments["artist"])
        result = _mapping(
            service.missing_albums_report(**arguments, is_cancelled=is_cancelled, progress=progress)
        )
        if result.get("status") == "choose_artist":
            return self._candidates(result)
        if result.get("status") == "complete":
            self._complete = result
        rows = tuple(self._row(item) for item in _entries(result.get("albums")))
        counts = _mapping(result.get("counts"))
        missing = sum(not _mapping(row.payload).get("in_library") for row in rows)
        artist = _mapping(result.get("artist"))
        stopped = result.get("status") == "stopped"
        total = int(result.get("total") or 0)
        read = int(result.get("read") or 0)
        headline = (
            f"{_plural(missing, 'release group')} missing for {artist.get('name')}"
            if missing
            else f"Nothing missing for {artist.get('name')} in the types you chose"
        )
        kept = f"{words.TOOL_META_KEPT_FILTERS()} · " if changed else ""
        return AuditOutcome(
            rows=rows,
            headline=headline,
            read_note=f"{kept}{read:,} of {total:,} release groups read from MusicBrainz",
            found=missing,
            cancelled=stopped,
            next_offset=result.get("next_offset") if stopped else None,
            read=read,
            total=total,
            lines=self._lines(result, counts),
            stop_reason=str(result.get("stop_reason") or ""),
            display_summary=lambda: (
                words.TOOL_META_MISSING_HEAD(n=missing, artist=str(artist.get("name")))
                if missing
                else words.TOOL_META_COMPLETE_HEAD(artist=str(artist.get("name"))),
                kept + words.TOOL_META_READ(read=read, total=total),
            ),
        )

    def _candidates(self, result: Mapping[str, Any]) -> AuditOutcome:
        artist = str(_mapping(result.get("artist")).get("name") or "")
        rows = tuple(
            ToolRow(
                key=f"artist:{item.get('musicbrainz_id')}",
                cells=(
                    str(item.get("name") or ""),
                    words.FIELD_ARTIST.text,
                    str(item.get("disambiguation") or item.get("type") or ""),
                    "",
                ),
                why=words.TOOL_META_CHOOSE_WHY.text,
                display_text=_candidate_text,
                selectable=False,
                tooltip=str(item.get("musicbrainz_id") or ""),
                payload={"kind": "candidate", **dict(item)},
            )
            for item in _entries(result.get("candidates"))
        )
        return AuditOutcome(
            rows=rows,
            headline=(
                f"Choose which MusicBrainz artist is {artist}"
                if rows
                else f"MusicBrainz knows no artist named {artist}"
            ),
            read_note="No discography read yet",
            found=0,
            lines=(f"{_plural(len(rows), 'MusicBrainz artist')} found for {artist}.",),
            display_summary=lambda: (
                words.TOOL_META_CHOOSE_HEAD(artist=artist)
                if rows
                else words.TOOL_META_UNKNOWN_HEAD(artist=artist),
                words.TOOL_META_UNREAD(),
            ),
        )

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        cells, why, tooltip = _release_text(item, load_catalog("en"))
        return ToolRow(
            key=str(item.get("release_group_id")),
            cells=cells,
            why=why,
            selectable=False,
            tooltip=tooltip,
            display_text=lambda row: _release_text(_mapping(row.payload), current_catalog()),
            payload={"kind": "album", **dict(item)},
        )

    def _lines(self, result: Mapping[str, Any], counts: Mapping[str, Any]) -> tuple[str, ...]:
        artist = _mapping(result.get("artist"))
        filters = _mapping(result.get("filters"))
        found_by = {
            "given": "the artist you chose",
            "library": "your matched files",
            "search": "a MusicBrainz artist search",
        }.get(str(artist.get("found_by") or ""), "MusicBrainz")
        releases = "official releases only" if filters.get("official_only") else "all releases"
        read, total = int(result.get("read") or 0), int(result.get("total") or 0)
        lines = [str(result["stop_reason"])] if result.get("stop_reason") else []
        lines += [
            f"MusicBrainz artist {artist.get('musicbrainz_name') or artist.get('name')} "
            f"({artist.get('musicbrainz_id')}), found from {found_by}.",
            f"Read {read:,} of {total:,} release groups ({releases}).",
        ]
        for group in _entries(result.get("groups")):
            lines.append(
                f"{group.get('label')}: {int(group.get('missing') or 0):,} missing, "
                f"{int(group.get('in_library') or 0):,} in your Library"
            )
        by_group = int(counts.get("in_library_by_release_group") or 0)
        by_title = int(counts.get("in_library_by_title") or 0)
        left_out = int(counts.get("filtered_out") or 0)
        lines.append(
            f"In your Library by matched files: {by_group:,}; by title: {by_title:,}; left out "
            f"by the filters: {left_out:,}."
        )
        if result.get("limited"):
            lines.append(
                "Only the first 5,000 release groups were read; the export lists those only."
            )
        return tuple(lines)

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """The missing release groups among the listed rows (the page's count after a Pause,
        a Stop or a Continue)."""

        return sum(
            _mapping(row.payload).get("kind") == "album"
            and not _mapping(row.payload).get("in_library")
            for row in rows
        )

    # More ------------------------------------------------------------------------------------

    def prepare_action(self, key: str, rows: Sequence[ToolRow]) -> bool:
        """On the GUI thread: Export asks where to save the file."""

        del rows
        if key != EXPORT_CSV or self._complete is None:
            # Without a complete report, the action only says so (no file dialog).
            return True
        self._export_to = self._choose_path(self._export_artist or "Artist")
        return self._export_to is not None

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome:
        if key == USE_ARTIST:
            row = rows[0] if rows else None
            payload = _mapping(row.payload if row is not None else None)
            identity = str(payload.get("musicbrainz_id") or "")
            artist = " ".join(str(query.get("artist") or "").split())
            if not identity or not artist:
                return ActionOutcome(words.TOOL_META_SELECT_FIRST())
            self._chosen[artist_spelling_key(artist)] = identity
            return ActionOutcome(
                words.TOOL_META_USING(artist=str(payload.get("name")), identity=identity),
                reaudit=True,
            )
        del service
        report = self._complete
        target, self._export_to = self._export_to, None
        if report is None:
            # 0.9.8: before any run it says to run the check (it spoke of a report that was
            # not there).
            if self._run is None:
                return ActionOutcome(words.TOOL_META_RUN_FIRST())
            return ActionOutcome(words.TOOL_META_INCOMPLETE())
        if target is None:
            return ActionOutcome(words.TOOL_META_NO_FILE())
        from beatneat.application.missing_albums import missing_albums_csv

        albums = _entries(report.get("albums"))
        artist = str(_mapping(report.get("artist")).get("name") or "")
        write_csv(target, missing_albums_csv(artist, albums))
        lines = [str(target)]
        if report.get("limited"):
            lines.append("Only the first 5,000 release groups were read; the file lists those.")
        return ActionOutcome(
            words.TOOL_META_EXPORTED(n=len(albums), path=str(target)), lines=tuple(lines)
        )

    # The steps a read-only tool does not have ---------------------------------------------------

    def preview(self, service: Any, rows: Sequence[ToolRow]) -> PreviewOutcome:
        del service, rows
        return PreviewOutcome(None, 0, "Missing albums only reads: there is nothing to preview.")

    def apply(self, service: Any, preview: PreviewOutcome, progress: Progress) -> ApplyOutcome:
        del service, preview, progress
        return ApplyOutcome("Missing albums only reads: nothing was written.", None)

    def undo(self, service: Any, operation_id: str) -> str:
        del service, operation_id
        return "Missing albums writes nothing, so there is nothing to undo."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        del outcome
        return WriteConfirmationSpec(title="Undo", summary="Nothing to undo.", rows=(), steps=())

    def choose(self, service: Any, row: ToolRow, value: str) -> str:
        del service, row, value
        return ""


__all__ = [
    "EXPORT_CSV",
    "RELEASE_FILTERS",
    "TYPE_FILTERS",
    "USE_ARTIST",
    "MissingAlbumsTool",
    "parse_years",
    "report_arguments",
    "write_csv",
]
