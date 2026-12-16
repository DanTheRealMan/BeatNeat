"""Recover a Kodi playlist only while its exact, confirmed swap is still in flight.

The small per-operation record in the library binds one open receipt member before
retirement. Only the receipt and both exact stages together can prove a vacancy.
An index entry or an Activity row alone never authorizes a publication.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel
from beatneat.db.plex_nfo_repository import pending_playlist_target

_PREFIX: Final = "kodi_playlist_swap:"
_KEY = re.compile("[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class PendingPlaylist:
    operation_id: str
    path: Path
    receipt: Path
    digest: str
    waiting: bool
    at: datetime

    @property
    def reason(self) -> str:
        if self.waiting:
            return (
                f"{self.path.name} is waiting after an interrupted repair. "
                "Open Activity for the change. Reconnect its folder and choose Try again now "
                "on Home."
            )
        return (
            f"A change to {self.path.name} is still open. If it stopped, restart BeatNeat "
            "or the automation server."
        )


def _digest(item: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(item, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def remember(
    factory: SessionFactory, operation_id: str, receipt: Path, path: Path, item: dict[str, Any]
) -> None:
    """Record the exact open member before either an Apply or Undo can retire a file."""
    from beatneat.application.playlist_catch_up import _check_writer

    _check_writer()
    try:
        with factory.begin() as session:
            record = session.get(AppSettingModel, _PREFIX + operation_id)
            if record is None:
                record = AppSettingModel(key=_PREFIX + operation_id)
                session.add(record)
            record.value = json.dumps(
                {
                    "schema_version": 1,
                    "path": str(path),
                    "receipt": str(receipt),
                    "sha256": _digest(item),
                    "waiting": False,
                }
            )
            record.updated_at = datetime.now(UTC)
            _check_writer()
    except SQLAlchemyError as exc:
        raise OSError("Could not save the Kodi playlist recovery record.") from exc


def _finish(factory: SessionFactory, operation_id: str, *, waiting: bool = False) -> None:
    from beatneat.application.playlist_catch_up import _check_writer

    _check_writer()
    with factory.begin() as session:
        record = session.get(AppSettingModel, _PREFIX + operation_id)
        if record is None:
            return
        if waiting:
            values = json.loads(record.value)
            values["waiting"] = True
            record.value = json.dumps(values)
        else:
            session.delete(record)
        _check_writer()


def forget(factory: SessionFactory, operation_id: str) -> None:
    """A failed cleanup must not turn a completed write into an unrecorded write."""
    try:
        _finish(factory, operation_id)
    except SQLAlchemyError:
        # The next startup compares the receipt and sees that the swap already ended.
        return


def pending(factory: SessionFactory, *, waiting_only: bool = True) -> list[PendingPlaylist]:
    """Home and Tools can name a disconnected folder without reading it."""
    result = []
    with factory() as session:
        query = select(AppSettingModel).where(
            AppSettingModel.key.startswith(_PREFIX, autoescape=True)
        )
        for row in session.scalars(query):
            op = row.key.removeprefix(_PREFIX)
            try:
                data = json.loads(row.value)
                if (
                    not isinstance(data, dict)
                    or data.get("schema_version") != 1
                    or not _KEY.fullmatch(op)
                ):
                    continue
                path, receipt = Path(data["path"]), Path(data["receipt"])
                waiting = data.get("waiting") is True
                if (
                    not path.is_absolute()
                    or not receipt.is_absolute()
                    or ".." in path.parts
                    or ".." in receipt.parts
                    or not re.fullmatch(r"[0-9a-f]{64}", data["sha256"])
                    or (waiting_only and not waiting)
                ):
                    continue
                result.append(
                    PendingPlaylist(
                        op,
                        path,
                        receipt,
                        data["sha256"],
                        waiting,
                        row.updated_at.replace(tzinfo=UTC),
                    )
                )
            except (TypeError, KeyError, ValueError, RecursionError):
                continue
    return result


def guard_playlist_paths(factory: SessionFactory, paths: Iterable[Path]) -> None:
    """A Kodi playlist can also be the exact M3U file published by a saved rule."""
    targets = {normalize_path(path): path for path in paths}
    if not targets:
        return
    for pin in pending(factory, waiting_only=False):
        if normalize_path(pin.path) in targets:
            raise ValueError(pin.reason)
    if path := pending_playlist_target(factory, targets.values()):
        raise ValueError(
            f"A playlist rule change to {path.name} is still open. "
            "If it stopped, restart BeatNeat or the automation server."
        )


def _activity_state(factory: SessionFactory, op: str) -> str | None:
    from beatneat.application.playlist_catch_up import CATCH_UP_TITLE
    from beatneat.db.models import WorkflowActivityEventModel as Event

    with factory() as session:
        return session.scalar(
            select(Event.event_type)
            .where(
                Event.operation_id == op,
                Event.operation_kind == "tool_run",
                Event.source_path == CATCH_UP_TITLE,
            )
            .order_by(Event.event_index.desc())
            .limit(1)
        )


def _settle(factory: SessionFactory, pin: PendingPlaylist) -> tuple[str, str]:
    """Never retire a file on restart. Publish only into a proven open vacancy."""
    from beatneat.application import playlist_catch_up as jobs
    from beatneat.application.metadata_mutation import _assert_no_reparse_components
    from beatneat.application.playlist_file_transactions import (
        current_playlist,
        playlist_at,
        playlist_backup,
        publish_playlist_stage,
        require_playlist_backup,
    )
    from beatneat.application.playlist_file_updates import require_playlist_roots

    op = pin.operation_id
    folder = pin.receipt.parent
    if (
        pin.receipt.name != jobs.RECEIPT_NAME
        or folder.name != op
        or folder.parent.name != "playlist-catch-up"
        or str(pin.receipt) != jobs._kept_places(factory).get(op)
    ):
        raise ValueError("Unexpected playlist receipt location.")
    for parent in (folder, pin.path.parent):
        _assert_no_reparse_components(parent)
        parent.stat()
    _assert_no_reparse_components(pin.receipt)
    document = jobs._read_receipt(folder, op)
    items = document["playlists"]
    matches = [
        (i, item)
        for i, item in enumerate(items)
        if isinstance(item, dict) and _digest(item) == pin.digest
    ]
    if len(matches) != 1:
        raise ValueError("The recorded replacement is no longer open.")
    index, item = matches[0]
    member = jobs._member(item, op)
    edit = member.edit
    undo = member.undo_state == "restoring"
    if (
        edit.kodi is None
        or str(edit.path) != str(pin.path)
        or member.forward is None
        or (not undo and (not member.replacing or member.undo_state is not None))
        or member.backup != playlist_backup(folder, edit)
    ):
        raise ValueError("The playlist replacement differs from its original plan.")
    require_playlist_roots((edit,), factory)
    require_playlist_backup(edit, member.backup)
    current = current_playlist(edit.path)
    swap = member.undo_swap if undo else member.forward
    original = (
        (swap.staged if swap is not None else member.undo_stage)
        if undo
        else member.forward.rollback
    )
    if original is None:
        raise ValueError("There is no exact earlier copy.")
    if current is None:
        if not jobs._in_flight(member):
            raise ValueError("The two staged files no longer prove an interrupted replacement.")
        jobs._check_writer()
        publish_playlist_stage(original, edit.path)
        current = current_playlist(edit.path)

    # A further interruption may have left the earlier copy already in place.
    before = current == playlist_at(original, edit.path) or (
        not undo and current == member.forward.before
    )
    after = swap is not None and current == (
        swap.before if undo else playlist_at(swap.staged, edit.path)
    )
    if not before and not after:
        raise ValueError("Someone else changed the playlist.")
    end = dict(item)
    if undo:
        end["undo"] = {**item["undo"], "state": "restored" if before else "rolled_back"}
    elif before:
        end["state"] = "rolled_back"
    else:
        end.pop("state")

    def settle(playlists: list[Any]) -> None:
        if playlists != items:
            raise jobs._ReceiptChanged("The playlist repair changed while it was being checked.")
        playlists[index] = end

    # Leave the remainder of a multi-playlist Undo available for explicit confirmation.
    finished_undo = undo and before and len(items) == 1
    jobs._update_receipt(
        folder, op, settle, undone_at=datetime.now(UTC).isoformat() if finished_undo else None
    )
    jobs._discard_every_stage(member, op)
    if before:
        return "rolled_back", f"Put back {pin.path.name} after an interrupted Kodi playlist change."
    return "committed", f"The repaired Kodi playlist {pin.path.name} is in place."


def recover(factory: SessionFactory, operation_id: str | None = None) -> dict[str, str]:
    """Run during writer startup or on an explicit retry from Home."""
    from beatneat.application import playlist_catch_up as jobs
    from beatneat.application.recovery_availability import unavailable

    pins = [
        p
        for p in pending(factory, waiting_only=operation_id is not None)
        if operation_id is None or p.operation_id == operation_id
    ]
    if not pins:
        return {}
    response: dict[str, str] = {}
    with jobs._TRANSACTION_LOCK, jobs._holding_writer(factory, "Kodi playlist recovery"):
        for pin in pins:
            op = pin.operation_id
            state = _activity_state(factory, op)
            if state is None:
                forget(factory, op)
                continue
            try:
                outcome, detail = _settle(factory, pin)
            except (RecursionError, *jobs._FILE_ERRORS) as exc:
                if unavailable(exc) or isinstance(exc, FileNotFoundError):
                    outcome = "waiting"
                    detail = (
                        f"{pin.path.name} is waiting. Reconnect its folder and choose "
                        "Try again now on Home."
                    )
                else:
                    outcome = "recovery_required"
                    detail = (
                        f"Check {pin.path.name} in Activity. Its replacement could not be verified."
                    )
            jobs._check_writer()
            if state == "STARTED" and outcome != "waiting":
                jobs._record_history(factory, op, detail, failed=outcome != "committed")
            _finish(factory, op, waiting=outcome == "waiting")
            response = {"operation_id": op, "outcome": outcome, "detail": detail}
    return response
