"""The version of a playlist that another program saved, before an Undo changes it (0.9.10).

An Undo puts back only its own lines of a playlist, also when another program saved it since. Every
change of BeatNeat has a copy and an Undo of its own, but nobody else keeps what that program saved.
So the playlist goes to the recovery folder first, as it is then, and Activity lists that with its
own Undo. It is the receipt of a playlist catch-up (``application/playlist_catch_up``) with the mark
``kept``, so Activity, Undo and the API find it as they find those.

* Undos that follow each other share one version: the one before the first of them.
* The receipt is written before the playlist changes, and settled with the Undo's prepared copies
  (:func:`settle_version`): by the Undo itself, or by the next start. When the program ended just
  between the Undo's last entry and that, the playlist itself shows that it was changed.
* Without that copy the playlist stays as it is, and the Undo names it.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.metadata_mutation import _assert_no_reparse_components
from beatneat.application.playlist_file_updates import PlaylistEdit
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.application.plex_nfo_transactions import _write_new
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.platform_paths import managed_path

if TYPE_CHECKING:
    from beatneat.application.playlist_file_transactions import PlaylistSwap

KEPT_TITLE: Final = "Playlists before an Undo"
KEPT_UNDO_TITLE: Final = "Playlists before an Undo · Undo"


def keep_version(
    sessions: SessionFactory, since: datetime, swap: PlaylistSwap, written: str, recovery: Path
) -> Path | None:
    """Keep the playlist as it is before the prepared ``swap`` of an Undo, when another program
    saved it since the change (at ``since``) that left it with the SHA-256 ``written``. Returns the
    folder of the copy and its receipt, or None: only BeatNeat changed the playlist. ``recovery``:
    the change's own recovery folder, for a library without one in Settings."""

    from beatneat.application.playlist_catch_up import RECEIPT_NAME, _saved_recovery_folder
    from beatneat.db.newer_playlist_changes import saved_elsewhere

    path, now, after = swap.edit.path, _content(swap.before), _content(swap.staged)
    version = saved_elsewhere(sessions, path, written, since, now[1])
    if version is None:
        return None
    chosen = _saved_recovery_folder(sessions)
    root = (Path(chosen).absolute() if chosen else recovery) / "playlist-catch-up"
    objects = {name: getattr(swap, name).document() for name in ("before", "staged", "rollback")}
    for number in itertools.count():
        key = f"playlist-before-undo:{normalize_path(path)}:{version}:{number}"
        kept = hashlib.sha256(key.encode()).hexdigest()[:32]
        folder = root / kept
        if not path_present(folder / RECEIPT_NAME):
            _begin(sessions, swap, folder, kept, objects)
            return folder
        if (item := _standing(folder, kept)) is None:
            continue
        edit = PlaylistEdit.from_document(item["edit"])
        if (edit.updated_size, edit.updated_sha256) == now and _content(edit.original) != after:
            # The Undo before this one left the playlist so: its version is this one's, too.
            both = replace(edit, updated_size=after[0], updated_sha256=after[1])
            _save(
                folder,
                kept,
                {
                    **item,
                    "edit": both.document(),
                    "earlier": item["edit"],
                    "objects": objects,
                    "state": "replacing",
                },
            )
            return folder
    raise CompanionFileError("The playlist could not be kept.")  # the count has no end


def _begin(
    sessions: SessionFactory,
    swap: PlaylistSwap,
    folder: Path,
    kept: str,
    objects: dict[str, object],
) -> None:
    from beatneat.application.playlist_catch_up import RECEIPT_NAME, _remember_receipt
    from beatneat.application.playlist_file_transactions import (
        playlist_backup,
        require_playlist_backup,
    )
    from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

    size, sha256 = _content(swap.staged)
    # Its entries are the change's own, which say what was changed there.
    edit = replace(
        swap.edit,
        original=swap.before,
        updated_size=size,
        updated_sha256=sha256,
        shared_base=None,
        encoding=None,
    )
    held = swap.rollback.identity
    data = read_sidecar_file(held.path, maximum_bytes=held.size_bytes)[1]
    copy = playlist_backup(folder, edit)
    _assert_no_reparse_components(copy)
    copy.parent.mkdir(parents=True, exist_ok=True)
    if not path_present(copy):
        _write_new(copy, data)
    require_playlist_backup(edit, copy)
    _save(
        folder,
        kept,
        {
            "kept": True,
            "edit": edit.document(),
            "backup": str(copy),
            "old_places": [],
            "objects": objects,
            "state": "replacing",
        },
    )
    _remember_receipt(sessions, kept, folder / RECEIPT_NAME)
    history = partial(
        WorkflowActivityEventStore(sessions).append,
        operation_kind="tool_run",
        source_path=KEPT_TITLE,
        operation_id=kept,
    )
    history(event_type="STARTED", message="Keeping a playlist as another program saved it.")
    history(
        event_type="COMPLETED",
        message=(
            f'Another program had saved the playlist "{edit.path}". An Undo changed only its own '
            f"lines there. Undo brings back the version before that. Its copy is in {folder}."
        ),
    )


def settle_version(folder: Path, staged: NfoFileSnapshot, rollback: NfoFileSnapshot) -> None:
    """Before the prepared copies of an Undo go: say in the receipt whether the playlist changed.
    Only then is the new one gone from its place beside the playlist and the earlier one there."""

    with suppress(CompanionFileError, OSError, KeyError, TypeError, ValueError):
        folder = managed_path(folder)
        item = _items(folder, folder.name)[0]
        if item.get("state") != "replacing":
            return
        changed = not path_present(staged.identity.path) and path_present(rollback.identity.path)
        earlier = item.pop("earlier", None)
        for name in ("objects", "state"):
            item.pop(name, None)
        if not changed and earlier is not None:
            item["edit"] = earlier
        elif not changed:
            item["state"] = "rolled_back"
        _save(folder, folder.name, item)


def _standing(folder: Path, kept: str) -> dict[str, Any] | None:
    """The kept version whose Undo is still offered. None: another one, or one that can't be
    read."""

    try:
        item = _items(folder, kept)[0]
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        return None
    return None if {"state", "undo"} & item.keys() else item


def _items(folder: Path, kept: str) -> list[dict[str, Any]]:
    from beatneat.application.playlist_catch_up import RECEIPT_NAME

    document = json.loads((folder / RECEIPT_NAME).read_text(encoding="utf-8"))
    if document["operation_id"] != kept or document.get("undone_at"):
        raise ValueError("This version of the playlist is back already.")
    return [dict(each) for each in document["playlists"]]


def _save(folder: Path, kept: str, item: dict[str, Any]) -> None:
    from beatneat.application.playlist_catch_up import _write_receipt

    _write_receipt(folder, kept, [item])


def _content(snapshot: NfoFileSnapshot) -> tuple[int, str]:
    return snapshot.identity.size_bytes, snapshot.identity.sha256_hex


__all__ = ["KEPT_TITLE", "KEPT_UNDO_TITLE", "keep_version", "settle_version"]
