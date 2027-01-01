"""How the Playlists page asks for playlists and for their changes (0.9.11).

Every call runs on a worker. A window that writes asks its own service; while the background
server writes, the same operations run there as runs that can be stopped until they write. When
the answer to a change gets lost, the record of changes says what became of it; without that
record the page says that it does not know.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from threading import Event
from typing import Any, Final, cast

from beatneat.application.playlist_contract import (
    PLAYLIST_PAGE_SIZE,
    Document,
    PlaylistControls,
    SpreadBy,
)
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.ui import messages_tools_plex as words
from beatneat.ui.playlist_arrange_model import ReadPlaylist, Switches
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_server_service import ToolServerService, ToolService

LIST: Final = "library.playlists.list"
READ: Final = "library.playlists.read"
PREVIEW: Final = "library.playlists.arrange.preview"
EXECUTE: Final = "library.playlists.arrange.execute"
UNDO: Final = "library.playlists.arrange.undo"
RESOLVE: Final = "library.playlists.arrange.resolve"
CHANGES: Final = "library.playlists.arrange.changes"
CHECKED: Final = "library.playlists.check.status"
TARGETS: Final = "library.playlists.export.targets"
LOOK: Final = "library.playlists.export.preview"
WRITE: Final = "library.playlists.export.execute"
COPIES: Final = "library.playlists.copies.list"
SET_COPY: Final = "library.playlists.copies.set"
# What a row says about its playlist, whatever became of the change.
_NAMED: Final = ("playlist", "program", "name", "copy_name", "copy_program")
# What became of a change whose answer got lost.
LOST: Final = "lost"
_NEWEST: Final = 200
_AFTER_LOST: Final = {"done": "applied", "undone": "undone", "open": "interrupted"}


@dataclass(frozen=True, slots=True)
class _Controls(PlaylistControls):
    def hooks(self, _kind: str) -> dict[str, Any]:
        return {
            "progress": self.progress,
            "begin_write": self.begin_write,
            "position": self.position,
            "is_cancelled": self.is_cancelled,
            **({"read_page": self.read_page} if self.read_page is not None else {}),
        }


@dataclass(frozen=True, slots=True)
class PlaylistsRead:
    """The list, when BeatNeat last looked for playlist files, and the changes of before."""

    playlists: list[Document]
    problems: list[Document]
    files_checked_at: str | None
    changes: list[Document] | None
    changes_problem: str = ""
    # Where a playlist can go besides a file. None: this BeatNeat can't write such files.
    targets: list[Document] | None = None
    # The copies in other programs and their nightly renewal. None: they could not be read.
    copies: Document | None = None
    copies_problem: str = ""


class _NeverStarted(ValueError):
    """The server cancelled the run before it began."""


class Stop:
    """What a running step may still do: ``asked`` to stop, or the page is ``closing``."""

    def __init__(self) -> None:
        self.asked, self.closing = Event(), Event()

    def ended(self) -> bool:
        return self.asked.is_set() or self.closing.is_set()


class PlaylistClient:
    """One step's calls. ``service`` is this window's own, or the background server's."""

    def __init__(self, service: ToolService, progress: Progress, stop: Stop) -> None:
        self._service, self._progress, self._stop = service, progress, stop

    @property
    def _remote(self) -> bool:
        return isinstance(self._service, ToolServerService)

    # Reading --------------------------------------------------------------------------------------
    def overview(self) -> PlaylistsRead:
        listed = self._run(LIST, {})
        checked: object = None
        # The age of the list is good to know; without it the list still stands.
        with suppress(Exception):
            checked = self._service.invoke(CHECKED, {}).get("last_checked_at")
        changes, problem = None, ""
        try:
            changes = self.changes()
        except Exception as error:
            problem = str(error)
        targets: list[Document] | None = None
        # Without an answer the page offers no files and no copies.
        with suppress(Exception):
            targets = cast("list[Document]", self._service.invoke(TARGETS, {})["targets"])
        copies, copies_problem = None, ""
        try:
            copies = self.copies()
        except Exception as error:
            copies_problem = str(error)
        return PlaylistsRead(
            cast("list[Document]", listed["playlists"]),
            cast("list[Document]", listed["problems"]),
            None if checked is None else str(checked),
            changes,
            problem,
            targets,
            copies,
            copies_problem,
        )

    def copies(self) -> Document:
        return self._service.invoke(COPIES, {})

    def renew_every_night(self, copy_id: str, on: bool) -> Document:
        """Save the choice for one copy. The answer is the new list."""

        self._service.invoke(SET_COPY, {"copy_id": copy_id, "every_night": on})
        return self.copies()

    def changes(self) -> list[Document]:
        answer = self._service.invoke(CHANGES, {"limit": _NEWEST})
        return cast("list[Document]", answer["changes"])

    def read(self, playlists: Sequence[str], spread_by: SpreadBy) -> list[Document]:
        """Collect pages from one reading, rejecting gaps and stale reads. Empty after a stop."""

        found: list[Document] = []
        for number, ref in enumerate(playlists):
            if self._stop.ended():
                return []
            self._progress(number, len(playlists), "")
            values = {
                "playlist": ref,
                "spread_by": spread_by,
                "offset": 0,
                "limit": PLAYLIST_PAGE_SIZE,
            }
            extra: list[Document] = []
            answer = self._run(READ, values, extra=extra)
            if self._stop.ended():
                return []
            entries = answer["entries"]
            entries.extend(extra)
            total = answer["songs"]
            while len(entries) < total and (entries or not answer["blocked"]):
                values["offset"] = len(entries)
                self._progress(len(entries), total, answer["name"])
                page = self._run(READ, values)
                if self._stop.ended():
                    return []
                if (
                    not page["entries"]
                    or page["offset"] != len(entries)
                    or any(
                        page[k] != answer[k]
                        for k in (
                            "playlist",
                            "songs",
                            "digest",
                            "spread_by",
                            "blocked",
                            "unknown",
                            "spacing",
                        )
                    )
                ):
                    raise ValueError(words.LISTS_MOVED_ON())
                entries.extend(page["entries"])
            if len(entries) > total or len({row["entry"] for row in entries}) != len(entries):
                raise ValueError(words.LISTS_MOVED_ON())
            found.append(answer)
        return found

    # Changing -------------------------------------------------------------------------------------
    def preview(
        self, playlists: Sequence[ReadPlaylist], switches: Switches, copy_name: str | None
    ) -> Document:
        wanted = []
        for playlist in playlists:
            row: Document = {
                "playlist": playlist.ref,
                "digest": playlist.digest,
                "pinned": sorted(playlist.pinned),
            }
            if copy_name is not None:
                row["copy_name"] = copy_name
            wanted.append(row)
        return self._run(
            PREVIEW, {"playlists": wanted, "include_order": True, **switches.arguments()}
        )

    def execute(self, previews: Sequence[Document]) -> list[Document]:
        ids = [str(row["confirmation_id"]) for row in previews]
        try:
            answer = self._run(EXECUTE, {"confirmation_ids": ids})
        except Exception as error:
            return [
                self._found_again(
                    str(row["confirmation_id"])[:32],
                    error,
                    {key: row.get(key) for key in _NAMED},
                )
                for row in previews
            ]
        return cast("list[Document]", answer["playlists"])

    def settle(self, change: Mapping[str, Any], choice: str) -> Document:
        """Undo, or one of the three ways on after a change that stopped."""

        change_id = str(change["change_id"])
        operation, values = UNDO, {"change_id": change_id}
        if choice != "undo":
            operation, values = RESOLVE, {**values, "choice": choice}
        try:
            return self._run(operation, values)
        except Exception as error:
            named = {key: change.get(key) for key in _NAMED}
            return self._found_again(change_id, error, named, before=str(change["state"]))

    # A file or a copy for another program ---------------------------------------------------------
    def look(
        self, playlist: ReadPlaylist, order: Sequence[str] | None, target: Document
    ) -> Document:
        """What a file or a copy would hold. Nothing is written yet."""

        values: Document = {"playlist": playlist.ref, "digest": playlist.digest, **target}
        if order is not None:
            values["order"] = list(order)
        return self._run(LOOK, values)

    def write(self, looked: Mapping[str, Any]) -> Document:
        """Write what ``look`` showed. ``replace`` goes along only when the look named a file."""

        confirmation = str(looked["confirmation_id"])
        values: Document = {"confirmation_id": confirmation}
        if looked.get("replaces") is not None:
            values["replace"] = True
        try:
            return self._run(WRITE, values)
        except Exception as error:
            named = {key: looked.get(key) for key in ("playlist", "program", "name", "path")}
            answer = self._found_again(confirmation[:32], error, named)
            return {**answer, "written": looked["written"], "left_out": looked["left_out"]}

    def _found_again(
        self, change_id: str, error: Exception, named: Document, *, before: str = ""
    ) -> Document:
        """What the record of changes says about a change that gave no answer."""

        result: Document = {
            **named,
            "status": LOST,
            "message": str(error),
            "help": "",
            "change_id": change_id,
            "choices": [],
        }
        try:
            row = next((row for row in self.changes() if row["change_id"] == change_id), None)
        except Exception:
            return result
        if row is not None and row["state"] != before:
            result["status"] = _AFTER_LOST.get(row["state"], "kept")
            result["message"], result["choices"] = row["message"], row["choices"]
        elif self._ended(error):
            # The call is over, and the record shows no step of it.
            result["status"] = "stopped" if isinstance(error, _NeverStarted) else "refused"
            result["choices"] = [] if row is None else row["choices"]
        return result

    def _ended(self, error: Exception) -> bool:
        """Whether nothing can still come of the call: this window's own service ended it, or the
        server refused it or never began it."""

        return not self._remote or (
            isinstance(error, ValueError) and not isinstance(error, DesktopServerUnavailable)
        )

    def _run(
        self, operation: str, values: Document, *, extra: list[Document] | None = None
    ) -> Document:
        def position(done: int, total: int, text: str) -> None:
            self._progress(done, total, text)

        service = self._service
        if operation == LIST or not isinstance(service, ToolServerService):
            controls = _Controls(
                progress=lambda text: self._progress(0, 0, text),
                begin_write=lambda _text: not self._stop.asked.is_set(),
                position=position,
                is_cancelled=self._stop.ended,
                read_page=extra.extend if extra is not None else None,
            )
            if isinstance(service, ToolServerService):
                return service.invoke(operation, values)
            return service.invoke(operation, values, controls=controls)
        answer = service.follow_playlist_recipe(
            operation,
            values,
            progress=self._progress,
            control=lambda: "cancel" if self._stop.asked.is_set() else None,
            on_document=lambda _run: None,
            reconnect_while=lambda: not self._stop.closing.is_set(),
        )
        if answer.get("cancelled") and not ({"status", "playlists"} & answer.keys()):
            raise _NeverStarted("")
        return answer


def require_writer(service: ToolService, refusal: Callable[[], str]) -> None:
    """This window's own service writes only while the window holds writing."""

    if not isinstance(service, ToolServerService):
        permits = getattr(service, "derived_writes_allowed", None)
        if callable(permits) and not permits():
            raise ValueError(refusal())


__all__ = [
    "LOST",
    "PlaylistClient",
    "PlaylistsRead",
    "Stop",
    "require_writer",
]
