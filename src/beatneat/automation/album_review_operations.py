"""Album-mode Review uses the same decision and file transaction authority as track Review."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import exact_files
from beatneat.application.album_review import AlbumReview, AlbumReviewTrack, inspect_album
from beatneat.application.review_warnings import approval_warnings
from beatneat.automation.serialization import document
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.db.settings_repository import UserSettingsRepository

if TYPE_CHECKING:
    from beatneat.application.review_recording import DeferredRecordingMatch
    from beatneat.automation.service import AutomationService


def _stamp(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, slots=True)
class _AlbumSource:
    file: exact_files.Held
    named: os.stat_result

    def check(self) -> None:
        # On Windows ctime can mean different things for a name and a handle.
        # Compare each to its own observation, never one to the other.
        file = self.file
        opened = os.fstat(file.fd)
        current = file.path.lstat()
        if (
            not stat.S_ISREG(current.st_mode)
            or _stamp(opened) != _stamp(file.info)
            or _stamp(current) != _stamp(self.named)
            or exact_files.version(current) != exact_files.version(opened)
        ):
            raise exact_files.Changed("The album source changed.")
        if exact_files.same_id(file.info, self.named):
            if not exact_files.same_id(file.info, current):
                raise exact_files.Changed("The album source was replaced.")
        else:
            # Without a lasting number this reads the name again, even under the lock and on a
            # very large album. Holding the file open proves nothing there.
            file.check()


@dataclass(frozen=True, slots=True)
class AlbumReviewAuthority:
    """The exact album view that licenses an approval or confirmed Bulk Apply."""

    path: Path
    review_id: str
    # 0.8.63: the members this Apply repaired or converted first, with the size and time they
    # were confirmed at (normalized path, size, time). Their new bytes are the confirmed repair's
    # result, so the view is compared as it was confirmed. Before, any repair before an album's
    # write made the view differ ("The album proposals changed").
    repaired: tuple[tuple[str, int, int], ...] = ()

    def read(self, session: Session) -> AlbumReview:
        album = _inspect(session, self.path)
        if _view(_as_confirmed(album, self.repaired))["review_id"] != self.review_id:
            raise ValueError("The album proposals changed. Refresh Album mode before continuing.")
        return album

    def save_matches(
        self,
        sessions: sessionmaker[Session],
        matches: list[DeferredRecordingMatch],
        selections: list[dict[str, str]],
    ) -> AlbumReviewAuthority:
        """Refresh only the confirmed sources, between two exact reads under one write lock."""
        if not matches:
            return self
        # Hash outside the database lock. The album is bounded, and only the
        # members edited outside BeatNeat need to be held again.
        with ExitStack() as stack:
            try:
                held = []
                for match in matches:
                    source = match.source
                    named = source.path.lstat()
                    file = stack.enter_context(exact_files.hold(source.path, source))
                    if file.info.st_mtime_ns != source.modified_time_ns:
                        raise ValueError("The file changed. Preview the album again.")
                    held.append(_AlbumSource(file, named))
                with sessions.begin() as session:
                    self.lock_for_write(session)
                    original = self.read(session)
                    for match in matches:
                        match.save(session)
                    refreshed = _inspect(session, self.path)
                    if {t.inventory_record_id for t in original.tracks} != {
                        t.inventory_record_id for t in refreshed.tracks
                    } or _selections(refreshed) != selections:
                        raise ValueError(
                            "The confirmed album members changed. Preview the album again."
                        )
                    for item in held:
                        item.check()
                    # Only these comparisons ran between the two reads. Bind
                    # the final write to the exact resulting view, including
                    # new tags and stamps. Never ignore a member's identity.
                    return replace(self, review_id=_view(refreshed)["review_id"])
            except OSError as error:
                raise ValueError(
                    "The file changed or is in use. Preview the album again."
                ) from error

    def after_repairs(self, confirmed: Mapping[str, tuple[int, int]]) -> AlbumReviewAuthority:
        """The same authority once the members in ``confirmed`` (normalized path -> the size and
        time confirmed) were repaired or converted first by this Apply."""

        return replace(
            self,
            repaired=tuple(sorted((key, size, time) for key, (size, time) in confirmed.items())),
        )

    def approved_selections(self, session: Session) -> list[dict[str, str]]:
        return _selections(self.read(session))

    def confirmation(self, bulk_plan_id: str) -> str:
        """Keep ordinary Bulk Apply and album confirmation identifiers distinct."""
        return hashlib.sha256(f"album-review:{self.review_id}:{bulk_plan_id}".encode()).hexdigest()

    def lock_for_write(self, session: Session) -> None:
        """Keep a competing change from slipping between the reviewed read and the write."""
        if active_rehearsal() is None:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")


class AlbumReviewOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def inspect(self, path: Path) -> dict[str, Any]:
        """Read the current album, its proposals and the reasons for individual Review."""
        with self._service.session_factory() as session:
            album = _inspect(session, path)
        # A preview may settle this warning. Keep it out of the proposal snapshot
        # that binds approval and execution to the same album and file facts.
        view = _view(album)
        for row, track in zip(view["tracks"], album.tracks, strict=True):
            if track.proposal is not None:
                row["proposal"]["approval_warnings"] = list(approval_warnings(track.proposal))
                row["proposal"]["recording_check_pending"] = track.proposal.recording_check_pending
        return view

    def approve(self, path: Path, review_id: str) -> dict[str, Any]:
        """Approve exactly the displayed eligible proposals in one database transaction."""
        authority = AlbumReviewAuthority(path, review_id)
        with self._service.session_factory.begin() as session:
            authority.lock_for_write(session)
            eligible = _eligible(authority.read(session))
            repository = IdentificationReviewRepository(session)
            pending = _targets(row for row in eligible if row.state == "ready")
            approved = repository.approve_candidates(pending) if pending else 0
            existing = _targets(row for row in eligible if row.state == "approved")
            if existing:
                repository.renew_approved_candidates(existing, reuse_unused=True)
            refreshed = _inspect(session, path)
        return {**_view(refreshed), "approved": approved, "media_changed": False}

    def preview(
        self, path: Path, review_id: str, *, navidrome_write_now: bool = False
    ) -> dict[str, Any]:
        authority = AlbumReviewAuthority(path, review_id)
        with self._service.session_factory() as session:
            selections = authority.approved_selections(session)
        return self._service.preview_bulk_review_apply(
            selections, album_review=authority, navidrome_write_now=navidrome_write_now
        )

    def execute(
        self,
        path: Path,
        review_id: str,
        confirmation_id: str,
        source_removal_confirmation_id: str | None,
        *,
        playlist_exception_confirmation_id: str | None = None,
        navidrome_write_now: bool = False,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        authority = AlbumReviewAuthority(path, review_id)
        with self._service.session_factory() as session:
            selections = authority.approved_selections(session)
        return self._service.execute_bulk_review_apply(
            selections,
            confirmation_id=confirmation_id,
            source_removal_confirmation_id=source_removal_confirmation_id,
            playlist_exception_confirmation_id=playlist_exception_confirmation_id,
            album_review=authority,
            navidrome_write_now=navidrome_write_now,
            progress=progress,
            is_cancelled=is_cancelled,
        )


def _inspect(session: Session, path: Path) -> AlbumReview:
    if UserSettingsRepository(session).load().review_album_mode != "on":
        raise ValueError(
            "Turn on Album mode in Review under Identification and research > Review in Settings."
        )
    return inspect_album(session, path.expanduser())


def _targets(rows: Iterable[AlbumReviewTrack]) -> tuple[ReviewDecisionTarget, ...]:
    return tuple(
        ReviewDecisionTarget(Path(row.path), row.proposal.top_candidate_id)
        for row in rows
        if row.proposal is not None
    )


def _selections(album: AlbumReview) -> list[dict[str, str]]:
    included = _eligible(album)
    if any(row.state != "approved" for row in included):
        raise ValueError("Approve the agreeing proposals before previewing Album Apply.")
    return [
        {"path": str(target.path), "candidate_id": target.candidate_id}
        for target in _targets(included)
    ]


def _eligible(album: AlbumReview) -> tuple[AlbumReviewTrack, ...]:
    eligible = tuple(row for row in album.tracks if row.state in {"ready", "approved"})
    if len(eligible) < 2:
        raise ValueError(
            "At least two agreeing proposals are needed. Review these tracks individually."
        )
    return eligible


def _as_confirmed(album: AlbumReview, repaired: Iterable[tuple[str, int, int]]) -> AlbumReview:
    """The album with each repaired member's size and time as they were confirmed."""

    confirmed = {key: (size, time) for key, size, time in repaired}
    if not confirmed:
        return album
    tracks = tuple(
        replace(track, size_bytes=identity[0], modified_time_ns=identity[1])
        if (identity := confirmed.get(normalize_path(Path(track.path)))) is not None
        else track
        for track in album.tracks
    )
    return replace(album, tracks=tracks)


def _view(album: AlbumReview) -> dict[str, Any]:
    result = document(album)
    snapshot = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {**result, "review_id": hashlib.sha256(snapshot.encode("utf-8")).hexdigest()}
