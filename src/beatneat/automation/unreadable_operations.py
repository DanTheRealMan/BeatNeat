"""Files BeatNeat cannot read, and their recoverable removal (0.8.x, unreleased; part Y).

Example: 61 never-identified files stayed unreadable on the current fingerprint chain
(24 copy-protected WMA files, 7 MP3s whose audio is all zeros, about 22 MP3s with no audio behind
their tags, the rest mostly undecodable or with damaged frames). Most have another, readable copy
of the same song in the Library; the backups hold the same bytes. Three operations:

* ``library.unreadable.list`` (read-only): every current file whose fingerprint failed with a
  recorded kind (``fingerprint_failure_kind``, ``domain/unreadable_audio``), with its readable
  copies (another current file with the same artist and title and a ready fingerprint, the
  closest length first), whether its file name agrees with its tags (a file named "Your Artist -
  Song A" but tagged "Song B" never counts the Song B copy as its copy), and, with
  ``check_backups``, the backup check below. ``outdated_failures`` counts the failures an older
  fingerprint engine made, which ``library.fingerprint.missing`` retries first.
* ``library.unreadable.recycle.preview``: the named files, each ``ready`` or refused with a
  reason: ``not_unreadable``, ``file_missing``, ``no_readable_copy``, ``name_tags_disagree``,
  ``only_changed_copy`` (0.9.11: the Sound workshop changed the sound of every readable copy),
  ``copy_unavailable``, ``backup_decodes_better`` (a copy in a ``genre_restore_mirror_roots``
  folder decodes better: replace the audio from it instead, ``audio.replace_from_backup``),
  ``backup_check_unavailable`` (mirror folders set but no ffmpeg), and the user-data refusals of
  the duplicate removal (``user_data_unreadable``, ``user_data_target_not_in_plex``) under
  ``duplicate_copies_carry_user_data`` = ``carry_or_refuse``. The ready files, their readable
  copies, the Plex user-data plan and the settings are bound into a ``confirmation_id``.
* ``library.unreadable.recycle.execute``: rebuilds the preview (any change refuses: the
  confirmation no longer matches), carries each file's Plex user data (rating, plays, collections,
  labels; ``DuplicateUserDataOperations``, journaled in ``duplicate_user_data_events``) to its
  readable copy, then removes the files through ``library.delete``: the Windows Recycle Bin for a
  local file, verified managed recovery for a network file, never a permanent deletion; each
  file's static Plex playlist entries go to its readable copy (``successor_paths``) and each
  journal event names the run, the kind, the copy and the carry (``unreadable_run_id``,
  ``unreadable_kind``, ``unreadable_copy_path``, ``duplicate_user_data_carry_id``). A file whose
  carry failed under ``carry_or_refuse`` is kept (what was applied is undone). Restorable with
  ``library.recovery.restore`` (the result's ``run_id``), which undoes the carries too.

The backup check uses the comparison of ``audio.replace_from_backup.preview`` for MP3 and FLAC
files: a copy that is the same recording and decodes with fewer errors means "replace from
backup", not "remove". For other formats, or a file that does not decode at all, each copy is
compared by its SHA-256 (the same bytes help nothing) and an error-tolerant decode (a copy that
decodes more than half of the expected length and more than the file does is better).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from sqlalchemy import func, select

from beatneat.application.audio_origins import AudioOrigins, ScannedFile
from beatneat.application.batch_planning import plan_digest
from beatneat.application.companion_removal import (
    CompanionRemovalPlan,
    recover_confirmed_companions,
)
from beatneat.application.duplicate_recycle import removal_destination
from beatneat.application.fingerprint_service import FINGERPRINT_ENGINE_VERSION
from beatneat.application.home_overview import plural
from beatneat.application.recovery_reservation import (
    BatchReservation,
    owns_batch_reservation,
)
from beatneat.application.removal_playlists import (
    PlaylistRemovalChoice,
    PlaylistRemovalPlan,
    RemovalPlaylistBatch,
    preview_playlist_removal,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.tempo_key_batch_repository import (
    unreadable_measurements,
)
from beatneat.domain.content_class import file_stem
from beatneat.domain.duplicate_copies import artist_key, loose_title_key, lossless_suffix
from beatneat.domain.unreadable_audio import UNREADABLE_KINDS, kind_label, kind_text

if TYPE_CHECKING:
    from beatneat.automation.duplicate_user_data_operations import TargetCarry
    from beatneat.automation.service import AutomationService

LIST_OPERATION: Final = "library.unreadable.list"
PREVIEW_OPERATION: Final = "library.unreadable.recycle.preview"
EXECUTE_OPERATION: Final = "library.unreadable.recycle.execute"
MAX_PATHS: Final = 256
MAX_LIST: Final = 1_000
MAX_COPIES: Final = 5
# A copy whose length is within this many seconds of the file's is ranked first.
SAME_LENGTH_SECONDS: Final = 3.0
_UNAVAILABLE: Final = ("unavailable", "missing", "error")
_SEPARATOR: Final = re.compile(r"\s+[-\N{EN DASH}\N{EM DASH}]\s+")
# File names that say nothing about the song ("Track 05", "01", "Audio Track 3").
_GENERIC_NAME: Final = re.compile(
    r"^(?:(?:audio\s+)?track|untitled|audio|piste|titel|pista)?[\s_.-]*\d{0,3}$", re.IGNORECASE
)

REFUSAL_MESSAGES: Final[Mapping[str, str]] = {
    "not_unreadable": ("The file is not recorded as unreadable. Fingerprint it first."),
    "file_missing": "The file is no longer where the Library has it; scan it again.",
    "no_readable_copy": (
        "No other Library file with the same artist and title has a ready fingerprint; keep this "
        "file until you have a readable copy."
    ),
    "name_tags_disagree": (
        "The file name names another song than its tags, so a copy of the tagged song is not "
        "its copy; check the file by hand."
    ),
    "only_changed_copy": (
        "The Sound workshop changed the sound of every readable copy, so none of them is this "
        "song as it was; choose a copy yourself if it may take its place."
    ),
    "copy_unavailable": "The readable copy is no longer a current Library file; scan again.",
    "copy_not_listed": "The chosen copy is not one of this file's readable copies.",
    "backup_decodes_better": (
        "A backup copy decodes better: replace the audio from it (Replace from backup) instead "
        "of removing the file."
    ),
    "backup_check_unavailable": (
        "The mirror folders are set but ffmpeg is not available, so the backup copies could not "
        "be compared."
    ),
    "user_data_unreadable": (
        "Plex did not answer, so the file's ratings, plays and tags could not be recorded; try "
        "again when Plex answers."
    ),
    "user_data_target_not_in_plex": (
        "The file has a Plex rating, plays or tags, but its readable copy is not in Plex; "
        "synchronize the copy with Plex and preview again."
    ),
    "user_data_carry_failed": (
        "The file's Plex user data was not carried to its readable copy; the file was kept (what "
        "was applied was undone)."
    ),
}


def name_agreement(path: str, title: str | None) -> tuple[bool | None, str | None]:
    """Whether the file name's title agrees with the title tag (None: the name says nothing, or
    there is no tag) and the name's title."""

    stem = file_stem(path)
    parts = _SEPARATOR.split(stem, maxsplit=1)
    named = (parts[1] if len(parts) == 2 and parts[1].strip() else stem).strip()
    if not named or _GENERIC_NAME.match(named) or not title:
        return None, named or None
    left, right = loose_title_key(named), loose_title_key(title)
    if not left or not right:
        return None, named
    agrees = left == right or (min(len(left), len(right)) >= 3 and (left in right or right in left))
    return agrees, named


def _song_key(artist: str | None, title: str | None) -> tuple[str, str] | None:
    left, right = artist_key(artist), loose_title_key(title)
    return (left, right) if left and right else None


class UnreadableOperations:
    """``library.unreadable.list`` and ``library.unreadable.recycle.*`` (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- reading ---------------------------------------------------------------------------------

    def _unreadable_rows(self, paths: Sequence[Path] | None) -> list[Any]:
        table = InventoryRecordModel
        with self._service.session_factory() as session:
            if paths is None:
                # 0.9.10: the Library's files, as Home counts them. A named file is read
                # wherever it is.
                query = select(table).where(
                    table.fingerprint_state == "failed",
                    table.fingerprint_failure_kind.is_not(None),
                    *library_files(session),
                )
            else:
                wanted = [normalize_path(Path(path)) for path in paths]
                query = select(table).where(table.normalized_path.in_(wanted))
            rows = list(session.scalars(query))
            session.expunge_all()
        return [row for row in rows if (row.status or "") not in _UNAVAILABLE]

    def _outdated_count(self) -> int:
        table = InventoryRecordModel
        with self._service.session_factory() as session:
            return int(
                session.scalar(
                    select(func.count(table.id)).where(
                        table.fingerprint_state == "failed",
                        (table.fingerprint_engine_version.is_(None))
                        | (table.fingerprint_engine_version < FINGERPRINT_ENGINE_VERSION),
                        table.status.not_in(_UNAVAILABLE),
                        *library_files(session),
                    )
                )
                or 0
            )

    def _ready_copies(self, keys: set[tuple[str, str]]) -> dict[tuple[str, str], list[Any]]:
        """The current files with a ready fingerprint whose artist and title make one of
        ``keys`` (one read of the ready rows' names; the keys are compared in memory)."""

        if not keys:
            return {}
        table = InventoryRecordModel
        found: dict[tuple[str, str], list[Any]] = {}
        titles = {title for _artist, title in keys}
        with self._service.session_factory() as session:
            query = select(
                table.id,
                table.path,
                table.artist,
                table.title,
                table.album,
                table.duration_seconds,
                table.bitrate,
                table.status,
                table.size_bytes,
                table.modified_time_ns,
            ).where(table.fingerprint_state == "ready", table.title.is_not(None))
            for row in session.execute(query.execution_options(yield_per=5_000)):
                if (row.status or "") in _UNAVAILABLE:
                    continue
                title = loose_title_key(row.title)
                if title not in titles:
                    continue
                key = _song_key(row.artist, row.title)
                if key is not None and key in keys:
                    found.setdefault(key, []).append(row)
        return found

    def _item(self, row: Any, copies: Sequence[Any], origins: AudioOrigins) -> dict[str, Any]:
        agrees, named = name_agreement(str(row.path), row.title)
        duration = row.duration_seconds

        def changed(copy: Any) -> bool:
            """0.9.11: a copy whose sound the workshop changed is not the song as it was."""

            sound = origins.sound_of(
                ScannedFile(
                    copy.id,
                    str(copy.path),
                    copy.size_bytes,
                    copy.modified_time_ns,
                    copy.duration_seconds,
                )
            )
            return sound is not None and sound.changed

        def rank(copy: Any) -> tuple[int, int, int, int, str]:
            close = (
                duration is not None
                and copy.duration_seconds is not None
                and abs(float(copy.duration_seconds) - float(duration)) <= SAME_LENGTH_SECONDS
            )
            # 0.9.9: a file made from a lossy one is worth what that file was.
            made = origins.at(str(copy.path))
            lossless = made is None and lossless_suffix(PureWindowsPath(str(copy.path)).suffix)
            bitrate = copy.bitrate if made is None else (made.bitrate_kbps or 0) * 1000
            return (
                1 if changed(copy) else 0,
                0 if close else 1,
                0 if lossless else 1,
                -int(bitrate or 0),
                str(copy.path).casefold(),
            )

        ranked = sorted((copy for copy in copies if copy.id != row.id), key=rank)[:MAX_COPIES]
        listed = [
            {
                "record_id": copy.id,
                "path": str(copy.path),
                "artist": copy.artist,
                "title": copy.title,
                "album": copy.album,
                "duration_seconds": copy.duration_seconds,
                "format": PureWindowsPath(str(copy.path)).suffix.lstrip(".").upper(),
                "bitrate": copy.bitrate,
                "same_length": rank(copy)[1] == 0,
            }
            for copy in ranked
        ]
        kind = str(row.fingerprint_failure_kind)
        only_changed = bool(ranked) and changed(ranked[0])
        confirmed = (
            listed[0]["path"] if listed and agrees is not False and not only_changed else None
        )
        if not listed:
            status = "no_readable_copy"
        elif agrees is False:
            status = "name_tags_disagree"
        elif only_changed:
            status = "only_changed_copy"
        else:
            status = "removable"
        return {
            "record_id": row.id,
            "path": str(row.path),
            "kind": kind,
            "label": kind_label(kind),
            "message": kind_text(kind, row.fingerprint_decoded_share),
            "decoded_share": row.fingerprint_decoded_share,
            "engine_version": row.fingerprint_engine_version,
            "artist": row.artist,
            "title": row.title,
            "album": row.album,
            "duration_seconds": duration,
            "size_bytes": row.size_bytes,
            "modified_time_ns": row.modified_time_ns,
            "name_title": named,
            "name_agrees": agrees,
            "copies": listed,
            "copy": confirmed,
            "status": status,
        }

    def _items(self, rows: Sequence[Any]) -> list[dict[str, Any]]:
        keys = {key for row in rows if (key := _song_key(row.artist, row.title)) is not None}
        copies = self._ready_copies(keys)
        origins = AudioOrigins(self._service.session_factory)
        items: list[dict[str, Any]] = []
        for row in rows:
            key = _song_key(row.artist, row.title)
            items.append(self._item(row, copies.get(key, []) if key is not None else [], origins))
        return items

    def list_files(
        self,
        *,
        paths: Sequence[Path] | None = None,
        kinds: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        check_backups: bool = False,
    ) -> dict[str, Any]:
        """``library.unreadable.list`` (read-only; see the module)."""

        if not 1 <= int(limit) <= MAX_LIST or int(offset) < 0:
            raise ValueError(f"limit is 1-{MAX_LIST:,} and offset 0 or more.")
        if paths is not None and not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"paths names 1-{MAX_PATHS} files.")
        wanted = None if not kinds else {str(kind) for kind in kinds}
        if wanted is not None and not wanted <= set(UNREADABLE_KINDS):
            raise ValueError(f"kinds are among {', '.join(UNREADABLE_KINDS)}.")
        rows = [
            row
            for row in self._unreadable_rows(paths)
            if row.fingerprint_state == "failed"
            and row.fingerprint_failure_kind
            and (wanted is None or row.fingerprint_failure_kind in wanted)
        ]
        rows.sort(key=lambda row: str(row.path).casefold())
        counts: dict[str, int] = {}
        for row in rows:
            counts[str(row.fingerprint_failure_kind)] = (
                counts.get(str(row.fingerprint_failure_kind), 0) + 1
            )
        page = rows[int(offset) : int(offset) + int(limit)]
        items = self._items(page)
        if check_backups and items:
            self._check_backups(items)
        outdated = self._outdated_count()
        with self._service.session_factory() as session:
            measurement_count, measurement_rows = unreadable_measurements(
                session,
                paths=None if paths is None else [normalize_path(path) for path in paths],
                offset=int(offset),
                limit=int(limit),
            )
        return {
            "read_only": True,
            "count": len(rows),
            "offset": int(offset),
            "limit": int(limit),
            "items": items,
            "by_kind": dict(sorted(counts.items())),
            "removable_count": sum(1 for item in items if item["status"] == "removable"),
            "outdated_failures": outdated,
            # Full-decode findings also exclude current fingerprint successes here.
            "decode_failures": self._decode_failures({str(row.path) for row in rows}),
            "measurement_failures": {
                "count": measurement_count,
                "items": [
                    {
                        "path": row.path,
                        "message": row.message,
                        "status": "measurement_failed",
                        "empty": row.empty,
                        "fingerprinted": row.fingerprinted,
                        "fingerprint_blocked_by_scan": row.fingerprint_blocked_by_scan,
                    }
                    for row in measurement_rows
                ],
            },
            "engine_version": FINGERPRINT_ENGINE_VERSION,
            "next_step": (
                {
                    "operation": "library.fingerprint.missing",
                    "arguments": {"retry_outdated": True},
                    "note": (
                        f"{plural(outdated, 'file')} failed on an older fingerprint engine; "
                        "retrying "
                        "them first may fingerprint most of them."
                    ),
                }
                if outdated
                else {
                    "operation": PREVIEW_OPERATION,
                    "arguments": {
                        "paths": [item["path"] for item in items if item["status"] == "removable"][
                            :MAX_PATHS
                        ]
                    },
                }
                if any(item["status"] == "removable" for item in items)
                else None
            ),
        }

    def _decode_failures(self, listed: set[str]) -> dict[str, Any]:
        """0.8.37 (part RP): the current Library files ffmpeg could not decode in the full-decode
        verification, without the files listed here already."""

        from beatneat.db.decode_verify_repository import DecodeVerifyStore

        try:
            rows, total = DecodeVerifyStore(self._service.session_factory).page(
                ["undecodable"], limit=MAX_LIST, unfingerprinted_only=True
            )
        except Exception:  # an older database without the table
            return {"count": 0, "items": [], "operation": "library.decode_verify.findings"}
        keys = {normalize_path(Path(path)) for path in listed}
        items = [
            {"path": row.path, "message": row.judgement.summary, "verified_at": row.verified_at}
            for row in rows
            if row.normalized_path not in keys
        ]
        return {
            "count": len(items) if total <= MAX_LIST else total,
            "items": items[:100],
            "operation": "library.decode_verify.findings",
        }

    # -- the backup check ------------------------------------------------------------------------

    def _check_backups(self, items: list[dict[str, Any]]) -> None:
        """Add each item's ``backup`` (see the module); an item whose backup decodes better says
        ``status`` ``backup_better``."""

        from beatneat.application.genre_repair import mirror_roots_of
        from beatneat.audio.backup_audio import SUPPORTED_SUFFIXES
        from beatneat.audio.quality_analysis import resolve_ffmpeg

        settings = self._service._settings()
        roots = mirror_roots_of(settings)
        if not roots:
            for item in items:
                item["backup"] = {"status": "no_mirror_folders"}
            return
        ffmpeg = resolve_ffmpeg(settings.ffmpeg_executable)
        if ffmpeg is None:
            for item in items:
                item["backup"] = {"status": "check_unavailable", "reason": "ffmpeg_unavailable"}
            return
        repairable = [
            item for item in items if Path(item["path"]).suffix.casefold() in SUPPORTED_SUFFIXES
        ]
        compared: dict[str, dict[str, Any]] = {}
        if repairable:
            from beatneat.automation.audio_repair_operations import AudioRepairOperations

            preview = AudioRepairOperations(self._service).backup_preview(
                [Path(item["path"]) for item in repairable]
            )
            for entry in preview.get("items") or []:
                compared[normalize_path(Path(str(entry["path"])))] = entry
        for item in items:
            entry = compared.get(normalize_path(Path(item["path"])))
            if entry is not None and entry.get("reason") not in {
                "unreadable",
                "unsupported_format",
            }:
                status = str(entry.get("status"))
                if status in {"ready", "refused"} and entry.get("plan"):
                    item["backup"] = {
                        "status": "backup_better",
                        "copy": entry["plan"].get("copy"),
                        "replace": "audio.replace_from_backup",
                        "errors_before": entry["plan"].get("errors_before"),
                        "errors_after": entry["plan"].get("errors_after"),
                    }
                elif status == "refused":
                    item["backup"] = {
                        "status": "check_unavailable",
                        "reason": str(entry.get("reason")),
                    }
                else:
                    item["backup"] = {
                        "status": "no_better_backup",
                        "reason": str(entry.get("reason")),
                    }
            else:
                item["backup"] = self._compare_copies(item, roots, ffmpeg)
            if item["backup"]["status"] == "backup_better" and item["status"] == "removable":
                item["status"] = "backup_better"

    def _compare_copies(
        self, item: Mapping[str, Any], roots: Sequence[Any], ffmpeg: str
    ) -> dict[str, Any]:
        """A file the replace preview cannot compare (another format, or no audio decodes):
        the copies by SHA-256 and an error-tolerant decode."""

        from beatneat.application.metadata_mutation import capture_source_identity
        from beatneat.audio.backup_audio import copy_candidates
        from beatneat.audio.unreadable_audio import decode_facts

        candidates = copy_candidates(str(item["path"]), roots)
        if not candidates:
            return {"status": "no_better_backup", "reason": "no_copy_found", "copies": []}
        try:
            library_sha = capture_source_identity(Path(item["path"])).sha256_hex
        except OSError as error:
            return {"status": "check_unavailable", "reason": "unreadable", "error": str(error)}
        expected = item.get("duration_seconds")
        share = item.get("decoded_share")
        library_seconds = float(share) * float(expected) if share is not None and expected else 0.0
        copies: list[dict[str, Any]] = []
        better: dict[str, Any] | None = None
        for candidate in candidates:
            entry: dict[str, Any] = candidate.document()
            try:
                sha = capture_source_identity(candidate.path).sha256_hex
            except OSError as error:
                copies.append(
                    {**entry, "usable": False, "reason": "unreadable", "error": str(error)}
                )
                continue
            if sha == library_sha:
                copies.append({**entry, "usable": False, "reason": "identical_to_library"})
                continue
            try:
                facts = decode_facts(candidate.path, ffmpeg)
            except OSError as error:
                copies.append(
                    {**entry, "usable": False, "reason": "unreadable", "error": str(error)}
                )
                continue
            enough = expected is None or facts.seconds >= 0.5 * float(expected)
            usable = facts.seconds > library_seconds + 5 and not facts.silent and enough
            entry.update(
                usable=usable,
                reason=None if usable else "not_cleaner",
                decoded_seconds=facts.seconds,
            )
            copies.append(entry)
            if usable and better is None:
                better = entry
        if better is not None:
            return {
                "status": "backup_better",
                "copy": better["path"],
                "replace": None,
                "note": (
                    "A backup copy holds other bytes that decode; Replace from backup cannot "
                    "take audio from this format or from a file that decodes nothing: copy the "
                    "backup copy into the Library by hand instead of removing this file."
                ),
                "copies": copies,
            }
        reasons = {str(entry.get("reason")) for entry in copies}
        reason = (
            "identical_to_library" if reasons == {"identical_to_library"} else "copies_not_cleaner"
        )
        return {"status": "no_better_backup", "reason": reason, "copies": copies}

    # -- the removal -----------------------------------------------------------------------------

    def _settings_bound(self, settings: Any) -> dict[str, Any]:
        from beatneat.application.genre_repair import mirror_roots_of
        from beatneat.automation.duplicate_user_data_operations import (
            DuplicateUserDataOperations,
        )

        return {
            "genre_restore_mirror_roots": [root.text for root in mirror_roots_of(settings)],
            "plex_playlist_carry": bool(getattr(settings, "plex_playlist_carry", True)),
            **DuplicateUserDataOperations.settings_document(settings),
        }

    def preview(
        self,
        paths: Sequence[Path],
        *,
        copies: Mapping[str, str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
    ) -> dict[str, Any]:
        """``library.unreadable.recycle.preview`` (read-only; see the module)."""

        preview, _, _ = self._preview(
            paths,
            copies=copies,
            playlist_removal_choice=playlist_removal_choice,
        )
        return preview

    def _preview(
        self,
        paths: Sequence[Path],
        *,
        copies: Mapping[str, str] | None,
        playlist_removal_choice: PlaylistRemovalChoice | None,
        room: BatchReservation | None = None,
    ) -> tuple[dict[str, Any], CompanionRemovalPlan, PlaylistRemovalPlan]:
        if not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"{PREVIEW_OPERATION} takes 1-{MAX_PATHS} paths.")
        records = self._service._inventory_records(
            [Path(path) for path in paths], maximum=MAX_PATHS
        )
        rows = self._unreadable_rows([Path(record.path) for record in records])
        by_key = {normalize_path(Path(str(row.path))): row for row in rows}
        chosen = {normalize_path(Path(key)): str(value) for key, value in (copies or {}).items()}
        settings = self._service._settings()
        items: list[dict[str, Any]] = []
        for record in records:
            key = normalize_path(Path(record.path))
            row = by_key.get(key)
            if row is None or row.fingerprint_state != "failed" or not row.fingerprint_failure_kind:
                items.append(
                    {"path": str(record.path), "status": "refused", "reason": "not_unreadable"}
                )
                continue
            items.append({"row": row})
        listed = self._items([item["row"] for item in items if "row" in item])
        iterator = iter(listed)
        for index, item in enumerate(items):
            if "row" in item:
                items[index] = next(iterator)
        candidates = [item for item in items if item.get("kind")]
        self._check_backups(candidates)
        for item in candidates:
            self._decide(item, chosen.get(normalize_path(Path(item["path"]))))
        carry = self._plan_carries(
            [item for item in items if item.get("status") == "ready"], settings
        )
        for item in items:
            if item.get("status") == "refused" and "message" not in item:
                item["message"] = REFUSAL_MESSAGES.get(str(item.get("reason")), "")
            elif item.get("status") == "refused":
                item["refusal"] = REFUSAL_MESSAGES.get(str(item.get("reason")), "")
        ready = [item for item in items if item.get("status") == "ready"]
        ready_paths = {Path(item["path"]) for item in ready}
        requested_destinations = {
            item["path"]: removal_destination(
                Path(item["path"]), settings.local_removal_destination
            )
            for item in ready
        }
        playlists = preview_playlist_removal(
            self._service.session_factory,
            requested_destinations,
            enabled=settings.playlist_files_follow_changes,
            choice=playlist_removal_choice,
        )
        destinations = playlists.destinations
        companions = self._service._library_companion_plan(
            [record for record in records if Path(record.path) in ready_paths],
            playlists.removal_settings(settings),
        )
        playlists.require_recovery_root(companions.backup_root)
        for item in ready:
            item["destination"] = destinations[item["path"]]
        managed = any(destination == "managed_recovery" for destination in destinations.values())
        removal_refusal = (
            "Choose a recovery folder in Safety settings before removing these files."
            if managed and companions.backup_root is None
            else None
        )
        companion_paths_by_owner = companions.paths_by_owner()
        for item in ready:
            if companion_paths := companion_paths_by_owner.get(item["path"]):
                item["companion_paths"] = companion_paths
        bound = self._settings_bound(settings)
        authority = {
            "operation": PREVIEW_OPERATION,
            "items": [self._authority(item) for item in ready],
            "settings": bound,
            "recovery_root": (
                str(companions.backup_root) if managed and companions.backup_root else None
            ),
            **companions.authority(),
            **playlists.authority(),
        }
        capacity = self._capacity(ready, companions, playlists.recovery_sizes(destinations), room)
        confirmation_id = (
            plan_digest(authority) if ready and not playlists.choice_required else None
        )
        return (
            {
                "read_only": True,
                "items": items,
                "count": len(items),
                "ready_count": len(ready),
                "refused_count": len(items) - len(ready),
                "user_data": carry,
                "settings": bound,
                "destination_policy": "Windows Recycle Bin or verified managed recovery",
                "removal_destinations": destinations,
                "removal_refusal": removal_refusal,
                "companions": companions.document(),
                "companion_refusal": companions.refusal,
                "recovery_capacity": capacity,
                **playlists.document(confirmation_id),
                "confirmation_id": confirmation_id,
                "executable": bool(ready)
                and not playlists.choice_required
                and removal_refusal is None,
            },
            companions,
            playlists,
        )

    def _decide(self, item: dict[str, Any], choice: str | None) -> None:
        """Ready, or refused with the first reason that applies."""

        path = Path(item["path"])
        if not path.is_file():
            item.update(status="refused", reason="file_missing")
            return
        if item["status"] == "no_readable_copy":
            item.update(status="refused", reason="no_readable_copy")
            return
        if item["status"] == "name_tags_disagree":
            item.update(status="refused", reason="name_tags_disagree")
            return
        if item["status"] == "only_changed_copy" and choice is None:
            item.update(status="refused", reason="only_changed_copy")
            return
        backup = item.get("backup") or {}
        if backup.get("status") == "backup_better":
            item.update(status="refused", reason="backup_decodes_better")
            return
        if backup.get("status") == "check_unavailable":
            item.update(status="refused", reason="backup_check_unavailable")
            return
        listed = {normalize_path(Path(copy["path"])): copy for copy in item["copies"]}
        if choice is not None:
            picked = listed.get(normalize_path(Path(choice)))
            if picked is None:
                item.update(status="refused", reason="copy_not_listed")
                return
            item["copy"] = picked["path"]
            item["copy_chosen_by"] = "you"
        else:
            item["copy_chosen_by"] = "ranking"
        copy = Path(str(item["copy"]))
        if not copy.is_file():
            item.update(status="refused", reason="copy_unavailable")
            return
        identity = copy.stat()
        item["copy_identity"] = {
            "size_bytes": identity.st_size,
            "modified_time_ns": identity.st_mtime_ns,
        }
        item["status"] = "ready"
        item.pop("reason", None)

    @staticmethod
    def _authority(item: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "path": item["path"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
            "kind": item["kind"],
            "copy": item["copy"],
            "copy_identity": item.get("copy_identity"),
            "destination": item["destination"],
            "backup": (item.get("backup") or {}).get("status"),
            "user_data": item.get("user_data_authority"),
        }

    def _capacity(
        self,
        ready: Sequence[Mapping[str, Any]],
        companions: CompanionRemovalPlan,
        playlist_sizes: Sequence[int],
        room: BatchReservation | None,
    ) -> Any:
        from beatneat.automation.serialization import jsonable

        managed = [item for item in ready if item["destination"] == "managed_recovery"]
        backup = companions.backup_root
        if not (managed or companions.members) or backup is None:
            return None
        return jsonable(
            self._service._batch_capacity(
                room,
                backup,
                files=len(managed) + len(companions.members) + len(playlist_sizes),
                size=(
                    sum(int(item["size_bytes"]) for item in managed)
                    + sum(item.identity.size_bytes for item in companions.members)
                    + sum(playlist_sizes)
                ),
            )
        )

    def _plan_carries(self, ready: Sequence[dict[str, Any]], settings: Any) -> dict[str, Any]:
        """Plan each ready file's Plex user-data carry to its readable copy (the duplicate
        removal's carry and settings); refuse a file whose data cannot be carried under
        ``carry_or_refuse``."""

        from beatneat.automation.duplicate_user_data_operations import (
            REFUSAL_MESSAGES as CARRY_MESSAGES,
        )
        from beatneat.automation.duplicate_user_data_operations import (
            DuplicateUserDataOperations,
            TargetCarry,
        )

        mode = settings.duplicate_copies_carry_user_data
        if mode == "off" or not ready:
            return {"status": "off" if mode == "off" else "not_needed", "mode": mode}
        refuse = mode == "carry_or_refuse"
        carries: dict[str, list[TargetCarry]] = {}
        by_group: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(ready):
            group = f"unreadable-{index}"
            carry = TargetCarry(group_id=group, target_path=str(item["copy"]), target_reason="copy")
            carry.removed.append(str(item["path"]))
            carries[group] = [carry]
            by_group[group] = item

        def problem(group: Any, carry: Any, code: str, **detail: Any) -> None:
            item = cast(dict[str, Any], group)
            note = {"code": code, "message": CARRY_MESSAGES.get(code, ""), **detail}
            if refuse:
                if item.get("status") == "ready":
                    item.update(status="refused", reason=code)
                item.setdefault("user_data_notes", []).append(note)
            else:
                item.setdefault("user_data_notes", []).append(note)

        status = DuplicateUserDataOperations(self._service)._plan_plex(
            carries, cast(Any, by_group), settings, problem
        )
        planned = 0
        for group, items in carries.items():
            item = by_group[group]
            carry = items[0]
            item["user_data"] = carry.document()
            if carry.plex_changes and item.get("status") == "ready":
                item["user_data_authority"] = carry.authority()
                planned += 1
        return {"status": "planned", "mode": mode, "plex": status, "carries": planned}

    @owns_batch_reservation
    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        copies: Mapping[str, str] | None = None,
        playlist_removal_choice: PlaylistRemovalChoice | None = None,
        playlist_exception_confirmation_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        _room: BatchReservation | None = None,
    ) -> dict[str, Any]:
        """``library.unreadable.recycle.execute`` (see the module)."""

        room = _room or BatchReservation()

        from beatneat.automation.duplicate_user_data_operations import (
            DuplicateUserDataOperations,
        )

        current, companions, playlists = self._preview(
            paths, copies=copies, playlist_removal_choice=playlist_removal_choice, room=room
        )
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError(
                "The confirmation does not match the current preview of the unreadable files "
                "(a file, its companion, its readable copy, its Plex user data or a setting "
                "changed): preview "
                "again."
            )
        if companions.refusal is not None:
            raise ValueError(companions.refusal)
        if current["removal_refusal"] is not None:
            raise ValueError(current["removal_refusal"])
        playlists.require_playlist_exceptions(confirmation_id, playlist_exception_confirmation_id)
        playlists.require_ready(self._service.session_factory)
        capacity = current.get("recovery_capacity")
        if isinstance(capacity, dict) and capacity.get("allowed") is False:
            raise ValueError(f"Recovery location limit reached: {capacity.get('message', '')}")
        settings = self._service._settings()
        ready = [item for item in current["items"] if item.get("status") == "ready"]
        run_id = uuid4().hex
        carry_ops = DuplicateUserDataOperations(self._service)
        refuse = settings.duplicate_copies_carry_user_data == "carry_or_refuse"
        carried: dict[str, dict[str, Any]] = {}
        kept: list[dict[str, Any]] = []
        to_remove: list[dict[str, Any]] = []
        total = len(ready)
        for number, item in enumerate(ready, start=1):
            if is_cancelled is not None and is_cancelled():
                break
            if progress is not None:
                progress(number - 1, total, f"Carrying {Path(item['path']).name}")
            user_data = item.get("user_data") or {}
            if item.get("user_data_authority"):
                carry = self._rebuild_carry(item, settings)
                if carry is not None and carry.plex_changes:
                    outcome = carry_ops.apply(
                        carry,
                        run_id=run_id,
                        origin=EXECUTE_OPERATION,
                        frames_written=None,
                        context={
                            "unreadable_run_id": run_id,
                            "unreadable_kind": item["kind"],
                        },
                    )
                    carried[item["path"]] = outcome
                    if outcome["state"] != "CARRIED" and refuse:
                        carry_ops.undo_entries([str(outcome["carry_id"])])
                        kept.append(
                            {
                                "path": item["path"],
                                "reason": "user_data_carry_failed",
                                "message": REFUSAL_MESSAGES["user_data_carry_failed"],
                                "failures": outcome.get("failures"),
                            }
                        )
                        continue
            del user_data
            to_remove.append(item)
        stopped = len(to_remove) + len(kept) < total
        removal: dict[str, Any] = {"completed": [], "failed": [], "completed_count": 0}
        if to_remove:
            removal_paths = [Path(item["path"]) for item in to_remove]
            approved_playlists = RemovalPlaylistBatch(playlists) if playlists.edits else None
            delete_preview = self._service.preview_library_delete(
                removal_paths,
                include_companions=False,
                include_playlist_files=False,
                _approved_playlists=approved_playlists,
                _check_capacity=False,
            )

            def removal_progress(done: int, count: int) -> None:
                if progress is not None:
                    progress(done, count, "Moving to recoverable storage")

            removal = self._service.execute_library_delete(
                removal_paths,
                confirmation_id=str(delete_preview["confirmation_id"]),
                include_companions=False,
                include_playlist_files=False,
                _approved_playlists=approved_playlists,
                expected_destinations={
                    normalize_path(Path(item["path"])): item["destination"] for item in to_remove
                },
                expected_recovery_root=companions.backup_root,
                successor_paths={Path(item["path"]): Path(item["copy"]) for item in to_remove},
                event_details={
                    Path(item["path"]): {
                        "unreadable_run_id": run_id,
                        "unreadable_kind": item["kind"],
                        "unreadable_copy_path": item["copy"],
                        **(
                            {"duplicate_user_data_carry_id": carried[item["path"]]["carry_id"]}
                            if item["path"] in carried
                            else {}
                        ),
                    }
                    for item in to_remove
                },
                is_cancelled=is_cancelled,
                progress=removal_progress,
                _room=room,
            )
        completed = removal.get("completed") or []
        completed_paths = [
            str((entry.get("receipt") or {}).get("path") or "") for entry in completed
        ]
        removed_paths = {normalize_path(Path(path)) for path in completed_paths}
        companion_completed, companion_failed = recover_confirmed_companions(
            companions,
            removed={Path(path) for path in completed_paths if path},
            journal=DuplicateRecoveryEventStore(self._service.session_factory),
            run_id=str(removal.get("run_id") or run_id),
        )
        for item in companions.members:
            if any(normalize_path(owner) in removed_paths for owner in item.owners):
                room.kept(1, item.identity.size_bytes)
        recovered_paths = {item["path"] for item in companion_completed}
        companion_paths_by_owner = companions.paths_by_owner()
        for path, entry in zip(completed_paths, completed, strict=True):
            if companion_paths := [
                value
                for value in companion_paths_by_owner.get(path, ())
                if value in recovered_paths
            ]:
                entry["companion_paths"] = companion_paths
        # A file the removal did not move keeps its place: its carry is undone.
        undone: list[dict[str, Any]] = []
        for item in to_remove:
            if normalize_path(Path(item["path"])) in removed_paths:
                continue
            undo_outcome = carried.get(item["path"])
            if undo_outcome is not None:
                undone.extend(carry_ops.undo_entries([str(undo_outcome["carry_id"])]))
        if progress is not None:
            progress(total, total, "done")
        removed_count = int(removal.get("completed_count") or 0)
        delete_run = removal.get("run_id")
        return {
            "run_id": delete_run,
            "unreadable_run_id": run_id,
            "removed_count": removed_count,
            "removed": completed,
            "companion_completed": companion_completed,
            "companion_failed": companion_failed,
            "failed": removal.get("failed") or [],
            "kept": kept,
            "not_ready": [item for item in current["items"] if item.get("status") != "ready"],
            "user_data_carries": list(carried.values()),
            "user_data_carry_undone": undone,
            "playlist_carry": removal.get("playlist_carry"),
            "plex_rescan": removal.get("plex_rescan"),
            "stopped": bool(stopped or removal.get("stopped")),
            "remaining": [
                item["path"]
                for item in ready
                if item not in to_remove and item["path"] not in {entry["path"] for entry in kept}
            ]
            + list(removal.get("remaining") or []),
            "restore": (
                {
                    "operation": "library.recovery.restore.preview",
                    "arguments": {"run_ids": [delete_run]},
                    "note": (
                        "library.recovery.restore brings the files back from managed recovery "
                        "and undoes their Plex user-data carries; files moved to the Windows "
                        "Recycle Bin are restored from there."
                    ),
                }
                if delete_run and removed_count
                else None
            ),
            "media_changed": bool(removed_count),
        }

    def _rebuild_carry(self, item: Mapping[str, Any], settings: Any) -> TargetCarry | None:
        """The carry the preview planned for ``item``, planned again for this execute (the
        confirmation proved the plan unchanged)."""

        from beatneat.automation.duplicate_user_data_operations import (
            DuplicateUserDataOperations,
            TargetCarry,
        )

        carry = TargetCarry(
            group_id="unreadable-0", target_path=str(item["copy"]), target_reason="copy"
        )
        carry.removed.append(str(item["path"]))
        holder: dict[str, Any] = {"status": "ready"}

        def problem(group: Any, _carry: Any, code: str, **_detail: Any) -> None:
            cast(dict[str, Any], group)["status"] = code

        DuplicateUserDataOperations(self._service)._plan_plex(
            {"unreadable-0": [carry]}, cast(Any, {"unreadable-0": holder}), settings, problem
        )
        return carry if holder["status"] == "ready" else None


__all__ = [
    "EXECUTE_OPERATION",
    "LIST_OPERATION",
    "PREVIEW_OPERATION",
    "REFUSAL_MESSAGES",
    "UnreadableOperations",
    "name_agreement",
]
