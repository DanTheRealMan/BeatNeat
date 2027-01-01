"""Bounded, privacy-controlled Library reports and playlists.

0.8.64 (review T1011g): a Plex filter is pinned to the published Plex read before anything is
written, so every page lists the same read; a plays cache that can't be read refuses the export
in words (:class:`LibraryExportPlexUnreadable`).
"""

from __future__ import annotations

import csv
import json
import os
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

from beatneat.application.playlist_index import playlist_written
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_plays import PlexPlaysUnreadable
from beatneat.db.repositories import InventoryRecord, InventoryRepository, pin_plex_read
from beatneat.domain.library import InventoryFilter
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.playlist_files import names_a_song

LibraryExportFormat = Literal["csv", "json", "m3u8"]
PathPrivacy = Literal["filename", "relative", "absolute"]
_PAGE_SIZE = 1_000


class LibraryExportError(RuntimeError):
    """Raised when a report cannot be written without ambiguity or privacy drift."""


# 0.8.64 (review T1011g): the one wording for a plays cache that can't be read just now.
PLEX_PLAYS_UNREAD: Final = "Plex's plays couldn't be read just now."


class LibraryExportPlexUnreadable(LibraryExportError):
    """0.8.64 (review T1011g): the filter's Plex part can't be read now (the plays cache can't
    be read just now), so its tracks can't be exported; nothing was written."""


@dataclass(frozen=True, slots=True)
class LibraryExportResult:
    target: Path
    export_format: LibraryExportFormat
    path_privacy: PathPrivacy
    record_count: int
    byte_count: int


class LibraryExportService:
    """Stream the globally sorted inventory without loading the library into memory."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    def export(
        self,
        *,
        target: Path,
        export_format: LibraryExportFormat,
        path_privacy: PathPrivacy = "filename",
        relative_root: Path | None = None,
        inventory_filter: InventoryFilter | None = None,
        replace_existing: bool = False,
    ) -> LibraryExportResult:
        if export_format not in {"csv", "json", "m3u8"}:
            raise ValueError("Library export format is invalid.")
        if path_privacy not in {"filename", "relative", "absolute"}:
            raise ValueError("Library export path privacy is invalid.")
        if path_privacy == "relative" and relative_root is None:
            raise ValueError("Relative-path export requires an explicit library root.")
        suffixes = {"csv": ".csv", "json": ".json", "m3u8": ".m3u8"}
        if target.suffix.casefold() != suffixes[export_format]:
            raise LibraryExportError(
                f"{export_format.upper()} export requires {suffixes[export_format]}."
            )
        destination = target.absolute()
        if not destination.parent.is_dir():
            raise LibraryExportError("The export destination directory is unavailable.")
        if destination.exists() and not replace_existing:
            raise LibraryExportError("The export destination already exists.")
        root = relative_root.absolute() if relative_root is not None else None
        try:
            # Review T1011g: one Plex read for every page, or a refusal in words.
            pinned = pin_plex_read(inventory_filter or InventoryFilter())
        except PlexPlaysUnreadable as error:
            raise LibraryExportPlexUnreadable(
                f"{PLEX_PLAYS_UNREAD} The Plex filter's tracks can't be exported until they "
                "can be read; try again later."
            ) from error
        temporary = destination.with_name(
            bounded_operation_name(
                stem=destination.name,
                token=uuid.uuid4().hex,
                marker="tmp",
                parent=destination.parent,
            )
        )
        record_count = 0
        try:
            encoding = "utf-8-sig" if export_format == "csv" else "utf-8"
            with temporary.open("x", encoding=encoding, newline="") as handle:
                record_count = self._write(
                    handle,
                    export_format=export_format,
                    path_privacy=path_privacy,
                    relative_root=root,
                    inventory_filter=pinned,
                )
                handle.flush()
                os.fsync(handle.fileno())
            if replace_existing:
                os.replace(temporary, destination)
            else:
                try:
                    os.link(temporary, destination)
                except FileExistsError as exc:
                    raise LibraryExportError(
                        "The export destination was occupied concurrently."
                    ) from exc
                except OSError as exc:
                    raise LibraryExportError(
                        "The destination filesystem could not promote the report safely."
                    ) from exc
                temporary.unlink()
            if export_format == "m3u8":
                playlist_written(destination)
        except (LibraryExportError, OSError):
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
            raise
        return LibraryExportResult(
            target=destination,
            export_format=export_format,
            path_privacy=path_privacy,
            record_count=record_count,
            byte_count=destination.stat().st_size,
        )

    def _write(
        self,
        handle: TextIO,
        *,
        export_format: LibraryExportFormat,
        path_privacy: PathPrivacy,
        relative_root: Path | None,
        inventory_filter: InventoryFilter,
    ) -> int:
        csv_writer = None
        if export_format == "csv":
            csv_writer = csv.DictWriter(handle, fieldnames=tuple(_record_document_fields()))
            csv_writer.writeheader()
        elif export_format == "json":
            handle.write("[\n")
        else:
            handle.write("#EXTM3U\n")

        offset = 0
        written = 0
        while True:
            with self._session_factory() as session:
                records = InventoryRepository(session).list_page(
                    limit=_PAGE_SIZE,
                    offset=offset,
                    sort_column=0,
                    descending=False,
                    inventory_filter=inventory_filter,
                )
            if not records:
                break
            for record in records:
                document = _record_document(
                    record,
                    path_privacy=path_privacy,
                    relative_root=relative_root,
                )
                if export_format == "csv" and csv_writer is not None:
                    csv_writer.writerow(document)
                elif export_format == "json":
                    if written:
                        handle.write(",\n")
                    handle.write(json.dumps(document, ensure_ascii=False, separators=(",", ":")))
                else:
                    duration = (
                        -1 if record.duration_seconds is None else int(record.duration_seconds)
                    )
                    artist = _single_line(record.artist or "Unknown artist")
                    title = _single_line(record.title or record.filename)
                    path = _exported_path(
                        record, path_privacy=path_privacy, relative_root=relative_root
                    )
                    handle.write(f"#EXTINF:{duration},{artist} - {title}\n{_playlist_line(path)}\n")
                written += 1
            offset += len(records)
            if len(records) < _PAGE_SIZE:
                break
        if export_format == "json":
            handle.write("\n]\n")
        return written


def _record_document_fields() -> tuple[str, ...]:
    return (
        "path",
        "filename",
        "title",
        "artist",
        "album_artist",
        "album",
        "track_number",
        "disc_number",
        "year",
        "genre",
        "duration_seconds",
        "bitrate",
        "sample_rate",
        "metadata_state",
        "fingerprint_state",
        "provider_state",
        "identification_state",
        "confidence_score",
        "review_state",
        "candidate_count",
    )


def _exported_path(
    record: InventoryRecord, *, path_privacy: PathPrivacy, relative_root: Path | None
) -> str:
    if path_privacy == "absolute":
        return str(record.path)
    if path_privacy == "relative" and relative_root is not None:
        with suppress(ValueError):
            return str(record.path.absolute().relative_to(relative_root))
    return record.filename


def _playlist_line(path: str) -> str:
    """0.9.11: a name that begins with ``#`` reads as a comment, and players cut off a space in
    front. With ``./`` before it, both name the song."""

    line = path if len(path.splitlines()) == 1 else _single_line(path)
    return line if names_a_song(line) and not line[:1].isspace() else f"./{line}"


def _record_document(
    record: InventoryRecord,
    *,
    path_privacy: PathPrivacy,
    relative_root: Path | None,
) -> dict[str, object]:
    path = _exported_path(record, path_privacy=path_privacy, relative_root=relative_root)
    return {
        "path": _single_line(path),
        "filename": _single_line(record.filename),
        "title": _single_line(record.title),
        "artist": _single_line(record.artist),
        "album_artist": _single_line(record.album_artist),
        "album": _single_line(record.album),
        "track_number": record.track_number,
        "disc_number": record.disc_number,
        "year": record.year,
        "genre": _single_line(record.genre),
        "duration_seconds": record.duration_seconds,
        "bitrate": record.bitrate,
        "sample_rate": record.sample_rate,
        "metadata_state": record.metadata_state.value,
        "fingerprint_state": record.fingerprint_state.value,
        "provider_state": record.provider_lookup_state.value,
        "identification_state": record.identification_state.value,
        "confidence_score": record.confidence_score,
        "review_state": record.review_state.value,
        "candidate_count": record.candidate_count,
    }


def _single_line(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).replace("\x00", "").splitlines()).strip()
