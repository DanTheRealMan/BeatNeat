"""Replacement copies for damaged sources (0.7.97, part A).

Example: over a dozen files were found damaged at write time (``source_recovery_required``) and
kept on a hand list; nothing looked for a good copy. A tranche receipt's
``needs_good_copy`` block now lists, for each damaged source:

* its **fingerprint twins**: Library files of about its length whose stored fingerprint aligns
  with its own (A9's alignment window) at the match rate (``fingerprint_twin``);
* other **copies of the same song**: the same title and act within the duplicate tolerance of its
  length (``same_title_and_length``, unproven);

each ranked by audio quality (the 0.7.88 profile's header facts when one is stored, else the
file's format and bit rate: lossless, VBR, bit rate; a failed integrity audit last), with a
follow-up duplicates preview (``library.duplicates.remove.preview`` of the damaged file and the
best copy): a replacement always goes through the duplicates lane and its confirmation, never
automatically. ``tranche_damaged_source_report`` = ``list_only`` lists the damaged files only.
Read-only.

0.8.61: a copy with a video track (a music video) is no replacement for a song under Files with a
video track in Duplicates = Leave out (``video_tracks``): it is left out of the candidates, and
``left_out_video`` counts it, since the follow-up duplicates preview would refuse it.

0.7.98 part B (``replacement_copy_search``): copies outside the Library too, in the
managed recovery folder and the shares' recycle bins (``application/recovery_copy_search``: a
clean copy may sit in the NAS recycle bin's ``MP3 Cleaner Recovery``), listed as
``recovery_candidates`` with how to bring one back (never automatic).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.audio_origins import AudioOrigins, ScannedFile
from beatneat.application.sound_marks import counted_file
from beatneat.application.video_tracks import LEAVE_OUT, VideoTrackIndex
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.db.compressed_text import inventory_fingerprint_sql
from beatneat.db.inventory_scope import library_sql
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    aligned_bit_error_rate,
    decompress_fingerprint,
)
from beatneat.domain.title_repeats import repeat_key

MAX_SOURCES: Final = 100
MAX_CANDIDATES: Final = 8
LENGTH_WINDOW_SECONDS: Final = 15.0
_LOSSLESS_SUFFIXES: Final = frozenset(
    {".flac", ".wav", ".ape", ".aiff", ".aif", ".aifc", ".dsf", ".dff"}
)


def _record(session: Session, path: Path) -> Any:
    return session.execute(
        text(
            "SELECT id, path, title, artist, duration_seconds, "  # nosec B608 # fixed column expression
            f"{inventory_fingerprint_sql()}, "
            "audio_integrity_state, audio_integrity_summary FROM inventory_records "
            "WHERE normalized_path = :key"
        ),
        {"key": profile_key(path)},
    ).first()


def _nearby(session: Session, record_id: int, duration: float | None) -> list[Any]:
    if duration is None or duration <= 0:
        return []
    scope, params = library_sql(session)
    return list(
        session.execute(
            text(
                "SELECT id, path, title, artist, duration_seconds, "  # nosec B608 # fixed column expression
                f"{inventory_fingerprint_sql()}, bitrate, "
                "audio_integrity_state, size_bytes, modified_time_ns, audio_integrity_findings "
                "FROM inventory_records "
                "WHERE id != :id AND status NOT IN ('unavailable', 'error') "
                "AND duration_seconds BETWEEN :low AND :high "
                f"AND {scope}"
            ),
            {
                **params,
                "id": record_id,
                "low": duration - LENGTH_WINDOW_SECONDS,
                "high": duration + LENGTH_WINDOW_SECONDS,
            },
        ).all()
    )


@dataclass(frozen=True, slots=True)
class _Candidate:
    """A candidate copy as the video-track check reads it (0.8.61)."""

    path: str
    size_bytes: int
    modified_time_ns: int
    integrity_findings: str | None


def _rank(candidate: dict[str, Any]) -> tuple[int, int, int, int, int, float, str]:
    return (
        0 if candidate["proof"] == "fingerprint_twin" else 1,
        1 if candidate.get("integrity") == "fail" else 0,
        1 if candidate.get("sound_changed") else 0,
        0 if candidate.get("lossless") else 1,
        0 if candidate.get("bitrate_mode") == "vbr" else 1,
        -float(candidate.get("bitrate_kbps") or 0.0),
        str(candidate["path"]),
    )


def replacement_candidates(
    session_factory: sessionmaker[Session],
    damaged: Sequence[Path],
    *,
    with_candidates: bool = True,
    alignment_seconds: float = 60.0,
    duration_tolerance_seconds: float = 3.0,
    recovery_folders: Sequence[tuple[Path, str]] = (),
    video_tracks: str = LEAVE_OUT,
) -> list[dict[str, Any]]:
    """The ``needs_good_copy`` entries of ``damaged`` (see the module), at most
    :data:`MAX_SOURCES`."""

    entries: list[dict[str, Any]] = []
    store = AudioQualityStore(session_factory)
    videos = VideoTrackIndex(session_factory, policy=video_tracks)
    origins = AudioOrigins(session_factory)
    with session_factory() as session:
        for path in list(dict.fromkeys(damaged))[:MAX_SOURCES]:
            row = _record(session, path)
            entry: dict[str, Any] = {"path": str(path)}
            if row is None:
                entries.append({**entry, "candidates": [], "note": "not in the Library"})
                continue
            entry.update(
                {
                    "title": row[2],
                    "artist": row[3],
                    "duration_seconds": row[4],
                    "integrity": row[6],
                    "damage": row[7],
                }
            )
            if not with_candidates:
                entries.append(entry)
                continue
            own_print = decompress_fingerprint(str(row[5])) if row[5] else None
            title_key, artist_key = repeat_key(row[2]), artist_spelling_key(row[3] or "")
            found: list[dict[str, Any]] = []
            for other in _nearby(session, int(row[0]), row[4]):
                proof: str | None = None
                rate: float | None = None
                other_print = decompress_fingerprint(str(other[5])) if other[5] else None
                if own_print is not None and other_print is not None:
                    comparison = aligned_bit_error_rate(
                        own_print.items, other_print.items, max_seconds=alignment_seconds
                    )
                    if comparison is not None and comparison.bit_error_rate <= MATCH_BIT_ERROR_RATE:
                        proof, rate = "fingerprint_twin", comparison.bit_error_rate
                if (
                    proof is None
                    and title_key
                    and repeat_key(other[2]) == title_key
                    and artist_spelling_key(other[3] or "") == artist_key
                    and row[4] is not None
                    and other[4] is not None
                    and abs(float(other[4]) - float(row[4])) <= duration_tolerance_seconds
                ):
                    proof = "same_title_and_length"
                if proof is None:
                    continue
                if videos.leaves_any_out and videos.is_video(
                    _Candidate(str(other[1]), int(other[8] or 0), int(other[9] or 0), other[10])
                ):
                    entry["left_out_video"] = int(entry.get("left_out_video") or 0) + 1
                    continue
                found.append(
                    {
                        "path": str(other[1]),
                        "proof": proof,
                        **({"bit_error_rate": rate} if rate is not None else {}),
                        "duration_seconds": other[4],
                        "bitrate_kbps": None if not other[6] else round(other[6] / 1000),
                        "lossless": Path(str(other[1])).suffix.casefold() in _LOSSLESS_SUFFIXES,
                        "integrity": other[7],
                        "_identity": (str(other[1]), int(other[8] or 0), int(other[9] or 0)),
                        "_record_id": int(other[0]),
                    }
                )
            profiles = store.current([candidate["_identity"] for candidate in found])
            for candidate in found:
                found_path, size, modified = candidate.pop("_identity")
                scanned = ScannedFile(
                    candidate.pop("_record_id"),
                    found_path,
                    size,
                    modified,
                    candidate["duration_seconds"],
                )
                profile = profiles.get(profile_key(found_path))
                if profile is not None:
                    candidate["lossless"] = profile.header.lossless
                    candidate["bitrate_kbps"] = profile.header.bitrate_kbps
                    candidate["bitrate_mode"] = profile.header.bitrate_mode
                    candidate["quality_profile"] = profile.status
                # 0.9.9: a file made from a lossy one is offered as what it holds.
                note = None if profile is None else profile.header.sound_note
                made = counted_file(origins, scanned, note, lossless=candidate["lossless"])
                if made.origin is not None:
                    own = candidate["bitrate_kbps"] if made.origin.lossy_file else None
                    kbps = made.origin.bitrate_kbps
                    if own is None or (kbps is not None and kbps < own):
                        candidate["bitrate_kbps"] = kbps
                        candidate["bitrate_mode"] = made.origin.bitrate_mode
                    candidate["lossless"] = False
                    candidate["made_from"] = made.origin.document()
                if made.sound is not None and made.sound.changed:
                    # 0.9.11: offered after every copy with its own sound, and said so.
                    candidate["sound_changed"] = made.sound.phrase
            ranked = sorted(found, key=_rank)[:MAX_CANDIDATES]
            entry["candidates"] = ranked
            if recovery_folders:
                # 0.7.98 part B: managed recovery and the recycle bins.
                from beatneat.application.recovery_copy_search import recovery_candidates

                outside, searched = recovery_candidates(
                    title=row[2],
                    artist=row[3],
                    duration_seconds=None if row[4] is None else float(row[4]),
                    damaged_path=str(path),
                    folders=recovery_folders,
                    tolerance_seconds=duration_tolerance_seconds,
                )
                entry["recovery_candidates"] = outside
                entry["searched_outside_library"] = searched
                if outside and not ranked:
                    entry["follow_up"] = {
                        "operation": None,
                        "path": outside[0]["path"],
                        "note": outside[0]["bring_back"],
                    }
            if ranked:
                entry["follow_up"] = {
                    "operation": "library.duplicates.remove.preview",
                    "arguments": {"paths": [str(path), ranked[0]["path"]]},
                    "note": (
                        "Replace through the duplicates lane: preview, check the kept copy, "
                        "then execute with its confirmation (never automatic)."
                    ),
                }
            entries.append(entry)
    return entries


__all__ = ["MAX_CANDIDATES", "MAX_SOURCES", "replacement_candidates"]
