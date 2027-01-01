"""Audio-quality profiles for duplicate copies: the cache, header reads and bounded decodes
(0.7.88 part B).

``domain/audio_quality`` holds the rules and ``audio/quality_analysis`` reads a file. This module
gives the duplicates audit (and its removal preview, the batched planner and the re-audit of past
removals) one source of profiles:

1. the **cache** (``audio_quality_profiles``, migration 0073): a profile is used while the file's
   size and modification time are those it was measured on;
2. a profile read **in this process** before (a memo shared by the previews and executes of one
   server, so an execute ranks exactly as its preview did);
3. what ``duplicate_copies_analysis_on_preview`` allows when neither has one: ``off`` the
   inventory's facts only, ``headers`` (default) the file's header read now (a few kilobytes),
   ``decode`` also a decode in memory, at most ``duplicate_copies_analysis_preview_max_files`` per
   audit call. A preview or audit never stores what it read: the cache is written only by
   ``library.audio_quality.analyze`` and ``library.audio_quality.missing``.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import configured_worker_processes, ordered_map, read_slot
from beatneat.audio.quality_analysis import analyse_detached, analyse_file, resolve_ffmpeg
from beatneat.config import UserSettings
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.domain.audio_quality import ANALYSIS_VERSION, QualityProfile, QualitySettings

PreviewMode = Literal["off", "headers", "decode"]
PREVIEW_MODES: Final[tuple[PreviewMode, ...]] = ("off", "headers", "decode")
# Profiles a server keeps in memory between a preview and its execute.
MEMO_LIMIT: Final = 50_000
# Headers one prefetch reads at once (``headers`` mode): a header read over the network share
# waits on its latency (37 ms median, 46 ms mean for a calibration sample), not on
# the processor, so the reads of a cluster's copies overlap.
HEADER_READERS: Final = 8


def quality_settings(settings: UserSettings) -> QualitySettings:
    """The detailed model's settings from the saved settings."""

    return QualitySettings(
        model=settings.duplicate_copies_quality_model,
        factors=tuple(settings.duplicate_copies_quality_factors),
        bitrate_band_percent=float(settings.duplicate_copies_quality_bitrate_band_percent),
        vbr_preference=settings.duplicate_copies_quality_vbr_preference,
        vbr_credit_percent=float(settings.duplicate_copies_quality_vbr_credit_percent),
        codec_equivalence=dict(settings.duplicate_copies_quality_codec_equivalence),
        transcode_sensitivity=settings.duplicate_copies_transcode_sensitivity,
        clipping_runs_per_minute=float(settings.duplicate_copies_quality_clipping_per_minute),
        quiet_margin_lu=float(settings.duplicate_copies_quality_quiet_margin_lu),
        dynamic_range_margin_db=float(settings.duplicate_copies_quality_dr_margin_db),
        # 0.8.36 part DQ: repairable findings never keep a clearly worse copy.
        repairable_ranking=settings.duplicate_copies_repairable_defects,
        repair_bitrate_steps=int(settings.duplicate_copies_repair_bitrate_steps),
        repair_over_transcode=bool(settings.duplicate_copies_repair_over_transcode),
    )


@dataclass(frozen=True, slots=True)
class AnalysisSettings:
    """How profiles are made: decoding on or off, the seconds decoded, the workers of a run, a
    preview's own reads, the folders a run leaves out, the ffmpeg executable."""

    enabled: bool = True
    seconds: int = 0
    workers: int = 3
    on_preview: PreviewMode = "headers"
    preview_max_files: int = 32
    skip_folders: tuple[str, ...] = ()
    ffmpeg_executable: str = "ffmpeg"
    origin_audit_sensitivity: str | None = None

    @classmethod
    def from_user_settings(cls, settings: UserSettings) -> AnalysisSettings:
        return cls(
            enabled=settings.duplicate_copies_analysis_enabled,
            seconds=int(settings.duplicate_copies_analysis_seconds),
            workers=int(settings.duplicate_copies_analysis_workers),
            on_preview=settings.duplicate_copies_analysis_on_preview,
            preview_max_files=int(settings.duplicate_copies_analysis_preview_max_files),
            skip_folders=tuple(settings.duplicate_copies_analysis_skip_folders),
            ffmpeg_executable=settings.ffmpeg_executable,
            origin_audit_sensitivity=(
                settings.duplicate_copies_transcode_sensitivity
                if settings.lossy_origin_duplicate_ranking
                else None
            ),
        )

    def document(self) -> dict[str, Any]:
        """What a preview's ranking depends on (bound into its confirmation)."""

        result = {
            "enabled": self.enabled,
            "seconds": self.seconds,
            "on_preview": self.on_preview,
            "preview_max_files": self.preview_max_files,
            "analysis_version": ANALYSIS_VERSION,
        }
        if self.origin_audit_sensitivity is not None:
            result["origin_audit_sensitivity"] = self.origin_audit_sensitivity
        return result


# -- the process memo -------------------------------------------------------------------------

_memo: OrderedDict[tuple[str, int, int, bool], QualityProfile] = OrderedDict()
_memo_lock = threading.Lock()


def _memo_get(key: tuple[str, int, int, bool]) -> QualityProfile | None:
    with _memo_lock:
        found = _memo.get(key)
        if found is not None:
            _memo.move_to_end(key)
        return found


def _memo_put(key: tuple[str, int, int, bool], profile: QualityProfile) -> None:
    with _memo_lock:
        _memo[key] = profile
        _memo.move_to_end(key)
        while len(_memo) > MEMO_LIMIT:
            _memo.popitem(last=False)


def clear_memo() -> None:
    """Forget the profiles read in this process (tests)."""

    with _memo_lock:
        _memo.clear()


Analyser = Callable[..., QualityProfile]


@dataclass(slots=True)
class ProfileCounts:
    cached: int = 0
    memo: int = 0
    headers_read: int = 0
    decoded: int = 0
    decode_budget_used: int = 0
    unavailable: int = 0


class QualityProfiles:
    """The profiles of one audit call (see the module); thread-safe."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        settings: AnalysisSettings,
        *,
        analyser: Analyser = analyse_file,
    ) -> None:
        self._store = None if session_factory is None else AudioQualityStore(session_factory)
        self._session_factory = session_factory
        self.settings = settings
        self._analyser = analyser
        self._lock = threading.Lock()
        self._found: dict[tuple[str, int, int], QualityProfile | None] = {}
        self._ffmpeg: str | bool | None = False
        self.counts = ProfileCounts()

    def _resolve_ffmpeg(self) -> str | None:
        with self._lock:
            if self._ffmpeg is False:
                self._ffmpeg = resolve_ffmpeg(self.settings.ffmpeg_executable)
            return self._ffmpeg if isinstance(self._ffmpeg, str) else None

    def _current(self, wanted: list[tuple[str, int, int]]) -> dict[str, QualityProfile]:
        current = {} if self._store is None else self._store.current(wanted)
        sensitivity = self.settings.origin_audit_sensitivity
        if sensitivity is None or self._session_factory is None:
            return current
        from beatneat.db.lossy_origin_repository import OriginRepository
        from beatneat.domain.lossy_origin import assess_origin

        with self._session_factory() as session:
            profiles = OriginRepository(session).profiles(wanted)
        current.update(
            (key, profile)
            for key, profile in profiles.items()
            if assess_origin(profile, sensitivity).verdict != "uncertain"
        )
        return current

    def prefetch(self, files: Iterable[tuple[str, int, int]], *, read_headers: bool = True) -> None:
        """Read the cached profiles of these (path, size, modification time) files at once; in
        ``headers`` mode also the headers of those without one, side by side (0.8.12: unless
        ``read_headers`` is False: ``profile`` then reads them one by one, as without a
        prefetch)."""

        wanted = [
            (path, int(size), int(mtime))
            for path, size, mtime in files
            if (profile_key(path), int(size), int(mtime)) not in self._found
        ]
        if not wanted:
            return
        current = self._current(wanted)
        missing: list[tuple[str, int, int]] = []
        with self._lock:
            for path, size, mtime in wanted:
                key = profile_key(path)
                profile = current.get(key)
                if profile is not None:
                    self._found[(key, size, mtime)] = profile
                    self.counts.cached += 1
                else:
                    missing.append((path, size, mtime))
        if not read_headers or self.settings.on_preview != "headers" or len(missing) < 2:
            return  # profile() reads a single one, or decodes within the budget
        unread = [
            (path, size, mtime)
            for path, size, mtime in missing
            if _memo_get((profile_key(path), size, mtime, True)) is None
            and _memo_get((profile_key(path), size, mtime, False)) is None
        ]
        if len(unread) < 2:
            return
        processes = min(HEADER_READERS, configured_worker_processes(), len(unread))
        read: list[QualityProfile | None]
        if self._analyser is analyse_file and processes > 1:
            # 0.8.36 (part RC): the header parses (Python) in worker processes of the shared
            # pool, at most HEADER_READERS files of the share at once: on threads they held the
            # caller's interpreter lock (Compare copies stalled the window up to 0.8 s).
            read = [
                None if document is None else QualityProfile.from_document(document)
                for _path, document, _measured, _reason in ordered_map(
                    partial(
                        analyse_detached, ffmpeg=None, seconds=self.settings.seconds, decode=False
                    ),
                    [path for path, _size, _mtime in unread],
                    processes=processes,
                    window=processes,
                    shared_reads=True,
                    chunk_size=1,
                    minimum_items=2,
                    pause=pause_for_gui,
                )
            ]
        else:
            with ThreadPoolExecutor(
                max_workers=min(HEADER_READERS, len(unread)), thread_name_prefix="quality-header"
            ) as executor:
                read = list(
                    executor.map(lambda item: self._read(Path(item[0]), decode=False), unread)
                )
        for (path, size, mtime), profile in zip(unread, read, strict=True):
            self._remember((profile_key(path), size, mtime), profile)

    def _remember(self, identity: tuple[str, int, int], profile: QualityProfile | None) -> None:
        """Keep a profile read now (in the memo for the execute; failed: none)."""

        if profile is None or profile.status == "failed":
            with self._lock:
                self._found[identity] = None
                self.counts.unavailable += 1
            return
        _memo_put((*identity, profile.decoded is not None), profile)
        with self._lock:
            self._found[identity] = profile
            if profile.decoded is not None:
                self.counts.decoded += 1
            else:
                self.counts.headers_read += 1

    def profile(self, path: str, size_bytes: int, modified_time_ns: int) -> QualityProfile | None:
        """One file's profile: cached, read in this process, or read now as the preview mode
        allows (None: none, and none may be read)."""

        key = profile_key(path)
        identity = (key, int(size_bytes), int(modified_time_ns))
        with self._lock:
            if identity in self._found:
                return self._found[identity]
        if self._store is not None:
            current = self._current([(path, int(size_bytes), int(modified_time_ns))])
            if key in current:
                with self._lock:
                    self._found[identity] = current[key]
                    self.counts.cached += 1
                return current[key]
        mode = self.settings.on_preview
        decoded_key = (*identity, True)
        header_key = (*identity, False)
        memo = _memo_get(decoded_key) or (None if mode == "decode" else _memo_get(header_key))
        if memo is not None:
            with self._lock:
                self._found[identity] = memo
                self.counts.memo += 1
            return memo
        if mode == "off":
            with self._lock:
                self._found[identity] = None
            return None
        decode = False
        if mode == "decode" and self.settings.enabled:
            with self._lock:
                if self.counts.decode_budget_used < self.settings.preview_max_files:
                    self.counts.decode_budget_used += 1
                    decode = True
        profile = self._read(Path(path), decode=decode)
        self._remember(identity, profile)
        with self._lock:
            return self._found[identity]

    def _read(self, path: Path, *, decode: bool) -> QualityProfile | None:
        try:
            with read_slot():
                return self._analyser(
                    path,
                    ffmpeg=self._resolve_ffmpeg() if decode else None,
                    seconds=self.settings.seconds,
                    decode=decode,
                )
        except Exception:
            return None

    def document(self) -> dict[str, Any]:
        with self._lock:
            counts = self.counts
            return {
                "mode": self.settings.on_preview,
                "cached": counts.cached,
                "read_in_this_process": counts.memo,
                "headers_read": counts.headers_read,
                "decoded_in_memory": counts.decoded,
                "decode_budget": self.settings.preview_max_files
                if self.settings.on_preview == "decode"
                else 0,
                "unavailable": counts.unavailable,
                "stored": False,
            }


@dataclass(frozen=True, slots=True)
class AnalysedFile:
    """One file a run analysed and what it found."""

    path: str
    status: str
    profile: QualityProfile | None = None
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def profile_documents(
    profiles: Sequence[tuple[str, QualityProfile | None]], settings: QualitySettings
) -> list[dict[str, Any]]:
    """Profiles as interface documents with their summary and transcode verdict."""

    from beatneat.domain import audio_quality as aq

    documents: list[dict[str, Any]] = []
    for path, profile in profiles:
        if profile is None:
            documents.append({"path": path, "status": "unavailable"})
            continue
        transcode = aq.transcode_assessment(
            profile.header, profile.decoded, settings.transcode_sensitivity
        )
        documents.append(
            {
                "path": path,
                "status": profile.status,
                "summary": aq.summary(profile.header, profile.decoded, settings),
                "transcode": None
                if transcode is None
                else {
                    "suspected": transcode.suspected,
                    "cutoff_hz": transcode.cutoff_hz,
                    "expected_hz": transcode.expected_hz,
                    "sharp": transcode.sharp,
                    "implied_kbps": transcode.implied_kbps,
                },
                "encoder_tier": aq.encoder_tier(profile.header),
                "equivalent_kbps": aq.equivalent_kbps(profile.header, settings, transcode),
                "profile": profile.document(),
            }
        )
    return documents


__all__ = [
    "MEMO_LIMIT",
    "PREVIEW_MODES",
    "AnalysedFile",
    "AnalysisSettings",
    "ProfileCounts",
    "QualityProfiles",
    "clear_memo",
    "profile_documents",
    "quality_settings",
]
