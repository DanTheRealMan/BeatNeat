"""The same reviewed picture subset and receipt checks for Activity and Tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from beatneat.application.kodi_cover_guidance import UNDO_GUIDANCE
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import Progress
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

GROUP: Final = "media_servers.kodi.album_covers.group."
REVIEW: Final = GROUP + "undo.preview"
UNDO: Final = GROUP + "undo.execute"


def _guidance() -> str:
    return msg.ACTIVITY_PICTURES_GUIDANCE() if viewing_draft() else UNDO_GUIDANCE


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
        message = msg.ACTIVITY_PICTURES_RESULT(done=done, n=len(self.operations))
        if done != len(self.operations):
            return " ".join((message, *problems, msg.ACTIVITY_PICTURES_REMAINING()))
        return f"{message} {_guidance()}"


def verified_pictures(
    group: str, expected: tuple[str, ...], value: object, *, undo: bool
) -> tuple[int, tuple[str, ...]]:
    error = msg.ACTIVITY_PICTURES_RECEIPTS()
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
        raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
    items, skipped = value.get("items"), value.get("skipped")
    if (
        not isinstance(items, list)
        or not isinstance(skipped, list)
        or type(value.get("count")) is not int
        or value["count"] != len(items)
        or value.get("total") != len(items) + len(skipped)
    ):
        raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
    rows: list[ChangeRow] = []
    problems: list[str] = []
    operations: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate([*items, *skipped]):
        if not isinstance(item, dict):
            raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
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
            raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
        seen.add(operation)
        # A partial Tools result keeps only the prefix proved by the Save reply.
        if expected.get(operation) != target and not (
            index >= len(items) and operation not in expected and item.get("state") == "not_saved"
        ):
            raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
        if index < len(items):
            operations.append(operation)
            rows.append(
                ChangeRow(
                    album,
                    msg.ACTIVITY_PICTURES_FIELD(),
                    target,
                    msg.ACTIVITY_PICTURES_MOVE(),
                    target,
                    kind="tags",
                )
            )
        else:
            reason = item.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
            problems.append(f"{target} · {reason}")
    chosen = set(operations)
    if not expected.keys() <= seen or operations != [
        key for key in reversed(expected) if key in chosen
    ]:
        raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
    if not rows:
        raise ValueError(msg.ACTIVITY_PICTURES_NONE() + " " + " ".join(problems))
    confirmation = value.get("confirmation_id")
    if (
        not isinstance(confirmation, str)
        or not confirmation.strip()
        or value.get("status") != "ready"
    ):
        raise ValueError(msg.ACTIVITY_PICTURES_CHANGED())
    count = len(rows)
    spec = WriteConfirmationSpec(
        title=msg.ACTIVITY_PICTURES_CONFIRM(n=count),
        confirm_label=msg.ACTIVITY_PICTURES_CONFIRM(n=count),
        summary=msg.ACTIVITY_PICTURES_SUMMARY(n=count),
        rows=tuple(rows),
        problems=tuple(problems),
        steps=(msg.ACTIVITY_PICTURES_VERIFY(), _guidance()),
        unchanged=(
            msg.ACTIVITY_PICTURES_SONGS(),
            msg.ACTIVITY_PICTURES_OTHERS(),
            msg.ACTIVITY_PICTURES_CACHE(),
        ),
    )
    return PictureReview(group, confirmation, tuple(operations), spec)
