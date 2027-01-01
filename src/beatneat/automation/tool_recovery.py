"""Route only tools with a complete, repeatable preview and a journaled backup path.

A failed capacity *preview* may be rebuilt once. The writer is never retried. Plans
that have their own outer authority (Full Auto, album Review and partitioned jobs)
must not switch destinations underneath it.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from typing import TYPE_CHECKING, Any, Concatenate, Protocol

from beatneat.automation import full_auto_recovery as recovery
from beatneat.ui import messages_write_safety as words

if TYPE_CHECKING:
    from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
    from beatneat.automation.service import AutomationService

type Document = dict[str, Any]
_previewing: ContextVar[bool] = ContextVar("tool_recovery_preview", default=False)


class _NoRoom(ValueError):
    pass


def checked(check: RecoveryCapacityAssessment) -> RecoveryCapacityAssessment:
    if not check.allowed and _previewing.get():
        raise _NoRoom(check.message)
    return check


def _choose(
    service: AutomationService, build: Callable[[], Document]
) -> tuple[Document, recovery.SecondFolder | None]:
    token = _previewing.set(True)
    try:
        with recovery.using(service, None):
            try:
                return build(), None
            except _NoRoom as blocked:
                try:
                    second = recovery.second_folder(service)
                except (ValueError, OSError, RuntimeError) as exc:
                    raise ValueError(f"{blocked} {words.ROOM_OTHER_FULL()}") from exc
        with recovery.using(service, second):
            result = build()
            second.require_same(second.root)
            return result, second
    finally:
        _previewing.reset(token)


def bound(token: str, second: recovery.SecondFolder) -> str:
    identity = [str(second.primary), str(second.root), second.device, second.number]
    raw = json.dumps([token, identity], ensure_ascii=True).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _route(service: AutomationService, options: dict[str, Any]) -> bool:
    return (
        not recovery.active(service)
        and not options.get("_part")
        and options.get("_prepared") is None
        and options.get("album_review") is None
        and options.get("recovery_capacity", True)
        and service._settings().full_auto_recovery_response == "secondary"
    )


def preview[**P](
    method: Callable[Concatenate[AutomationService, P], Document],
) -> Callable[Concatenate[AutomationService, P], Document]:
    @wraps(method)
    def wrapped(service: AutomationService, /, *args: P.args, **kwargs: P.kwargs) -> Document:
        if not _route(service, kwargs):
            return method(service, *args, **kwargs)
        plan, second = _choose(service, lambda: method(service, *args, **kwargs))
        if second is not None and plan.get("confirmation_id"):
            notice = words.ROOM_DESTINATION(folder=str(second.root))
            original = plan["confirmation_id"]
            plan["confirmation_id"] = bound(original, second)
            for key in ("source_removal_confirmation_id", "preview_id"):
                if plan.get(key) == original:
                    plan[key] = plan["confirmation_id"]
            plan["warning"] = ((plan.get("warning") or "") + " " + notice).strip()
            plan["recovery_notice"] = notice
        return plan

    return wrapped


class _Execution(Protocol):
    def __call__[**P](
        self, method: Callable[Concatenate[AutomationService, P], Document]
    ) -> Callable[Concatenate[AutomationService, P], Document]: ...


def execute(build: Callable[..., Document]) -> _Execution:
    """Only the preview's own options enter its rebuild. Keep all separate consents."""
    names = frozenset(inspect.signature(build).parameters)

    def decorate[**P](
        method: Callable[Concatenate[AutomationService, P], Document],
    ) -> Callable[Concatenate[AutomationService, P], Document]:
        @wraps(method)
        def wrapped(service: AutomationService, /, *args: P.args, **kwargs: P.kwargs) -> Document:
            if not _route(service, kwargs):
                return method(service, *args, **kwargs)
            options = {key: value for key, value in kwargs.items() if key in names}
            plan, second = _choose(service, lambda: build(service, *args, **options))
            if second is not None:
                provided = kwargs.get("confirmation_id")
                if not plan.get("confirmation_id") or provided != bound(
                    plan["confirmation_id"], second
                ):
                    raise ValueError(words.ROOM_CHANGED())
                kwargs["confirmation_id"] = plan["confirmation_id"]
                if kwargs.get("source_removal_confirmation_id") == provided:
                    kwargs["source_removal_confirmation_id"] = plan["confirmation_id"]
            with recovery.using(service, second):
                return method(service, *args, **kwargs)

        return wrapped

    return decorate
