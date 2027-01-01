"""Preview, apply and undo of arranged playlists, for every program (0.9.11).

It reads through the sources, lets the engine (``domain/playlist_arrange``) make the order, and
hands the confirmed order to the program's writer (``application/playlist_contract``). It writes
nothing itself but the one-use confirmations.

* **Preview** reads each playlist again and saves one confirmation per playlist. It holds the
  reading's digest, the switches, the seed, the pins, the whole new order and the writer's plan.
* **Apply** reads the playlist once more. Any difference refuses that playlist. The order written
  is the confirmed one, never a new calculation.
* **Each playlist ends for itself.** One that fails or was stopped changes nothing about the
  ones before it, and the ones after it still get their turn. After an error the writer's journal
  says what happened, not a guess.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, replace
from typing import Any, Final, Protocol

from beatneat.application.playlist_contract import (
    PLAYLIST_PAGE_SIZE,
    SPREAD_BY,
    ArrangeChange,
    ArrangeOrder,
    ArrangeRequest,
    Choice,
    Claim,
    Document,
    FactReader,
    LooksFirst,
    PlaylistChanges,
    PlaylistControls,
    PlaylistNotice,
    PlaylistReading,
    PlaylistRef,
    PlaylistSource,
    PlaylistWriter,
    Program,
    SpreadBy,
    WriteResult,
    blocked,
    entry_document,
    error_words,
    picture_document,
    spacing_document,
)
from beatneat.domain.playlist_arrange import (
    ArrangeOptions,
    PlaylistArrangement,
    arrange_playlist,
    playlist_picture,
    playlist_spacing,
)

MAX_PLAYLISTS: Final = 100
_WHAT: Final[Mapping[Program, str]] = {"plex": "Plex playlists", "file": "playlist files"}
_CHANGED: Final = "The playlist changed after the preview. Nothing was written."
_PREVIEW_AGAIN: Final = "Preview it again to see the new order."
_NOT_STARTED: Final = "Stopped before this playlist. Nothing in it was changed."
_UNKNOWN: Final = (
    "BeatNeat lost track of this playlist while it was being changed. Look at it before you "
    "change it again."
)
_FAILED: Final = "BeatNeat could not change this playlist. Nothing was written."
_COPY_INSTEAD: Final = "Arrange an ordinary copy instead."
CONFIRMATION_SECONDS: Final = 3_600
_LOG: Final = logging.getLogger(__name__)


class ArrangePreviews(Protocol):
    """Saved previews. A confirmation ID starts with the 32 hex digits of the change ID."""

    def issue(self, key: str, document: Callable[[str], Document]) -> str:
        """Save ``document(change ID)``, replacing the last one of ``key``."""
        ...

    def get(self, confirmation_id: str) -> Document:
        """ValueError when it was replaced, used or has expired."""
        ...

    def claim(self, confirmation_id: str) -> Claim: ...


class PlaylistArranger:
    def __init__(
        self,
        sources: Sequence[PlaylistSource],
        writers: Sequence[PlaylistWriter],
        previews: ArrangePreviews,
        facts: FactReader,
        writing: Callable[[], AbstractContextManager[object]] = nullcontext,
        copies: Sequence[PlaylistChanges] = (),
    ) -> None:
        """``writing``: takes the right to write for one confirmation or one playlist, so other
        work gets its turn between two playlists. It raises when another program has it.
        ``copies`` (0.9.12): copies in programs whose own playlists are not listed here (JRiver).
        History shows them, and they are undone here too."""

        self.sources = {source.program: source for source in sources}
        self.writers = {writer.program: writer for writer in writers}
        self.previews, self.facts, self.writing = previews, facts, writing
        self.changers: tuple[PlaylistChanges, ...] = (*self.writers.values(), *copies)

    # ---- reading --------------------------------------------------------------------------------
    def listing(self, controls: PlaylistControls | None = None) -> Document:
        """Every playlist of every program, and the programs whose playlists may be missing."""

        controls = controls or PlaylistControls()
        opened = {
            str(change.ref): change for change in self._open_changes() if change.copy_name is None
        }
        rows: list[Document] = []
        problems: list[Document] = []
        for program, source in self.sources.items():
            found = source.listing(controls)
            if found.problem is not None:
                problems.append({"program": program, **found.problem.document()})
            for summary in found.playlists:
                change = opened.get(str(summary.ref))
                if change is not None:
                    summary = replace(summary, blocked=_open_block(change))
                rows.append(summary.document())
        rows.sort(key=lambda row: (row["name"].casefold(), row["playlist"]))
        return {"playlists": rows, "problems": problems}

    def read(
        self,
        ref: PlaylistRef,
        *,
        spread_by: SpreadBy = "artist",
        offset: int = 0,
        limit: int = 100,
        controls: PlaylistControls | None = None,
    ) -> Document:
        """One playlist, entry by entry, with what each is spread by."""

        if type(offset) is not int or type(limit) is not int:
            raise ValueError("Choose whole numbers for the first entry and the number of entries.")
        if offset < 0 or not 1 <= limit <= PLAYLIST_PAGE_SIZE:
            raise ValueError("Choose 1 to 10,000 entries, from entry 0 on.")
        reading = self.reading(ref, controls or PlaylistControls())
        facts = self.facts(reading, _spread_by(spread_by))

        def page(start: int) -> list[Document]:
            return [
                entry_document(i + 1, reading.entries[i], facts.songs[i])
                for i in range(start, min(start + limit, len(reading.entries)))
            ]

        entries = page(offset)
        if controls is not None and controls.read_page is not None:
            for start in range(offset + limit, len(reading.entries), limit):
                if controls.is_cancelled():
                    break
                controls.position(start, reading.songs, reading.name)
                controls.read_page(page(start))
        return {
            **_reading_document(reading),
            "spread_by": spread_by,
            "unknown": facts.unknown,
            "outside_library": sum(not entry.in_library for entry in reading.entries),
            "spacing": spacing_document(playlist_spacing([song.group for song in facts.songs])),
            "offset": offset,
            "limit": limit,
            "entries": entries,
        }

    def changes(self, limit: int = 50) -> Document:
        """What was changed, playlist by playlist: the open changes first, then the newest."""

        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Choose 1 to 500 changes.")
        rows = [change for changer in self.changers for change in changer.changes(limit)]
        rows.sort(key=lambda change: change.changed_at, reverse=True)
        opened = [change for change in rows if change.state == "open"]
        ended = [change for change in rows if change.state != "open"]
        return {
            "changes": [
                change.document() for change in (*opened, *ended[: max(0, limit - len(opened))])
            ]
        }

    # ---- preview --------------------------------------------------------------------------------
    def preview(
        self,
        requests: Sequence[ArrangeRequest],
        options: ArrangeOptions,
        *,
        spread_by: SpreadBy = "artist",
        include_order: bool = False,
        controls: PlaylistControls | None = None,
    ) -> Document:
        """The new order of each playlist, and a confirmation for each that can be changed."""

        controls = controls or PlaylistControls()
        _spread_by(spread_by)
        if not (options.remove_repeats or options.shuffle or options.spread) and any(
            request.copy_name is None for request in requests
        ):
            raise ValueError("Turn on Remove repeats, Shuffle or Spread first.")
        if not 1 <= len(requests) <= MAX_PLAYLISTS:
            raise ValueError("Choose 1 to 100 playlists.")
        if len({str(request.ref) for request in requests}) != len(requests):
            raise ValueError("Choose each playlist once.")
        rows: list[Document] = []
        for number, request in enumerate(requests, 1):
            if controls.is_cancelled():
                return {"status": "cancelled", "playlists": []}
            controls.position(number - 1, len(requests), "Reading the playlists.")
            row = self._preview_one(request, options, spread_by, include_order, controls)
            if row is None:
                return {"status": "cancelled", "playlists": []}
            rows.append(row)
        controls.position(len(requests), len(requests), "Every playlist was read.")
        return {
            "status": "previewed",
            "options": {**asdict(options), "spread_by": spread_by},
            "expires_in_seconds": CONFIRMATION_SECONDS,
            "playlists": rows,
        }

    def _preview_one(
        self,
        request: ArrangeRequest,
        options: ArrangeOptions,
        spread_by: SpreadBy,
        include_order: bool,
        controls: PlaylistControls,
    ) -> Document | None:
        """One playlist's row (None: Stop came before its confirmation was saved)."""

        if request.pinned and request.digest is None:
            # A file's entry IDs are line numbers: in another version they name other songs.
            raise ValueError("Give the digest of the reading the pinned entries come from.")
        copy_name = _copy_name(request.copy_name)
        reading = self.reading(request.ref, controls)
        row: Document = {
            **_reading_document(reading),
            "copy_name": copy_name,
            "pinned": list(request.pinned),
            "confirmation_id": None,
        }
        block = stops(reading.blocked, copy_name)
        if block is not None:
            return {**row, "status": "blocked", "blocked": block.document()}
        if request.digest not in {None, reading.digest}:
            return {**row, "status": "blocked", "blocked": blocked("changed").document()}
        pins = reading.places(request.pinned)
        facts = self.facts(reading, spread_by)
        arranged = arrange_playlist(facts.songs, options, pins)
        ids = [entry.entry_id for entry in reading.entries]
        row |= {
            "blocked": None,
            "unknown": facts.unknown,
            "leaves": len(arranged.leaves),
            "moved": arranged.moved,
            "wanted": arranged.wanted,
            "before": spacing_document(arranged.before),
            "after": spacing_document(arranged.after),
        }
        if include_order:
            row["order"] = [ids[place] for place in arranged.order]
            row["repeats"] = [[ids[place], ids[stays]] for place, stays in arranged.leaves]
            row["picture"] = picture_document(playlist_picture(facts.songs, arranged, pins))
        if arranged.unchanged and copy_name is None:
            return {**row, "status": "unchanged"}
        writer = self.writers.get(reading.ref.program)
        if writer is None:
            block = blocked("not_yet", what=_WHAT[reading.ref.program])
            return {**row, "status": "blocked", "blocked": block.document()}
        plan = writer.plan(_order("0" * 32, reading, arranged, copy_name))
        if plan.blocked is not None:
            return {**row, "status": "blocked", "blocked": plan.blocked.document()}
        if not controls.begin_write("Saving the preview."):
            return None

        def document(change_id: str) -> Document:
            return {
                "order": _order(change_id, reading, arranged, copy_name).document(),
                "plan": plan.document(),
                "options": {**asdict(options), "spread_by": spread_by},
                "pinned": list(request.pinned),
            }

        with self.writing():
            confirmation = self.previews.issue(f"arrange\0{reading.ref}", document)
        return {
            **row,
            "status": "ready",
            "confirmation_id": confirmation,
            "method": plan.method,
            "steps": plan.steps,
            "message": plan.message,
        }

    # ---- apply and undo -------------------------------------------------------------------------
    def execute(
        self, confirmation_ids: Sequence[str], controls: PlaylistControls | None = None
    ) -> Document:
        """Make the confirmed changes, one playlist after the other."""

        controls = controls or PlaylistControls()
        if not 1 <= len(confirmation_ids) <= MAX_PLAYLISTS:
            raise ValueError("Give 1 to 100 confirmation IDs from a preview.")
        # Every confirmation must hold before the first playlist is touched.
        confirmed = {value: self.previews.get(value) for value in confirmation_ids}
        if len(confirmed) != len(confirmation_ids):
            raise ValueError("Give each confirmation ID once.")
        self._require_writing()
        rows: list[Document] = []
        for number, (confirmation, saved) in enumerate(confirmed.items(), 1):
            order = ArrangeOrder.from_document(saved["order"])
            if controls.is_cancelled():
                result = WriteResult("stopped", _NOT_STARTED)
            else:
                named = _named_controls(controls, order.name, number, len(confirmed))
                result = self._execute_one(confirmation, saved, order, named)
            rows.append(_result_document(order.ref, order.name, order.copy_name, None, result))
        return _results(rows)

    def _execute_one(
        self,
        confirmation: str,
        saved: Mapping[str, Any],
        order: ArrangeOrder,
        controls: PlaylistControls,
    ) -> WriteResult:
        writer = self.writers[order.ref.program]
        controls.progress("Checking the playlist once more.")
        reading = self.reading(order.ref, controls)
        block = stops(reading.blocked, order.copy_name)
        if block is not None:
            return WriteResult("refused", block.reason, help=block.help)
        if reading.digest != order.digest:
            return WriteResult("refused", _CHANGED, help=_PREVIEW_AGAIN)
        plan = writer.plan(order)
        if plan.blocked is not None:
            return WriteResult("refused", plan.blocked.reason, help=plan.blocked.help)
        if plan.document() != saved["plan"]:
            return WriteResult("refused", _CHANGED, help=_PREVIEW_AGAIN)
        return self._written(
            writer,
            order.change_id,
            lambda: writer.execute(order, plan, self.previews.claim(confirmation), controls),
        )

    def settle(
        self, change_id: str, choice: Choice, controls: PlaylistControls | None = None
    ) -> Document:
        """Undo a finished change, or decide about one that stopped."""

        writer, change = self._change(change_id)
        if (
            choice == "undo"
            and change.ref.program == "file"
            and change.state == "done"
            and not change.choices
        ):
            # History may still be showing a button from before the copy disappeared.
            return _result_document(
                change.ref,
                change.name,
                change.copy_name,
                change.copy_program,
                WriteResult("refused", change.message, change_id),
            )
        if choice not in change.choices:
            raise ValueError("This can't be done with the change any more. Look at it again.")
        self._require_writing()
        controls = controls or PlaylistControls()
        result = self._written(
            writer,
            change_id,
            lambda: writer.settle(change_id, choice, controls),
            (lambda: writer.look_first(change_id, choice, controls))
            if isinstance(writer, LooksFirst)
            else None,
        )
        return _result_document(
            change.ref, change.name, change.copy_name, change.copy_program, result
        )

    def _written(
        self,
        writer: PlaylistChanges,
        change_id: str,
        write: Callable[[], WriteResult],
        look: Callable[[], WriteResult | None] | None = None,
    ) -> WriteResult:
        """After an error the journal decides whether the playlist was touched. ``look`` comes
        before the right to write is taken, and can end it."""

        before = writer.change(change_id)
        try:
            ended = None if look is None else look()
            if ended is not None:
                return ended
            with self.writing():
                return write()
        except Exception as exc:
            known = isinstance(exc, ValueError | OSError | RuntimeError)
            words = error_words(exc) if known else _FAILED
            if not known:
                _LOG.exception("A playlist change failed.")
            try:
                after = writer.change(change_id)
            except Exception:
                _LOG.exception("The journal of a playlist change could not be read.")
                return WriteResult("interrupted", _UNKNOWN, change_id)
            choices = () if after is None else after.choices
            if after == before or (after is not None and after.state == "closed"):
                return WriteResult("refused", words, change_id if choices else None, (), choices)
            if after is None:
                return WriteResult("interrupted", _UNKNOWN, change_id)
            return WriteResult("interrupted", after.message, change_id, (), choices)

    # ---- small steps ----------------------------------------------------------------------------
    def _require_writing(self) -> None:
        """Refuse the whole call at once when this process can't write at all."""

        with self.writing():
            pass

    def _open_changes(self) -> tuple[ArrangeChange, ...]:
        return tuple(
            change
            for writer in self.writers.values()
            for change in writer.changes(1)
            if change.state == "open"
        )

    def _change(self, change_id: str) -> tuple[PlaylistChanges, ArrangeChange]:
        for changer in self.changers:
            change = changer.change(change_id)
            if change is not None:
                return changer, change
        raise ValueError("BeatNeat has no such change of a playlist.")

    def reading(self, ref: PlaylistRef, controls: PlaylistControls) -> PlaylistReading:
        """The playlist now, with the reason why it can't change."""

        reading = self.sources[ref.program].read(ref.key, controls)
        if reading.blocked is not None:
            return reading
        for change in self._open_changes():
            if change.ref == reading.ref and change.copy_name is None:
                return replace(reading, blocked=_open_block(change))
        return reading


def _spread_by(value: str) -> SpreadBy:
    for known in SPREAD_BY:
        if value == known:
            return known
    raise ValueError("Spread by artist, album, genre, decade or mood.")


def _copy_name(value: str | None) -> str | None:
    if value is None:
        return None
    name = value.strip()
    if not name or len(name) > 120 or not name.isprintable():
        raise ValueError("Choose a name of up to 120 characters on one line for the copy.")
    return name


def stops(block: PlaylistNotice | None, copy_name: str | None) -> PlaylistNotice | None:
    """A playlist that can't change can still be the model of an ordinary copy."""

    return None if block is None or (copy_name is not None and block.copy) else block


def _open_block(change: ArrangeChange) -> PlaylistNotice:
    block = blocked("open_change", playlist=change.name, change_id=change.change_id)
    if change.choices:
        return block
    # Nothing is left to decide: the change's own words say what happened.
    return replace(block, reason=change.message, help=_COPY_INSTEAD, copy=True)


def _reading_document(reading: PlaylistReading) -> Document:
    return {
        "playlist": str(reading.ref),
        "program": reading.ref.program,
        "name": reading.name,
        "digest": reading.digest,
        "songs": reading.songs,
        "blocked": None if reading.blocked is None else reading.blocked.document(),
        "notes": [note.document() for note in reading.notes],
    }


def _order(
    change_id: str,
    reading: PlaylistReading,
    arranged: PlaylistArrangement,
    copy_name: str | None,
) -> ArrangeOrder:
    ids = [entry.entry_id for entry in reading.entries]
    return ArrangeOrder(
        change_id,
        reading.ref,
        reading.name,
        reading.digest,
        tuple((entry.entry_id, entry.key) for entry in reading.entries),
        tuple(ids[place] for place in arranged.order),
        tuple((ids[place], ids[stays]) for place, stays in arranged.leaves),
        copy_name,
    )


def _named_controls(
    controls: PlaylistControls, name: str, number: int, count: int
) -> PlaylistControls:
    """With several playlists every message names the one it is about."""

    if count == 1:
        return controls
    front = f"{name} ({number} of {count}): "
    return replace(
        controls,
        progress=lambda message: controls.progress(front + message),
        begin_write=lambda message: controls.begin_write(front + message),
        position=lambda done, total, message: controls.position(done, total, front + message),
    )


def _result_document(
    ref: PlaylistRef,
    name: str,
    copy_name: str | None,
    copy_program: str | None,
    result: WriteResult,
) -> Document:
    return {
        "playlist": str(ref),
        "program": ref.program,
        "name": name,
        "copy_name": copy_name,
        "copy_program": copy_program,
        **result.document(),
    }


def _results(rows: list[Document]) -> Document:
    """``all_applied`` is the only word about all of them, and only true when each one was."""

    return {
        "all_applied": all(row["status"] == "applied" for row in rows),
        "playlists": rows,
    }


__all__ = ["CONFIRMATION_SECONDS", "MAX_PLAYLISTS", "ArrangePreviews", "PlaylistArranger"]
