"""Bounded read-only analysis of files sharing current fingerprint evidence."""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Select, func, not_, or_, select

from beatneat.application.audio_quality import quality_settings
from beatneat.application.video_tracks import (
    INCLUDE,
    LEAVE_OUT,
    VideoTrackIndex,
    stored_video_condition,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.duplicate_copies import CopyFacts, folder_fit, lossless_suffix, rank_copies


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
    *,
    leave_out_video: bool | VideoTrackIndex = False,
    excluded: Collection[str] = (),
    ranges: Collection[tuple[int, int]] = (),
) -> Select[tuple[int]]:
    """The current exact-fingerprint groups, with their stable fingerprint IDs.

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
            InventoryRecordModel.status != "unavailable",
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

    def __init__(self, session_factory: SessionFactory, *, video_tracks: str = INCLUDE) -> None:
        self._session_factory = session_factory
        self._videos = VideoTrackIndex(session_factory, policy=video_tracks)

    @classmethod
    def for_settings(
        cls, session_factory: SessionFactory, settings: object
    ) -> DuplicateAnalysisService:
        """The service of a ``UserSettings`` (its ``duplicate_copies_video_tracks``)."""

        return cls(
            session_factory,
            video_tracks=str(getattr(settings, "duplicate_copies_video_tracks", LEAVE_OUT)),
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
                leave_out_video=self._videos, excluded=excluded
            ).subquery()
            return int(session.scalar(select(func.count()).select_from(grouped)) or 0)

    def _decided_left_out(self, session: Any) -> frozenset[str]:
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
        grouped = fingerprint_group_ids(leave_out_video=self._videos).subquery()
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
                record.current_fingerprint_id.in_(select(grouped.c.id)),
                record.fingerprint_state == "ready",
                record.status != "unavailable",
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
            excluded = _without_paths(self._decided_left_out(session))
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
                        InventoryRecordModel.status != "unavailable",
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
                    InventoryRecordModel.status != "unavailable",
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
            groups: list[DuplicateCandidateGroup] = []
            for row in group_rows:
                member_rows = session.execute(
                    select(
                        InventoryRecordModel.id,
                        InventoryRecordModel.path,
                        InventoryRecordModel.size_bytes,
                        InventoryRecordModel.modified_time_ns,
                        InventoryRecordModel.duration_seconds,
                        InventoryRecordModel.bitrate,
                        InventoryRecordModel.sample_rate,
                        InventoryRecordModel.channels,
                        InventoryRecordModel.title,
                        InventoryRecordModel.artist,
                        InventoryRecordModel.album,
                        InventoryRecordModel.artwork_count,
                        InventoryRecordModel.metadata_state,
                        InventoryRecordModel.identification_state,
                        InventoryRecordModel.audio_integrity_findings,
                    )
                    .where(
                        InventoryRecordModel.current_fingerprint_id == row.id,
                        InventoryRecordModel.fingerprint_state == "ready",
                        InventoryRecordModel.status != "unavailable",
                        *_without_videos(self._videos),
                        *excluded,
                    )
                    .order_by(
                        InventoryRecordModel.normalized_path,
                        InventoryRecordModel.id,
                    )
                    .limit(member_limit)
                ).all()
                review = IdentificationReviewRepository(session)
                members_list: list[DuplicateCandidateMember] = []
                for member in member_rows:
                    identified_candidates = review.list_current_candidates(
                        Path(member.path), limit=1
                    )
                    identified = identified_candidates[0] if identified_candidates else None
                    members_list.append(
                        DuplicateCandidateMember(
                            inventory_record_id=member.id,
                            path=Path(member.path),
                            size_bytes=member.size_bytes,
                            modified_time_ns=member.modified_time_ns,
                            duration_seconds=member.duration_seconds,
                            bitrate=member.bitrate,
                            sample_rate=member.sample_rate,
                            channels=member.channels,
                            title=member.title,
                            artist=member.artist,
                            album=member.album,
                            artwork_count=member.artwork_count,
                            metadata_state=member.metadata_state,
                            identified_title=None if identified is None else identified.title,
                            identified_artist=None if identified is None else identified.artist,
                            identified_album=None if identified is None else identified.album,
                            identification_confidence_score=(
                                None if identified is None else identified.confidence_score
                            ),
                            identification_provider=None
                            if identified is None
                            else identified.provider,
                            identification_state=member.identification_state,
                            identification_candidate_status=(
                                None if identified is None else identified.status
                            ),
                        )
                    )
                raw_members = tuple(members_list)
                members = _unique_duplicate_members(raw_members)
                if len(members) < 2:
                    # One physical source can never be its own duplicate, even if a legacy
                    # catalog contains multiple stale rows that resolve to it.
                    continue
                repeated_rows = len(raw_members) - len(members)
                effective_total = max(len(members), int(row.member_count) - repeated_rows)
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
        return tuple(groups)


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


def fingerprint_keeper(
    group: DuplicateCandidateGroup, settings: UserSettings
) -> tuple[DuplicateCandidateMember, int, bool]:
    """Rank the score leaders by the saved copy rules using the available scan facts."""

    scores = {
        assessment.inventory_record_id: assessment.score for assessment in group.keep_assessments
    }
    score = max(scores.values())
    tied = sorted(
        (member for member in group.members if scores[member.inventory_record_id] == score),
        key=lambda member: (_canonical_member_key(member.path), str(member.path)),
    )
    if len(tied) == 1:
        return tied[0], score, False
    facts = [
        CopyFacts(
            path=str(member.path),
            lossless=lossless_suffix(member.path.suffix),
            bitrate=member.bitrate,
            integrity="not_checked",
            tag_status="written" if member.identification_candidate_status == "applied" else "none",
            sample_rate=member.sample_rate,
            channels=member.channels,
            size_bytes=member.size_bytes,
            duration=member.duration_seconds,
            folder_fit=folder_fit(
                str(member.path),
                album=member.album,
                artist=member.artist,
                album_artist=None,
                rank_sync_backups_last=settings.duplicate_copies_rank_sync_backups_last,
            ),
        )
        for member in tied
    ]
    winner = rank_copies(
        facts,
        order=settings.duplicate_copies_quality_order,
        priority=settings.duplicate_copies_location_priority,
        prefer_fitting_folders=settings.duplicate_copies_prefer_fitting_folders,
        quality=quality_settings(settings),
    )[0].facts.path
    return next(member for member in tied if str(member.path) == winner), score, True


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


def _assess_keep_candidates(
    members: tuple[DuplicateCandidateMember, ...], *, reference_duration_ms: int
) -> tuple[DuplicateKeepAssessment, ...]:
    """Rank quality/completeness evidence without making a deletion decision."""

    maximum_bitrate = max((member.bitrate or 0 for member in members), default=0)
    maximum_sample_rate = max((member.sample_rate or 0 for member in members), default=0)
    maximum_size = max(member.size_bytes for member in members)
    reference_duration = reference_duration_ms / 1000
    scored: list[tuple[DuplicateCandidateMember, int, tuple[str, ...]]] = []
    for member in members:
        reasons: list[str] = []
        bitrate_points = (
            0
            if member.bitrate is None or maximum_bitrate == 0
            else round(35 * member.bitrate / maximum_bitrate)
        )
        reasons.append(
            "Bitrate unknown (+0/35)"
            if member.bitrate is None
            else f"Bitrate {member.bitrate / 1000:.0f} kbps (+{bitrate_points}/35)"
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
