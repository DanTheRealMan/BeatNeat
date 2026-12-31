"""Tools > Tags and names > Release IDs: the adapter of its page.

A file written for one album can keep the MusicBrainz IDs of an album it was on before, and Plex
then lists it with the wrong album. This tool writes the IDs of the album BeatNeat chose, or
removes the old ones. Nothing else in the file changes.

* **Check** runs ``library.release_ids.audit`` over the whole scope: every file BeatNeat wrote, or
  those in one folder. It only reads, and it can be paused.
* **Apply** plans the ticked files with ``library.release_ids.repair.preview``, asks once, and
  writes them with ``.execute`` (at most ``MAX_FILES`` at a time). **Undo** is ``.undo``.
* After either, ``recheck`` reads only the files that were written, not the whole scope.
* A file whose album another program changed is never repaired. Until a scan has read the change the
  check counts it as open; after it the file is of another album, and nothing is open.

0.9.9: the first tool on the redesigned page (``page_style = "scope"``), and the example the others
follow. What the page itself does is in ``ui/tool_run.py`` and ``ui/tool_page_view.py``; what
Credits and Copied comments do the same way is in ``ui/whole_check_tool.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from beatneat.application.release_id_audit import AUDIT_STATUSES
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.named_files import NAMED, with_all
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import entries, mapping, plural
from beatneat.ui.tool_left_open import CHANGED
from beatneat.ui.tool_model import (
    ApplyOutcome,
    AuditOutcome,
    Change,
    NextStep,
    ToolFilter,
    ToolOption,
    ToolRow,
    Why,
)
from beatneat.ui.whole_check_tool import (
    UNEXPLAINED,
    WholeCheckTool,
    left_out_badge,
    why_left_out,
)
from beatneat.ui.write_confirmation import ChangeRow

# The chips above the results: value, words, the statuses of the audit each holds.
_REPAIR: Final = "repair"
_CHIPS: Final[tuple[tuple[str, Message, tuple[str, ...]], ...]] = (
    (_REPAIR, words.RELEASE_IDS_REPAIR, ("set_release", "remove_stale")),
    ("nothing", words.RELEASE_IDS_NOTHING, ("unverified",)),
    ("changed", words.RELEASE_IDS_CHANGED, ("changed_since_scan", "changed_since_write")),
    ("unreadable", words.RELEASE_IDS_UNREADABLE, ("unreadable",)),
    ("right", words.RELEASE_IDS_RIGHT, ("ok", "not_album_write")),
)
_CHIP_OF: Final = {status: value for value, _words, statuses in _CHIPS for status in statuses}
# The values a person can read, and the IDs that stay folded.
_VALUES: Final[dict[str, Message]] = {
    "album_type": words.RELEASE_IDS_TYPE,
    "album_status": words.RELEASE_IDS_STATUS,
    "release_country": words.RELEASE_IDS_COUNTRY,
    "barcode": words.RELEASE_IDS_BARCODE,
    "catalog_number": words.RELEASE_IDS_CATALOG,
}
_IDS: Final[dict[str, Message]] = {
    "album_id": words.RELEASE_IDS_ID_RELEASE,
    "release_group_id": words.RELEASE_IDS_ID_GROUP,
    "release_track_id": words.RELEASE_IDS_ID_TRACK,
    "album_artist_ids": words.RELEASE_IDS_ID_ALBUM_ARTIST,
    "artist_ids": words.RELEASE_IDS_ID_ARTIST,
    "recording_id": words.RELEASE_IDS_ID_RECORDING,
    "disc_id": words.RELEASE_IDS_ID_DISC,
    "asin": words.RELEASE_IDS_ID_ASIN,
}


def _in_chip(row: ToolRow, value: str) -> bool:
    return _CHIP_OF.get(_status(row)) == value


def _status(row: ToolRow) -> str:
    return str(mapping(row.payload).get("status") or "")


def _joined(values: object) -> str:
    return ", ".join(str(value) for value in values) if isinstance(values, (list, tuple)) else ""


def _named(change: Mapping[str, Any]) -> dict[str, Any]:
    """A planned change with the name the page uses for its field."""

    label = {**_VALUES, **_IDS}.get(str(change.get("field")))
    return {**change, "label": label()} if label else dict(change)


def _written_on(item: Mapping[str, Any]) -> date:
    """The day of the write, in local time."""

    moment = datetime.fromisoformat(str(mapping(item.get("write")).get("occurred_at")))
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone().date()


class ReleaseIdsTool(WholeCheckTool):
    key = "release_ids"
    name = "Release IDs"
    statuses = AUDIT_STATUSES
    subtitle = words.RELEASE_IDS_SUBTITLE.text
    description = words.RELEASE_IDS_START.text
    start_text = words.RELEASE_IDS_START.text
    help_topic = "tool-release-ids"
    columns = (
        words.RELEASE_IDS_FILE.text,
        words.RELEASE_IDS_ALBUM.text,
        words.RELEASE_IDS_CHANGES.text,
    )
    change_column = words.RELEASE_IDS_CHANGES.text
    repair_noun = words.TOOL_ADAPTER_UNDO_NOUN_IDS
    found_words = words.RELEASE_IDS_FOUND
    none_words = words.RELEASE_IDS_NONE
    filters = (
        ToolFilter(
            "folder",
            words.RELEASE_IDS_LOOK_IN.text,
            placeholder=words.RELEASE_IDS_LOOK_IN_HINT.text,
            tooltip=words.RELEASE_IDS_LOOK_IN_TIP.text,
            browse="folder",
        ),
        ToolFilter(
            "show",
            words.RELEASE_IDS_SHOW.text,
            kind="chips",
            choices=with_all([(label.text, value) for value, label, _statuses in _CHIPS]),
            match=_in_chip,
            named=NAMED,
        ),
    )
    options = (
        ToolOption(
            "include_unverified",
            words.RELEASE_IDS_UNEXPLAINED.text,
            words.RELEASE_IDS_UNEXPLAINED_TIP.text,
        ),
    )

    # Scope and check ---------------------------------------------------------------------------

    def _read(self, service: Any) -> Callable[..., Any]:
        return service.audit_release_ids  # type: ignore[no-any-return]

    def audit(
        self,
        service: Any,
        progress: Progress,
        is_cancelled: Callable[[], bool],
        *,
        offset: int = 0,
        query: Mapping[str, Any] | None = None,
    ) -> AuditOutcome:
        result = self._check(service, progress, is_cancelled, offset=offset, query=query)
        rows = self._ticked([self._row(item) for item in self._items(result)], result)
        by_status = mapping(mapping(result.get("summary")).get("by_status"))
        counts = {
            value: sum(int(by_status.get(status) or 0) for status in statuses)
            for value, _words, statuses in _CHIPS
        }
        return self._outcome(
            service,
            result,
            self.adjust_rows(rows, query),
            query,
            found=counts[_REPAIR],
            counts=counts,
            # A file whose other album the Library knows is the person's own choice, not open.
            unread={CHANGED: int(by_status.get("changed_since_scan") or 0)},
            unsolved={UNEXPLAINED: counts["nothing"]},
        )

    @staticmethod
    def proposal(row: ToolRow) -> object:
        """What a tick on this row confirms: all that is known of the file and its change. Which
        write touched the file last is not part of it: an Undo is one too."""

        return {key: value for key, value in mapping(row.payload).items() if key != "latest_write"}

    def found_in(self, rows: Sequence[ToolRow]) -> int:
        return sum(_in_chip(row, _REPAIR) for row in rows)

    # Results -----------------------------------------------------------------------------------

    def _row(self, item: Mapping[str, Any]) -> ToolRow:
        path = str(item.get("path") or "")
        status = str(item.get("status") or "")
        album = str(item.get("album") or "")
        repairable = _CHIP_OF.get(status) == _REPAIR
        if status == "set_release":
            changes = words.RELEASE_IDS_TO_ALBUM(album=album)
        elif status in {"remove_stale", "unverified"}:
            changes = words.RELEASE_IDS_REMOVES()
        else:
            changes = words.RELEASE_IDS_NO_CHANGE()
        return ToolRow(
            key=path,
            cells=(PureWindowsPath(path).name, album, changes),
            why=words.RELEASE_IDS_NOTHING() if status == "unverified" else "",
            selectable=repairable,
            tooltip=path,
            payload=item,
            left_out=left_out_badge(item),
            unread=status in {"changed_since_scan", "unreadable"},
            unsolved=status == "unverified",
        )

    def adjust_rows(
        self, rows: Sequence[ToolRow], query: Mapping[str, Any] | None
    ) -> tuple[ToolRow, ...]:
        """The files nothing explains wait for a tick, or are left out, as the check box says."""

        offered = bool(mapping(query).get("include_unverified"))
        left_out = "" if offered else words.RELEASE_IDS_NOTHING()
        return tuple(
            replace(row, selectable=offered, needs_choice=offered, left_out=left_out)
            if _status(row) == "unverified"
            else row
            for row in rows
        )

    def _is_right(self, row: ToolRow) -> bool:
        return _in_chip(row, "right")

    def why(self, row: ToolRow) -> Why:
        item = mapping(row.payload)
        if row.answer and not item:
            return self._why_answer(row)
        repairable = _in_chip(row, _REPAIR)
        shared = " " + words.RELEASE_IDS_SHARED() if item.get("conflict_group") else ""
        return Why(
            title=row.cells[0],
            path=row.key,
            text=self._reason(row, item) + shared,
            changes=self._changes(item),
            note=words.RELEASE_IDS_NEXT() if repairable else "",
            technical=self._technical(item),
        )

    @staticmethod
    def _reason(row: ToolRow, item: Mapping[str, Any]) -> str:
        if left_out := why_left_out(item):
            return left_out
        status = _status(row)
        fixed = {
            "unverified": words.RELEASE_IDS_WHY_CHOICE
            if row.needs_choice
            else words.RELEASE_IDS_WHY_NOTHING,
            "changed_since_scan": words.RELEASE_IDS_WHY_CHANGED_NOW,
            "changed_since_write": words.RELEASE_IDS_WHY_CHANGED,
            "unreadable": words.RELEASE_IDS_WHY_UNREADABLE,
            "ok": words.RELEASE_IDS_WHY_RIGHT,
            "not_album_write": words.RELEASE_IDS_WHY_ARTIST_ONLY,
        }.get(status)
        if fixed is not None:
            return fixed()
        album = str(mapping(item.get("write")).get("written_album") or item.get("album") or "")
        day = _written_on(item)
        if item.get("ids_missing"):
            return words.RELEASE_IDS_WHY_MISSING(album=album, date=day)
        if old := str(mapping(item.get("evidence")).get("release_title") or ""):
            return words.RELEASE_IDS_WHY_KEPT(album=album, date=day, old=old)
        return words.RELEASE_IDS_WHY_OTHER(album=album, date=day)

    @staticmethod
    def _changes(item: Mapping[str, Any]) -> tuple[tuple[str, Change], ...]:
        """The values now and after that a person can read: whose IDs, the type, the country."""

        planned = entries(mapping(item.get("planned")).get("changes"))
        if not planned:
            return ()
        old = str(mapping(item.get("evidence")).get("release_title") or "")
        if not old and not item.get("ids_missing"):
            old = words.RELEASE_IDS_OLD_ALBUM()
        after = str(item.get("album") or "") if item.get("status") == "set_release" else None
        return (
            (words.RELEASE_IDS_IDS(), Change(old, after)),
            *(
                (label(), Change(_joined(change.get("from")), _joined(change.get("to")) or None))
                for change in planned
                if (label := _VALUES.get(str(change.get("field")))) is not None
            ),
        )

    @staticmethod
    def _technical(item: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        """The IDs themselves, now and after, and the write they came from: folded."""

        planned = {
            str(change.get("field")): change
            for change in entries(mapping(item.get("planned")).get("changes"))
        }
        current = mapping(item.get("current"))
        shown: list[tuple[str, str]] = []
        for field, label in _IDS.items():
            change = planned.get(field)
            if change is not None:
                after = _joined(change.get("to")) or None
                shown.append((label(), Change(_joined(change.get("from")), after).text()))
            elif value := _joined(current.get(field)):
                shown.append((label(), value))
        if operation := str(mapping(item.get("write")).get("operation_id") or ""):
            shown.append((words.RELEASE_IDS_OPERATION(), operation))
        return tuple(shown)

    # Apply and Undo ----------------------------------------------------------------------------

    def _preview_call(
        self, service: Any, paths: list[Path], query: Mapping[str, Any] | None = None
    ) -> Any:
        return service.preview_release_id_repair(
            paths=paths, include_unverified=bool(mapping(query).get("include_unverified"))
        )

    def _execute_call(
        self,
        service: Any,
        confirmation_id: str,
        paths: list[Path],
        progress: Progress,
        query: Mapping[str, Any] | None = None,
    ) -> Any:
        return service.execute_release_id_repair(
            confirmation_id=confirmation_id,
            paths=paths,
            include_unverified=bool(mapping(query).get("include_unverified")),
            progress=progress,
        )

    def _done_text(self, count: int, result: Mapping[str, Any]) -> str:
        said = words.RELEASE_IDS_DONE(n=count)
        if mergeable := self._mergeable(result):
            said += " " + words.RELEASE_IDS_DONE_PLEX(n=mergeable)
        return said

    def _applied(self, result: Mapping[str, Any]) -> ApplyOutcome:
        done = super()._applied(result)
        if not (done.count and self._mergeable(result)):
            return done
        step = NextStep(words.RELEASE_IDS_OPEN_DUPLICATES(), "album_duplicates")
        return replace(done, next_step=step)

    @staticmethod
    def _mergeable(result: Mapping[str, Any]) -> int:
        """The Plex albums the repair made ready to merge."""

        return len(mapping(result.get("plex_album_groups")).get("mergeable_group_ids") or [])

    def _apply_lines(self, result: Mapping[str, Any]) -> tuple[str, ...]:
        return (
            *(
                f"  {item.get('path')}: {plural(len(item.get('changes') or []), 'change')}"
                for item in entries(result.get("files"))
            ),
            *(
                f"  failed: {item.get('path')} · {item.get('message')}"
                for item in entries(result.get("failed_files"))
            ),
        )

    def _undo_call(self, service: Any, operation_id: str) -> Any:
        return service.undo_release_id_repair(operation_id)

    def _summary(self, count: int) -> str:
        return words.RELEASE_IDS_CONFIRM(n=count)

    def _repair_confirmation(
        self, files: Sequence[Mapping[str, Any]], rows: Sequence[ToolRow]
    ) -> tuple[tuple[ChangeRow, ...], str]:
        """Lead with the albums after the preview has verified the changes in the list."""
        shown = {PureWindowsPath(row.key): mapping(row.payload) for row in rows}
        songs: list[ChangeRow] = []
        details: list[str] = []
        for item in files:
            path = PureWindowsPath(str(item.get("path") or ""))
            raw = self._confirm_rows([item])
            changes = self._changes(shown.get(path, {}))
            if not changes or not raw:
                songs.extend(raw)
                continue
            field, album = changes[0]
            songs.append(ChangeRow(path.name, field, album.now, album.after, str(path)))
            songs.extend(row for row in raw if row.kind == "names")
            details.append(str(path))
            details.extend(f"{row.field} · {row.before or '—'} → {row.after or '—'}" for row in raw)
        return tuple(songs), "\n".join(details)

    def _confirm_rows(self, files: Sequence[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
        named = [
            {**item, "changes": [_named(change) for change in entries(item.get("changes"))]}
            for item in files
        ]
        return super()._confirm_rows(named)


__all__ = ["ReleaseIdsTool"]
