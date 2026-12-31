"""The Library's files in one folder (0.9.10), for a check of a folder that a person chose: it
lists each of them, also those with nothing to change (``ui/named_files.py``)."""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.audio.media import is_supported_media_path
from beatneat.db.left_out_files import UNUSABLE_STATES
from beatneat.db.models import InventoryRecordModel
from beatneat.filesystem.path_identity import library_key


def tracks_in_folder(sessions: sessionmaker[Session], folder: Path, most: int) -> list[str] | None:
    """The paths of the current files in ``folder`` and the folders below it, by name; None when
    there are more than ``most``."""

    prefix = library_key(folder).rstrip("\\/") + os.sep
    limit = prefix[:-1] + chr(ord(os.sep) + 1)
    record = InventoryRecordModel
    with sessions() as session:
        found = session.scalars(
            select(record.path)
            .where(
                record.normalized_path >= prefix,
                record.normalized_path < limit,
                record.status.not_in(UNUSABLE_STATES),
            )
            .order_by(record.normalized_path)
            .limit(most + 1)
        ).all()
    return None if len(found) > most else [path for path in found if is_supported_media_path(path)]


__all__ = ["tracks_in_folder"]
