"""A Home reminder can request a question. Only an idle desktop start can answer it."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from beatneat import data_folders as folders
from beatneat.application.folder_startup import SERVER_STOP_STEPS
from beatneat.data_folders import DataFolderStartupError, FolderChoiceRequired, choice_file
from beatneat.file_locations import _directory, _parse_choice, choice_note, read_library_choice


@dataclass(frozen=True, slots=True)
class OtherLibrary:
    old: Path
    new: Path
    selected: Path
    answer: bytes
    songs: int
    state: bytes

    @property
    def text(self) -> str:
        path = self.new if self.selected == self.old else self.old
        count = "1 song" if self.songs == 1 else f"{self.songs:,} songs"
        return (
            f"Another library with {count} is at {path}. BeatNeat uses the one at {self.selected}."
        )


def _automatic(old: Path, new: Path) -> tuple[Path, bytes] | None:
    record = read_library_choice(choice_file(old, new), old, new)
    if not record or not record[1]:
        return None
    return record[0], record[2]


def _marked(path: Path, item: OtherLibrary, *, ask: bool, publish: bool = False) -> bool:
    data = item.answer if ask else item.answer + b"\0" + item.state
    name = choice_note(path, data, "ask" if ask else "dismiss")
    if publish:
        folders._publish_choice(name, item.answer)
    saved = _parse_choice(name, item.old, item.new, main=path)
    return saved is not None and saved[2] == item.answer


def requested(old: Path, new: Path) -> bool:
    record = _automatic(old, new)
    if not record:
        return False
    return _marked(choice_file(old, new), OtherLibrary(old, new, *record, 0, b""), ask=True)


def inspect_other(old: Path, new: Path) -> OtherLibrary | None:
    record = _automatic(old, new)
    if not record or requested(old, new):
        return None
    selected, answer = record
    other = new if selected == old else old
    if not _directory(other):
        return None
    summary = folders._observe(other).summary
    if summary.songs <= 0:
        return None
    versions = []
    for suffix in ("", "-wal"):
        try:
            info = (other / (folders._DATABASE + suffix)).lstat()
        except FileNotFoundError:
            continue
        versions.append((suffix, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    state = repr((summary.songs, summary.last_change, versions)).encode("utf-8")
    item = OtherLibrary(old, new, selected, answer, summary.songs, state)
    return None if _marked(choice_file(old, new), item, ask=False) else item


def home_notice(old: Path, new: Path) -> OtherLibrary | str | None:
    """Read a writer's identity only for a pending request. The byte lock has no names."""
    if not requested(old, new):
        return inspect_other(old, new)
    import os

    from beatneat.application.upgrade_reservation import API_SERVER_KIND, MCP_SERVER_KIND
    from beatneat.db.writer_lease import live_holder_record

    advice = "To choose, close the other BeatNeat programs first."
    another_writer = False
    for folder in (old, new):
        if not _directory(folder) or folders._observe(folder).summary.reason:
            return f"BeatNeat cannot read the library at {folder}. Your request is still pending."
        holder = live_holder_record(folder / folders._DATABASE)
        if not holder or holder.process_id == os.getpid():
            continue
        another_writer = True
        if holder.kind == API_SERVER_KIND:
            return (
                f"{advice} The automation server is running. Your request is saved.\n"
                f"{SERVER_STOP_STEPS}"
            )
        if holder.kind == MCP_SERVER_KIND:
            return f"{advice} Stop the MCP server in its client, then start BeatNeat again."
        if holder.kind == "desktop app":
            return f"{advice} Close the other window, then start BeatNeat again."
    return (
        f"{advice} Then start BeatNeat again."
        if another_writer
        else "Start BeatNeat again to choose."
    )


def respond(item: OtherLibrary, *, ask: bool) -> None:
    if _automatic(item.old, item.new) != (item.selected, item.answer):
        raise DataFolderStartupError("The library choice changed. Reopen BeatNeat.")
    if not _marked(choice_file(item.old, item.new), item, ask=ask, publish=True):
        raise DataFolderStartupError("BeatNeat could not save the reminder. Try again.")


def ask_if_free(
    old: Path, new: Path, choose: Callable[[FolderChoiceRequired], Path | None]
) -> bool:
    """Wait for both libraries to be readable and idle. Cancel keeps the request pending."""
    if not requested(old, new):
        return True
    with ExitStack() as stack:
        try:
            stack.enter_context(folders._library_lock(old, new, exclusive=True))
        except DataFolderStartupError as exc:
            cause = exc.__cause__
            if isinstance(cause, BlockingIOError) or getattr(cause, "winerror", None) == 33:
                return False
            raise
        original = _automatic(old, new)
        if not original or not requested(old, new):
            return True
        if folders._old_name_is_blocked(old, new) or not all(_directory(p) for p in (old, new)):
            return False
        left, right = folders._observe(old).summary, folders._observe(new).summary
        if left.reason or right.reason:
            return False
        question = FolderChoiceRequired(left, right)
        selected = choose(question)
        if selected is None:
            return True
        if (
            selected not in (old, new)
            or not _directory(selected)
            or _automatic(old, new) != original
            or not requested(old, new)
        ):
            raise DataFolderStartupError("The library choice changed. Reopen BeatNeat.")
        path = choice_file(old, new)
        payload = b"legacy" if selected == old else b"current"
        folders._publish_choice(choice_note(path, original[1], "picked"), payload)
        if read_library_choice(path, old, new) != (selected, "", payload):
            raise DataFolderStartupError(
                "Another start chose a different library. Reopen BeatNeat."
            )
        return True
