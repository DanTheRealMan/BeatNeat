"""Whether a folder's tracks and its image already have the best cover there (0.9.9).

The page of Folder artwork answers that while it reads the pictures it shows, and it needs Qt.
The deep check of the Library check-up gives the same answer here without a screen:

* only the folders that ``folder_art.folder_finding`` calls "compare" are asked;
* the cover of a track comes from the saved cover facts while the file has the size and the time
  they were read at, else from the file. The images of the folder are read;
* a track that can't be opened, also one whose cover is known, or an image nobody can read beside
  a cover that would be right, means that there is no answer.

``tests/ui/test_v099_honest_checkup.py`` compares both on the same folders. Nothing is written.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Literal

from sqlalchemy import select

from beatneat.application.cover_fact_reader import facts_from_picture, read_cover_facts
from beatneat.application.cover_facts import current_facts
from beatneat.application.folder_art import (
    MAX_COMPARED_TRACKS,
    FolderArtAuditService,
    FolderListing,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.cover_facts import PictureFact, picture_fact, picture_groups
from beatneat.providers.reviewer_artwork import ReviewerArtworkError, read_reviewer_image_file

type CoverAnswer = Literal["right", "to_look_at", "unread", "nothing"]

# As many images, and as many different covers of tracks, as the page compares.
_MAX_PICTURES: Final = 16


class FolderCovers:
    """Answer for one folder after the other; safe to call from several threads."""

    def __init__(self, session_factory: SessionFactory, settings: UserSettings) -> None:
        self._session_factory = session_factory
        self._smallest = settings.reviewed_cover_min_pixels
        self._auditor = FolderArtAuditService(
            session_factory, intake_folders=settings.intake_folders
        )

    def answer(self, folder: Path) -> CoverAnswer:
        listing = self._auditor.list_folder(folder)
        if listing.error is not None or len(listing.audio_files) > MAX_COMPARED_TRACKS:
            return "unread"
        if not listing.audio_files:
            return "nothing"
        covers, unread = self._track_covers(listing)
        images = [art.path for art in listing.art_files if art.kind != "plex_background"]
        files = [
            (path, fact)
            for path in images[:_MAX_PICTURES]
            if (fact := _image_fact(path)) is not None
        ]
        if unread:
            return "unread"
        if not self._right(covers, files, len(listing.audio_files)):
            return "to_look_at"
        # An image that can't be read may be another one than the tracks have.
        return "right" if len(files) == len(images) else "unread"

    def _right(
        self,
        covers: Sequence[PictureFact],
        files: Sequence[tuple[Path, PictureFact]],
        tracks: int,
    ) -> bool:
        """Every track has the largest copy of the picture that most of them have, the folder's
        image is that one too, and it is large enough."""

        known: dict[str, PictureFact] = {}
        counts: Counter[str] = Counter()
        for fact in covers:
            if len(known) >= _MAX_PICTURES and fact[0] not in known:
                continue
            known.setdefault(fact[0], fact)
            counts[fact[0]] += 1
        grouped = picture_groups(
            [fact for _path, fact in files]
            + [known[digest] for digest, count in counts.items() for _ in range(count)]
        )
        if not grouped:
            return False
        best = min(grouped[0], key=lambda member: -member.pixels).sha256
        front = next((fact for path, fact in files if path.stem.casefold() == "folder"), None)
        return (
            counts[best] == tracks
            and (front is None or front[0] == best)
            and min(known[best][2:4]) >= self._smallest
        )

    def _track_covers(self, listing: FolderListing) -> tuple[list[PictureFact], int]:
        """The covers of the folder's tracks that have one, and how many tracks can't be read."""

        saved = self._saved_covers(listing)
        covers: list[PictureFact] = []
        unread = 0
        for path, _size, _time in listing.audio_files:
            key = normalize_path(path)
            try:
                if key in saved:
                    fact = saved[key]
                    # Another program may hold the file, and Windows lists its old size and time.
                    path.open("rb").close()
                else:
                    fact = _shown(picture_fact(read_cover_facts(path)))
            except OSError:
                unread += 1
                continue
            if fact is not None:
                covers.append(fact)
        return covers, unread

    def _saved_covers(self, listing: FolderListing) -> dict[str, PictureFact | None]:
        """The covers that are known for these very files; None for a track without one."""

        now = {normalize_path(path): (size, time) for path, size, time in listing.audio_files}
        record = InventoryRecordModel
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    record.id, record.normalized_path, record.size_bytes, record.modified_time_ns
                ).where(record.normalized_path.in_(now))
            ).all()
        same = {
            row.id: row.normalized_path
            for row in rows
            if now[row.normalized_path] == (row.size_bytes, row.modified_time_ns)
        }
        return {
            same[record_id]: _shown(fact.picture)
            for record_id, fact in current_facts(self._session_factory, set(same)).items()
            if fact.status in {"picture", "no_picture"}
        }


def _shown(fact: PictureFact | None) -> PictureFact | None:
    """Only a picture whose pixels can be read is compared."""

    return fact if fact is not None and fact[1] is not None else None


def _image_fact(path: Path) -> PictureFact | None:
    try:
        image = read_reviewer_image_file(path).image
    except (OSError, ReviewerArtworkError, ValueError):
        return None
    return _shown(picture_fact(facts_from_picture(image.data, image.content_type)))


__all__ = ["CoverAnswer", "FolderCovers"]
