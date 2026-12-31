"""Tools > Tags and names > Missing albums (0.8.61): the adapter of its page. It only reads.

* **Scope**: the artist (filled when the tool opens from a track or an album in Library), the
  years, the release types and official releases only or all.
* **Check** calls ``library.missing_albums.report`` off the window's thread: the discography is
  read page by page. Pause and Cancel end it between pages, and so does a MusicBrainz that does
  not answer (the line above the results says so). Continue runs the same report again with the
  filters of its first run: the pages already read come from the cache (or this session's memory
  while the database is read-only), then it reads on, and the whole list so far replaces the
  listed one (``continue_replaces``).
* **Review** lists the missing release groups, by type (0.9.9: the ones you have are read with
  them and stand under their own chip). The line above says which MusicBrainz artist was read and
  how many are missing of each type. When several MusicBrainz artists have the name,
  the results list them instead.
* **More**: Use this artist and Choose another artist…, Open on MusicBrainz, and Export as CSV…,
  which saves the listed release groups of a check that read the whole discography. It reads
  nothing again, and a stopped check is never exported.

Nothing is written but the CSV file you choose: no tag, file or Library record.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Final, NamedTuple

from beatneat.db.left_out_files import GONE
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.missing_albums import RELEASE_TYPES, TYPE_LABELS, TYPE_PRESETS
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import files_left_out
from beatneat.ui.tool_model import (
    ActionOutcome,
    ApplyOutcome,
    AuditOutcome,
    NextStep,
    PreviewOutcome,
    ToolAction,
    ToolFilter,
    ToolRow,
    Why,
)
from beatneat.ui.whole_check_tool import named_reasons, with_gone
from beatneat.ui.write_confirmation import WriteConfirmationSpec

USE_ARTIST: Final = "use_artist"
CHANGE_ARTIST: Final = "change_artist"
OPEN_PAGE: Final = "open_page"
EXPORT_CSV: Final = "export_csv"
_YEARS: Final = re.compile(r"^\s*(\d{4})?\s*(?:(-|to)\s*(\d{4})?)?\s*$")
TYPE_FILTERS: Final[tuple[tuple[str, str], ...]] = (
    (words.MISSING_ALBUMS_AS_SET.text, ""),
    (words.TOOL_META_TYPES_TWO.text, "albums_and_eps"),
    (words.TOOL_META_TYPES_ALBUM.text, "albums"),
    (words.TOOL_META_TYPES_FOUR.text, "albums_eps_live_compilations"),
    (words.TOOL_META_TYPES_ALL.text, "all"),
    *((f"{TYPE_LABELS[kind]} only", kind) for kind in RELEASE_TYPES if kind != "album"),
)
RELEASE_FILTERS: Final[tuple[tuple[str, str], ...]] = (
    (words.MISSING_ALBUMS_AS_SET.text, ""),
    (words.MISSING_ALBUMS_OFFICIAL.text, "official"),
    (words.TOOL_META_RELEASES_ALL.text, "all"),
)
# Why a release group was not compared (``reason_words``).
_UNDATED: Final = "undated"
_AWAY: Final = "out_of_reach_count"
# The chips above the results.
_MISSING: Final = "missing"
_OWNED: Final = "owned"
_BOTH: Final = "both"
_ARTIST_PAGE: Final = "https://musicbrainz.org/artist/"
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
# How the MusicBrainz artist was found, as the line above the results says it.
_FOUND_BY: Final[Mapping[str, Message]] = {
    "given": words.MISSING_ALBUMS_ARTIST_CHOSEN,
    "library": words.MISSING_ALBUMS_ARTIST_FILES,
    "search": words.MISSING_ALBUMS_ARTIST_SEARCH,
}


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
    arguments: dict[str, Any] = {"artist": artist, "include_owned": True}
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
    return mapping(row.payload).get("kind") == "candidate"


def _is_album(row: ToolRow) -> bool:
    return mapping(row.payload).get("kind") == "album"


def _owned(row: ToolRow) -> bool:
    return bool(mapping(row.payload).get("in_library"))


def _in_chip(row: ToolRow, value: str) -> bool:
    """Whether a chip lists the row. The artists to choose from stand under every chip, and so
    does the line of a name that nobody has."""

    return not _is_album(row) or value == _BOTH or _owned(row) == (value == _OWNED)


def _type_text(kind: str) -> str:
    label = _RELEASE_LABELS.get(kind)
    return label() if label else TYPE_LABELS.get(kind, kind)


def _names(values: object) -> str:
    return ", ".join(str(value) for value in values) if isinstance(values, list) else ""


def _reason(item: Mapping[str, Any]) -> str:
    """Why a release group is missing, or how the Library has it."""

    matched_by = str(item.get("matched_by") or "")
    albums = _names(item.get("library_albums"))
    if matched_by == "release_group":
        return words.TOOL_META_MATCHED_WHY(albums=albums)
    if matched_by == "title":
        return words.TOOL_META_TITLE_WHY(albums=albums)
    if same := _names(item.get("same_title_albums")):
        return words.TOOL_META_SAME_WHY(albums=same)
    return words.TOOL_META_MISSING_WHY()


def _scope_words(result: Mapping[str, Any]) -> str:
    """The filters of a report as it applied them: "Albums, EPs · 1990-1999 · Official only"."""

    filters = mapping(result.get("filters"))
    kinds = filters.get("types")
    years = [filters.get("year_from"), filters.get("year_to")]
    span = "-".join("" if year is None else str(year) for year in years)
    if years[0] is not None and years[0] == years[1]:
        span = str(years[0])
    parts = (
        ", ".join(_type_text(str(kind)) for kind in kinds) if isinstance(kinds, list) else "",
        "" if span == "-" else span,
        words.MISSING_ALBUMS_OFFICIAL() if filters.get("official_only") else "",
    )
    return " · ".join(part for part in parts if part)


def _not_compared(result: Mapping[str, Any]) -> int:
    """The release groups nobody compared with the Library: past the most one check reads, and
    without a date while years were chosen. An artist without any release group counts as one:
    there was nothing to compare the Library's albums with."""

    total = int(result.get("total") or 0)
    missed = total - int(result.get("read") or 0)
    return max(0, missed) + int(result.get("undated") or 0) + (not total)


def _away(result: Mapping[str, Any]) -> int:
    """The artist's files that the last scan could not reach (0.9.10): their albums may be here
    and still be listed as missing."""

    return int(mapping(result.get("library")).get(_AWAY) or 0)


class _Heading(NamedTuple):
    """A heading in the reader's language, and as the saved record of the check has it."""

    text: Callable[[], str]
    record: str

    def __call__(self) -> str:
        return self.text()


def _nothing_missing(result: Mapping[str, Any], name: str, *, listed: int) -> _Heading:
    """What a report without a missing album says (0.9.9): "nothing missing" only of what was
    compared, with the filters named."""

    left, away = _not_compared(result), _away(result)
    if not int(result.get("total") or 0):
        return _Heading(
            lambda: words.MISSING_ALBUMS_NONE_FIT(artist=name, scope=_scope_words(result)),
            f"MusicBrainz lists no release group of {name}",
        )
    if not listed:
        return _Heading(
            lambda: words.MISSING_ALBUMS_NONE_FIT(artist=name, scope=_scope_words(result)),
            f"No release group of {name} fits the filters",
        )
    if left or away:
        # Only those that fit the filters: a single that was filtered out can be missing.
        return _Heading(
            lambda: words.MISSING_ALBUMS_NONE_OF(artist=name, n=listed),
            f"Nothing missing for {name} in the {plural(listed, 'release group')} compared; "
            f"{left:,} not compared, {plural(away, 'file')} out of reach",
        )
    return _Heading(
        lambda: words.MISSING_ALBUMS_NONE(artist=name, scope=_scope_words(result)),
        f"Nothing missing for {name} in the filters you chose",
    )


def _stop_reason(result: Mapping[str, Any]) -> str:
    """Why a check ended without being asked to, in the reader's words."""

    reason = str(result.get("stop_reason") or "")
    known = {
        message.text: message
        for message in (
            words.MISSING_ALBUMS_NO_ANSWER,
            words.MISSING_ALBUMS_BAD_PAGE,
            words.MISSING_ALBUMS_EMPTY_PAGE,
        )
    }
    return known[reason]() if reason in known else reason


def _artist_name(item: Mapping[str, Any]) -> str:
    """An artist with what tells it from others of the name ("Delta Fenwick · folk singer")."""

    name, about = str(item.get("name") or ""), str(item.get("disambiguation") or "")
    return f"{name} · {about}" if about else name


def _page_of(row: ToolRow | None) -> str:
    """The row's page on musicbrainz.org ("" for anything else)."""

    payload = mapping(row.payload if row is not None else None)
    if payload.get("kind") == "candidate":
        address = _ARTIST_PAGE + str(payload.get("musicbrainz_id") or "")
    else:
        address = str(payload.get("musicbrainz_url") or "")
    return address if address.startswith("https://musicbrainz.org/") else ""


def _open_page(address: str) -> bool:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    return QDesktopServices.openUrl(QUrl(address))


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


def names_of(service: Any, artist: str) -> tuple[bool, tuple[str, ...]]:
    """Whether the Library has an artist that MusicBrainz doesn't know, and names that look like
    it. It reads the whole Library: never in the window's thread."""

    from beatneat.application.library_artist_tracks import names_like

    folders = tuple(service._settings().intake_folders)
    return names_like(service.session_factory, artist, intake_folders=folders)


def _unknown_row(artist: str, held: bool, near: Sequence[str]) -> ToolRow:
    """The line of a name that MusicBrainz doesn't know."""

    return ToolRow(
        key=f"name:{artist.casefold()}",
        cells=(artist, words.FIELD_ARTIST(), "", words.MISSING_ALBUMS_UNKNOWN()),
        why="",
        selectable=False,
        payload={"kind": "unknown", "name": artist, "held": held, "near": list(near)},
        answer="absent",
    )


def _why_unknown(row: ToolRow) -> Why:
    payload = mapping(row.payload)
    name, near = str(payload.get("name") or ""), [str(one) for one in payload.get("near") or ()]
    said = [words.TOOL_META_UNKNOWN_HEAD(artist=name) + "."]
    if near:
        said.append(words.ARTIST_NAMES_NEAR(names=", ".join(near)))
    elif not payload.get("held"):
        said.append(words.ARTIST_NAMES_ABSENT(name=name))
    said.append(words.MISSING_ALBUMS_UNKNOWN_HELP())
    return Why(
        title=name,
        text="\n\n".join(said),
        steps=tuple(
            NextStep(words.TOOL_ANSWERS_CHECK(name=one), check={"artist": one}) for one in near
        ),
    )


class MissingAlbumsTool:
    """The report's part of the page (see the module)."""

    key = "missing_albums"
    name = "Missing albums"
    page_style = "scope"
    touches = ("reads",)
    subtitle = words.MISSING_ALBUMS_SUBTITLE.text
    description = words.MISSING_ALBUMS_START.text
    start_text = words.MISSING_ALBUMS_START.text
    inspector_action = USE_ARTIST

    @staticmethod
    def scope_reason(query: Mapping[str, Any]) -> str:
        return "" if str(query.get("artist") or "").strip() else words.TOOL_META_ARTIST_ERROR()

    help_topic = "tool-missing-albums"
    columns = (
        words.MISSING_ALBUMS_TITLE.text,
        words.TOOL_META_ALBUM_TYPE.text,
        words.TOOL_META_ALBUM_DATE.text,
        words.TOOL_META_ALBUM_HELD.text,
    )
    column_widths = (320, 120, 120, 140)
    why_column = ""  # the pane beside the results says why
    right_column = words.TOOL_META_ALBUM_HELD.text
    noun = "release group"
    # 0.9.8: the progress counts release groups (it said "items").
    progress_unit = "release groups"
    cancellable = True
    resumable = True
    takes_query = True
    has_full_tool = False
    writes = False
    # A Continue returns the whole report so far.
    continue_replaces = True
    reason_words: ClassVar[Mapping[str, Message]] = {
        _UNDATED: words.MISSING_ALBUMS_UNDATED,
        _AWAY: words.PLEX_SYNC_AWAY_N,
    }
    filters = (
        ToolFilter(
            "artist",
            words.FIELD_ARTIST.text,
            placeholder=words.MISSING_ALBUMS_ARTIST_HINT.text,
            tooltip=words.TOOL_META_ARTIST_TIP.text,
        ),
        ToolFilter(
            "years",
            words.TOOL_META_YEARS.text,
            placeholder=words.MISSING_ALBUMS_YEARS_HINT.text,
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
        ToolFilter(
            "show",
            words.MISSING_ALBUMS_SHOW.text,
            kind="chips",
            choices=(
                (words.MISSING_ALBUMS_MISSING.text, _MISSING),
                (words.TOOL_META_ALBUM_HELD.text, _OWNED),
                (words.MISSING_ALBUMS_BOTH.text, _BOTH),
            ),
            match=_in_chip,
            skips_empty=True,
        ),
    )
    actions = (
        ToolAction(
            USE_ARTIST,
            words.TOOL_META_USE.text,
            words.MISSING_ALBUMS_USE_TIP.text,
            progress_text=words.TOOL_META_USE_PROGRESS.text,
            needs_row=True,
            applies=_is_candidate,
            reads_only=True,
        ),
        ToolAction(
            CHANGE_ARTIST,
            words.MISSING_ALBUMS_CHANGE.text,
            words.MISSING_ALBUMS_CHANGE_TIP.text,
            progress_text=words.MISSING_ALBUMS_CHANGE_PROGRESS.text,
            reads_only=True,
        ),
        ToolAction(
            OPEN_PAGE,
            words.MISSING_ALBUMS_OPEN.text,
            words.MISSING_ALBUMS_OPEN_TIP.text,
            progress_text=words.MISSING_ALBUMS_OPEN_PROGRESS.text,
            needs_row=True,
            applies=lambda row: bool(_page_of(row)),
            reads_only=True,
        ),
        ToolAction(
            EXPORT_CSV,
            words.TOOL_META_EXPORT.text,
            words.MISSING_ALBUMS_EXPORT_TIP.text,
            progress_text=words.TOOL_META_EXPORT_PROGRESS.text,
            on_listed=True,
            applies=_is_album,
            reads_only=True,
        ),
    )

    def __init__(
        self,
        choose_path: Callable[[str], Path | None] = _choose_csv_path,
        open_page: Callable[[str], bool] = _open_page,
    ) -> None:
        self._choose_path = choose_path
        self._open_page = open_page
        # Artist key -> the MusicBrainz artist picked with Use this artist, and how it reads.
        self._chosen: dict[str, str] = {}
        self._about: dict[str, str] = {}
        self._export_to: Path | None = None
        self._export_artist = ""
        # The arguments of the check a Continue goes on with, and the last complete report.
        self._run: dict[str, Any] | None = None
        self._complete: Mapping[str, Any] | None = None
        # The heading above the results of the last check.
        self._heading: Callable[[int], str] = lambda _found: ""

    # Scope and check ---------------------------------------------------------------------------

    def scope_text(self, query: Mapping[str, Any]) -> str:
        return " ".join(str(query.get("artist") or "").split()) or words.MISSING_ALBUMS_NO_ARTIST()

    @staticmethod
    def coverage(service: Any, query: Mapping[str, Any]) -> str:
        """Before the check: the artist's files that it can't see (0.9.10)."""

        from beatneat.application.missing_albums import artist_left_out

        found = artist_left_out(service.session_factory, str(query.get("artist") or ""))
        return files_left_out(found.unreachable, found.gone)

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        # A Continue (``offset`` past the first page) goes on with the first run's filters (the
        # page offers none while others are shown); the report is read again from its first page,
        # the pages already read coming from the cache, and the whole list replaces the listed one.
        if offset == 0 or self._run is None:
            self._run = report_arguments(query or {}, self._chosen)
        arguments = dict(self._run)
        self._complete = None
        self._export_artist = str(arguments["artist"])
        result = mapping(
            service.missing_albums_report(**arguments, is_cancelled=is_cancelled, progress=progress)
        )
        if result.get("status") == "choose_artist":
            return self._candidates(service, result)
        if result.get("status") == "complete":
            self._complete = result
        rows = tuple(self._row(item) for item in entries(result.get("albums")))
        missing = sum(not _owned(row) for row in rows)
        name = str(mapping(result.get("artist")).get("name") or "")
        stopped = result.get("status") == "stopped"
        total = int(result.get("total") or 0)
        read = int(result.get("read") or 0)
        nothing = _nothing_missing(result, name, listed=len(rows))
        self._heading = lambda found: (
            words.MISSING_ALBUMS_FOUND(n=found, total=len(rows)) if found else nothing()
        )
        return AuditOutcome(
            rows=rows,
            # The saved record of the last check stays in English.
            headline=(
                f"{plural(missing, 'release group')} missing for {name}"
                if missing
                else nothing.record
            ),
            read_note=with_gone(
                " · ".join(self._read_lines(result, read, total)),
                {GONE: mapping(result.get("library")).get("gone_count")},
            ),
            found=missing,
            cancelled=stopped,
            next_offset=result.get("next_offset") if stopped else None,
            # A check that stopped goes on with the rest; one that ended leaves these out.
            read=read if stopped else max(1, total),
            total=total if stopped else max(1, total),
            unread=0 if stopped else _not_compared(result) + _away(result),
            unread_reasons={}
            if stopped
            else named_reasons({_UNDATED: int(result.get("undated") or 0), _AWAY: _away(result)}),
            lines=self._lines(result, mapping(result.get("counts"))),
            stop_reason=_stop_reason(result),
            counts={_MISSING: missing, _OWNED: len(rows) - missing, _BOTH: len(rows)},
        )

    def found_text(self, found: int) -> str:
        return self._heading(found)

    def open_text(self, found: int, checked: int, left: str) -> str:
        """The heading when some release groups were not compared: what was, then the rest."""

        heading = self._heading(found)
        return f"{heading} · {left}" if checked else heading

    def _read_lines(self, result: Mapping[str, Any], read: int, total: int) -> tuple[str, ...]:
        """Which artist was read, how much of the discography, and what each type holds."""

        from beatneat.application.missing_albums import MAX_RELEASE_GROUPS

        artist = mapping(result.get("artist"))
        identity = str(artist.get("musicbrainz_id") or "")
        name = self._about.get(identity) or str(
            artist.get("musicbrainz_name") or artist.get("name") or ""
        )
        found_by = _FOUND_BY.get(str(artist.get("found_by") or ""), words.MISSING_ALBUMS_ARTIST)
        chosen = _scope_words(result)
        return (
            words.TOOL_META_READ(read=read, total=total),
            *(
                (words.MISSING_ALBUMS_LIMITED(limit=MAX_RELEASE_GROUPS),)
                if result.get("limited")
                else ()
            ),
            found_by(artist=name),
            # What the filters left out, also when some albums are missing.
            *((chosen,) if chosen else ()),
            *(
                words.MISSING_ALBUMS_GROUP(
                    type=_type_text(str(group.get("release_type") or "other")),
                    missing=int(group.get("missing") or 0),
                    total=int(group.get("missing") or 0) + int(group.get("in_library") or 0),
                )
                for group in entries(result.get("groups"))
            ),
        )

    def _candidates(self, service: Any, result: Mapping[str, Any]) -> AuditOutcome:
        """Several MusicBrainz artists have the name, or none: the results are the artists."""

        artist = str(mapping(result.get("artist")).get("name") or "")
        rows = tuple(
            ToolRow(
                key=f"artist:{item.get('musicbrainz_id')}",
                cells=(_artist_name(item), words.FIELD_ARTIST(), "", ""),
                why=words.MISSING_ALBUMS_WHICH_WHY(),
                selectable=False,
                payload={"kind": "candidate", **dict(item)},
            )
            for item in entries(result.get("candidates"))
        )
        found = len(rows)
        if not rows:
            rows = (_unknown_row(artist, *names_of(service, artist)),)
        self._heading = lambda found: (
            words.MISSING_ALBUMS_WHICH(artist=artist)
            if found
            else words.TOOL_META_UNKNOWN_HEAD(artist=artist)
        )
        return AuditOutcome(
            rows=rows,
            headline=(
                f"Choose which MusicBrainz artist is {artist}"
                if found
                else f"MusicBrainz knows no artist named {artist}"
            ),
            read_note=words.TOOL_META_UNREAD(),
            found=found,
            lines=(f"{plural(found, 'MusicBrainz artist')} found for {artist}.",),
            # No chip counts artists: they stand under each until one is chosen.
            counts={"artists": found},
        )

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        match = _MATCHED.get(str(item.get("matched_by") or ""), words.TOOL_META_YES)
        return ToolRow(
            key=str(item.get("release_group_id")),
            cells=(
                str(item.get("title") or ""),
                _type_text(str(item.get("release_type") or "other")),
                str(item.get("first_release_date") or words.TOOL_META_UNDATED()),
                match() if item.get("in_library") else words.MISSING_ALBUMS_MISSING(),
            ),
            why=_reason(item),
            selectable=False,
            tooltip=str(item.get("musicbrainz_url") or ""),
            payload={"kind": "album", **dict(item)},
            answer="right" if item.get("in_library") else "",
        )

    def why(self, row: ToolRow) -> Why:
        if row.answer == "absent":
            return _why_unknown(row)
        page = _page_of(row)
        title, kind, released, _held = row.cells
        facts = (
            (words.TOOL_META_ALBUM_TYPE(), kind),
            (words.TOOL_META_ALBUM_DATE(), released),
        )
        return Why(
            title=title,
            text=row.why,
            facts=() if _is_candidate(row) else facts,
            technical=((words.MISSING_ALBUMS_PAGE(), page),) if page else (),
        )

    def _lines(self, result: Mapping[str, Any], counts: Mapping[str, Any]) -> tuple[str, ...]:
        artist = mapping(result.get("artist"))
        filters = mapping(result.get("filters"))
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
        for group in entries(result.get("groups")):
            lines.append(
                f"{group.get('label')}: {int(group.get('missing') or 0):,} missing, "
                f"{int(group.get('in_library') or 0):,} in your library"
            )
        by_group = int(counts.get("in_library_by_release_group") or 0)
        by_title = int(counts.get("in_library_by_title") or 0)
        left_out = int(counts.get("filtered_out") or 0)
        lines.append(
            f"In your library by matched files: {by_group:,}; by title: {by_title:,}; left out "
            f"by the filters: {left_out:,}."
        )
        if undated := int(result.get("undated") or 0):
            lines.append(
                f"Not compared with the chosen years: {plural(undated, 'release group')} "
                "without a date."
            )
        if result.get("limited"):
            lines.append(
                "Only the first 5,000 release groups were read; the export lists those only."
            )
        return tuple(lines)

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        """What the listed rows count as found (the page's count after a Pause, a Cancel or a
        Continue): the missing release groups, or the artists to choose from."""

        return sum(_is_candidate(row) or (_is_album(row) and not _owned(row)) for row in rows)

    # More ------------------------------------------------------------------------------------

    def prepare_action(self, key: str, rows: Sequence[ToolRow]) -> bool:
        """On the window's thread: Export asks where to save the file, and a page opens in the
        browser. Without a complete report Export only says so (no file dialog)."""

        if key == OPEN_PAGE:
            # What is left to run is the message that the browser did not open.
            page = _page_of(rows[0] if rows else None)
            return not (page and self._open_page(page))
        if key != EXPORT_CSV or self._complete is None:
            return True
        self._export_to = self._choose_path(self._export_artist or "Artist")
        return self._export_to is not None

    def run_action(
        self, service: Any, key: str, rows: Sequence[ToolRow], query: Mapping[str, Any]
    ) -> ActionOutcome:
        del service
        row = rows[0] if rows else None
        if key == OPEN_PAGE:
            return ActionOutcome(words.MISSING_ALBUMS_NOT_OPENED(url=_page_of(row)))
        if key in {USE_ARTIST, CHANGE_ARTIST}:
            # The artist the last check asked about, whatever the box says by now.
            asked = self._run if self._run is not None else query
            artist = artist_spelling_key(str(asked.get("artist") or ""))
            return self._change(artist) if key == CHANGE_ARTIST else self._use(artist, row)
        return self._export(rows)

    def _use(self, artist: str, row: ToolRow | None) -> ActionOutcome:
        payload = mapping(row.payload if row is not None else None)
        identity = str(payload.get("musicbrainz_id") or "")
        if not identity or not artist:
            return ActionOutcome(words.TOOL_META_SELECT_FIRST())
        self._chosen[artist] = identity
        self._about[identity] = _artist_name(payload)
        return ActionOutcome(words.MISSING_ALBUMS_USING(artist=self._about[identity]), reaudit=True)

    def _change(self, artist: str) -> ActionOutcome:
        if self._chosen.pop(artist, None) is None:
            return ActionOutcome(words.MISSING_ALBUMS_NOTHING_CHOSEN())
        return ActionOutcome("", reaudit=True)

    def _export(self, rows: Sequence[ToolRow]) -> ActionOutcome:
        """The listed release groups as a CSV file, from a report that read everything."""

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

        albums = [mapping(row.payload) for row in rows if _is_album(row)]
        artist = str(mapping(report.get("artist")).get("name") or "")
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
    "CHANGE_ARTIST",
    "EXPORT_CSV",
    "OPEN_PAGE",
    "RELEASE_FILTERS",
    "TYPE_FILTERS",
    "USE_ARTIST",
    "MissingAlbumsTool",
    "parse_years",
    "report_arguments",
    "write_csv",
]
