"""Preview only the mapped folders with newly saved covers, separately from the local write."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from beatneat.application.album_cover_plan import album_cover_device
from beatneat.application.album_cover_transactions import AlbumCoverTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.kodi_follow_up import (
    CHANGES_PER_FOLLOW_UP,
    CONFIRMATION_MINUTES,
    SERVER,
    KodiSettings,
)
from beatneat.application.media_server_settings import map_network_path
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.media_server_follow_up import (
    MediaServerFollowUpJournal,
    latest_preview,
    server_path_key,
)
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent, validate_hex_id

_AGAIN = "The saved pictures or device changed. Preview the folder scan again."


def _line(
    transactions: AlbumCoverTransactions,
    view: KodiSettings,
    receipt: str,
    number: int,
) -> dict[str, Any]:
    validate_hex_id(receipt, "An album picture receipt")
    try:
        plan = transactions.committed_plan(receipt)
        if plan.existing is not None:
            raise ValueError(
                "For a replaced picture, refresh the folder in Tools > Media servers > Kodi > "
                "Cached pictures."
            )
        if not plan.matches_scan_mapping(view):
            raise ValueError(_AGAIN)
    except (CompanionFileError, MetadataMutationError, OSError) as error:
        raise ValueError(_AGAIN) from error
    local = str(plan.target.parent)
    folder = map_network_path(local, view.connection.mappings)
    if not folder:
        raise ValueError(_AGAIN)
    return {
        "n": number,
        "action": "scan",
        "role": "new",
        "operation_id": receipt,
        "file": local,
        "folder": folder,
    }


def preview_saved_folders(
    factory: SessionFactory,
    journal: MediaServerFollowUpJournal,
    settings: UserSettings,
    device: str,
    operation_ids: Sequence[str],
    now: datetime,
) -> dict[str, Any]:
    """No request goes to Kodi until the person confirms these exact folders."""
    view = album_cover_device(settings, device)
    if not view.configured:
        raise ValueError("Set up this Kodi device's address and web server user in Settings.")
    if not operation_ids or len(set(operation_ids)) != len(operation_ids):
        raise ValueError("Select one receipt for each new picture.")
    transactions = AlbumCoverTransactions(factory)
    confirmation = uuid4().hex
    expires = (now + timedelta(minutes=CONFIRMATION_MINUTES)).isoformat()
    events = []
    folders = []
    seen: set[str] = set()
    for start in range(0, len(operation_ids), CHANGES_PER_FOLLOW_UP):
        chunk = operation_ids[start : start + CHANGES_PER_FOLLOW_UP]
        lines = []
        for number, receipt in enumerate(chunk):
            line = _line(transactions, view, receipt, number)
            key = server_path_key(line["folder"])
            if key in seen:
                raise ValueError("Select one picture per Kodi folder.")
            seen.add(key)
            lines.append(line)
            folders.append(line["file"])
        identifier = uuid4().hex
        noun = "folder" if len(lines) == 1 else "folders"
        title = f"Scan {len(lines):,} album {noun} in {view.label}."
        details = {
            "device": view.label,
            "kind": "album_cover_scan",
            "server": SERVER,
            "start": start,
        }
        events.append(
            NewJournalEvent(identifier, "STARTED", identifier, view.scope, title, details)
        )
        events.append(
            NewJournalEvent(
                identifier,
                "PREVIEWED",
                identifier,
                view.scope,
                title,
                {"confirmation_id": confirmation, "expires_at": expires, "lines": lines},
            )
        )
    # Keep every line in the shared follow-up journal or issue no confirmation at all.
    journal.journal.append_many(events)
    return {
        "status": "ready",
        "device": view.label,
        "folders": folders,
        "operation_ids": list(operation_ids),
        "confirmation_id": confirmation,
        "expires_at": expires,
    }


def confirmed_saved_folders(
    factory: SessionFactory,
    journal: MediaServerFollowUpJournal,
    settings: UserSettings,
    confirmation_id: str,
    now: datetime,
) -> list[tuple[KodiSettings, JournalEntry]]:
    """The original local cover receipt must still prove every destination before connecting."""
    entries = sorted(
        journal.confirmed_entries(confirmation_id),
        key=lambda entry: int(entry.started.get("start", 0)),
    )
    transactions = AlbumCoverTransactions(factory)
    pending = []
    for entry in entries:
        if entry.started.get("kind") != "album_cover_scan" or entry.state == "CANCELLED":
            raise ValueError(_AGAIN)
        if entry.state == "COMPLETED":
            continue
        view = album_cover_device(settings, entry.started["device"])
        preview = latest_preview(journal.events(entry.entry_id))
        if not view.configured or view.scope != entry.scope or preview is None:
            raise ValueError(_AGAIN)
        if datetime.fromisoformat(preview.details["expires_at"]) < now:
            raise ValueError("The scan preview expired. Preview the folders again.")
        for number, line in enumerate(preview.details["lines"]):
            if line != _line(transactions, view, line["operation_id"], number):
                raise ValueError(_AGAIN)
        pending.append((view, entry))
    if not pending:
        raise ValueError("Preview the saved folders before scanning them in Kodi.")
    return pending
