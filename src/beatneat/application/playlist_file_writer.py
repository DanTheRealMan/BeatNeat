"""Changes playlist files for the Playlists page: the writer of the program ``file`` (0.9.11).

It puts the lines of an M3U or M3U8 file in a new order (``domain/playlist_files.reorder_playlist``)
or saves them as an ordinary copy beside it. Backup, recovery and Undo are those of
:class:`PlaylistFileTransactions`: whatever stops, the file is the old one or the new one.

**Undo of older changes.** The Undo of a Rename, a conversion or a removal puts back the playlist
exactly as that change left it, or its lines by their number. After a new order neither is true any
more, so that Undo refuses until the new order was undone. The question says so
(:data:`_OLDER_UNDO`). Finding the lines by their text instead isn't safe: a line can have stood
there before with the new name, a repeat can have left, and an Undo that stopped is proven by line
number.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.kodi_playlist_recovery import pending as pending_kodi_playlists
from beatneat.application.kodi_playlists import has_credentials
from beatneat.application.m3u_import import read_playlist
from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.pending_file_recovery import open_change_of
from beatneat.application.playlist_contract import (
    ArrangeChange,
    ArrangeOrder,
    ChangeState,
    Choice,
    Claim,
    PlaylistControls,
    PlaylistNotice,
    PlaylistRef,
    Program,
    WritePlan,
    WriteResult,
    blocked,
    error_words,
)
from beatneat.application.playlist_export import PLAYLIST_FORMATS, reads_in_order
from beatneat.application.playlist_file_transactions import fenced
from beatneat.application.playlist_file_updates import _saved_playlist_roots, playlist_library_root
from beatneat.application.playlist_recipe_files import (
    MAX_PLAYLIST_FILE_BYTES,
    SHORTEST_PLAYLIST_FILE,
    NotOurFile,
    PlaylistFilePlan,
    PlaylistFileTransactions,
    recovery_copy_facts,
)
from beatneat.application.playlist_sources import playlist_file_digest
from beatneat.application.plex_nfo_transactions import _require_original_backup, active_backup_path
from beatneat.application.removal_playlists import pending_playlist_removal
from beatneat.application.streamed_payload import StreamedPayload, payload_identity
from beatneat.db.engine import SessionFactory
from beatneat.db.format_conversion_repository import (
    FORMAT_CONVERSION_SPEC,
    FormatConversionPlaylistStore,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_nfo_repository import OTHER_VERSION, PlexNfoEvent, playlist_file_heads
from beatneat.db.plex_repair_journal import RepairJournal
from beatneat.domain.playlist_files import (
    IMPORT_SUFFIXES,
    PlaylistFormatError,
    imported_lines,
    playlist_entry_lines,
    reorder_playlist,
    require_playlist_songs,
)

_LOG: Final = logging.getLogger(__name__)
_OLDER_UNDO: Final = (
    "To undo an older change of this file later, such as a Rename, undo the new order first."
)
_FINISH_FIRST: Final = (
    "Choose Try again now on Home if it is offered there. If not, restart BeatNeat. Then preview "
    "again."
)
_NOT_READ_BACK: Final = (
    "BeatNeat wrote {file}, but reading it back gave another order. Look at the file before you "
    "change it again."
)
_WRITTEN_AGAIN: Final = (
    "BeatNeat wrote this file again since. Undo the newer change first, then this one."
)
_NEWER_CHANGES: Final = 500
type _Check = Callable[[], None]


class PlaylistFileRefused(Exception):
    """A playlist file can't be written now. The notice says why; nothing was written."""

    def __init__(self, notice: PlaylistNotice) -> None:
        super().__init__(notice.reason)
        self.notice = notice


def refuse(code: str, **words: str) -> PlaylistFileRefused:
    return PlaylistFileRefused(blocked(code, **words))


def open_playlist_file_change(factory: SessionFactory, path: Path) -> str | None:
    """The ID of a change of this playlist file that isn't finished, whoever began it: the
    Playlists page, a saved rule, a Rename, a song's Apply, a conversion, a removal or a Kodi
    repair. Reads only; the write itself asks the same journals again."""

    for event in playlist_file_heads(factory, target=path):
        return event.operation_id
    key = normalize_path(path)
    for pin in pending_kodi_playlists(factory, waiting_only=False):
        if normalize_path(pin.path) == key:
            return pin.operation_id
    conversions = FormatConversionPlaylistStore(
        factory, RepairJournal(factory, FORMAT_CONVERSION_SPEC)
    )
    return (
        open_change_of(factory, path)
        or conversions.pending_change({path})
        or pending_playlist_removal({path}, factory)
    )


def require_no_open_change(factory: SessionFactory, path: Path, name: str) -> None:
    change = open_playlist_file_change(factory, path)
    if change is not None:
        notice = blocked("open_change", playlist=name, change_id=change)
        raise PlaylistFileRefused(replace(notice, help=_FINISH_FIRST))


@dataclass(frozen=True, slots=True)
class PlaylistFileSettings:
    """What a write of a playlist file needs from the service."""

    # The current user settings.
    settings: Callable[[], Any]
    # A check that raises once another program has the right to write.
    permit: Callable[[], _Check]
    # Told the ID of each finished change, so Navidrome can scan it.
    written: Callable[[str], None] = lambda _change_id: None


class PlaylistFiles:
    """Plans and writes playlist files with a backup, a journal and an Undo. The arranged files and
    the copies for other programs share it."""

    def __init__(self, factory: SessionFactory, use: PlaylistFileSettings) -> None:
        self.factory, self.use = factory, use
        self.transactions = PlaylistFileTransactions(factory)

    def plan(
        self, target: Path, data: bytes | StreamedPayload, songs: Sequence[str], **about: Any
    ) -> PlaylistFilePlan:
        """The exact file that would be written, or :class:`PlaylistFileRefused`. ``songs``: the
        lines that BeatNeat has to find in ``data`` when it reads the file."""

        export = about.get("purpose") == "export"
        if not export and (not isinstance(data, bytes) or len(data) > MAX_PLAYLIST_FILE_BYTES):
            raise refuse("too_big")
        settings = self.use.settings()
        backup = settings_backup_root(settings)
        if backup is None:
            raise refuse("no_recovery_folder")
        root = playlist_library_root(target, _saved_playlist_roots(self.factory)) or target.parent
        if export and target.is_relative_to(backup):
            raise refuse("export_inside")
        # Migration 0205 checks the new stage and Undo safety size against
        # the journal plan. New exports (no replacement) never need this plan.
        if export and payload_identity(data)[0] > MAX_PLAYLIST_FILE_BYTES:
            raise refuse("export_undo_limit")
        if not export and (backup.is_relative_to(root) or root.is_relative_to(backup)):
            raise refuse("recovery_inside")
        rule = about.pop("recipe_id")
        about_digest = hashlib.sha256(
            json.dumps([rule, about], ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        try:
            if export:
                if not any(
                    target.suffix.lower() == "." + kind and reads_in_order(data, kind, songs)
                    for kind in PLAYLIST_FORMATS
                ):
                    raise refuse("changed")
            elif isinstance(data, bytes):
                require_playlist_songs(target, data, songs)
            plan = self.transactions.plan(rule, about_digest, target, root, backup, data, **about)
            existing = plan.existing
            if existing is not None and existing.identity.sha256_hex == plan.sha256:
                raise refuse("in_order")
            self.transactions.validate_preview(
                plan, replace_existing=True, max_path=settings_max_path(settings)
            )
        except NotOurFile as error:
            raise refuse("not_ours") from error
        except (CompanionFileError, OSError, ValueError) as error:
            raise refuse("refused", detail=str(error)) from error
        return plan

    def write(
        self, plan: PlaylistFilePlan, data: bytes | StreamedPayload, change_id: str, claim: Claim
    ) -> None:
        """Journal and write it. An error says in words that nothing was changed, or leaves an
        open change in the journal."""

        with fenced(self.use.permit()):
            self.transactions.store.preview(
                plan.target_key, plan.serialize(), operation_id=change_id, claim=claim
            )
            if plan.purpose in {"export", "copy"}:
                self.transactions.clear_abandoned_stages(plan.target.parent)
            try:
                self.transactions.execute(
                    plan, change_id, data=data, max_path=settings_max_path(self.use.settings())
                )
            except CompanionFileError as error:
                head = self.head(change_id)
                if head.details.get(OTHER_VERSION) is True:
                    raise CompanionFileError(_other_version_words(head, plan)) from error
                raise
        self.scan(change_id)

    def undo(self, change_id: str) -> None:
        with fenced(self.use.permit()):
            self.transactions.undo(change_id, max_path=settings_max_path(self.use.settings()))
        self.scan(change_id)

    def settle(self, change_id: str) -> PlexNfoEvent:
        """Let a change that stopped end with the old file or the new one, as a start does."""

        with fenced(self.use.permit()):
            return self.transactions.recover_event(self.head(change_id))

    def scan(self, change_id: str) -> None:
        """The file is written: a scan that can't be asked for changes nothing about that."""

        try:
            self.use.written(change_id)
        except Exception:
            _LOG.exception("The scan after a playlist file change could not be planned.")

    def head(self, change_id: str) -> PlexNfoEvent:
        return self.transactions.store.transaction(change_id)[-1]


# event phase: (state, what can be done now)
_STATES: Final[dict[str, tuple[ChangeState, tuple[Choice, ...]]]] = {
    "INTENT_RECORDED": ("open", ("continue",)),
    "PREPARED": ("open", ("continue",)),
    "UNDO_INTENT": ("open", ("continue",)),
    "UNDO_PREPARED": ("open", ("continue",)),
    "COMMITTED": ("done", ("undo",)),
    "UNDO_ABORTED": ("done", ("undo",)),
    "UNDONE": ("undone", ()),
    "ABORTED": ("closed", ()),
    # The file is gone, or BeatNeat's copy of the old version is not proven.
    "RECOVERY_REQUIRED": ("open", ()),
}


@lru_cache(maxsize=512)
def _checked_copy(
    plan: PlaylistFilePlan, operation: str, facts: tuple[Path, int, int, int, int]
) -> None:
    """Remember successful History checks only, bound to the receipt and the file we read."""
    saved = _require_original_backup(plan, operation)
    if saved is None or facts != (
        saved.identity.path,
        saved.identity.size_bytes,
        saved.identity.modified_time_ns,
        saved.device,
        saved.inode,
    ):
        raise CompanionFileError("The recovery copy of the old file could not be verified.")


def playlist_file_change(event: PlexNfoEvent) -> ArrangeChange | None:
    """A change of the journal in the page's words (None: a saved rule's, or only a preview)."""

    if event.phase not in _STATES:
        return None
    plan = PlaylistFilePlan.deserialize(event.plan_document)
    if plan.purpose == "recipe":
        return None
    state, choices = _STATES[event.phase]
    if event.details.get(OTHER_VERSION) is True:
        state, choices = "closed", ()
    message = _words(event, plan, state)
    if "undo" in choices and plan.existing is not None:
        path = active_backup_path(plan, plan.backup_path(event.operation_id, "original"))
        facts = recovery_copy_facts(path, plan.existing.identity.size_bytes)
        if facts is not None:
            try:
                _checked_copy(plan, event.operation_id, facts)
            except CompanionFileError:
                facts = None
        if facts is None:
            choices = ()
            message = (
                "The recovery copy of the old playlist is missing or has changed. "
                "Check the recovery folder and reopen History."
            )
    return ArrangeChange(
        event.operation_id,
        PlaylistRef("file", str(plan.target))
        if plan.purpose == "export"
        else PlaylistRef.parse(plan.playlist),
        plan.target.name if plan.purpose == "export" else plan.name,
        state,
        datetime.fromtimestamp(event.occurred_at, UTC).isoformat(),
        message,
        choices,
        None if plan.purpose == "export" else plan.copy_name,
    )


def _words(event: PlexNfoEvent, plan: PlaylistFilePlan, state: ChangeState) -> str:
    file = plan.target.name
    if event.details.get(OTHER_VERSION) is True:
        return _other_version_words(event, plan)
    if event.phase == "RECOVERY_REQUIRED":
        kept = plan.backup_path(event.operation_id, "original")
        old = "" if plan.existing is None else f" The old version was copied to {kept}."
        return (
            f"BeatNeat stopped while it was changing {file} and can't prove which version is "
            f"there. It leaves the file as it is and can't change it again.{old}"
        )
    if state == "open":
        return (
            f"BeatNeat stopped while it was writing {file}. Continue checks the file: it ends as "
            "the old one or the new one, never half of each."
        )
    if state == "closed":
        return f"{file} was not changed."
    if state == "undone":
        if plan.purpose == "arrange":
            return f"The old order of {file} is back."
        return f"{file} was removed." if plan.existing is None else f"The earlier {file} is back."
    if plan.purpose == "arrange":
        return f"{file} has the new order."
    return f"{plan.target} was written." + (f" It is for {plan.place}." if plan.place else "")


def _other_version_words(event: PlexNfoEvent, plan: PlaylistFilePlan) -> str:
    copy = event.details.get("old_version")
    old = f" BeatNeat's copy of the old version is {copy}." if copy else ""
    return (
        f"Another program saved {plan.target.name} while BeatNeat was changing it. That version "
        f"stays, and you can arrange it again.{old}"
    )


class PlaylistFileWriter:
    """The :class:`PlaylistWriter` of playlist files. It also knows the copies for Kodi and
    Navidrome (``application/playlist_copies``), so History shows them and Undo removes them."""

    program: Program = "file"

    def __init__(self, factory: SessionFactory, use: PlaylistFileSettings) -> None:
        self.factory, self.files = factory, PlaylistFiles(factory, use)

    # ---- plan ------------------------------------------------------------------------------------
    def plan(self, order: ArrangeOrder) -> WritePlan:
        try:
            plan, _data, _texts = self._made(order)
        except PlaylistFileRefused as refused:
            return WritePlan("file", 1, "", blocked=refused.notice)
        evidence = hashlib.sha256(plan.serialize().encode()).hexdigest()
        source = Path(order.ref.key).name
        if plan.purpose == "new":
            message = (
                f"BeatNeat saves the new order as {plan.target.name}. {source} stays as it is."
            )
            return WritePlan("new", 1, message, evidence)
        message = (
            f"BeatNeat writes {source} again in the new order. It keeps the old file, so Undo can "
            f"put it back. {_OLDER_UNDO}"
        )
        return WritePlan("file", 1, message, evidence)

    def _made(self, order: ArrangeOrder) -> tuple[PlaylistFilePlan, bytes, list[str]]:
        """The plan, the new bytes, and the text of every entry in the order asked for."""

        path = Path(order.ref.key)
        try:
            _snapshot, data = read_playlist(path, known=True, importing=True)
        except ValueError as error:
            if not path.parent.is_dir():
                raise refuse("folder_off", folder=str(path.parent)) from error
            if not path_present(path):
                raise refuse("gone") from error
            raise refuse("unreadable", detail=str(error)) from error
        if playlist_file_digest(path, data) != order.digest:
            raise refuse("changed")
        try:
            if path.suffix.lower() in IMPORT_SUFFIXES:
                if order.copy_name is None:
                    raise refuse("import_only", kind=path.suffix[1:].upper())
                # The same numbered entries as in the reading, with no foreign directives.
                lines = imported_lines(path, data)
                data = ("\n".join(lines.values()) + "\n").encode()
                path = path.with_suffix(".m3u8")
            lines = dict(playlist_entry_lines(path, data))
            if any(has_credentials(text.strip()) for text in lines.values()):
                raise refuse("password")
        except PlaylistFormatError as error:
            raise refuse("unreadable", detail=str(error)) from error
        wanted = [int(entry) for entry in order.after]
        try:
            updated = _long_enough(reorder_playlist(path, data, wanted))
            if Path(order.ref.key).suffix.lower() in IMPORT_SUFFIXES:
                updated = b"#EXTM3U\n" + updated
        except PlaylistFormatError as error:
            raise refuse("refused", detail=str(error)) from error
        target = path if order.copy_name is None else _beside(path, order.copy_name)
        require_no_open_change(self.factory, target, target.stem)
        if order.copy_name is not None and path_present(target):
            raise refuse("name_taken", name=order.copy_name)
        texts = [lines[number] for number in wanted]
        plan = self.files.plan(
            target,
            updated,
            texts,
            recipe_id=playlist_file_owner("arrange", str(order.ref)),
            purpose="arrange" if order.copy_name is None else "new",
            playlist=str(order.ref),
            name=order.name,
            copy_name=order.copy_name,
        )
        return plan, updated, texts

    # ---- write -----------------------------------------------------------------------------------
    def execute(
        self, order: ArrangeOrder, plan: WritePlan, claim: Claim, controls: PlaylistControls
    ) -> WriteResult:
        try:
            made, data, texts = self._made(order)
        except PlaylistFileRefused as refused:
            return WriteResult("refused", refused.notice.reason, help=refused.notice.help)
        if hashlib.sha256(made.serialize().encode()).hexdigest() != plan.evidence:
            notice = blocked("changed")
            return WriteResult("refused", notice.reason, help=notice.help)
        if not controls.begin_write(f"Writing {made.target.name}."):
            return WriteResult("stopped", f"Stopped. {made.target.name} was not changed.")
        self.files.write(made, data, order.change_id, claim)
        controls.progress(f"Reading {made.target.name} back.")
        entries = _entries_now(made.target)
        if [text for _entry, text in entries] != texts:
            words = _NOT_READ_BACK.format(file=made.target.name)
            return WriteResult("interrupted", words, order.change_id, (), ("undo",))
        return WriteResult(
            "applied",
            f"{made.target.name} has the new order. BeatNeat read the file back and compared "
            "every song.",
            order.change_id,
            tuple(entry for entry, _text in entries),
            ("undo",),
        )

    def settle(self, change_id: str, choice: Choice, controls: PlaylistControls) -> WriteResult:
        before = PlaylistFilePlan.deserialize(self.files.head(change_id).plan_document)
        file = before.target.name
        if not controls.begin_write(f"Checking {file}."):
            return WriteResult("stopped", f"Stopped. {file} was not changed.", change_id)
        if choice == "undo":
            if self._written_again(change_id, before.target):
                change = self.change(change_id)
                choices = () if change is None else change.choices
                return WriteResult("refused", _WRITTEN_AGAIN, change_id, (), choices)
            try:
                self.files.undo(change_id)
            except CompanionFileError as error:
                return self._undo_refused(change_id, before, error)
        else:
            self.files.settle(change_id)
        head = self.files.head(change_id)
        change = playlist_file_change(head)
        if change is None:  # it had a state before, and its journal only grows
            raise RuntimeError(f"The change of {file} could not be read.")
        if change.state == "open":
            return WriteResult("interrupted", change.message, change_id, (), change.choices)
        # Its entries are named by their lines, so the file says which they are now.
        entries = _entries_now(before.target) if before.purpose == "arrange" else []
        status = {"COMMITTED": "applied", "UNDONE": "undone"}.get(head.phase, "kept")
        return WriteResult(
            "applied" if status == "applied" else "undone" if status == "undone" else "kept",
            change.message,
            change_id,
            tuple(entry for entry, _text in entries),
            change.choices,
        )

    def _written_again(self, change_id: str, target: Path) -> bool:
        """0.9.12: whether a newer change of BeatNeat stands in this file. Its Undo comes first."""

        began = self.files.transactions.store.transaction(change_id)[0].sequence
        for head in playlist_file_heads(self.factory, limit=_NEWER_CHANGES, target=target):
            if head.sequence < began:
                return False
            stands = head.phase in {"COMMITTED", "UNDO_ABORTED"} and head.operation_id != change_id
            if stands and OTHER_VERSION not in head.details:
                first = self.files.transactions.store.transaction(head.operation_id)[0]
                if first.sequence > began:
                    return True
        return False

    def _undo_refused(
        self, change_id: str, plan: PlaylistFilePlan, error: CompanionFileError
    ) -> WriteResult:
        # The full check can detect damage hidden by an unchanged size and timestamp.
        _checked_copy.cache_clear()
        head = self.files.head(change_id)
        change = playlist_file_change(head)
        choices = () if change is None else change.choices
        if change is not None and change.state == "open":
            return WriteResult("interrupted", change.message, change_id, (), choices)
        words = error_words(error)
        if change is not None and not choices:
            words = change.message
        elif plan.target.parent.is_dir():
            try:
                self.files.transactions.committed_plan(change_id)
            except (CompanionFileError, OSError):
                words = f"{plan.target.name} changed after BeatNeat wrote it. Undo left it alone."
                if plan.purpose == "arrange":
                    words += " You can arrange it again as it is now."
        return WriteResult("refused", words, change_id, (), choices)

    # ---- the journal -----------------------------------------------------------------------------
    def changes(self, limit: int) -> tuple[ArrangeChange, ...]:
        heads = {
            event.operation_id: event
            for event in (
                *playlist_file_heads(self.factory, rules=False),
                *playlist_file_heads(self.factory, limit=limit, rules=False),
            )
        }
        newest = sorted(heads.values(), key=lambda event: event.sequence, reverse=True)
        found = (playlist_file_change(event) for event in newest)
        return tuple(change for change in found if change is not None)

    def change(self, change_id: str) -> ArrangeChange | None:
        events = self.files.transactions.store.transaction(change_id)
        return playlist_file_change(events[-1]) if events else None


def playlist_file_owner(*parts: str) -> str:
    """What a file belongs to, as the journal keeps it: only the same owner replaces its file."""

    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]


def _beside(path: Path, name: str) -> Path:
    """The file of a new playlist in the same folder, so relative lines still find their songs."""

    target = playlist_file_name(path.parent, name, path.suffix)
    if target is None:
        raise refuse("bad_name", name=name)
    return target


def playlist_file_name(folder: Path, name: str, suffix: str) -> Path | None:
    """``folder/name.suffix`` when every system can have a file with that name (else None)."""

    file = f"{name}{suffix}"
    if "/" in name or "\\" in name or name.startswith(".") or name != name.strip():
        return None
    # Read as a Windows path: a file made on Linux can stand on a share that Windows uses.
    return None if absolute_media_server_path(f"C:\\{file}") is None else folder / file


def _long_enough(data: bytes) -> bytes:
    """The journal takes no shorter file, so a very short one ends with empty lines: every program
    passes over them."""

    ending = b"\r\n" if b"\r\n" in data else b"\n"
    while len(data) < SHORTEST_PLAYLIST_FILE:
        data += ending
    return data


def _entries_now(path: Path) -> list[tuple[str, str]]:
    """Each entry's ID and text, read from the file again. Empty when it can't be read."""

    try:
        _snapshot, data = read_playlist(path, known=True)
        return [(str(number), text) for number, text in playlist_entry_lines(path, data)]
    except ValueError:
        return []


__all__ = [
    "PlaylistFileRefused",
    "PlaylistFileSettings",
    "PlaylistFileWriter",
    "PlaylistFiles",
    "open_playlist_file_change",
    "playlist_file_change",
    "playlist_file_name",
    "playlist_file_owner",
    "refuse",
    "require_no_open_change",
]
