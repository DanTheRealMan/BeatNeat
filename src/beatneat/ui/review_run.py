"""The desktop and the writer window ask the same question for a long Review Apply."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from beatneat.application.apply_parts import approval_mark
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.playlists_left import NAMES_KEPT, PLAYLISTS_LEFT
from beatneat.db.review_runs import digest
from beatneat.ui import messages_review as words
from beatneat.ui import review_messages
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.write_confirmation import ChangeRow, PreviewChoice, WriteConfirmationSpec


@dataclass(frozen=True)
class PreparedRun:
    arguments: dict[str, Any]
    prompt: WriteConfirmationSpec
    paths: tuple[Path, ...]
    omitted: tuple[tuple[Path, str], ...] = ()
    keep: Path | None = None
    insufficient_space: bool = False
    confirmed_while_queued: bool = False


def check_run_approvals(
    preview: Mapping[str, Any],
    paths: Sequence[Path],
    approvals: Mapping[Path, tuple[str, SourceIdentity]],
) -> None:
    """0.9.10: an Apply in parts must write the approvals just recorded, of the same files. The
    songs that it leaves out are in its question, each with the reason."""

    said = preview["choice"].get("approvals")
    if not isinstance(said, str):  # a server before 0.9.10
        raise ValueError("The server did not supply a complete Review confirmation.")
    left = {row["path"] for row in preview["refused"]}
    marks = [
        approval_mark(approval, {**asdict(file), "path": str(file.path)})
        for approval, file in (approvals[path] for path in paths if str(path) not in left)
    ]
    if digest(marks) != said:
        raise ValueError("A recorded approval or its file changed. Review it again.")


def _size(amount: int) -> str:
    for scale, unit in ((10**12, "TB"), (10**9, "GB"), (10**6, "MB"), (1000, "KB")):
        if amount >= scale:
            return f"{(amount * 10 + scale - 1) // scale / 10:g} {unit}"
    return f"{amount:,} bytes"


def finished(result: Mapping[str, Any]) -> str:
    """How many songs an Apply wrote, and what it left as it was."""

    wrote = words.RUN_PROGRESS(done=f"{result['written']:,}", total=f"{result['total']:,}")
    left = {each["code"] for each in result.get(PLAYLISTS_LEFT) or ()} - {"playlist_not_needed"}
    kept = [Path(each["path"]).name for each in result.get(NAMES_KEPT) or ()]
    said = []
    refused = [row for row in result.get("refused") or () if row.get("reason") == "source_changed"]
    if refused:
        from beatneat.ui.messages_write_safety import EDIT_SUMMARY

        names = ", ".join(Path(row["path"]).name for row in refused[:3])
        said.append(f"{names}  {EDIT_SUMMARY()}")
    if owed := result.get("covers_owed"):
        wrote = words.RUN_WROTE_TAGS(done=f"{result['written']:,}", total=f"{result['total']:,}")
        names = ", ".join(Path(item["path"]).name for item in owed[:3])
        said.append(words.RUN_COVERS_OWED(count=f"{len(owed):,}", names=names))
    if left:
        said.append(playlists_left_words([result]))
        if "playlist_old_names" in left:
            said.append(words.RUN_PLAYLISTS_WAY_OUT())
    if kept:
        more = [review_messages.LOOK_ALIKES_NOT_BACK_MORE(n=len(kept) - 3)] if len(kept) > 3 else []
        said.append(words.RUN_NAMES_KEPT(n=len(kept), names=", ".join([*kept[:3], *more])))
    return f"{wrote}. {' '.join(said)}" if said else wrote


def prepared(
    rows: list[dict[str, str]],
    preview: dict[str, Any],
    omitted: tuple[tuple[Path, str], ...] = (),
    keep: Path | None = None,
) -> PreparedRun:
    choice = preview["choice"]
    if (
        digest(choice) != preview["confirmation_id"]
        or digest(rows) != choice["selection"]
        or preview["total"] != len(rows)
        or preview["planned"] + len(preview["refused"]) != len(rows)
    ):
        raise ValueError(words.RUN_MISMATCH())
    args: dict[str, Any] = {"selections": rows, "confirmation_id": preview["confirmation_id"]}
    for key in ("source_removal_confirmation_id", "playlist_exception_confirmation_id"):
        if preview.get(key):
            args[key] = preview[key]
    if choice.get("use_history"):
        args["use_history"] = True
    history = choice.get("history", False)
    covers = preview["saved_covers"]
    args["saved_cover_decisions"] = [
        item["decision_id"] for item in covers if Path(item["path"]) != keep
    ]
    args["withdraw_saved_cover_decisions"] = [
        item["decision_id"] for item in covers if Path(item["path"]) == keep
    ]
    changes = [
        ChangeRow(Path(old).name, words.RUN_MOVE(), old, new) for old, new in preview["folders"]
    ]
    changes.extend(
        ChangeRow(Path(item["source"]).name, words.RUN_MOVE(), item["source"], item["target"])
        for item in preview["path_changes"]
    )
    changes.extend(
        ChangeRow(item["name"], words.RUN_COVER(), None, item["path"])
        for item in covers
        if Path(item["path"]) != keep
    )
    skipped = [(Path(row["path"]), row["message"]) for row in preview["refused"]] + list(omitted)
    changes.extend(ChangeRow(path.name, words.RUN_LEFT(), str(path), why) for path, why in skipped)
    total = preview["total"] + len(omitted)
    summary = words.RUN_SUMMARY(
        planned=f"{preview['planned']:,}",
        total=f"{total:,}",
        moves=f"{len(preview['path_changes']):,}",
        covers=f"{len(args['saved_cover_decisions']):,}",
        extra=f"{preview['extra_count']:,}",
        repairs=f"{preview['repair_count']:,}",
        left=f"{len(skipped):,}",
    )
    undo = words.RUN_HISTORY_UNDO() if history else words.RUN_UNDO()
    label = review_messages.DIALOG_APPLY_CHANGES()
    choices: tuple[PreviewChoice, ...] = ()
    if preview.get("kept_files"):
        summary += " " + words.RUN_KEEP(
            count=f"{preview['kept_files']:,}", size=_size(preview["kept_bytes"])
        )
    if history:
        summary += " " + words.RUN_SHORT_SPACE(size=_size(preview["temporary_bytes"])) + " " + undo
    if preview.get("raise_limits"):
        summary += " " + words.RUN_LIMIT(
            count=f"{preview['file_limit']:,}", size=_size(preview["byte_limit"])
        )
        label = words.RUN_RAISE()
        if not history:
            choices = (PreviewChoice("history", words.RUN_HISTORY(), False),)
    if preview.get("songs_fit", preview["planned"]) < preview["planned"]:
        problem = words.RUN_FIT(fit=f"{preview['songs_fit']:,}", total=f"{preview['planned']:,}")
        if history:
            raise ValueError(problem)
        summary = problem + " " + summary
        label = words.RUN_AGAIN()
    return PreparedRun(
        args,
        WriteConfirmationSpec(
            title=words.RUN_TITLE(),
            summary=summary,
            rows=tuple(changes),
            steps=(undo,),
            problems=tuple(preview["warnings"]),
            can_undo=True,
            reversibility=undo,
            confirm_label=label,
            preview_choices=choices,
        ),
        tuple(Path(row["path"]) for row in rows),
        omitted,
        keep,
        preview.get("songs_fit", preview["planned"]) < preview["planned"],
    )
