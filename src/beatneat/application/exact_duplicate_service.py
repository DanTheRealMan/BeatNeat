"""Bounded read-only exact-byte classification for fingerprint candidate groups.

0.8.10: ``classify_paths`` checks named Library files the same way (the Duplicates
workspace's "Check the bytes match" on a group of copies, whatever proved them copies).

0.8.62 (T0994): the files Duplicates leaves out are never hashed or grouped here either: the
shared video-track filter (``application/video_tracks.VideoTrackIndex``) decides each candidate
first, under *Files with a video track in Duplicates* (``for_settings``), and a Matroska or WebM
video (or one whose tracks cannot be read) under either setting. They are reported in
``left_out_video_paths``.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from sqlalchemy import select

from beatneat.application.video_tracks import INCLUDE, VideoTrackIndex
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files
from beatneat.db.inventory_selection import InventorySelection
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.media_reads import read_slot

_READ_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class ExactDuplicateGroup:
    """Files with matching size and full-file SHA-256 evidence."""

    sha256_digest: str
    size_bytes: int
    members: tuple[Path, ...]
    evidence_kind: str = "exact_bytes_sha256"
    source_removal_authorized: bool = False

    def __post_init__(self) -> None:
        if len(self.sha256_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.sha256_digest
        ):
            raise ValueError("Exact-byte evidence requires a lowercase SHA-256 digest.")
        if (
            not isinstance(self.size_bytes, int)
            or isinstance(self.size_bytes, bool)
            or self.size_bytes < 0
        ):
            raise ValueError("Exact-byte evidence requires a non-negative size.")
        if not isinstance(self.members, tuple) or len(self.members) < 2:
            raise ValueError("Exact-byte groups require at least two files.")
        if any(not isinstance(path, Path) or not path.is_absolute() for path in self.members):
            raise ValueError("Exact-byte member paths must be absolute.")
        if self.evidence_kind != "exact_bytes_sha256":
            raise ValueError("Exact-byte evidence kind is fixed.")
        if self.source_removal_authorized is not False:
            raise ValueError("Exact-byte analysis cannot authorize source removal.")


@dataclass(frozen=True, slots=True)
class ExactDuplicateAnalysis:
    """One time-bounded read-only classification result."""

    fingerprint_digest: str
    total_candidates: int
    hashed_members: int
    exact_groups: tuple[ExactDuplicateGroup, ...]
    stale_paths: tuple[Path, ...]
    unavailable_paths: tuple[Path, ...]
    cancelled: bool
    source_removal_authorized: bool = False
    # 0.8.10: the files were named (``classify_paths``); ``fingerprint_digest`` is "".
    named_paths: bool = False
    # 0.8.62 (T0994): the candidates Duplicates leaves out (a video track, or tracks that could
    # not be read), never hashed or grouped.
    left_out_video_paths: tuple[Path, ...] = ()
    # 0.9.10: the files that were read whole. Nothing is known of any other file.
    hashed_paths: tuple[Path, ...] = ()
    # 0.9.10: only the files whose fingerprint has this length, too (None: every length).
    duration_ms: int | None = None

    def __post_init__(self) -> None:
        if self.named_paths:
            if self.fingerprint_digest:
                raise ValueError("A check of named files has no fingerprint digest.")
        elif len(self.fingerprint_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.fingerprint_digest
        ):
            raise ValueError("Candidate evidence requires a lowercase SHA-256 digest.")
        if (
            not isinstance(self.total_candidates, int)
            or isinstance(self.total_candidates, bool)
            or not isinstance(self.hashed_members, int)
            or isinstance(self.hashed_members, bool)
            or not 0 <= self.hashed_members <= self.total_candidates
        ):
            raise ValueError("Exact-byte result counts are inconsistent.")
        if not isinstance(self.cancelled, bool):
            raise ValueError("Exact-byte cancellation state must be boolean.")
        if self.source_removal_authorized is not False:
            raise ValueError("Exact-byte analysis cannot authorize source removal.")


@dataclass(frozen=True, slots=True)
class _Candidate:
    path: Path
    size_bytes: int
    modified_time_ns: int
    # 0.8.62: the stored integrity audit's findings (a stored video finding decides at once).
    integrity_findings: str | None = None


class _AnalysisCancelled(RuntimeError):
    pass


class ExactDuplicateAnalysisService:
    """Hash one bounded current fingerprint group without persisting or mutating media."""

    def __init__(
        self, session_factory: SessionFactory, *, videos: VideoTrackIndex | None = None
    ) -> None:
        self._session_factory = session_factory
        # 0.8.62 (T0994): the shared filter; without settings, the read-only formats' rule.
        self._videos = videos or VideoTrackIndex(session_factory, policy=INCLUDE)

    @classmethod
    def for_settings(
        cls, session_factory: SessionFactory, settings: object
    ) -> ExactDuplicateAnalysisService:
        """The service of a ``UserSettings`` (its ``duplicate_copies_video_tracks``)."""

        return cls(session_factory, videos=VideoTrackIndex.for_settings(session_factory, settings))

    def classify(
        self,
        fingerprint_digest: str,
        *,
        duration_ms: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ExactDuplicateAnalysis:
        """Classify current candidates by full-file SHA-256 with live identity checks.
        ``duration_ms`` (0.9.10): only those whose fingerprint has this length, too."""

        digest = _validated_digest(fingerprint_digest)
        result = self._classify(digest, self._load_candidates(digest, duration_ms), is_cancelled)
        return replace(result, duration_ms=duration_ms)

    def classify_paths(
        self,
        paths: Sequence[Path],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ExactDuplicateAnalysis:
        """Classify two or more named current Library files by full-file SHA-256 (0.8.10)."""

        return self._classify("", self._load_path_candidates(paths), is_cancelled, named_paths=True)

    def _classify(
        self,
        digest: str,
        candidates: tuple[_Candidate, ...],
        is_cancelled: Callable[[], bool] | None,
        *,
        named_paths: bool = False,
    ) -> ExactDuplicateAnalysis:
        cancelled = is_cancelled or (lambda: False)
        hashed: dict[tuple[int, str], list[Path]] = defaultdict(list)
        stale: list[Path] = []
        unavailable: list[Path] = []
        hashed_members = 0
        # 0.8.62 (T0994): the files Duplicates leaves out are never hashed or grouped.
        eligible = self._videos.leave_out(candidates)
        kept = {id(candidate) for candidate in eligible}
        left_out = tuple(candidate.path for candidate in candidates if id(candidate) not in kept)
        try:
            for candidate in eligible:
                if cancelled():
                    raise _AnalysisCancelled
                status, file_digest = _hash_current_candidate(candidate, cancelled)
                if status == "stale":
                    stale.append(candidate.path)
                    continue
                if status == "unavailable":
                    unavailable.append(candidate.path)
                    continue
                if file_digest is None:
                    unavailable.append(candidate.path)
                    continue
                hashed[(candidate.size_bytes, file_digest)].append(candidate.path)
                hashed_members += 1
        except _AnalysisCancelled:
            return ExactDuplicateAnalysis(
                fingerprint_digest=digest,
                total_candidates=len(candidates),
                hashed_members=hashed_members,
                exact_groups=(),
                stale_paths=tuple(stale),
                unavailable_paths=tuple(unavailable),
                cancelled=True,
                named_paths=named_paths,
                left_out_video_paths=left_out,
                hashed_paths=tuple(path for paths in hashed.values() for path in paths),
            )

        exact_groups = tuple(
            ExactDuplicateGroup(
                sha256_digest=file_digest,
                size_bytes=size_bytes,
                members=tuple(paths),
            )
            for (size_bytes, file_digest), paths in sorted(hashed.items())
            if len(paths) >= 2
        )
        return ExactDuplicateAnalysis(
            fingerprint_digest=digest,
            total_candidates=len(candidates),
            hashed_members=hashed_members,
            exact_groups=exact_groups,
            stale_paths=tuple(stale),
            unavailable_paths=tuple(unavailable),
            cancelled=False,
            named_paths=named_paths,
            left_out_video_paths=left_out,
            hashed_paths=tuple(path for paths in hashed.values() for path in paths),
        )

    def _load_path_candidates(self, paths: Sequence[Path]) -> tuple[_Candidate, ...]:
        scope = InventorySelection(paths)
        if scope.keys is None or len(scope.keys) < 2:
            raise ValueError("Choose at least two different files from the Library.")
        with self._session_factory() as session:
            model = InventoryRecordModel
            query = select(
                model.path, model.size_bytes, model.modified_time_ns, model.audio_integrity_findings
            ).where(model.status != "error", *library_files(session))
            candidates = tuple(
                _Candidate(Path(path), size, mtime, findings)
                for path, size, mtime, findings in scope.rows(session, query)
            )
        if scope.unknown:
            raise ValueError("Every file of an exact-byte check must be a current Library file.")
        return candidates

    def _load_candidates(
        self, fingerprint_digest: str, duration_ms: int | None = None
    ) -> tuple[_Candidate, ...]:
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    InventoryRecordModel.path,
                    InventoryRecordModel.size_bytes,
                    InventoryRecordModel.modified_time_ns,
                    InventoryRecordModel.audio_integrity_findings,
                )
                .join(
                    FingerprintModel,
                    InventoryRecordModel.current_fingerprint_id == FingerprintModel.id,
                )
                .where(
                    InventoryRecordModel.fingerprint_state == "ready",
                    *library_files(session),
                    FingerprintModel.algorithm == "chromaprint",
                    FingerprintModel.algorithm_version == "2",
                    FingerprintModel.fingerprint_digest == fingerprint_digest,
                    *(
                        ()
                        if duration_ms is None
                        else (FingerprintModel.duration_ms == duration_ms,)
                    ),
                )
                .order_by(InventoryRecordModel.normalized_path, InventoryRecordModel.id)
                .execution_options(yield_per=500)
            )
            candidates = tuple(
                _Candidate(
                    Path(row.path),
                    row.size_bytes,
                    row.modified_time_ns,
                    row.audio_integrity_findings,
                )
                for row in rows
            )
        if len(candidates) < 2:
            raise ValueError("Exact-byte analysis requires at least two current candidates.")
        return candidates


@read_slot()
def _hash_current_candidate(
    candidate: _Candidate,
    is_cancelled: Callable[[], bool],
) -> tuple[str, str | None]:
    try:
        before = candidate.path.lstat()
    except OSError:
        return "unavailable", None
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        return "unavailable", None
    if before.st_size != candidate.size_bytes or before.st_mtime_ns != candidate.modified_time_ns:
        return "stale", None

    digest = hashlib.sha256()
    try:
        with candidate.path.open("rb") as source:
            opened_before = os.fstat(source.fileno())
            if not stat.S_ISREG(opened_before.st_mode):
                return "unavailable", None
            if not os.path.samestat(before, opened_before):
                return "stale", None
            while True:
                if is_cancelled():
                    raise _AnalysisCancelled
                chunk = source.read(_READ_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
            opened_after = os.fstat(source.fileno())
        after = candidate.path.lstat()
    except _AnalysisCancelled:
        raise
    except OSError:
        return "unavailable", None
    if (
        stat.S_ISLNK(after.st_mode)
        or not stat.S_ISREG(after.st_mode)
        or not os.path.samestat(opened_before, opened_after)
        or not os.path.samestat(after, opened_after)
        or after.st_size != candidate.size_bytes
        or after.st_mtime_ns != candidate.modified_time_ns
        or after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
    ):
        return "stale", None
    return "hashed", digest.hexdigest()


def _validated_digest(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Fingerprint digest must be a lowercase SHA-256 value.")
    digest = value.strip()
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise ValueError("Fingerprint digest must be a lowercase SHA-256 value.")
    return digest
