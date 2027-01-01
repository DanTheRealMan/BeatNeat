"""Choose a recovery folder before confirmation. Never redirect an in-flight write."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.recovery_capacity import (
    RecoveryCapacityAssessment,
    RecoveryCapacityError,
    assess_recovery_capacity_for,
)
from beatneat.ui import messages_full_auto as words
from beatneat.ui import messages_review as review
from beatneat.ui.storage_sizes import storage_size

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

type Document = dict[str, Any]


def unwritten(row: Mapping[str, Any]) -> bool:
    """A closed capacity check, with no earlier repair, cover, tag write or move."""
    return (
        row.get("outcome") == "recovery_capacity_required"
        and row.get("applied") is False
        and not row.get("artwork_embedded")
        and not row.get("recovery_required")
        and not row.get("error")
        and not any(v for k, v in row.items() if k.endswith(("_operation_id", "_operation_ids")))
    )


def pause_text(details: Mapping[str, Any]) -> str:
    return words.SPACE_PAUSE(
        count=f"{details['planned_file_count']:,}",
        needed=storage_size(details["planned_bytes"]),
        free=storage_size(details["disk_free_bytes"]),
    )


class CapacityPause(ValueError):
    def __init__(self, assessment: RecoveryCapacityAssessment, response: str) -> None:
        self.assessment = assessment
        self.cleanup = response == "cleanup"
        self.details = dict(
            planned_file_count=assessment.planned_file_count,
            planned_bytes=assessment.planned_bytes,
            disk_free_bytes=assessment.disk_free_bytes,
        )
        message = pause_text(self.details)
        if self.cleanup:
            message += " " + words.CLEANUP_HINT()
        if response == "secondary":
            message += " " + words.SECOND_UNAVAILABLE()
        super().__init__(message)


@dataclass(frozen=True)
class SecondFolder:
    primary: Path
    root: Path
    device: int
    number: int

    @property
    def notice(self) -> str:
        return words.SECOND_DESTINATION(folder=str(self.root))

    def require_same(self, root: Path) -> None:
        """Also check between songs, before reserving space in a long run."""
        try:
            info = _plain_directory(root)
        except OSError as exc:
            raise ValueError(words.SECOND_UNAVAILABLE()) from exc
        if root != self.root or (info.st_dev, info.st_ino) != (self.device, self.number):
            raise ValueError(words.SECOND_UNAVAILABLE())


def _plain_directory(root: Path) -> os.stat_result:
    if (
        not root.is_absolute()
        or root == root.parent
        or ".." in root.parts
        or root.drive.startswith("\\\\")
    ):
        raise ValueError(words.SECOND_UNAVAILABLE())
    for folder in (*reversed(root.parents), root):
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(words.SECOND_UNAVAILABLE())
    if (
        not info.st_ino
        or root.resolve(strict=True) != root
        or not os.access(root, os.R_OK | os.W_OK)
    ):
        raise ValueError(words.SECOND_UNAVAILABLE())
    return info


def second_folder(service: AutomationService) -> SecondFolder:
    return checked_folder(service._settings(), service._library_root_paths())


def checked_folder(settings: UserSettings, library_roots: list[Path]) -> SecondFolder:
    primary = settings_backup_root(settings)
    root = Path(settings.secondary_recovery_directory or "")
    if settings.full_auto_recovery_response != "secondary" or primary is None:
        raise ValueError(words.SECOND_UNAVAILABLE())
    info = _plain_directory(root)
    for other in (primary, *library_roots):
        other = other.resolve(strict=False)
        if root.is_relative_to(other) or other.is_relative_to(root):
            raise ValueError(words.SECOND_UNAVAILABLE())
    return SecondFolder(primary, root, info.st_dev, info.st_ino)


# A desktop selection checks all parts together. Nested previews (e.g. convert first)
# must use that exact choice, even when a single part would fit in the primary folder.
_scope: ContextVar[tuple[int, SecondFolder | None] | None] = ContextVar(
    "full_auto_recovery", default=None
)


def active(service: AutomationService) -> bool:
    scope = _scope.get()
    return scope is not None and scope[0] == id(service)


def folder(service: AutomationService) -> SecondFolder | None:
    scope = _scope.get()
    return scope[1] if scope is not None and scope[0] == id(service) else None


def binding(service: AutomationService, settings: UserSettings) -> Document:
    if settings.full_auto_recovery_response == "current":
        return {}
    fields: Document = {"full_auto_recovery_response": settings.full_auto_recovery_response}
    if second := folder(service):
        second.require_same(second.root)
        fields["second_recovery_folder"] = [
            str(second.primary),
            str(second.root),
            second.device,
            second.number,
        ]
    return fields


@contextmanager
def using(service: AutomationService, second: SecondFolder | None) -> Iterator[None]:
    if second and second_folder(service) != second:
        raise ValueError(review.RUN_SETTING_CHANGED())
    token = _scope.set((id(service), second))
    try:
        with service._batch_settings():
            yield
    finally:
        _scope.reset(token)


def check(
    service: AutomationService, root: Path, count: int, size: int
) -> RecoveryCapacityAssessment:
    settings = service._settings()
    second = folder(service)
    if second:
        # Recount even if an earlier directory of the same name was recently measured.
        assessment = assess_recovery_capacity_for(
            settings.model_copy(update={"recovery_usage_check": "walk_every_check"}),
            root,
            planned_file_count=count,
            planned_bytes=size,
            reserve=False,
        )
    else:
        assessment = service._recovery_capacity(
            root, planned_file_count=count, planned_bytes=size, reserve=False
        )
    response = settings.full_auto_recovery_response
    if response != "current" and (
        not assessment.allowed
        or size > assessment.disk_free_bytes
        or (second and assessment.low_disk_warning)
    ):
        raise CapacityPause(assessment, response)
    return assessment


def choose(
    service: AutomationService, build: Callable[[], Document]
) -> tuple[Document, SecondFolder | None]:
    with using(service, None):
        try:
            return build(), None
        except CapacityPause as pause:
            if service._settings().full_auto_recovery_response != "secondary":
                raise
            try:
                alternate = second_folder(service)
            except (OSError, ValueError, RuntimeError) as exc:
                raise pause from exc
    try:
        with using(service, alternate):
            plan = build()
            if plan:
                plan["warning"] = (plan.get("warning", "") + " " + alternate.notice).strip()
                plan["recovery_notice"] = alternate.notice
            return plan, alternate
    except (OSError, RecoveryCapacityError) as exc:
        raise ValueError(words.SECOND_UNAVAILABLE()) from exc


def standalone(
    service: AutomationService, paths: list[Path], **options: Any
) -> tuple[Document, SecondFolder | None]:
    """CLI, API and MCP use one preview, including any conversions and companion files."""
    from beatneat.automation.full_auto_selection import Space

    def build() -> Document:
        page = service.preview_full_auto(paths, **options)
        settings = service._settings()
        root = settings_backup_root(settings)
        if root is None:
            raise ValueError(words.REQUIRED(needs=words.RECOVERY()))
        space = Space(root, settings.backup_strategy == "database_history")
        space.add(page)
        space.check(service)
        return page

    return choose(service, build)


@contextmanager
def execution(service: AutomationService, paths: list[Path], **options: Any) -> Iterator[None]:
    if active(service) or service._settings().full_auto_recovery_response == "current":
        yield
        return
    _, second = standalone(service, paths, store_reviewed_covers=False, **options)
    with using(service, second):
        yield
