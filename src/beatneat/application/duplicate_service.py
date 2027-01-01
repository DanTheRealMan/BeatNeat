"""Bounded read-only analysis of files sharing current fingerprint evidence."""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import ColumnElement, Select, and_, case, func, not_, or_, select
from sqlalchemy.orm import Session, aliased

from beatneat.application.audio_origins import AudioOrigins, ScannedFile
from beatneat.application.audio_quality import quality_settings
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.sound_marks import counted_file, own_copies
from beatneat.application.video_tracks import (
    INCLUDE,
    LEAVE_OUT,
    VideoTrackIndex,
    stored_video_condition,
)
from beatneat.config import UserSettings
from beatneat.db.audio_quality_repository import AudioQualityStore, profile_key
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import library_files
from beatneat.db.left_out_files import left_out_files
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository, LeadingCandidate
from beatneat.domain.audio_quality import (
    CopyQuality,
    HeaderFacts,
    LossyOrigin,
    QualityProfile,
    QualitySettings,
    damage_known,
    same_band,
    stores_padding,
)
from beatneat.domain.audit_currency import CURRENCY_FIELDS, effective_integrity_state
from beatneat.domain.curation_rules_0796 import names_remaster
from beatneat.domain.duplicate_copies import (
    ASKED_FAMILIES,
    CopyFacts,
    FolderFit,
    family,
    folder_fit,
    lossless_suffix,
    rank_copies,
    unproven_replacement,
)
from beatneat.domain.lossy_origin import early_end, resolution_is_real
from beatneat.domain.sound_note import WorkshopSound
from beatneat.domain.source_damage import (
    SourceIntegrityClass,
    classify_source_integrity,
    repair_codes,
)


@dataclass(frozen=True, slots=True)
class DuplicateCandidateMember:
    """Exact persisted source identity for one duplicate candidate."""

    inventory_record_id: int
    path: Path
    size_bytes: int
    modified_time_ns: int
    duration_seconds: float | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    artwork_count: int = 0
    metadata_state: str = "pending"
    identified_title: str | None = None
    identified_artist: str | None = None
    identified_album: str | None = None
    identification_confidence_score: float | None = None
    identification_provider: str | None = None
    identification_state: str = "not_started"
    identification_candidate_status: str | None = None
    # 0.9.10: the saved verdict of the integrity check, and the saved audio-quality profile that
    # the ranking of Duplicates compares. Neither says which file this is.
    integrity: SourceIntegrityClass = field(default="not_checked", compare=False)
    quality: QualityProfile | None = field(default=None, compare=False, repr=False)
    # 0.9.9: the lossy file a lossless one was made from by BeatNeat's journals (it then counts
    # as that file), or the one it may still be when another program changed it since.
    made_from: LossyOrigin | None = None
    possible_origin: LossyOrigin | None = None
    # 0.9.11: what the Sound workshop did to it.
    sound: WorkshopSound | None = None
    # The song in this group that a person made it of (``sound_marks.own_copies``).
    own_copy_of: str | None = None
    # Where the analysed audio ends, and the bit rate a cutoff there would point to when it is
    # one that an old recording and a decoded MP3 share (:func:`domain.lossy_origin.early_end`).
    cutoff_hz: float | None = None
    early_end_kbps: float | None = None
    # The bit depth the header states, and whether a measurement shows that the depth and the
    # sample rate hold real detail.
    bits_per_sample: int | None = None
    detail_proven: bool = False
    # 0.9.10: what the header says of the codec, where neither the ending nor a saved analysis
    # does (.m4a, .wma, .wv, Matroska).
    codec: Literal["lossless", "lossy", "unread"] | None = field(default=None, compare=False)
    repair_codes: tuple[str, ...] = field(default=(), compare=False)

    @property
    def playback(self) -> CopyQuality:
        return CopyQuality(
            key=str(self.path),
            profile=self.quality,
            header=self.quality.header if self.quality else HeaderFacts(),
            integrity=self.integrity,
            duration=self.duration_seconds,
            repair_codes=self.repair_codes,
        )

    @property
    def damaged(self) -> bool:
        return damage_known(self.playback)

    @property
    def lossless(self) -> bool:
        """Whether the copy counts as lossless: by its format, and not made from a lossy file."""

        return stores_lossless(self) and self.made_from is None

    @property
    def counted_bitrate(self) -> int | None:
        """The bit rate the copy is compared by (bits a second): its source's when it was made
        from a lossy file."""

        if self.made_from is None:
            return self.bitrate
        kbps = self.made_from.bitrate_kbps
        return None if not kbps else min(round(kbps * 1000), self.bitrate or round(kbps * 1000))

    def __post_init__(self) -> None:
        if (
            not isinstance(self.inventory_record_id, int)
            or isinstance(self.inventory_record_id, bool)
            or self.inventory_record_id < 1
        ):
            raise ValueError("Inventory record identity must be a positive integer.")
        if not isinstance(self.path, Path) or not self.path.is_absolute():
            raise ValueError("Duplicate candidate paths must be absolute persisted paths.")
        if (
            not isinstance(self.size_bytes, int)
            or isinstance(self.size_bytes, bool)
            or self.size_bytes < 0
        ):
            raise ValueError("Duplicate candidate size must be a non-negative integer.")
        if (
            not isinstance(self.modified_time_ns, int)
            or isinstance(self.modified_time_ns, bool)
            or self.modified_time_ns < 0
        ):
            raise ValueError("Duplicate candidate mtime must be a non-negative integer.")
        if self.duration_seconds is not None and self.duration_seconds < 0:
            raise ValueError("Duplicate candidate duration must be non-negative when known.")
        for name in ("bitrate", "sample_rate", "channels"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or value < 1):
                raise ValueError(f"Duplicate candidate {name} must be positive when known.")
        if (
            not isinstance(self.artwork_count, int)
            or isinstance(self.artwork_count, bool)
            or self.artwork_count < 0
        ):
            raise ValueError("Duplicate candidate artwork count must be non-negative.")
        if self.metadata_state not in {"pending", "read", "failed"}:
            raise ValueError("Duplicate candidate metadata state is invalid.")
        if self.identification_confidence_score is not None and not (
            0 <= self.identification_confidence_score <= 1
        ):
            raise ValueError("Duplicate candidate identification confidence is invalid.")


@dataclass(frozen=True, slots=True)
class DuplicateKeepAssessment:
    """Explainable, advisory keep score that never authorizes removal."""

    inventory_record_id: int
    score: int
    rank: int
    recommended: bool
    tied_best: bool
    reasons: tuple[str, ...]
    source_removal_authorized: bool = False

    def __post_init__(self) -> None:
        if self.inventory_record_id < 1 or not 0 <= self.score <= 100 or self.rank < 1:
            raise ValueError("Duplicate keep assessment values are invalid.")
        if not self.reasons or len(self.reasons) > 10:
            raise ValueError("Duplicate keep assessment requires bounded explanations.")
        if self.recommended and self.tied_best:
            raise ValueError("A tied keep score cannot be a single recommendation.")
        if self.source_removal_authorized is not False:
            raise ValueError("Keep assistance cannot authorize source removal.")


def group_key(digest: str, duration_ms: int) -> str:
    return f"{digest}:{duration_ms}"


@dataclass(frozen=True, slots=True)
class DuplicateCandidateGroup:
    """Evidence-only candidate group; it never authorizes source removal."""

    fingerprint_digest: str
    algorithm: str
    algorithm_version: str
    duration_ms: int
    total_members: int
    members: tuple[DuplicateCandidateMember, ...]
    members_truncated: bool
    keep_assessments: tuple[DuplicateKeepAssessment, ...]
    evidence_kind: str = "identical_chromaprint"
    source_removal_authorized: bool = False

    @property
    def key(self) -> str:
        """Which fingerprint this is: files of two lengths can hold the same one."""

        return group_key(self.fingerprint_digest, self.duration_ms)

    def __post_init__(self) -> None:
        if len(self.fingerprint_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.fingerprint_digest
        ):
            raise ValueError("Fingerprint evidence must include a lowercase SHA-256 digest.")
        if self.algorithm != "chromaprint" or self.algorithm_version != "2":
            raise ValueError(
                "Duplicate analysis accepts only current Chromaprint algorithm 2 evidence."
            )
        if (
            not isinstance(self.duration_ms, int)
            or isinstance(self.duration_ms, bool)
            or self.duration_ms < 1
        ):
            raise ValueError("Fingerprint duration must be a positive integer.")
        if (
            not isinstance(self.total_members, int)
            or isinstance(self.total_members, bool)
            or self.total_members < 2
        ):
            raise ValueError("Duplicate candidate groups require at least two members.")
        if not isinstance(self.members, tuple) or not 2 <= len(self.members) <= self.total_members:
            raise ValueError(
                "Duplicate candidate members must be a bounded non-empty group subset."
            )
        if len({_canonical_member_key(member.path) for member in self.members}) != len(
            self.members
        ):
            raise ValueError("Duplicate candidate groups require unique canonical files.")
        if self.members_truncated is not (len(self.members) < self.total_members):
            raise ValueError("Duplicate candidate truncation must match the persisted group size.")
        if len(self.keep_assessments) != len(self.members) or {
            assessment.inventory_record_id for assessment in self.keep_assessments
        } != {member.inventory_record_id for member in self.members}:
            raise ValueError("Keep assessments must map exactly to the bounded group members.")
        if self.evidence_kind != "identical_chromaprint":
            raise ValueError("Duplicate candidate evidence kind is fixed and non-executable.")
        if self.source_removal_authorized is not False:
            raise ValueError("Duplicate analysis cannot authorize source removal.")


@dataclass(frozen=True, slots=True)
class LookAlikeScope:
    """Which tracks to look for: these paths, or a folder with its subfolders."""

    paths: tuple[Path, ...] = ()
    folder: Path | None = None

    def conditions(self, record: Any) -> tuple[ColumnElement[bool], ...]:
        if self.folder is None:
            keys = sorted({normalize_path(path) for path in self.paths})
            return (record.normalized_path.in_(_listed(keys)),)
        folder = normalize_path(self.folder)
        first = folder if folder.endswith(os.sep) else folder + os.sep
        # Every path that starts with the folder sorts between it and the next separator.
        return (
            record.normalized_path >= first,
            record.normalized_path < first[:-1] + chr(ord(first[-1]) + 1),
        )


# Why a check can't compare a track of its scope.
CoverageGap = Literal[
    "waiting",  # no fingerprint yet
    "unreadable",  # the file could not be read, so it has none
    "short",  # too short for a fingerprint
    "video",  # left out: a video track, or its tracks could not be read
    "unreachable",  # the last scan could not reach it, so nothing is known of it
    "missing",  # chosen, but no file of the Library
]


@dataclass(frozen=True, slots=True)
class LookAlikeCoverage:
    """How many tracks a scope has, and how many of them a check can't compare, by the reason."""

    tracks: int = 0
    gaps: Mapping[CoverageGap, int] = field(default_factory=dict)
    # A complete scan found these deleted or moved: named, and in neither number above.
    gone: int = 0

    @property
    def left_out(self) -> int:
        return sum(self.gaps.values())

    @property
    def compared(self) -> int:
        return self.tracks - self.left_out

    @property
    def complete(self) -> bool:
        return self.tracks > 0 and not self.left_out


@dataclass(frozen=True, slots=True)
class LookAlikeListing:
    """What a check begins with: the groups to read, and what their scope covers."""

    ids: tuple[int, ...]
    coverage: LookAlikeCoverage
    # Tracks outside the scope that were not compared: a copy could be among them.
    elsewhere: int = 0


def _without_videos(leave_out_video: bool | VideoTrackIndex) -> tuple[ColumnElement[bool], ...]:
    """0.8.61: the condition that leaves out the records known to hold a video track (Files with
    a video track in Duplicates = Leave out), or none. 0.8.62: an index leaves out what it
    decides (``VideoTrackIndex.stored_condition``): under Include, the Matroska and WebM videos,
    which are read-only rows."""

    if isinstance(leave_out_video, VideoTrackIndex):
        condition = leave_out_video.stored_condition(InventoryRecordModel.__tablename__)
        return () if condition is None else (not_(condition),)
    if not leave_out_video:
        return ()
    return (not_(stored_video_condition(InventoryRecordModel.__tablename__)),)


def _without_paths(excluded: Collection[str]) -> tuple[ColumnElement[bool], ...]:
    """0.8.62 (T0994): the condition that leaves out these normalized paths (one JSON bound
    value, whatever their number), or none."""

    if not excluded:
        return ()
    listed = func.json_each(json.dumps(sorted(excluded))).table_valued("value")
    return (InventoryRecordModel.normalized_path.not_in(select(listed.c.value)),)


def fingerprint_group_ids(
    session: Session,
    *,
    leave_out_video: bool | VideoTrackIndex = False,
    excluded: Collection[str] = (),
    ranges: Collection[tuple[int, int]] = (),
) -> Select[int]:
    """The current exact-fingerprint groups, with their stable fingerprint IDs. Only files of your
    library are copies of each other (0.9.10): the kept copy must be one that stays in it.

    ``leave_out_video`` (0.8.61): without the files known to hold a video track (an index: the
    ones it leaves out, 0.8.62). ``excluded`` (0.8.62, T0994): without these normalized paths
    too (the files an index decided just now, :meth:`DuplicateAnalysisService.count_groups`).
    The check-up passes half-open fingerprint ID ranges when just part of the
    library changed. Limit the index read before grouping any fingerprints.
    """

    fingerprint = InventoryRecordModel.current_fingerprint_id
    # A group must first share a fingerprint at all. The existing fingerprint index
    # answers this without loading inventory metadata for each singleton in the library.
    shared = (
        select(fingerprint.label("id"))
        .where(
            or_(*((fingerprint >= low) & (fingerprint < high) for low, high in ranges))
            if ranges
            else fingerprint.is_not(None)
        )
        .group_by(fingerprint)
        .having(func.count() > 1)
        .subquery()
    )
    # Inventory paths are unique. Finding a second eligible row proves the group exists
    # and lets SQLite stop before reading other members of large groups.
    second_member = (
        select(1)
        .where(
            fingerprint == shared.c.id,
            InventoryRecordModel.fingerprint_state == "ready",
            *library_files(session),
            *_without_videos(leave_out_video),
            *_without_paths(excluded),
        )
        .limit(1)
        .offset(1)
        .correlate(shared)
        .exists()
    )
    return (
        select(FingerprintModel.id)
        .select_from(shared)
        .join(FingerprintModel, FingerprintModel.id == shared.c.id)
        .where(
            FingerprintModel.algorithm == "chromaprint",
            FingerprintModel.algorithm_version == "2",
            second_member,
        )
    )


class DuplicateAnalysisService:
    """Query duplicate candidates without modifying media files.

    0.8.61: ``video_tracks`` is *Files with a video track in Duplicates*
    (``duplicate_copies_video_tracks``): under ``leave_out`` a file with a video track is never a
    member of a group (the stored verdicts in SQL; a member never checked has its track list read,
    bounded, and remembered for this process); ``include`` lists every file, as before, but a
    Matroska or WebM file with a video track (0.8.62: a read-only row) under either."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        video_tracks: str = INCLUDE,
        quality: QualitySettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._videos = VideoTrackIndex(session_factory, policy=video_tracks)
        self._quality = quality or QualitySettings()

    @classmethod
    def for_settings(
        cls, session_factory: SessionFactory, settings: UserSettings
    ) -> DuplicateAnalysisService:
        """The service of a ``UserSettings`` (its ``duplicate_copies_video_tracks``)."""

        return cls(
            session_factory,
            video_tracks=str(getattr(settings, "duplicate_copies_video_tracks", LEAVE_OUT)),
            quality=quality_settings(settings),
        )

    def count_groups(self) -> int:
        """Count current identical-fingerprint groups in SQL.

        0.8.61: the groups' members of a format with a video-track reader that no stored
        verdict decided yet (a few MP4 and M4A files) are checked (bounded reads, remembered for
        this process). 0.8.62 (T0994): the files left out are then filtered in SQL before the
        groups are counted, exactly as :meth:`list_groups` filters them before it pages, so the
        count is the groups the pages list."""

        with self._session_factory() as session:
            excluded = self._decided_left_out(session)
            grouped = fingerprint_group_ids(
                session, leave_out_video=self._videos, excluded=excluded
            ).subquery()
            return int(session.scalar(select(func.count()).select_from(grouped)) or 0)

    def _decided_left_out(
        self,
        session: Session,
        only: Sequence[int] | None = None,
        *,
        library: Sequence[ColumnElement[bool]] | None = None,
    ) -> frozenset[str]:
        """0.8.62 (T0994): the normalized paths of the grouped files the index leaves out that
        no stored verdict names: every such member of a group is decided first (read in bulk,
        bounded, remembered for this process), so SQL leaves them out before it counts and pages
        and no page comes back short. A file whose tracks cannot be read is among them where a
        verdict is needed (``VideoTrackIndex.needs_verdict``)."""

        if not self._videos.leaves_any_out:
            return frozenset()
        suffixes = sorted(self._videos.reader_suffixes())
        if not suffixes:
            return frozenset()
        record = InventoryRecordModel
        if library is None:
            library = library_files(session)
        # ``only`` (0.9.10): just the members of these groups.
        members = (
            _listed(only)
            if only is not None
            else select(
                fingerprint_group_ids(session, leave_out_video=self._videos).subquery().c.id
            )
        )
        named = or_(*(func.lower(record.path).like(f"%{suffix}") for suffix in suffixes))
        candidates = session.execute(
            select(
                record.current_fingerprint_id,
                record.path,
                record.normalized_path,
                record.size_bytes,
                record.modified_time_ns,
                record.audio_integrity_findings,
            ).where(
                named,
                record.current_fingerprint_id.in_(members),
                record.fingerprint_state == "ready",
                *library,
                *_without_videos(self._videos),
            )
        ).all()
        if not candidates:
            return frozenset()
        probes = [_VideoProbe.of(row) for row in candidates]
        self._videos.prepare(probes)
        return frozenset(
            str(row.normalized_path)
            for row, probe in zip(candidates, probes, strict=True)
            if self._videos.is_video(probe)
        )

    def list_groups(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        member_limit: int = 256,
        sort_column: int = 0,
        descending: bool = True,
        anchor: DuplicateCandidateMember | None = None,
    ) -> tuple[DuplicateCandidateGroup, ...]:
        """Return a sorted page, optionally scoped to one current file's fingerprint group."""

        _validate_page(limit=limit, offset=offset, member_limit=member_limit)
        member_count = func.count(func.distinct(InventoryRecordModel.normalized_path))
        first_path = func.min(InventoryRecordModel.normalized_path)
        sort_expressions = (
            member_count,
            FingerprintModel.fingerprint_digest,
            FingerprintModel.duration_ms,
            first_path,
            member_count,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("Duplicate group sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        with self._session_factory() as session:
            # 0.8.62 (T0994): the files left out are decided first and filtered in SQL, before
            # the groups and their members are limited, so a page is full and the member cap
            # holds eligible copies only.
            library = library_files(session)
            excluded = _without_paths(self._decided_left_out(session, library=library))
            scope: tuple[ColumnElement[bool], ...] = ()
            if anchor is not None:
                current_fingerprint = (
                    select(InventoryRecordModel.current_fingerprint_id)
                    .where(
                        InventoryRecordModel.id == anchor.inventory_record_id,
                        InventoryRecordModel.path == str(anchor.path),
                        InventoryRecordModel.size_bytes == anchor.size_bytes,
                        InventoryRecordModel.modified_time_ns == anchor.modified_time_ns,
                        InventoryRecordModel.fingerprint_state == "ready",
                        *library,
                    )
                    .correlate(None)
                    .scalar_subquery()
                )
                scope = (FingerprintModel.id == current_fingerprint,)
            group_rows = session.execute(
                select(
                    FingerprintModel.id,
                    FingerprintModel.fingerprint_digest,
                    FingerprintModel.algorithm,
                    FingerprintModel.algorithm_version,
                    FingerprintModel.duration_ms,
                    member_count.label("member_count"),
                    first_path.label("first_path"),
                )
                .join(
                    InventoryRecordModel,
                    InventoryRecordModel.current_fingerprint_id == FingerprintModel.id,
                )
                .where(
                    InventoryRecordModel.fingerprint_state == "ready",
                    *library,
                    FingerprintModel.algorithm == "chromaprint",
                    FingerprintModel.algorithm_version == "2",
                    *scope,
                    *_without_videos(self._videos),
                    *excluded,
                )
                .group_by(FingerprintModel.id)
                .having(func.count(func.distinct(InventoryRecordModel.normalized_path)) > 1)
                .order_by(
                    ordered,
                    FingerprintModel.fingerprint_digest,
                    FingerprintModel.id,
                )
                .offset(offset)
                .limit(limit)
            ).all()
            found = self._groups_of(session, group_rows, member_limit, excluded, library)
        return self._described(found)

    def list_look_alikes(self, scope: LookAlikeScope | None = None) -> LookAlikeListing:
        """What a check of ``scope`` (None: every track) begins with: the ids of every group with
        a copy in it, by their first path, for :meth:`read_look_alikes`, and what the scope
        covers. The fingerprints were made earlier: nothing here opens an audio file."""

        with self._session_factory() as session:
            excluded = self._decided_left_out(session)
            coverage = self._coverage(session, scope, excluded)
            elsewhere = 0
            if scope is not None:
                # A track of the scope can sound like any track of the library.
                inside = coverage.left_out - coverage.gaps.get("missing", 0)
                elsewhere = max(0, self._coverage(session, None, excluded).left_out - inside)
            return LookAlikeListing(self._group_ids(session, scope, excluded), coverage, elsewhere)

    def _group_ids(
        self, session: Session, scope: LookAlikeScope | None, excluded: Collection[str]
    ) -> tuple[int, ...]:
        first_path = func.min(InventoryRecordModel.normalized_path)
        grouped = fingerprint_group_ids(
            session, leave_out_video=self._videos, excluded=excluded
        ).subquery()
        fingerprint = InventoryRecordModel.current_fingerprint_id
        statement = (
            select(fingerprint)
            .where(
                fingerprint.in_(select(grouped.c.id)),
                InventoryRecordModel.fingerprint_state == "ready",
                *library_files(session),
                *_without_videos(self._videos),
                *_without_paths(excluded),
            )
            .group_by(fingerprint)
            .order_by(first_path, fingerprint)
        )
        if scope is not None:
            inside = aliased(InventoryRecordModel)
            statement = statement.where(
                fingerprint.in_(
                    select(inside.current_fingerprint_id).where(*scope.conditions(inside))
                )
            )
        return tuple(value for value in session.scalars(statement) if value is not None)

    def read_look_alikes(
        self, ids: Sequence[int] = (), *, keys: Sequence[str] = (), member_limit: int = 256
    ) -> tuple[DuplicateCandidateGroup, ...]:
        """These groups as they are now, in the order of ``ids`` (or of ``keys``, for a check of
        only the groups a write touched). A group that no longer has two copies is left out."""

        _validate_page(limit=1, offset=0, member_limit=member_limit)
        fingerprint = FingerprintModel
        if keys:
            digests = sorted({key.partition(":")[0] for key in keys})
            wanted = fingerprint.fingerprint_digest.in_(_listed(digests))
            order: dict[Any, int] = {value: place for place, value in enumerate(keys)}
        else:
            wanted = fingerprint.id.in_(_listed(ids))
            order = {value: place for place, value in enumerate(ids)}
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    fingerprint.id,
                    fingerprint.fingerprint_digest,
                    fingerprint.algorithm,
                    fingerprint.algorithm_version,
                    fingerprint.duration_ms,
                ).where(
                    wanted,
                    fingerprint.algorithm == "chromaprint",
                    fingerprint.algorithm_version == "2",
                )
            ).all()

            def name(row: Any) -> str | int:
                return group_key(row.fingerprint_digest, row.duration_ms) if keys else int(row.id)

            ordered = sorted(
                (row for row in rows if name(row) in order), key=lambda row: order[name(row)]
            )
            # A check decided the files left out when it listed the groups; the few groups read
            # again after a write decide only their own members.
            library = library_files(session)
            excluded = _without_paths(
                self._decided_left_out(session, [int(row.id) for row in ordered], library=library)
            )
            found = self._groups_of(session, ordered, member_limit, excluded, library)
        return self._described(found)

    def fingerprint_coverage(self, scope: LookAlikeScope | None = None) -> LookAlikeCoverage:
        """What a check of ``scope`` can compare, before it is started."""

        with self._session_factory() as session:
            return self._coverage(session, scope, self._decided_left_out(session))

    def waiting_fingerprints(self, scope: LookAlikeScope | None) -> tuple[Path, ...]:
        """The same waiting tracks as the coverage line, with the same selection boundaries."""
        record = InventoryRecordModel
        conditions = () if scope is None else scope.conditions(record)
        with self._session_factory() as session:
            return tuple(
                Path(path)
                for path in session.scalars(
                    select(record.path)
                    .select_from(record)
                    .outerjoin(
                        FingerprintModel, FingerprintModel.id == record.current_fingerprint_id
                    )
                    .where(
                        record.status != "missing",
                        *library_files(session),
                        *conditions,
                        self._coverage_reason(self._decided_left_out(session)) == "waiting",
                    )
                    .order_by(record.id)
                )
            )

    def _coverage_reason(self, excluded: Collection[str]) -> Any:
        record = InventoryRecordModel
        fingerprinted = and_(
            record.fingerprint_state == "ready",
            FingerprintModel.algorithm == "chromaprint",
            FingerprintModel.algorithm_version == "2",
        )
        return case(
            (record.status == "error", "unreadable"),
            (
                and_(fingerprinted, *_without_videos(self._videos), *_without_paths(excluded)),
                "compared",
            ),
            (fingerprinted, "video"),
            (record.fingerprint_state == "too_short", "short"),
            (record.fingerprint_state == "failed", "unreadable"),
            else_="waiting",
        )

    def _coverage(
        self, session: Session, scope: LookAlikeScope | None, excluded: Collection[str]
    ) -> LookAlikeCoverage:
        """Every track of the scope is counted once: as compared, or under the reason why not.
        What the last scan could not reach or not read has no answer, whatever is known from
        before (``db/left_out_files``, the rule of every tool)."""

        record = InventoryRecordModel
        reason = self._coverage_reason(excluded)
        conditions = () if scope is None else scope.conditions(record)
        counts: Counter[Any] = Counter()
        for each in session.execute(
            select(reason.label("reason"), func.count().label("tracks"))
            .select_from(record)
            .outerjoin(FingerprintModel, FingerprintModel.id == record.current_fingerprint_id)
            .where(record.status != "missing", *library_files(session), *conditions)
            .group_by("reason")
        ):
            counts[each.reason] = int(each.tracks)
        chosen = None if scope is None or scope.folder is not None else scope.paths
        left = left_out_files(
            session, folder=None if scope is None else scope.folder, tracks=chosen
        )
        counts["unreachable"] = left.unreachable
        if chosen is not None:
            named = len({normalize_path(path) for path in chosen})
            counts["missing"] = max(0, named - counts.total() - left.gone)
        tracks = counts.total()
        del counts["compared"]
        return LookAlikeCoverage(tracks, {gap: n for gap, n in counts.items() if n}, left.gone)

    def _groups_of(
        self,
        session: Session,
        group_rows: Sequence[Any],
        member_limit: int,
        excluded: tuple[ColumnElement[bool], ...],
        library: Sequence[ColumnElement[bool]],
    ) -> list[_FoundGroup]:
        """The groups of these fingerprints with their copies, read together."""

        record = InventoryRecordModel
        by_group: dict[int, list[Any]] = {int(row.id): [] for row in group_rows}
        for member in session.execute(
            select(
                record.current_fingerprint_id,
                record.id,
                record.path,
                record.size_bytes,
                record.modified_time_ns,
                record.duration_seconds,
                record.bitrate,
                record.sample_rate,
                record.channels,
                record.title,
                record.artist,
                record.album,
                record.artwork_count,
                record.metadata_state,
                record.identification_state,
                *(getattr(record, name) for name in _INTEGRITY_FIELDS),
            )
            .where(
                record.current_fingerprint_id.in_(_listed(list(by_group))),
                record.fingerprint_state == "ready",
                *library,
                *_without_videos(self._videos),
                *excluded,
            )
            .order_by(record.current_fingerprint_id, record.normalized_path, record.id)
        ):
            by_group[int(member.current_fingerprint_id)].append(member)
        shown = {key: members[:member_limit] for key, members in by_group.items()}
        leading = IdentificationReviewRepository(session).leading_candidates(
            [member.id for members in shown.values() for member in members]
        )
        profiles = AudioQualityStore(self._session_factory).current(
            [
                (member.path, member.size_bytes, member.modified_time_ns)
                for members in shown.values()
                for member in members
            ]
        )
        found: list[_FoundGroup] = []
        for row in group_rows:
            pause_for_gui()  # a check reads thousands of groups beside the window
            raw_members = tuple(
                _member(member, leading.get(member.id), profiles) for member in shown[int(row.id)]
            )
            members = _unique_duplicate_members(raw_members)
            if len(members) < 2:
                # One physical source can never be its own duplicate, even if a legacy
                # catalog contains multiple stale rows that resolve to it.
                continue
            repeated_rows = len(raw_members) - len(members)
            effective_total = max(len(members), len(by_group[int(row.id)]) - repeated_rows)
            found.append((row, members, effective_total))
        return found

    def _described(self, found: Sequence[_FoundGroup]) -> tuple[DuplicateCandidateGroup, ...]:
        """The groups with what their lossless copies were made from, and scored."""

        described = self._with_origins([member for _row, members, _ in found for member in members])
        groups: list[DuplicateCandidateGroup] = []
        for row, plain, effective_total in found:
            pause_for_gui()
            members = _with_own_copies([described.get(it.inventory_record_id, it) for it in plain])
            groups.append(
                DuplicateCandidateGroup(
                    fingerprint_digest=row.fingerprint_digest,
                    algorithm=row.algorithm,
                    algorithm_version=row.algorithm_version,
                    duration_ms=row.duration_ms,
                    total_members=effective_total,
                    members=members,
                    members_truncated=len(members) < effective_total,
                    keep_assessments=_assess_keep_candidates(
                        members, reference_duration_ms=row.duration_ms
                    ),
                )
            )
        return _with_stated_bits(groups)

    def _with_origins(
        self, members: Sequence[DuplicateCandidateMember]
    ) -> dict[int, DuplicateCandidateMember]:
        """0.9.9: the lossless copies with what they were made from and what their analysis
        measured, by record id. Nothing is read from the files but the header of a FLAC file
        changed outside BeatNeat, and (0.9.10) of a file whose codec nothing else says."""

        wanted = [member for member in members if _may_be_lossless(member.path)]
        codecs = _read_codecs(wanted)
        origins = AudioOrigins(self._session_factory)
        known: dict[int, DuplicateCandidateMember] = {}
        for member in members:
            pause_for_gui()
            scanned = ScannedFile(
                member.inventory_record_id,
                str(member.path),
                member.size_bytes,
                member.modified_time_ns,
                member.duration_seconds,
            )
            profile = member.quality
            codec = codecs.get(member.inventory_record_id)
            found = counted_file(
                origins,
                scanned,
                None if profile is None else profile.header.sound_note,
                lossless=stores_lossless(replace(member, codec=codec)),
            )
            early = early_end(profile, self._quality)
            measured = None if profile is None else profile.decoded
            known[member.inventory_record_id] = replace(
                member,
                made_from=found.origin,
                possible_origin=found.possible,
                sound=found.sound,
                cutoff_hz=None if measured is None else measured.cutoff_hz,
                early_end_kbps=None if early is None else early.implied_kbps,
                bits_per_sample=None if profile is None else profile.header.bits_per_sample,
                codec=codec,
                detail_proven=profile is not None
                and resolution_is_real(profile, self._quality.transcode_sensitivity)
                and profile.decoded is not None
                and not stores_padding(profile.header, profile.decoded),
            )
        return known


def _with_own_copies(
    members: Sequence[DuplicateCandidateMember],
) -> tuple[DuplicateCandidateMember, ...]:
    """0.9.11: the group with the copies a person made of its song named as such."""

    own = own_copies([member.sound for member in members])
    if not any(own):
        return tuple(members)
    song = next((str(it.path) for it, mine in zip(members, own, strict=True) if not mine), None)
    return tuple(
        replace(it, own_copy_of=(it.sound.original if it.sound else None) or song) if mine else it
        for it, mine in zip(members, own, strict=True)
    )


def left_alone(member: DuplicateCandidateMember, settings: UserSettings) -> bool:
    """Whether the setting leaves this copy alone, because a person made it."""

    return (
        member.own_copy_of is not None and settings.duplicate_copies_sound_workshop == "leave_alone"
    )


@lru_cache(maxsize=4_096)
def _stated_bits(path: str, _size_bytes: int, _modified_time_ns: int) -> int | None:
    """The bit depth a lossless file's header states (None: unreadable, or it states none)."""

    from beatneat.audio.quality_analysis import read_header

    try:
        return read_header(Path(path)).bits_per_sample
    except Exception:  # an unreadable header: the bit rates decide what the copy claims
        return None


# Headers read at the same time (a network share answers several at once).
_HEADER_LANES = 8


def _with_stated_bits(
    groups: list[DuplicateCandidateGroup],
) -> tuple[DuplicateCandidateGroup, ...]:
    """0.9.9: the groups with the bit depth of the copies that compete as lossless files and
    were never analysed: one header read each, remembered for this process."""

    wanted = {
        member.inventory_record_id: (
            str(member.path),
            member.size_bytes,
            member.modified_time_ns,
        )
        for group in groups
        if sum(member.lossless for member in group.members) > 1
        for member in group.members
        if member.lossless and member.bits_per_sample is None
    }
    if not wanted:
        return tuple(groups)
    with ThreadPoolExecutor(_HEADER_LANES, thread_name_prefix="stated-bits") as lanes:
        bits = dict(
            zip(wanted, lanes.map(lambda file: _stated_bits(*file), wanted.values()), strict=True)
        )
    return tuple(
        replace(
            group,
            members=tuple(
                replace(member, bits_per_sample=bits[member.inventory_record_id])
                if member.inventory_record_id in bits
                else member
                for member in group.members
            ),
        )
        for group in groups
    )


def _may_be_lossless(path: Path) -> bool:
    return lossless_suffix(path.suffix) or family(path.suffix) in ASKED_FAMILIES


class _Unread(Exception):
    """The header can't be read now. Not remembered: the drive can be back a moment later."""


@lru_cache(maxsize=1 << 16)
def _codec_is_lossless(path: str, suffix: str, _size_bytes: int, _modified_time_ns: int) -> bool:
    """The answer of Duplicates' own reader, once for each file and process."""

    from beatneat.application.duplicate_copies import FileReader

    answer = FileReader().codec_is_lossless(path, family(suffix) or "")
    if answer is None:
        raise _Unread
    return answer


def _codec(file: tuple[str, str, int, int]) -> Literal["lossless", "lossy", "unread"]:
    try:
        return "lossless" if _codec_is_lossless(*file) else "lossy"
    except _Unread:
        return "unread"


def _read_codecs(
    members: Sequence[DuplicateCandidateMember],
) -> dict[int, Literal["lossless", "lossy", "unread"]]:
    """0.9.10: by record id, the codec of the files whose ending and saved analysis don't say
    whether they are lossless. One header read each."""

    asked = {
        member.inventory_record_id: (
            str(member.path),
            member.path.suffix,
            member.size_bytes,
            member.modified_time_ns,
        )
        for member in members
        if not lossless_suffix(member.path.suffix)
        and (member.quality is None or member.quality.header.codec == HeaderFacts().codec)
    }
    if not asked:
        return {}
    with ThreadPoolExecutor(_HEADER_LANES, thread_name_prefix="stored-codec") as lanes:
        return dict(zip(asked, lanes.map(_codec, asked.values()), strict=True))


def stores_lossless(member: DuplicateCandidateMember) -> bool:
    """Whether the file's format is a lossless one, whatever the file was made from: by its
    ending, or for an .m4a, .wma, .wv, .ogg or Matroska file by its codec."""

    analysed = member.quality is not None and bool(member.quality.header.lossless)
    return analysed or member.codec == "lossless" or lossless_suffix(member.path.suffix)


# Two lossless files of one song differ this much in size through their compression alone.
_COMPRESSION_SPREAD = 1.25


def unproven_keeper(
    keeper: DuplicateCandidateMember,
    member: DuplicateCandidateMember,
    settings: UserSettings | None = None,
) -> str | None:
    """0.9.9: why ``member`` is not removed for ``keeper`` without a person's decision (a refusal
    code), or None. A lossless copy would go for a lossy one, the kept copy may come from a
    lossy file, or only its bit depth or sample rate speaks for it and nothing measured shows that
    this detail is real.

    0.9.10: or the kept copy failed the integrity check, or a header couldn't be read. With
    ``settings`` every reason of the Duplicates ranking counts too
    (:func:`domain.duplicate_copies.unproven_replacement`)."""

    if settings is not None and left_alone(member, settings):
        return "own_copies"
    if keeper.damaged:
        return "kept_copy_damaged"
    if "unread" in (keeper.codec, member.codec):
        # Nobody knows whether this file is a lossless one, or what it was made from.
        return "kept_copy_origin_unclear"
    if settings is not None:
        code = unproven_replacement(
            _copy_facts(keeper, settings),
            _copy_facts(member, settings),
            possible_origin=keeper.possible_origin,
            **_ranking_rules(settings),
        )
        if code is not None:
            return code
    origin = keeper.made_from or keeper.possible_origin
    if origin is None and stores_lossless(keeper) and not stores_lossless(member):
        # 0.9.10: a lossy copy of a lossless file gets a fingerprint of its own, so a lossless
        # copy with the very fingerprint of a lossy one was most likely made from it.
        return "kept_copy_origin_unclear"
    if not keeper.lossless:
        return "kept_copy_lossy" if member.lossless else None
    doubt = keeper.possible_origin
    kbps = None if doubt is None else doubt.bitrate_kbps or 0.0
    if doubt is None and not same_band(keeper.cutoff_hz, member.cutoff_hz):
        kbps = keeper.early_end_kbps
    if kbps is not None and (member.lossless or (member.counted_bitrate or 0) >= kbps * 1000):
        return "kept_copy_origin_unclear"
    if not member.lossless or keeper.detail_proven:
        return None
    if (keeper.sample_rate or 0) > (member.sample_rate or keeper.sample_rate or 0):
        return "kept_copy_detail_unproven"
    if keeper.bits_per_sample is not None and member.bits_per_sample is not None:
        claims_more = keeper.bits_per_sample > member.bits_per_sample
    else:
        claims_more = (keeper.bitrate or 0) > (member.bitrate or 0) * _COMPRESSION_SPREAD
    return "kept_copy_detail_unproven" if claims_more else None


# A row of ``FingerprintModel``, its copies, and how many it has in all.
type _FoundGroup = tuple[Any, tuple[DuplicateCandidateMember, ...], int]


def _listed(values: Sequence[Any]) -> Select[Any]:
    """One bound JSON value for any number of IDs or digests."""

    listed = func.json_each(json.dumps(list(values))).table_valued("value")
    return select(listed.c.value)


# What the integrity verdict needs, besides the columns that a member reads anyway.
_INTEGRITY_FIELDS = tuple(name for name in CURRENCY_FIELDS if name != "duration_seconds")


def _member(
    record: Any, identified: LeadingCandidate | None, profiles: Mapping[str, QualityProfile]
) -> DuplicateCandidateMember:
    return DuplicateCandidateMember(
        inventory_record_id=record.id,
        path=Path(record.path),
        size_bytes=record.size_bytes,
        modified_time_ns=record.modified_time_ns,
        duration_seconds=record.duration_seconds,
        bitrate=record.bitrate,
        sample_rate=record.sample_rate,
        channels=record.channels,
        title=record.title,
        artist=record.artist,
        album=record.album,
        artwork_count=record.artwork_count,
        metadata_state=record.metadata_state,
        identified_title=None if identified is None else identified.title,
        identified_artist=None if identified is None else identified.artist,
        identified_album=None if identified is None else identified.album,
        identification_confidence_score=(
            None if identified is None else identified.confidence_score
        ),
        identification_provider=None if identified is None else identified.provider,
        identification_state=record.identification_state,
        identification_candidate_status=None if identified is None else identified.status,
        integrity=classify_source_integrity(
            effective_integrity_state(record), record.audio_integrity_findings
        ).classification,
        repair_codes=repair_codes(record.audio_integrity_findings),
        quality=profiles.get(profile_key(record.path)) if profiles else None,
    )


@dataclass(frozen=True, slots=True)
class _VideoProbe:
    """A look-alike member as the video-track check reads it (0.8.61)."""

    path: str
    size_bytes: int
    modified_time_ns: int
    integrity_findings: str | None

    @classmethod
    def of(cls, member: Any) -> _VideoProbe:
        return cls(
            path=str(member.path),
            size_bytes=int(member.size_bytes),
            modified_time_ns=int(member.modified_time_ns),
            integrity_findings=member.audio_integrity_findings,
        )


@dataclass(frozen=True, slots=True)
class KeepOrder:
    """A group's copies, the best first, and the rule that put the first one ahead."""

    members: tuple[DuplicateCandidateMember, ...]
    decided_by: str


def keep_order(members: Sequence[DuplicateCandidateMember], settings: UserSettings) -> KeepOrder:
    """The ranking of Duplicates (``rank_copies``), with the saved settings and what the members
    say of the files: nothing is read here.

    The playback comparison comes before the optional factors here too. A group that
    needs measurements is held by :func:`unproven_keeper`. A copy the setting leaves alone
    comes last."""

    apart = [member for member in members if left_alone(member, settings)]
    ranked, decided_by = _ranked([it for it in members if it not in apart], settings)
    return KeepOrder((*ranked, *_ranked(apart, settings)[0]), decided_by)


def _ranked(
    members: Sequence[DuplicateCandidateMember], settings: UserSettings
) -> tuple[tuple[DuplicateCandidateMember, ...], str]:

    if len(members) < 2:
        return tuple(members), ""
    ranked = rank_copies(
        [_copy_facts(member, settings) for member in members], **_ranking_rules(settings)
    )
    by_path = {str(member.path): member for member in members}
    best = ranked[0]
    stage = best.deciding_stage if best.deciding_stage == "origin.sound" else best.decided_by
    return tuple(by_path[copy.facts.path] for copy in ranked), stage or "path"


def _ranking_rules(settings: UserSettings) -> dict[str, Any]:
    return {
        "order": settings.duplicate_copies_quality_order,
        "priority": settings.duplicate_copies_location_priority,
        "prefer_fitting_folders": settings.duplicate_copies_prefer_fitting_folders,
        "quality": quality_settings(settings),
    }


@lru_cache(maxsize=1_024)
def _folder_fit(path: str, album: str | None, artist: str | None, backups_last: bool) -> FolderFit:
    """Asked for the ranking and again for its holds."""

    return folder_fit(
        path,
        album=album,
        artist=artist,
        album_artist=None,
        rank_sync_backups_last=backups_last,
    )


def _profile(member: DuplicateCandidateMember) -> QualityProfile | None:
    """The saved analysis; for a lossless copy without one, the bit depth its header states."""

    saved = member.quality or QualityProfile(HeaderFacts())
    if member.bits_per_sample is None or saved.header.bits_per_sample is not None:
        return member.quality
    return replace(saved, header=replace(saved.header, bits_per_sample=member.bits_per_sample))


def _copy_facts(member: DuplicateCandidateMember, settings: UserSettings) -> CopyFacts:
    return CopyFacts(
        path=str(member.path),
        lossless=member.lossless,
        origin=member.made_from,
        sound=member.sound,
        bitrate=member.counted_bitrate,
        integrity=member.integrity,
        repair_codes=member.repair_codes,
        tag_status="written" if member.identification_candidate_status == "applied" else "none",
        sample_rate=member.sample_rate,
        channels=member.channels,
        size_bytes=member.size_bytes,
        duration=member.duration_seconds,
        folder_fit=_folder_fit(
            str(member.path),
            member.album,
            member.artist,
            settings.duplicate_copies_rank_sync_backups_last,
        ),
        quality=_profile(member),
        remaster=settings.duplicate_copies_quality_remaster == "after_measured"
        and names_remaster(member.title, member.album),
    )


def fingerprint_keeper(
    group: DuplicateCandidateGroup, settings: UserSettings
) -> tuple[DuplicateCandidateMember, int, bool]:
    """The copy to keep, its score, and whether copies tie at the best score."""

    keeper = keep_order(group.members, settings).members[0]
    scores = {each.inventory_record_id: each.score for each in group.keep_assessments}
    tied = sum(score == max(scores.values()) for score in scores.values()) > 1
    return keeper, scores[keeper.inventory_record_id], tied


def _canonical_member_key(path: Path) -> str:
    """One member's key: the absolute, case-normalized path, built from the text alone.

    0.8.33: no ``resolve`` (``realpath`` and a ``stat`` of each folder of every member on the
    share: 65 s on the GUI thread for one page of groups, and it turned a mapped drive into
    its UNC name, which the standing rule forbids). The key is the one the catalog groups by
    (``normalized_path``), so two rows of one file under the same name still count once.
    """

    return normalize_path(path.expanduser())


def _unique_duplicate_members(
    members: tuple[DuplicateCandidateMember, ...],
) -> tuple[DuplicateCandidateMember, ...]:
    unique: list[DuplicateCandidateMember] = []
    seen: set[str] = set()
    for member in members:
        key = _canonical_member_key(member.path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(member)
    return tuple(unique)


def _validate_page(*, limit: object, offset: object, member_limit: object) -> None:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
        raise ValueError("Duplicate group limit must be between 1 and 1000.")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("Duplicate group offset must be a non-negative integer.")
    if (
        not isinstance(member_limit, int)
        or isinstance(member_limit, bool)
        or not 2 <= member_limit <= 1000
    ):
        raise ValueError("Duplicate member limit must be between 2 and 1000.")


type _Scored = tuple[DuplicateCandidateMember, int, tuple[str, ...]]


def _below_better_copies(scored: list[_Scored]) -> list[_Scored]:
    """0.9.9: a file made from a lossy one scores below the best real copy that is at least as
    good as its source, whatever its size, tags or cover add. 0.9.11: a copy whose sound was
    changed scores below every copy with its own sound."""

    found: list[_Scored] = []
    for member, score, reasons in scored:
        origin = member.made_from
        if member.sound is not None and member.sound.changed:
            own_sound = [
                points
                for other, points, _reasons in scored
                if other.sound is None or not other.sound.changed
            ]
            phrase = f"{member.sound.phrase[0].upper()}{member.sound.phrase[1:]}"
            if own_sound and score >= min(own_sound):
                score = max(min(own_sound) - 1, 0)
                phrase += ": scored below the copies with their own sound"
            found.append((member, score, (*reasons, phrase)))
            continue
        if origin is None:
            found.append((member, score, reasons))
            continue
        own = member.counted_bitrate or 0
        better = [
            points
            for other, points, _reasons in scored
            if other.made_from is None
            and other.possible_origin is None
            and (
                other.lossless
                or str(other.path) in origin.sources
                or (other.counted_bitrate or 0) >= own
            )
        ]
        phrase = f"{origin.phrase[0].upper()}{origin.phrase[1:]}"
        if better and score >= max(better):
            score = max(max(better) - 1, 0)
            reasons = (*reasons, f"{phrase}: scored below the original copies")
        else:
            reasons = (*reasons, phrase)
        found.append((member, score, reasons))
    return found


def _assess_keep_candidates(
    members: tuple[DuplicateCandidateMember, ...], *, reference_duration_ms: int
) -> tuple[DuplicateKeepAssessment, ...]:
    """Rank quality/completeness evidence without making a deletion decision."""

    maximum_bitrate = max((member.counted_bitrate or 0 for member in members), default=0)
    maximum_sample_rate = max((member.sample_rate or 0 for member in members), default=0)
    maximum_size = max(member.size_bytes for member in members)
    reference_duration = reference_duration_ms / 1000
    scored: list[tuple[DuplicateCandidateMember, int, tuple[str, ...]]] = []
    for member in members:
        reasons: list[str] = []
        bitrate_points = (
            0
            if member.counted_bitrate is None or maximum_bitrate == 0
            else round(35 * member.counted_bitrate / maximum_bitrate)
        )
        reasons.append(
            "Bitrate unknown (+0/35)"
            if member.counted_bitrate is None
            else f"Bitrate {member.counted_bitrate / 1000:.0f} kbps (+{bitrate_points}/35)"
        )
        sample_points = (
            0
            if member.sample_rate is None
            else 10
            if member.sample_rate == maximum_sample_rate
            else 5
        )
        reasons.append(
            "Sample rate unknown (+0/10)"
            if member.sample_rate is None
            else f"Sample rate {member.sample_rate / 1000:.1f} kHz (+{sample_points}/10)"
        )
        if member.duration_seconds is None:
            duration_points = 0
            reasons.append("Duration unknown (+0/20)")
        else:
            delta = abs(member.duration_seconds - reference_duration)
            duration_points = max(0, 20 - min(20, round(delta * 2)))
            reasons.append(f"Fingerprint-duration difference {delta:.1f} s (+{duration_points}/20)")
        metadata_points = 5 * sum(
            bool(value and value.strip()) for value in (member.title, member.artist, member.album)
        )
        reasons.append(f"Core metadata completeness (+{metadata_points}/15)")
        artwork_points = 5 if member.artwork_count else 0
        reasons.append(
            f"Embedded artwork {'present' if artwork_points else 'absent'} (+{artwork_points}/5)"
        )
        channel_points = 5 if member.channels == 2 else 3 if member.channels == 1 else 0
        reasons.append(
            "Channel count unknown (+0/5)"
            if member.channels is None
            else f"{member.channels}-channel audio (+{channel_points}/5)"
        )
        size_points = 5 if member.size_bytes == maximum_size else 0
        reasons.append(
            f"{'Largest file in group' if size_points else 'Smaller file in group'} "
            f"(+{size_points}/5; weak evidence)"
        )
        score = (
            bitrate_points
            + sample_points
            + duration_points
            + metadata_points
            + artwork_points
            + channel_points
            + size_points
        )
        scored.append((member, score, tuple(reasons)))
    scored = _below_better_copies(scored)
    ordered = sorted(scored, key=lambda item: (-item[1], str(item[0].path).casefold()))
    best_score = ordered[0][1]
    tied_best = sum(score == best_score for _member, score, _reasons in ordered) > 1
    rank_by_id: dict[int, int] = {}
    previous_score: int | None = None
    rank = 0
    for position, (member, score, _reasons) in enumerate(ordered, start=1):
        if score != previous_score:
            rank = position
            previous_score = score
        rank_by_id[member.inventory_record_id] = rank
    return tuple(
        DuplicateKeepAssessment(
            inventory_record_id=member.inventory_record_id,
            score=score,
            rank=rank_by_id[member.inventory_record_id],
            recommended=score == best_score and not tied_best,
            tied_best=score == best_score and tied_best,
            reasons=reasons,
        )
        for member, score, reasons in scored
    )
