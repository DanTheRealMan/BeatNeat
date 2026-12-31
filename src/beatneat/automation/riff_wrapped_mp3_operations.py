"""MPEG audio in a RIFF/WAVE container under an .mp3 name: the lossless remux to a plain MP3.

0.8.1. Example: ``D:\\Music\\Backups\\iPod-1\\Scorpions\\Scorpians - Rock You Like A Hurricane.mp3``
is an MPEG Layer III stream inside RIFF/WAVE (``fmt `` format tag 0x0055) with an ID3v2 tag inserted
before the RIFF header. ffmpeg refuses it ("invalid start code ID3 in RIFF header"), Full Auto holds
it ``source_recovery_required``, and both backup copies hold the same bytes (no clean source).
0.7.98 part B lists it in ``review.damaged_sources.list`` (``container`` ``wav`` under ``.mp3``).

* :meth:`RiffWrappedMp3Operations.candidates` (read-only) pages through the damaged sources (the
  current inventory files of the ``damaged_source`` pipeline, by path) and lists those whose bytes
  are MPEG audio wrapped in RIFF/WAVE under an ``.mp3`` name, each with its layout
  (``audio.riff_mp3.inspect_riff_mp3``) and, with ``riff_wrapped_mp3_repair`` = ``offer``
  (default), the ``library.riff_wrapped_mp3.preview`` offer; ``off`` lists them with no offer.
* :meth:`preview` (read-only) binds each named file's bytes (size, time, SHA-256) and its layout
  (the frames' span and count, the carried ID3v2 tag's span, the ID3v1 tag) into a confirmation
  id; ``off`` marks the files ``report``.
* :meth:`execute` (the preview's confirmation; an operation run that stops between files)
  journals each file (``riff_mp3_repair_events``, migration 0081): the plain MP3 is written beside
  the file under a hidden name (the ID3v2 tag, the MPEG frames and the ID3v1 tag copied byte for
  byte, no re-encode) and checked (plain MPEG, the same frame count, duration and frame bytes as
  the source stream, a clean ffmpeg decode of the expected length, the same tags); it takes the
  song's place, and the original stays in the backup folder (``riff-mp3-repair-recovery``). Then
  the file is scanned again, audited and fingerprinted.
* :meth:`undo` puts the original RIFF-wrapped bytes back.

The steps of the write, what happens after a stop, and Undo are ``automation/media_repairs``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio import riff_mp3
from beatneat.automation.media_repairs import MediaRepairs, Progress, spelled, unchanged
from beatneat.automation.recovery_transaction import discard, hidden_name, words
from beatneat.db.inventory_scope import library_filter
from beatneat.db.media_repair_journal import RIFF_MP3_REPAIR_SPEC

if TYPE_CHECKING:
    from beatneat.db.repositories import InventoryRecord

MAX_PATHS: Final = 256
MAX_CANDIDATES: Final = 1_000
RECOVERY_NAMESPACE: Final = "riff-mp3-repair-recovery"
PREVIEW_OPERATION: Final = "library.riff_wrapped_mp3.preview"
_PAGE: Final = 500


class RiffWrappedMp3Operations(MediaRepairs):
    """``library.riff_wrapped_mp3.candidates`` / ``.preview`` / ``.execute`` / ``.undo`` /
    ``.journal`` (see the module)."""

    SPEC = RIFF_MP3_REPAIR_SPEC
    NAMESPACE = RECOVERY_NAMESPACE
    OPERATION = "library.riff_wrapped_mp3"
    WHAT = "RIFF MP3 repair"
    BOUND = ("action", "layout_key")

    # -- candidates -----------------------------------------------------------------------------

    def candidates(self, *, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """The damaged sources from ``offset`` (by path) whose bytes are RIFF-wrapped MPEG under
        an .mp3 name, at most ``limit`` of them; read-only (see the module)."""

        from beatneat.db.repositories import InventoryRepository

        if not 1 <= limit <= MAX_CANDIDATES or offset < 0:
            raise ValueError(f"The wrapped MP3 list returns between 1 and {MAX_CANDIDATES} files.")
        mode = self._service._settings().riff_wrapped_mp3_repair
        with self._service.session_factory() as session:
            damaged = replace(library_filter(session), pipeline="damaged_source")
            total = InventoryRepository(session).count(inventory_filter=damaged)
        items: list[dict[str, Any]] = []
        position = offset
        while position < total and len(items) < limit:
            with self._service.session_factory() as session:
                records = InventoryRepository(session).list_page(
                    limit=_PAGE,
                    offset=position,
                    sort_column=12,
                    descending=False,
                    inventory_filter=damaged,
                )
            if not records:
                break
            for record in records:
                position += 1
                item = _candidate(record, mode)
                if item is not None:
                    items.append(item)
                    if len(items) >= limit:
                        break
        offered = [str(item["path"]) for item in items if item["offer"] is not None]
        return {
            "items": items,
            "count": len(items),
            "offered_count": len(offered),
            "damaged_total": total,
            "examined": position - offset,
            "offset": offset,
            "limit": limit,
            "next_offset": position if position < total else None,
            "offer": (
                {"operation": PREVIEW_OPERATION, "arguments": {"paths": offered[:MAX_PATHS]}}
                if offered
                else None
            ),
            "settings": {"riff_wrapped_mp3_repair": mode},
            "note": (
                (
                    "The setting for MP3 inside a WAVE container is off. Files are listed for "
                    "inspection."
                )
                if mode == "off"
                else "The repair copies the MPEG frames and the tags into a plain MP3 (no "
                "re-encode); the original goes to managed recovery."
            ),
            "media_changed": False,
        }

    # -- preview --------------------------------------------------------------------------------

    def preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each named file's layout and planned remux, bound into a confirmation id."""

        service = self._service
        if not 1 <= len(paths) <= MAX_PATHS:
            raise ValueError(f"library.riff_wrapped_mp3 takes 1-{MAX_PATHS} paths.")
        records = service._inventory_records([Path(path) for path in paths], maximum=MAX_PATHS)
        mode = service._settings().riff_wrapped_mp3_repair
        ffmpeg, backup = self._ffmpeg(), self._backup()
        items = [
            self._item(Path(record.path), mode=mode, backup=backup, ffmpeg=ffmpeg)
            for record in records
        ]
        bound = {"riff_wrapped_mp3_repair": mode}
        return {**self._envelope(items, bound, backup), "ffmpeg": bool(ffmpeg)}

    def _item(
        self, path: Path, *, mode: str, backup: Path | None, ffmpeg: str | None
    ) -> dict[str, Any]:
        from beatneat.audio.media import sniff_container

        item: dict[str, Any] = {"path": str(path)}
        if path.suffix.casefold() != ".mp3":
            return {**item, "status": "skipped", "reason": "not_an_mp3_name"}
        layout = riff_mp3.inspect_riff_mp3(path)
        if layout is None:
            return {
                **item,
                "status": "skipped",
                "reason": "not_riff_wrapped_mpeg",
                "container": sniff_container(path),
            }
        try:
            identity = capture_source_identity(path)
            tag = riff_mp3.read_carried_tag(path, layout)
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        if identity.size_bytes != layout.size_bytes:
            return {**item, "status": "refused", "reason": "changed_while_read"}
        item.update(
            size_bytes=identity.size_bytes,
            modified_time_ns=identity.modified_time_ns,
            sha256=identity.sha256_hex,
            action="remux",
            target=str(path),
            layout=layout.document(),
            layout_key=_layout_key(layout),
            stream=layout.first_frame.document(),
            frame_count=layout.frame_count,
            duration_seconds=round(layout.duration_seconds, 3),
            tags=_tags_document(layout, tag),
            result_size_bytes=len(tag) + layout.frames.size + (128 if layout.trailing_id3v1 else 0),
        )
        if layout.first_frame.layer == 1:
            return {**item, "status": "refused", "reason": "unsupported_layer"}
        if layout.gap_bytes:
            return {**item, "status": "refused", "reason": "frames_interrupted"}
        if layout.first_frame.layer == 2:
            item["next_step"] = {
                "operation": "library.mp2_in_mp3.preview",
                "arguments": {"paths": [str(path)]},
                "note": "The stream is MPEG Layer II: after the remux, library.mp2_in_mp3 "
                "converts it to a real MP3 or renames it to .mp2.",
            }
        if mode == "off":
            return {
                **item,
                "status": "report",
                "reason": ("The setting for MP3 inside a WAVE container is off."),
            }
        if backup is None:
            return {**item, "status": "refused", "reason": "no_backup_directory"}
        if ffmpeg is None:
            return {**item, "status": "refused", "reason": "ffmpeg_unavailable"}
        return {**item, "status": "ready"}

    # -- execute --------------------------------------------------------------------------------

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        """Remux each ready file of an unchanged preview (see the module)."""

        return self._execute_confirmed(
            self.preview(paths), confirmation_id, self._repair, is_cancelled, progress
        )

    def _repair(self, item: Mapping[str, Any], run: str, backup: Path) -> dict[str, Any]:
        return self._alone(item, lambda: self._remux(item, run, backup))

    def _remux(self, item: Mapping[str, Any], run: str, backup: Path) -> dict[str, Any]:
        with self._working(
            item,
            run=run,
            backup=backup,
            message=f"Remux the RIFF-wrapped MPEG file {Path(str(item['path'])).name} into a "
            "plain MP3.",
            layout_key=item["layout_key"],
            stream=item["stream"],
            frame_count=item["frame_count"],
            tags=item["tags"],
        ) as entry:
            place = spelled(Path(entry.scope))
            staged = hidden_name(place, entry.entry_id, self.STAGE)
            written = False
            verification: dict[str, Any] = {}
            try:
                if not unchanged(place, item):
                    raise riff_mp3.RemuxError(
                        "The file changed after the preview.", code="source_changed"
                    )
                layout = riff_mp3.inspect_riff_mp3(place)
                if layout is None or _layout_key(layout) != item["layout_key"]:
                    raise riff_mp3.RemuxError(
                        "The file no longer reads as the previewed RIFF layout.",
                        code="source_changed",
                    )
                written = not staged.exists()
                remuxed = riff_mp3.remux_to_mp3(place, staged, layout)
                verification = riff_mp3.verify_remux(self._ffmpeg(), layout, remuxed)
                made = capture_source_identity(staged)
                if made.sha256_hex != remuxed.sha256:
                    verification["verified"] = False
                    verification["error"] = "The staged MP3 does not read back as written."
                if not verification["verified"]:
                    failed = [name for name, ok in verification["checks"].items() if not ok]
                    raise riff_mp3.RemuxError(
                        "The plain MP3 failed its checks: " + (", ".join(failed) or "read back"),
                        code="verification_failed",
                    )
            except (riff_mp3.RemuxError, OSError, ValueError) as error:
                left: list[dict[str, Any]] = []
                discard(staged if written else None, None, left)  # the copy made here
                code = error.code if isinstance(error, riff_mp3.RemuxError) else "remux_failed"
                told = {"verification": verification, "left_behind": left}
                refused = self._refused(entry, words(error), code, **told)
                named = {"path": entry.scope, "repair_id": entry.entry_id}
                return {**named, **refused, "verification": verification}
            facts = {"remux": remuxed.document(), "verification": verification}
            result = self._swap_in(
                entry,
                backup=backup,
                place=place,
                staged=staged,
                made=made,
                message="The plain MP3 is written and verified beside the file.",
                details=facts,
            )
            return {**result, **facts}

    def _done(
        self, started: Mapping[str, Any], staged: Mapping[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        remux = staged.get("remux") or {}
        return (
            "The file is a verified plain MP3 now (frames and tags copied byte for byte); the "
            "original is in the backup folder.",
            {name: remux.get(name) for name in ("frames_copied", "left_out_bytes")},
        )

    def undo(
        self, *, repair_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """Put repaired files back to their original RIFF-wrapped bytes."""

        return self._undo(repair_ids, run_id)


def _candidate(record: InventoryRecord, mode: str) -> dict[str, Any] | None:
    """One candidates item when the record's bytes are RIFF-wrapped MPEG under .mp3, else None
    (at most two 4 KiB reads for any other file)."""

    from beatneat.audio.media import sniff_container
    from beatneat.domain.audit_currency import effective_verdict
    from beatneat.domain.source_damage import classify_source_integrity

    path = Path(record.path)
    if path.suffix.casefold() != ".mp3" or record.size_bytes == 0:
        return None
    if sniff_container(path) != "wav":
        return None
    layout = riff_mp3.inspect_riff_mp3(path)
    if layout is None:
        return None
    try:
        tag = riff_mp3.read_carried_tag(path, layout)
    except OSError:
        tag = b""
    damage = classify_source_integrity(*effective_verdict(record))
    reason: str | None = None
    if layout.first_frame.layer == 1:
        reason = "unsupported_layer"
    elif layout.gap_bytes:
        reason = "frames_interrupted"
    return {
        "path": str(path),
        "size_bytes": record.size_bytes,
        "title": record.title,
        "artist": record.artist,
        "album": record.album,
        "damage_summary": damage.summary,
        "layout": layout.document(),
        "stream": layout.first_frame.document(),
        "frame_count": layout.frame_count,
        "duration_seconds": round(layout.duration_seconds, 3),
        "tags": _tags_document(layout, tag),
        "repairable": reason is None,
        "reason": reason,
        "offer": (
            {"operation": PREVIEW_OPERATION, "arguments": {"paths": [str(path)]}}
            if mode == "offer" and reason is None
            else None
        ),
    }


def _tags_document(layout: riff_mp3.RiffMpegLayout, tag: bytes) -> dict[str, Any]:
    return {
        "id3v2": riff_mp3.tag_summary(tag) if tag else None,
        "id3v2_source": layout.carried_id3v2_source,
        "id3v1": layout.trailing_id3v1,
        # Both: the RIFF's own id3 chunk stays in the original (managed recovery) only.
        "riff_id3_chunk_not_carried": layout.leading_id3v2 is not None
        and layout.riff_id3_chunk is not None,
        "riff_info": dict(layout.riff_info),
    }


def _layout_key(layout: riff_mp3.RiffMpegLayout) -> dict[str, Any]:
    """What a remux of this layout copies (bound into the confirmation, checked again)."""

    tag = layout.carried_id3v2
    return {
        "method": layout.method,
        "frames": [layout.frames.offset, layout.frames.size],
        "frame_count": layout.frame_count,
        "id3v2": None if tag is None else [tag.offset, tag.size],
        "id3v1": layout.trailing_id3v1,
    }


__all__ = [
    "MAX_CANDIDATES",
    "MAX_PATHS",
    "PREVIEW_OPERATION",
    "RECOVERY_NAMESPACE",
    "RiffWrappedMp3Operations",
]
