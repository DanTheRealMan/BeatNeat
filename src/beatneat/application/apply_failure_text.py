"""Plain words for an Apply that stopped (0.8.62): which file, why, and what to do next.

Example (production, 2026-11-29): a Review Bulk Apply of 32 files stopped at the third file.
The two files written before it were put back from their verified backups, but every surface
said only "Bulk Apply failed and every completed file was restored from its verified backup."
The batch journal kept ``error_kind: MetadataMutationError`` and ``step: record_intent``. The
cause, a file whose change no longer matched its approval (the approval wrote no genre, the
Apply would have written the file's junk genre "BadMusic"), had to be worked out from the
database by hand.

Now a failed write carries its reason from the place that refused it to everything that shows
it:

* ``MetadataMutationError(kind=..., reason=...)``: the refusal's kind (``SOURCE_CHANGED``,
  ``APPROVAL_CHANGED``...) and, when the refusal knows more, its own plain reason ("its approval
  writes no genre, but this Apply would write "BadMusic"").
* ``failure_reason``: the plain clause for any exception ("the file changed after the
  preview").
* ``next_step``: what to do about it ("Rescan it and approve it again.").
* ``bulk_failure_message`` / ``file_failure_message``: the sentence the batch error, the
  workflow activity row, Activity, Recent jobs and the Apply banner all show::

      Bulk Apply stopped at file 3 of 32, Library\\Some Artist\\03 A Song.mp3:
      its change no longer matches its approval (...), so nothing was written for it. The 2
      files already written were put back from their verified backups. Their approvals stay,
      so they can be applied again. Approve it again in Review. To write the other 31 now,
      leave it out of the selection and apply again.

  A write that changed nothing says so first ("Nothing was written: Bulk Apply refused file 1
  of 29, ..., because ..."), never "no file was changed, or a write needs recovery".

A file is named by its path inside the library (``member_name``), never by its full path, so
two copies with one title are told apart by their folders.
Messages never hold secrets: they are built from the transaction's own reasons and tag values.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from beatneat.application.mutation_plan import MutationManifest

# The refusal kinds a write names (``MetadataMutationError.kind``).
SOURCE_CHANGED: Final = "source_changed"
SOURCE_MISSING: Final = "source_missing"
DESTINATION_EXISTS: Final = "destination_exists"
APPROVAL_CHANGED: Final = "approval_changed"
RECOVERY_REQUIRED: Final = "recovery_required"
PATH_TOO_LONG: Final = "path_too_long"
LINK_IN_PATH: Final = "link_in_path"
FILESYSTEM: Final = "filesystem"
VERIFICATION: Final = "verification"
PATH_HOLD: Final = "path_hold"
CHANGE_WAITING: Final = "change_waiting"

_REASONS: Final[dict[str, str]] = {
    SOURCE_CHANGED: "the file changed after the preview",
    SOURCE_MISSING: "the file is no longer where Review found it",
    DESTINATION_EXISTS: "another file already has its new name",
    APPROVAL_CHANGED: "its change no longer matches its approval",
    RECOVERY_REQUIRED: "an earlier Apply of this file still needs recovery",
    PATH_TOO_LONG: "a path the write would create is too long",
    LINK_IN_PATH: "a folder on its path is a link or junction, which a write never follows",
    FILESYSTEM: "the file system refused a step of the write",
    VERIFICATION: "the written copy failed its exact verification",
    PATH_HOLD: "its new name or folder is held",
    CHANGE_WAITING: "an interrupted change of it is still waiting",
}
_NEXT_STEPS: Final[dict[str, str]] = {
    SOURCE_CHANGED: "Rescan it and approve it again.",
    SOURCE_MISSING: "Rescan its folder, then approve it again.",
    DESTINATION_EXISTS: (
        "Rename or move the file that already has that name, or approve keeping the current name."
    ),
    APPROVAL_CHANGED: "Approve it again in Review.",
    RECOVERY_REQUIRED: "Restart BeatNeat to run recovery, then review Activity.",
    PATH_TOO_LONG: "Shorten its name in Review, or let Over-long paths rename it to fit.",
    LINK_IN_PATH: "Move it to an ordinary folder, then rescan it.",
    FILESYSTEM: (
        "Check that the library and recovery folders are reachable and writable, then apply again."
    ),
    VERIFICATION: "Rescan it, then apply again; Activity has the details.",
    PATH_HOLD: "Review the hold in its details, then apply again.",
    CHANGE_WAITING: (
        "Choose Try again now on Home, or see Needs attention in Activity. Then apply again."
    ),
}
_DEFAULT_NEXT_STEP: Final = "Open Activity for the details, then apply again."
_MAX_REASON: Final = 300
_MAX_NAME: Final = 160
# The folders of a full Windows (C:\..., \\server\share\...) or POSIX path inside a message:
# removed, so the path reads as its last name ("at C:\Music\A\x.mp3." -> "at x.mp3."). A folder
# name never ends in a space, so the words between two paths are never taken for a folder.
_PATH_FOLDERS: Final = re.compile(
    r"(?:\b[A-Za-z]:|\\\\[^\\\s\"']+)\\(?:(?:[^\\\n\"':]|:(?!\\))*[^\\\s\"':]\\)*"
    r"|(?<![\w.:])/(?:[^/\s\"']+/)+"
)
# 0.8.64: the first words of this program's own sentences, the only ones a reason's clause
# lower-cases after "because" ("The file changed" -> "the file changed"). Any other first word
# stays as it is, so a file or folder name is never changed ("because Synthetic Source.mp3 was
# left as it is", never "because synthetic Source.mp3").
# The plain words that start a sentence, then those of a write's own technical refusals.
_SENTENCE_LEADS: Final = frozenset(
    [
        "A",
        "All",
        "An",
        "Another",
        "Any",
        "Both",
        "Each",
        "Either",
        "Every",
        "It",
        "Its",
        "Neither",
        "No",
        "None",
        "Not",
        "Nothing",
        "One",
        "Only",
        "Some",
        "Something",
        "Such",
        "That",
        "The",
        "Their",
        "There",
        "These",
        "They",
        "This",
        "Those",
        "Too",
        "Atomic",
        "Committed",
        "Could",
        "Execution",
        "Filesystem",
        "Managed",
        "Metadata",
        "Requested",
        "Transaction",
    ]
)


def failure_kind(exc: BaseException | None) -> str | None:
    """The refusal kind of ``exc`` or of an error in its cause chain (``None``: unknown)."""

    for item in _chain(exc):
        kind = getattr(item, "kind", None)
        if isinstance(kind, str) and kind:
            return kind
    for item in _chain(exc):
        if type(item).__name__ == "PathLimitError":
            return PATH_TOO_LONG
    for item in _chain(exc):
        if isinstance(item, OSError):
            return FILESYSTEM
    return None


def failure_reason(exc: BaseException | None, *, paths: Iterable[Path] = ()) -> str:
    """The plain clause that says why ``exc`` stopped a write ("the file changed after ...").

    A refusal's own ``reason`` first, then its kind's, then its message (full paths shortened
    to their names, bounded). A clause that starts with the name of one of ``paths`` (the file,
    its name without the extension, or its folder) keeps that name exactly as it is.
    """

    paths = tuple(paths)
    names = _names(paths)
    for item in _chain(exc):
        reason = getattr(item, "reason", None)
        if isinstance(reason, str) and reason.strip():
            return _clause(reason, names)
    kind = failure_kind(exc)
    if kind in _REASONS:
        return _REASONS[kind]
    if exc is None:
        return "it stopped without a reason"
    specific = next(
        (item for item in _chain(exc) if type(item).__name__ == "MetadataMutationError"), exc
    )
    return _clause(plain_message(str(specific) or type(specific).__name__, paths=paths), names)


def next_step(exc: BaseException | None) -> str:
    """What to do about ``exc`` ("Rescan it and approve it again.")."""

    kind = failure_kind(exc)
    step = _NEXT_STEPS.get(kind or "", _DEFAULT_NEXT_STEP)
    return step + left_copy_note() if kind == RECOVERY_REQUIRED else step


def left_copy_note() -> str:
    """Explain what survives a restart on systems without verified removal of leftover copies."""

    from beatneat.application import filesystem_safety

    if filesystem_safety.removes_verified_files():
        return ""
    return (
        " On this system BeatNeat can't remove a copy that a stopped Apply left, so the Apply "
        "may stay listed after a restart. Activity names the copy."
    )


def plain_message(message: str, *, paths: Iterable[Path] = ()) -> str:
    """``message`` without full paths (each of ``paths``, then any other, as its name), bounded."""

    text = " ".join(str(message).split())
    for path in sorted({str(path) for path in paths if str(path)}, key=len, reverse=True):
        text = text.replace(path, _name(path))
    text = _PATH_FOLDERS.sub("", text)
    return _bounded(text, _MAX_REASON)


def member_name(manifest: MutationManifest) -> str:
    """A write's file by its path inside the library (its name when it is outside the root)."""

    source = manifest.source.path
    try:
        relative = os.path.relpath(source, manifest.library_root)
    except ValueError:  # another drive
        relative = ""
    if not relative or relative.startswith("..") or os.path.isabs(relative):
        relative = source.name
    return _bounded(relative, _MAX_NAME)


def bulk_failure_message(
    *,
    position: int,
    total: int,
    name: str,
    reason: str,
    completed: int,
    compensated: bool,
    step: str,
    recorded_after_write: bool = False,
    approvals_to_renew: Sequence[str] = (),
    put_back_failure: tuple[int, str, str] | None = None,
    letter_repair: bool = False,
) -> str:
    """The sentence a stopped batch shows (see the module): file ``position`` (1-based) of
    ``total`` named ``name`` stopped it for ``reason``; ``completed`` files had been written
    (counting that file when ``recorded_after_write``: it was written and a later step of the
    batch failed) and were put back (``compensated``) or need recovery; ``approvals_to_renew``
    names the files put back whose approvals could not be kept. ``put_back_failure`` (0.8.65)
    names the file that could not be put back: its position (1-based), name and reason."""

    others = total - 1
    lines: list[str] = []
    action = "Fix garbled letters" if letter_repair else "Bulk Apply"
    if recorded_after_write:
        lines.append(
            f"{action} stopped after writing file {position} of {total}, {name}: {reason}."
        )
    elif compensated and not completed:
        # 0.8.62 (owner): exactly what happened, never "nothing changed, or recovery is needed".
        lines.append(
            f"Nothing was written: {action} stopped at file {position} of {total}, {name}, "
            f"because {reason}."
        )
    elif compensated:
        lines.append(
            f"{action} stopped at file {position} of {total}, {name}: {reason}, so nothing "
            "was written for it."
        )
    else:
        lines.append(f"{action} stopped at file {position} of {total}, {name}: {reason}.")
    if not compensated:
        lines.append(
            "The files already written could not all be put back; they need recovery: restart "
            "BeatNeat to run it, then review Activity." + left_copy_note()
        )
        if put_back_failure is not None:
            lines.append(put_back_failure_sentence(*put_back_failure, total=total))
    else:
        if completed == 1:
            lines.append("The file already written was put back from its verified backup.")
        elif completed > 1:
            lines.append(
                f"The {completed:,} files already written were put back from their verified "
                "backups."
            )
        if letter_repair:
            lines.append(step)
            return " ".join(lines)
        if completed and approvals_to_renew:
            named = ", ".join(approvals_to_renew[:3]) + (
                f" and {len(approvals_to_renew) - 3:,} more" if len(approvals_to_renew) > 3 else ""
            )
            lines.append(f"Approve again before applying: {named}.")
        elif completed:
            lines.append(
                "Its approval stays, so it can be applied again."
                if completed == 1
                else "Their approvals stay, so they can be applied again."
            )
        lines.append(step)
        if others >= 2:
            lines.append(
                f"To write the other {others:,} now, leave it out of the selection and apply again."
            )
        elif others == 1:
            lines.append("To write the other file now, apply it on its own.")
    return " ".join(lines)


def bulk_stopped_message(
    *,
    position: int,
    total: int,
    name: str,
    reason: str,
    kept: int,
    state: str,
    step: str,
) -> str:
    """The sentence of a Bulk Apply that stopped and kept what it had written (0.8.65).

    File ``position`` (1-based) of ``total``, named ``name``, stopped it for ``reason``.
    ``kept`` files were written and stay written. ``state`` says what became of the file
    that stopped it: ``unchanged`` (nothing was written for it), ``written`` (it was written
    and a later step failed) or ``needs_recovery``. ``step`` is what to do about it. Example::

        Bulk Apply stopped at file 37 of 48, Unsorted\\A Song.mp3: the file changed after the
        preview, so nothing was written for it. The 36 files already written stay written.
        Rescan it and approve it again. The 11 files after it were not started; their
        approvals stay, so they can be applied again.
    """

    after = total - position
    lines: list[str] = []
    if state == "written":
        lines.append(
            f"Bulk Apply stopped after writing file {position} of {total}, {name}: {reason}."
        )
        lines.append(_stay_written(kept, "written"))
        lines.append(
            "Library and Review catch up with that file at the next start, or with Reconcile "
            "inventory in Activity."
        )
    elif state == "needs_recovery":
        lines.append(f"Bulk Apply stopped at file {position} of {total}, {name}: {reason}.")
        lines.append(
            "That file needs recovery: restart BeatNeat to run it, or use Reconcile "
            "inventory in Activity." + left_copy_note()
        )
        if kept:
            lines.append(_stay_written(kept, "already written"))
    elif not kept:
        lines.append(
            f"Nothing was written: Bulk Apply stopped at file {position} of {total}, {name}, "
            f"because {reason}."
        )
        lines.append(step)
    else:
        lines.append(
            f"Bulk Apply stopped at file {position} of {total}, {name}: {reason}, so nothing "
            "was written for it."
        )
        lines.append(_stay_written(kept, "already written"))
        lines.append(step)
    if after == 1:
        lines.append(
            "The file after it was not started; its approval stays, so it can be applied again."
        )
    elif after > 1:
        lines.append(
            f"The {after:,} files after it were not started; their approvals stay, so they "
            "can be applied again."
        )
    return " ".join(lines)


def changed_song_names(names: Sequence[str]) -> str:
    """Name the first changed song and count the rest in a bounded refusal."""
    first = PureWindowsPath(names[0]).name
    return f"{first} and {len(names) - 1:,} more" if len(names) > 1 else first


def stale_confirmation_message(
    changed: Sequence[str],
    replanned: Sequence[str] = (),
    unreadable: Sequence[str] = (),
    *,
    what: str = "Bulk Apply",
    advice: str = "Preview again.",
) -> str:
    """Why a confirmed Bulk Apply (or ``what``: one file's Apply) was refused before it wrote
    anything (0.8.65), by file name: the files that changed since the preview, those whose
    planned change is different now although they did not (an approval, a setting, a file beside
    them), and those that can't be read now. Without names (the preview was another program's,
    or only its covers changed) it says only that the confirmation does not match: why is not
    known."""

    parts = []
    if changed:
        parts.append(f"{_up_to_three(changed)} changed since the preview.")
    if replanned:
        start = "What" if parts else "what"
        parts.append(
            f"{start} would be written for {_up_to_three(replanned)} changed since the preview."
        )
    if unreadable:
        parts.append(f"{_up_to_three(unreadable)} can't be read now.")
    said = " ".join(parts) or (f"the confirmation does not match what this {what} would write now.")
    return f"Nothing was written: {said} {advice}"


def run_ended_message(written: int, total: int, error: Exception) -> str:
    """0.9.10: why an Apply in parts ends at a part that isn't as it was confirmed."""

    said = str(error)
    if not written:
        return said
    for nothing in ("Nothing was written: ", "The write was refused before it started. "):
        said = said.removeprefix(nothing)
    left = total - written
    rest = "The last one waits" if left == 1 else f"The other {left:,} wait"
    return f"{written:,} of {total:,} songs were written. {rest} in Review. Why: {said}"


def _up_to_three(names: Sequence[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3:,} more" if len(names) > 3 else "")


def covers_waiting_sentence(names: Sequence[str]) -> str:
    """What a stopped Bulk Apply adds for the files it kept whose listed covers are not written
    yet (0.8.65): which files, and what writes their covers."""

    shown = _up_to_three(names)
    if len(names) == 1:
        return (
            f"The cover for {shown} is not written yet. It waits, and Write them now in Activity "
            "writes it."
        )
    return (
        f"The covers for {shown} are not written yet. They wait, and Write them now in Activity "
        "writes them."
    )


def _stay_written(count: int, how: str) -> str:
    if count == 1:
        return f"The file {how} stays written."
    return f"The {count:,} files {how} stay written."


def put_back_failure_sentence(position: int, name: str, reason: str, *, total: int) -> str:
    """Which file could not be put back, and why (0.8.65): "File 30 of 48, ..., could not be
    put back because ..."."""

    return f"File {position} of {total}, {name}, could not be put back because {reason}."


def refused_members_message(refused: list[tuple[int, str, str]], *, total: int, step: str) -> str:
    """The sentence of a batch refused before it started: each refused (index, name, reason)."""

    first_index, first_name, first_reason = refused[0]
    lines = [
        f"Nothing was written: Bulk Apply refused file {first_index + 1} of {total}, "
        f"{first_name}, because {first_reason}."
    ]
    if len(refused) > 1:
        named = "; ".join(f"file {index + 1}, {name}" for index, name, _reason in refused[1:4])
        more = len(refused) - 4
        lines.append(f"Also refused: {named}" + (f" and {more:,} more" if more > 0 else "") + ".")
    lines.append(step)
    others = total - len(refused)
    leave = "it" if len(refused) == 1 else "them"
    if others >= 2:
        lines.append(
            f"To write the other {others:,} now, leave {leave} out of the selection and apply "
            "again."
        )
    elif others == 1:
        lines.append("To write the other file now, apply it on its own.")
    return " ".join(lines)


def file_failure_message(
    exc: BaseException, *, name: str, paths: Iterable[Path] = (), recovery_required: bool = False
) -> str:
    """The sentence a stopped one-file Apply shows."""

    if recovery_required:
        return (
            f"Apply stopped at {name}, because {failure_reason(exc, paths=paths)}. The file "
            "needs recovery: restart BeatNeat to run it, then review Activity." + left_copy_note()
        )
    return (
        f"Nothing was written: Apply stopped at {name}, because "
        f"{failure_reason(exc, paths=paths)}. {next_step(exc)}"
    )


# 0.8.62: "Bulk Apply wrote nothing:" is the repairs' own sentence (the
# batch put every repair back before any tag was written), so it needs no "or a committed write
# requires recovery" either.
_PLAIN_STARTS: Final = (
    "Nothing was written:",
    "Bulk Apply wrote nothing:",
    "No tags were written:",
    "Bulk Apply stopped",
    "Apply stopped",
)


def failure_title(action: str | None) -> str | None:
    """The banner title of a stopped write (None: not an Apply)."""

    return {
        "bulk_apply": "Bulk Apply stopped",
        "apply": "Apply stopped",
        "queued_apply": "Apply stopped",
    }.get(action or "")


def is_plain_failure(text: str) -> bool:
    """Whether ``text`` is one of this module's sentences (it says what happened itself)."""

    return text.startswith(_PLAIN_STARTS)


def _chain(exc: BaseException | None) -> list[BaseException]:
    found: list[BaseException] = []
    current = exc
    while current is not None and current not in found and len(found) < 12:
        found.append(current)
        current = current.__cause__ or current.__context__
    return found


def _clause(text: str, names: tuple[str, ...] = ()) -> str:
    """A sentence as a clause: no closing stop, and its first letter lower-case only when it
    starts with one of this program's own sentence leads (``_SENTENCE_LEADS``) and not with one
    of ``names`` ("The Wall.mp3 was left as it is" keeps its name). 0.8.64: before, every first
    word but a few was lowered, so a file named first read "because synthetic Source.mp3"."""

    cleaned = " ".join(text.split()).rstrip(" .")
    if cleaned.split(" ", 1)[0] in _SENTENCE_LEADS and not cleaned.startswith(names):
        cleaned = cleaned[0].lower() + cleaned[1:]
    return _bounded(cleaned, _MAX_REASON)


def _names(paths: Iterable[Path | str]) -> tuple[str, ...]:
    """The file and folder names a clause may start with: each path's name, its name without
    the extension, and its folder's name (spaces collapsed, as the clause collapses them)."""

    found: dict[str, None] = {}
    for path in paths:
        text = str(path)
        if not text:
            continue
        pure = PureWindowsPath(text)  # takes both separators
        for name in (pure.name, pure.stem, pure.parent.name):
            collapsed = " ".join(name.split())
            if collapsed:
                found[collapsed] = None
    return tuple(found)


def _name(path: str) -> str:
    trimmed = path.rstrip("\\/")
    return re.split(r"[\\/]", trimmed)[-1] or trimmed


def _bounded(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


__all__ = [
    "APPROVAL_CHANGED",
    "CHANGE_WAITING",
    "DESTINATION_EXISTS",
    "FILESYSTEM",
    "LINK_IN_PATH",
    "PATH_HOLD",
    "PATH_TOO_LONG",
    "RECOVERY_REQUIRED",
    "SOURCE_CHANGED",
    "SOURCE_MISSING",
    "VERIFICATION",
    "bulk_failure_message",
    "bulk_stopped_message",
    "changed_song_names",
    "failure_kind",
    "failure_reason",
    "failure_title",
    "file_failure_message",
    "is_plain_failure",
    "member_name",
    "next_step",
    "plain_message",
    "put_back_failure_sentence",
    "refused_members_message",
]
