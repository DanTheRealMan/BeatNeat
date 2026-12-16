"""The same reviewed picture subset and receipt checks for Activity and Tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from beatneat.application.kodi_cover_guidance import UNDO_GUIDANCE
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_common import plural
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

GROUP: Final = "media_servers.kodi.album_covers.group."
REVIEW: Final = GROUP + "undo.preview"
UNDO: Final = GROUP + "undo.execute"
_AGAIN = "The picture selection changed. Review it again in Activity."


@dataclass(frozen=True, slots=True)
class PictureControls:
    progress: Progress
    is_cancelled: Callable[[], bool] = lambda: False

    def hooks(self, kind: str) -> dict[str, Any]:
        if kind != "items":
            raise ValueError("Use picture progress for the album selection.")
        return {"progress": self.progress, "is_cancelled": self.is_cancelled}


@dataclass(frozen=True, slots=True)
class PictureReview:
    group: str
    confirmation: str
    operations: tuple[str, ...]
    spec: WriteConfirmationSpec

    def result(self, value: object) -> str:
        done, problems = verified_pictures(self.group, self.operations, value, undo=True)
        message = f"Undid {done:,} of {plural(len(self.operations), 'picture')}."
        if done != len(self.operations):
            return " ".join((message, *problems, "Review the remaining pictures in Activity."))
        return f"{message} {UNDO_GUIDANCE}"


def verified_pictures(
    group: str, expected: tuple[str, ...], value: object, *, undo: bool
) -> tuple[int, tuple[str, ...]]:
    error = "The picture receipts could not be verified. Check Activity."
    if not isinstance(value, dict):
        raise ValueError(error)
    done = value.get("done_count")
    problems = value.get("problems")
    if (
        type(done) is not int
        or not 0 <= done <= len(expected)
        or value.get("group_id") != group
        or type(value.get("total")) is not int
        or value["total"] != len(expected)
        or value.get("operation_ids") != list(expected[:done])
        or not isinstance(problems, list)
        or not all(isinstance(reason, str) for reason in problems)
        or (done == len(expected) and problems)
        or value.get("status")
        != ("stopped" if done < len(expected) else "undone" if undo else "written")
    ):
        raise ValueError(error)
    return done, tuple(problems)


def picture_review(group: str, expected: dict[str, str], value: object) -> PictureReview:
    if not isinstance(value, dict) or value.get("group_id") != group:
        raise ValueError(_AGAIN)
    items, skipped = value.get("items"), value.get("skipped")
    if (
        not isinstance(items, list)
        or not isinstance(skipped, list)
        or type(value.get("count")) is not int
        or value["count"] != len(items)
        or value.get("total") != len(items) + len(skipped)
    ):
        raise ValueError(_AGAIN)
    rows: list[ChangeRow] = []
    problems: list[str] = []
    operations: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate([*items, *skipped]):
        if not isinstance(item, dict):
            raise ValueError(_AGAIN)
        operation, target, album = item.get("operation_id"), item.get("target"), item.get("album")
        if (
            not isinstance(operation, str)
            or not operation
            or operation in seen
            or not isinstance(target, str)
            or not target
            or not isinstance(album, str)
            or not album
        ):
            raise ValueError(_AGAIN)
        seen.add(operation)
        # A partial Tools result keeps only the prefix proved by the Save reply.
        if expected.get(operation) != target and not (
            index >= len(items) and operation not in expected and item.get("state") == "not_saved"
        ):
            raise ValueError(_AGAIN)
        if index < len(items):
            operations.append(operation)
            rows.append(
                ChangeRow(album, "Album picture", target, "Move to managed recovery", target)
            )
        else:
            reason = item.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(_AGAIN)
            problems.append(f"{target} · {reason}")
    chosen = set(operations)
    if not expected.keys() <= seen or operations != [
        key for key in reversed(expected) if key in chosen
    ]:
        raise ValueError(_AGAIN)
    if not rows:
        raise ValueError("No matching pictures to undo. " + " ".join(problems))
    confirmation = value.get("confirmation_id")
    if (
        not isinstance(confirmation, str)
        or not confirmation.strip()
        or value.get("status") != "ready"
    ):
        raise ValueError(_AGAIN)
    count = plural(len(rows), "picture")
    spec = WriteConfirmationSpec(
        title=f"Undo {count}",
        confirm_label=f"Undo {count}",
        summary=f"Move {count} into managed recovery. Leave all other files in place.",
        rows=tuple(rows),
        problems=tuple(problems),
        steps=("Verify a recovery copy before removing each matching picture.", UNDO_GUIDANCE),
        unchanged=("songs", "other pictures", "Kodi's cache"),
    )
    return PictureReview(group, confirmation, tuple(operations), spec)
